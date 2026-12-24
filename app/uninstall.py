"""Alles zurücknehmen, was der Teddy Manager in TeddyCloud eingerichtet hat (aufgerufen von uninstall.sh):

    docker exec teddy-manager python -m app.uninstall [--dry-run] [--files]

- Figuren bekommen den Inhalt zurück, den sie davor hatten (aus dem Änderungsprotokoll), sonst werden sie geleert.
- Die eigenen Einträge in tonies.custom.json, der Menüeintrag und Abend-Einstellungen der Boxen verschwinden.
- Mit --files auch die eigenen Ordner mit Liedern, gebauten Tonies und Bildern.
"""
import os
import shutil
import sys

from . import boxplan, builder, config, db, tc, transfer

FLAG = "uninstalled"        # hält den laufenden Teddy Manager davon ab, alles gleich wieder einzurichten


def main(argv):
    dry, files = "--dry-run" in argv, "--files" in argv
    do = (lambda text: print("would " + text)) if dry else (lambda text: print(text))
    failed = 0
    tc.use_saved()              # läuft als eigener Prozess, der die Adresse noch nicht kennt
    if not tc.connect() or tc.STATE["auth"]:
        print("TeddyCloud is not reachable:", tc.STATE["error"] or "login needed")
        return 2
    if not dry:
        db.set_setting(FLAG, "1")
    models = []
    for t in db.q("SELECT uid, name FROM tonies"):
        ruid, model = tc.uid_to_ruid(t["uid"]), builder.model_for(t["uid"])
        models.append(model)
        try:
            now = tc.content_state(tc.tag_info(ruid))
            if now["tonie_model"] != model and not now["source"].startswith(f"lib://{config.TM_SUB}/"):
                continue            # gehört uns nicht mehr
            old = builder.before_us(ruid)
            do(f"restore {t['name']}: {old['source'] or '(empty)'}")
            if not dry:
                tc.content_set(ruid, "release", **old)
        except tc.TCError as e:
            failed += 1
            print(f"FAILED {t['name']}: {e}")
    if models:
        do(f"remove {len(models)} entries from tonies.custom.json")
        if not dry:
            for m in models:
                try:
                    tc.custom_delete([m])
                except tc.TCError as e:
                    failed += 1
                    print(f"FAILED {m}: {e}")
            tc.reload_tonies()
    try:
        for name in boxplan.reset(dry):
            do(f"reset the evening settings of box {name}")
    except tc.TCError as e:
        failed += 1
        print("FAILED box settings:", e)
    if files and not failed and not (transfer.shared("library") and transfer.shared("custom_img")):     # vor unseren Ordnern: legt sie sonst wieder an
        do("delete what was uploaded to TeddyCloud")
        if not dry:
            transfer.remove_all()
    folders = [os.path.join(config.PLUGIN_DIR, "teddy-manager")] + ([config.TM_DIR, config.IMG_DIR] if files and not failed else [])
    for path in folders:
        # nur eigene Ordner, nie die Library oder TeddyClouds Bilderordner selbst
        if os.path.isdir(path) and os.path.realpath(path) not in {os.path.realpath(p) for p in (config.LIB_DIR, os.path.dirname(config.IMG_DIR), "/")}:
            do(f"delete {path}")
            if not dry:
                shutil.rmtree(path, ignore_errors=True)
    if files and failed:
        print("Songs and pictures are kept because not everything could be restored.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
