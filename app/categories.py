"""Lieder automatisch in Kategorien einordnen (Schlaflieder, Weihnachten, Tanzen …).

Standard: Stichwörter in Titel, Interpret, Album und Dateiname – kostenlos, offline, ohne Einrichtung.
Optional: ein KI-Dienst mit OpenAI-kompatibler Schnittstelle (z. B. Ollama, lokal und kostenlos).
An die KI gehen nur Titel, Interpret und Album – keine Audiodaten.
Rangfolge: von Hand > Stichwörter > KI. Von Hand gesetzte Kategorien fasst die Automatik nie an
(auch nicht beim Neu-Einordnen); passen Stichwörter, gelten nur sie; die KI ergänzt nur Titel ohne Treffer.
Ohne erreichbare KI bleiben frühere KI-Ergebnisse (auch per Kopieren & Einfügen) erhalten.
"""
import json
import logging
import os
import re
import threading
import time
from urllib.parse import urlparse

import httpx

from . import config, db

log = logging.getLogger("tm.categories")

# (Name deutsch, Name englisch, Farbe, Stichwörter)
DEFAULTS = [
    ("Schlaflieder", "Lullabies", "#1e3a8a",
     "schlaf, schlaflieder, gutenachtlieder, schlummer, gute nacht, gutenacht, guten abend, wiegenlied, lullaby, sleep, sandmann, sandmännchen, "
     "träum, mond, sternlein, abendlied, la le lu, lalelu, nachtlied, kuschel, bettzeit, bedtime, goodnight, twinkle"),
    ("Weihnachten", "Christmas", "#c62828",
     "weihnacht, weihnachtslieder, advent, nikolaus, christkind, tannenbaum, schneeflöckchen, glöckchen, jingle, christmas, xmas, "
     "santa, stille nacht, heilige nacht, rudolph, rentier, kinderlein kommet, lasst uns froh, plätzchen, krippe"),
    ("Tanzen & Bewegung", "Dance & move", "#fb8c00",
     "tanz, tanzlieder, dance, bewegung, bewegungslieder, hüpf, hopp, klatsch, stampf, fliegerlied, rote pferd, hände hoch, hoch die hände, "
     "aramsamsam, macarena, zumba, disco, party, jump, shake, boogie, polonaise, kopf schulter, körperteil, "
     "fitness, hampel, gymnastik, turnen"),
    ("Lustig & Quatsch", "Funny", "#fdd835",
     "quatsch, lustig, witzig, verrückt, blödsinn, unsinn, crazy, funny, silly, drei chinesen, kontrabass, "
     "schnappi, pups, pipi, kacka, popo, klo, langweilig, schabernack, kuddelmuddel"),
    ("Tiere", "Animals", "#2e7d32",
     "tier, tierlieder, katze, kätzchen, hund, ente, entchen, häschen, vögel, vogel, frosch, affe, elefant, krokodil, pferd, kuh, "
     "schwein, hase, igel, fuchs, löwe, giraffe, dino, schnecke, biene, käfer, raupe, maus, bär, eisbär, zoo, "
     "bauernhof, farm, animal, kuckuck, spinne, esel, papagei, gorilla, pavian, alpaka, lama, fisch, shark, hai, "
     "wal, pinguin, tiger, zebra, schaf, ziege, huhn, hahn"),
    ("Jahreszeiten & Feste", "Seasons & holidays", "#8d6e63",
     "jahres, frühling, sommer, herbst, winter, schnee, laterne, sankt martin, st. martin, ostern, osterhase, "
     "regen, drachen, karneval, fasching, halloween"),
    ("Geburtstag", "Birthday", "#ec407a", "geburtstag, birthday, wie schön dass du geboren"),
    ("Fernsehen & Film", "TV & movies", "#8e24aa",
     "fernseh, intro, paw patrol, peppa, feuerwehrmann sam, biene maja, sendung mit der maus, sesamstraße, "
     "sesame, disney, pocahontas, eiskönigin, frozen, vaiana, moana, könig der löwen, lion king, encanto, pumuckl, "
     "benjamin blümchen, bibi blocksberg, bibi & tina, pippi, wickie, heidi, bob der baumeister, conni, lausemaus, "
     "lummerland, puppenkiste, jim knopf, bluey, cocomelon, titellied, titelsong, theme song, soundtrack, kika, toggo"),
]

BATCH = 25          # Titel pro KI-Anfrage (klein genug auch für lokale Modelle)
STATE = {"running": False, "error": "", "last_run": None, "ai_used": False}
_wake = threading.Event()


# ---------- Stichwörter ----------
def _norm(s):
    return " " + re.sub(r"\s+", " ", (s or "").lower().replace("ß", "ss")) + " "


def words(text):
    return [w.strip() for w in (text or "").split(",") if w.strip()]


def _hit(word, text, whole=False):
    w = _norm(word).strip()
    if not w:
        return False
    if whole:                             # nur ganze Wörter (Interpret: „Sommer“ nicht in „Sommerland“)
        return re.search(r"(?<![a-zäöü0-9])" + re.escape(w) + r"(?![a-zäöü0-9])", text) is not None
    if len(w) >= 5:                       # lange Wörter auch mitten im Wort („Einschlaflied“)
        return w in text
    return re.search(r"(?<![a-zäöü0-9])" + re.escape(w), text) is not None   # kurze nur am Wortanfang („Ente“, nicht „Rente“)


def media_text(m):
    """(Text für normale Treffer, Interpret nur für ganze Wörter). Der Interpret wird aus dem Dateinamen entfernt."""
    artist = (m.get("artist") or "").strip()
    orig = m.get("orig_name") or ""
    if artist:
        orig = re.sub(re.escape(artist), " ", orig, flags=re.I)
    return _norm(" ".join([m.get("title") or "", m.get("album") or "", orig])), _norm(artist)


def rule_match(cats, text):
    main, artist = text if isinstance(text, tuple) else (text, "")
    return [c["id"] for c in cats
            if any(_hit(w, main) or (artist.strip() and _hit(w, artist, whole=True)) for w in words(c["words"]))]


def categories():
    return db.q("SELECT * FROM categories ORDER BY pos, id")


def seed(lang="de"):
    """Beim ersten Start Vorschläge anlegen (danach nie wieder, auch wenn alle gelöscht wurden)."""
    if db.get_setting("cats_seeded"):
        return
    with db.tx() as c:
        if not c.execute("SELECT 1 FROM categories LIMIT 1").fetchone():
            for i, (de, en, color, kw) in enumerate(DEFAULTS):
                c.execute("INSERT INTO categories(name,color,words,pos,created) VALUES(?,?,?,?,?)",
                          (en if lang == "en" else de, color, kw, i, time.time()))
    db.set_setting("cats_seeded", "1")


def guess_theme(name):
    """Thema eines Tonies aus seinem Namen erraten („Einschlaflieder“ → Schlaflieder)."""
    cats = categories()
    text = _norm(name)
    for c in cats:   # Kategoriename steckt im Tonie-Namen („Weihnachten“)
        if any(len(w) >= 5 and w in text for w in re.findall(r"[a-zäöü]+", _norm(c["name"]))):
            return c["id"]
    hits = rule_match(cats, text)
    return hits[0] if hits else None


# ---------- KI (optional, OpenAI-kompatibel) ----------
def ai_config():
    return {"url": (db.get_setting("ai_url") or os.environ.get("AI_URL", "")).strip(),
            "model": (db.get_setting("ai_model") or os.environ.get("AI_MODEL", "")).strip(),
            "key": (db.get_setting("ai_key") or os.environ.get("AI_KEY", "")).strip()}


def ai_enabled(cfg=None):
    cfg = cfg or ai_config()
    return bool(cfg["url"] and cfg["model"])


def endpoint(url):
    """Ollama-Adresse ohne Pfad → …/v1/chat/completions; …/v1 → …/v1/chat/completions."""
    url = url.rstrip("/")
    if url.endswith("/chat/completions"):
        return url
    if urlparse(url).path in ("", "/"):
        return url + "/v1/chat/completions"
    return url + "/chat/completions"


SYSTEM = ("You sort songs for a children's audio player into categories. For each song choose the categories "
          "that clearly fit, usually zero to two. Use title, artist and album. If unsure, choose none. "
          'Reply with JSON only: {"songs": [{"id": <song id>, "categories": [<category ids>]}]}')


def _parse(text):
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
    start = min([i for i in (text.find("{"), text.find("[")) if i >= 0], default=-1)
    if start < 0:
        raise ValueError("Antwort enthält kein JSON")
    return json.JSONDecoder().raw_decode(text[start:])[0]


def _payload(cats, items):
    return {"categories": [{"id": c["id"], "name": c["name"], "examples": words(c["words"])[:8]} for c in cats],
            "songs": [{"id": m["id"], "title": m["title"], "artist": m.get("artist") or "",
                       "album": m.get("album") or ""} for m in items]}


def _rows(data):
    rows = data.get("songs", data.get("items", [])) if isinstance(data, dict) else data
    if isinstance(data, dict) and not rows:   # auch {"12": [3, 5]} akzeptieren
        rows = [{"id": k, "categories": v} for k, v in data.items() if str(k).isdigit()]
    return rows if isinstance(rows, list) else []


def _refs(data, cats, wanted, keys=None):
    """{media_id: [Verweis, …]}; Verweis = Kategorie-ID (int) oder Schlüssel einer neuen Kategorie (str)."""
    valid = {c["id"] for c in cats}
    by_name = {c["name"].casefold(): c["id"] for c in cats}
    keys = keys or {}
    out = {}
    for row in _rows(data):
        try:
            mid = int(row.get("id"))
            raw = row.get("categories") or []
        except (TypeError, ValueError, AttributeError):
            continue
        if mid not in wanted or not isinstance(raw, list):
            continue
        refs = []
        for x in raw:
            sx = str(x).strip()
            if sx.lstrip("-").isdigit() and int(sx) in valid:
                refs.append(int(sx))
            elif sx.casefold() in keys:
                refs.append(keys[sx.casefold()])
            elif sx.casefold() in by_name:   # manche Chats schreiben den Namen statt der Nummer
                refs.append(by_name[sx.casefold()])
        out[mid] = list(dict.fromkeys(refs))[:3]
    return out


def extract(text, cats, wanted):
    """KI-Antwort (auch mit Text drumherum oder ```json```) → {media_id: [category_id, …]} für bekannte IDs."""
    return _refs(_parse(text), cats, wanted)


def ai_classify(cats, items, cfg, timeout=300):
    """Gibt {media_id: [category_id, …]} zurück. Wirft bei Verbindungs- oder Formatfehlern."""
    body = {"model": cfg["model"], "stream": False, "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": SYSTEM},
                         {"role": "user", "content": json.dumps(_payload(cats, items), ensure_ascii=False)}]}
    headers = {"Authorization": f"Bearer {cfg['key']}"} if cfg["key"] else {}
    url = endpoint(cfg["url"])
    r = httpx.post(url, json=body, headers=headers, timeout=timeout)
    if r.status_code == 400 and "response_format" in r.text:   # Dienst kennt den JSON-Modus nicht
        body.pop("response_format")
        r = httpx.post(url, json=body, headers=headers, timeout=timeout)
    if r.status_code >= 400:
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:160]}")
    return extract(r.json()["choices"][0]["message"]["content"], cats, {m["id"] for m in items})


# ---------- KI per Kopieren & Einfügen (kostenloser Chat, ohne Schlüssel) ----------
PROMPT = {
    "de": ("Ordne diese Kinderlieder in Kategorien ein. Wähle pro Lied die Kategorien, die eindeutig passen "
           "(meist 0 bis 2), im Zweifel keine. Nutze Titel, Interpret und Album und dein Wissen über bekannte Lieder.\n"
           "{new}\n"
           "Antworte NUR mit JSON in genau diesem Format, ohne Erklärung:\n"
           '{"new_categories": [{"key": "n1", "name": "Fahrzeuge", "words": "auto, bagger, traktor, feuerwehr, zug"}], '
           '"songs": [{"id": 12, "categories": [3, "n1"]}, {"id": 13, "categories": []}]}\n'
           'Ohne neue Kategorien: "new_categories": [].\n\n'
           "Vorhandene Kategorien (Nummer = Name, Beispiele):\n{cats}\n\nLieder (Nummer: Titel – Interpret – Album):\n{songs}\n"),
    "en": ("Sort these children's songs into categories. For each song pick the categories that clearly fit "
           "(usually 0 to 2); if unsure, pick none. Use title, artist and album and what you know about well-known songs.\n"
           "{new}\n"
           "Reply ONLY with JSON in exactly this format, no explanation:\n"
           '{"new_categories": [{"key": "n1", "name": "Vehicles", "words": "car, digger, tractor, fire engine, train"}], '
           '"songs": [{"id": 12, "categories": [3, "n1"]}, {"id": 13, "categories": []}]}\n'
           'Without new categories: "new_categories": [].\n\n'
           "Existing categories (number = name, examples):\n{cats}\n\nSongs (number: title – artist – album):\n{songs}\n"),
}
NEW_RULE = {
    "de": ("Passt keine vorhandene Kategorie, aber mindestens 3 Lieder haben ein gemeinsames Thema, lege eine neue Kategorie an "
           "(höchstens {max}, kurzer deutscher Name, nicht doppelt zu einer vorhandenen). Gib für jede 5 bis 15 Stichwörter an, "
           "an denen man solche Lieder am Titel erkennt. Verweise im Lied auf neue Kategorien mit ihrem key."),
    "en": ("If no existing category fits but at least 3 songs share a theme, create a new category "
           "(at most {max}, short English name, no duplicate of an existing one). Give each 5 to 15 keywords "
           "that identify such songs by their title. Refer to new categories in a song by their key."),
}
NO_CATS = {"de": "(noch keine – lege passende Kategorien an)", "en": "(none yet – create suitable categories)"}
PASTE_MAX = 150     # passt bequem in ein kostenloses Chatfenster
NEW_MAX = 5         # neue Kategorien pro Antwort (ohne vorhandene: NEW_MAX_EMPTY)
NEW_MAX_EMPTY = 10


def _open_songs():
    """Lieder für die KI: automatisch, ohne Stichwort-Treffer und noch ohne Kategorie."""
    return db.q("""SELECT id, title, artist, album, ai_at FROM media WHERE deleted_at IS NULL AND cat_manual=0
                   AND kind!='podcast' AND id NOT IN (SELECT media_id FROM media_categories) ORDER BY ai_at IS NOT NULL, id""")


def prompt(lang="de"):
    """Text zum Kopieren in ChatGPT, Claude, Gemini … – zuerst Lieder, die noch keine KI gesehen hat."""
    cats = categories()
    songs = _open_songs()
    fresh = [m for m in songs if m["ai_at"] is None]
    pick = (fresh or songs)[:PASTE_MAX]
    if not pick:
        return {"text": "", "count": 0, "left": len(songs)}
    lang = lang if lang in PROMPT else "en"
    line = lambda m: f'{m["id"]}: ' + " – ".join(x for x in (m["title"], m["artist"], m["album"]) if x)
    cat_line = lambda c: f'{c["id"]} = {c["name"]}' + (f' ({", ".join(words(c["words"])[:6])})' if c["words"] else "")
    text = PROMPT[lang].replace("{new}", NEW_RULE[lang].replace("{max}", str(NEW_MAX if cats else NEW_MAX_EMPTY))) \
        .replace("{cats}", "\n".join(cat_line(c) for c in cats) if cats else NO_CATS[lang]) \
        .replace("{songs}", "\n".join(line(m) for m in pick))
    return {"text": text, "count": len(pick), "left": len(songs)}


def _new_cats(data, cats):
    """Vorgeschlagene neue Kategorien aus der Antwort: [{key, name, words}] (bereinigt, ohne Dubletten)."""
    raw = data.get("new_categories") or data.get("newCategories") or [] if isinstance(data, dict) else []
    have = {c["name"].casefold() for c in cats}
    out, seen = [], set()
    for i, n in enumerate(raw if isinstance(raw, list) else []):
        if not isinstance(n, dict):
            continue
        name = re.sub(r"\s+", " ", str(n.get("name") or "")).strip()[:40]
        key = str(n.get("key") or n.get("id") or name).strip()
        w = n.get("words") or n.get("keywords") or ""
        w = ", ".join(words(", ".join(map(str, w)) if isinstance(w, list) else str(w)))[:2000]
        if name and key and name.casefold() not in seen:
            seen.add(name.casefold())
            out.append({"key": key, "name": name, "words": w, "exists": name.casefold() in have})
    return out[:NEW_MAX if cats else NEW_MAX_EMPTY]


def _free_colors(cats):
    used = {config.color_hex(c["color"]) for c in cats}
    pal = list(config.COLORS.values())
    return [x for x in pal if x not in used] + pal


def apply_answer(text):
    """Eingefügte Chat-Antwort übernehmen. Rangfolge bleibt: von Hand und Stichwörter gehen vor.
    Neue Kategorien aus der Antwort werden angelegt, wenn mindestens ein Lied sie nutzt."""
    data = _parse(text)
    cats = categories()
    rows = {m["id"]: m for m in db.q("""SELECT id, title, artist, album, orig_name, cat_manual FROM media
                                         WHERE deleted_at IS NULL AND kind!='podcast'""")}
    new = _new_cats(data, cats)
    by_name = {c["name"].casefold(): c["id"] for c in cats}
    keys = {n["key"].casefold(): (by_name[n["name"].casefold()] if n["exists"] else "new:" + n["key"]) for n in new}
    found = _refs(data, cats, set(rows), keys)
    if not found and not _rows(data):
        raise ValueError("Antwort enthält keine Lieder")
    used = {r for ids in found.values() for r in ids if isinstance(r, str)}
    now, updated, sorted_in, created = time.time(), 0, 0, []
    with db.tx() as c:
        colors = _free_colors(cats)
        pos = (c.execute("SELECT MAX(pos) FROM categories").fetchone()[0] or 0) + 1
        ids_of = {}
        for n in new:
            ref = "new:" + n["key"]
            if n["exists"] or ref not in used:
                continue
            ids_of[ref] = c.execute("INSERT INTO categories(name,color,words,pos,created) VALUES(?,?,?,?,?)",
                                    (n["name"], colors[len(created) % len(colors)], n["words"], pos, now)).lastrowid
            created.append({"id": ids_of[ref], "name": n["name"], "words": n["words"]})
            pos += 1
        for mid, refs in found.items():
            m = rows[mid]
            if m["cat_manual"] or rule_match(cats, media_text(m)):
                continue
            ids = list(dict.fromkeys(ids_of.get(r, r) for r in refs if not isinstance(r, str) or r in ids_of))
            c.execute("DELETE FROM media_categories WHERE media_id=? AND source!='manual'", (mid,))
            c.executemany("INSERT INTO media_categories(media_id,category_id,source) VALUES(?,?,'ai')", [(mid, i) for i in ids])
            c.execute("UPDATE media SET ai_at=? WHERE id=?", (now, mid))
            updated += 1
            sorted_in += bool(ids)
        if created:   # Stichwörter neuer Kategorien gelten auch für andere (und künftige) Lieder
            fresh = [x for x in created if x["words"]]
            redo = [(mid,) for mid, m in rows.items() if fresh and not m["cat_manual"] and rule_match(fresh, media_text(m))]
            c.executemany("UPDATE media SET cat_at=NULL WHERE id=?", redo)
    if created:
        kick()
    return {"answered": len(found), "updated": updated, "sorted": sorted_in, "left": len(_open_songs()),
            "created": [x["name"] for x in created]}


# ---------- Hintergrund ----------
def pending_count():
    return db.q1("""SELECT COUNT(*) n FROM media WHERE deleted_at IS NULL AND cat_at IS NULL AND cat_manual=0
                    AND kind!='podcast'""")["n"]


def run_pending():
    rows = db.q("""SELECT id, title, artist, album, orig_name FROM media WHERE deleted_at IS NULL AND cat_at IS NULL
                   AND cat_manual=0 AND kind!='podcast' ORDER BY id""")
    if not rows:
        return
    cats = categories()
    cfg = ai_config()
    use_ai = bool(cats) and ai_enabled(cfg)
    STATE.update(running=True, error="", ai_used=use_ai)
    try:
        for i in range(0, len(rows), BATCH):
            chunk = rows[i:i + BATCH]
            rules = {m["id"]: rule_match(cats, media_text(m)) for m in chunk}
            ai = None
            ask = [m for m in chunk if not rules[m["id"]]]     # KI nur für Titel ohne Stichwort-Treffer
            if use_ai and ask:
                try:
                    ai = ai_classify(cats, ask, cfg)
                except Exception as e:   # KI nicht erreichbar: mit Stichwörtern weitermachen, nicht endlos neu versuchen
                    STATE["error"] = str(e)[:200]
                    log.warning("KI-Einordnung fehlgeschlagen: %s", e)
                    use_ai = False
            now = time.time()
            with db.tx() as c:
                for m in chunk:
                    mid = m["id"]
                    if c.execute("SELECT cat_manual FROM media WHERE id=?", (mid,)).fetchone()[0]:
                        continue   # inzwischen von Hand gesetzt
                    if rules[mid]:                                   # Stichwörter gehen vor
                        c.execute("DELETE FROM media_categories WHERE media_id=?", (mid,))
                        c.executemany("INSERT INTO media_categories(media_id,category_id,source) VALUES(?,?, 'rule')",
                                      [(mid, cid) for cid in rules[mid]])
                    elif ai is not None and mid in ai:               # KI hat geantwortet
                        c.execute("DELETE FROM media_categories WHERE media_id=?", (mid,))
                        c.executemany("INSERT INTO media_categories(media_id,category_id,source) VALUES(?,?, 'ai')",
                                      [(mid, cid) for cid in ai[mid]])
                        c.execute("UPDATE media SET ai_at=? WHERE id=?", (now, mid))
                    else:                                            # frühere KI-Ergebnisse behalten
                        c.execute("DELETE FROM media_categories WHERE media_id=? AND source!='ai'", (mid,))
                    c.execute("UPDATE media SET cat_at=? WHERE id=?", (now, mid))
    finally:
        STATE.update(running=False, last_run=time.time())


def rerun_all():
    with db.tx() as c:
        c.execute("UPDATE media SET cat_at=NULL WHERE cat_manual=0")
    kick()


def kick():
    _wake.set()


def _loop():
    while True:
        try:
            run_pending()
        except Exception:
            log.exception("Einordnung fehlgeschlagen")
        _wake.wait(120)
        _wake.clear()


def start(lang=None):
    if lang:        # sonst erst, wenn das erste Gerät seine Sprache meldet (Namen der Vorschläge)
        seed(lang)
    threading.Thread(target=_loop, daemon=True, name="categories").start()
