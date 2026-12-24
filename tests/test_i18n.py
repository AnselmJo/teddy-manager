"""Texte: Deutsch und Englisch vollständig, und jede Meldung des Servers hat eine englische Fassung (static/i18n.js)."""
import ast
import glob
import json
import os
import re
import shutil
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(__file__))
CALLS = {"need", "HTTPException", "BuildError", "TCError", "AuthRequired", "ImportError_", "ValueError", "set_status", "Unexpected", "TafError", "WrongPassword",
         "_upd", "_set_status", "PlainTextResponse"}


def text(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(v.value if isinstance(v, ast.Constant) else "7" for v in node.values)
    return None


def server_messages():
    out = set()
    for path in glob.glob(os.path.join(ROOT, "app", "*.py")):
        tree = ast.parse(open(path, encoding="utf-8").read())
        for n in ast.walk(tree):
            nodes = []
            if isinstance(n, ast.Call) and getattr(n.func, "id", getattr(n.func, "attr", "")) in CALLS:
                for a in list(n.args) + [k.value for k in n.keywords if k.arg in ("msg", "message", "step", "error", "detail")]:
                    nodes += [x for x in ast.walk(a) if isinstance(x, (ast.Constant, ast.JoinedStr))] \
                        if isinstance(a, (ast.IfExp, ast.BinOp, ast.BoolOp)) else [a]
            elif isinstance(n, ast.Return) and isinstance(n.value, ast.Tuple):   # return 400, "Meldung" / return "Meldung", False
                nodes = n.value.elts
            out |= {s for s in map(text, nodes) if s}
    # nur Sätze und Wörter für Menschen: keine Schlüssel, SQL, Pfade, Muster
    return sorted(s for s in out if (" " in s.strip() or s[0].isupper()) and not s.startswith(("SELECT", "UPDATE", "http", "/", "[", "\\"))
                  and "=?" not in s and "{" not in s)


def node(script):
    exe = shutil.which("node")
    if not exe:
        pytest.skip("node fehlt")
    src = open(os.path.join(ROOT, "static", "i18n.js"), encoding="utf-8").read()
    pre = "globalThis.localStorage={getItem:()=>'en'};\n"
    return json.loads(subprocess.run([exe, "-e", pre + src + "\n" + script], capture_output=True, text=True, check=True).stdout)


def lang_files():
    return sorted(glob.glob(os.path.join(ROOT, "static", "lang", "*.json")))


def test_every_language_is_complete():
    """Weitere Sprachen: alle Schlüssel da, keine überzähligen, dieselben Platzhalter."""
    langs, en = node("console.log(JSON.stringify([Object.keys(LANGS), I18N.en]))")
    assert sorted(langs) == sorted(["de", "en"] + [os.path.basename(p)[:-5] for p in lang_files()])
    for path in lang_files():
        with open(path, encoding="utf-8") as f:
            other = json.load(f)
        assert set(other) == set(en), (path, set(en) ^ set(other))
        for k, text_ in en.items():
            assert set(re.findall(r"{\w+}", text_)) == set(re.findall(r"{\w+}", other[k])), (path, k)
            assert "<" not in other[k], (path, k)


def test_every_used_text_exists():
    keys = set(node("console.log(JSON.stringify(Object.keys(I18N.de)))"))
    for name in ("app.js", "admin.js"):
        with open(os.path.join(ROOT, "static", name), encoding="utf-8") as f:
            used = set(re.findall(r"""\bt\(\s*"([A-Za-z0-9]+)"[,)]""", f.read()))
        assert used <= keys, (name, used - keys)


def test_both_languages_have_all_keys():
    keys = node("console.log(JSON.stringify([Object.keys(I18N.de), Object.keys(I18N.en)]))")
    assert set(keys[0]) == set(keys[1])


def test_server_messages_are_translated():
    msgs = server_messages()
    assert len(msgs) > 50
    out = node(f"console.log(JSON.stringify({json.dumps(msgs)}.map(srv)))")
    german = [m for m, o in zip(msgs, out) if o == m and m not in SAME]
    assert not german, f"Ohne englische Fassung in SERVER_EN (static/i18n.js): {german}"


# gleich in beiden Sprachen
SAME = {"ffmpeg: 7", "7 7", "7 GB", "Not found", "TeddyCloud GET /api/sse -> HTTP 7", "HTTP 7", "0–100 %", "5–180 min", "OK", "TAF (7)", "Album?", "Box?", "Name/URL?", "Name?", "Tonie?", "UID?", "URL: http(s)://…", "Video-ID?",
        "TeddyCloud 7 7 -> HTTP 77", "TeddyCloud GET /api/getTagInfo -> HTTP 77"}


def test_combined_message():
    msg = "TeddyCloud nicht erreichbar (ConnectError: x) Neuer Versuch folgt automatisch."
    assert node(f"console.log(JSON.stringify([srv({json.dumps(msg)})]))") == ["TeddyCloud unreachable (ConnectError: x) Trying again automatically."]


def test_other_browser_languages_get_english():
    src = open(os.path.join(ROOT, "static", "i18n.js"), encoding="utf-8").read()
    exe = shutil.which("node") or pytest.skip("node fehlt")
    pre = "globalThis.localStorage={getItem:()=>null};Object.defineProperty(globalThis,'navigator',{value:{language:'%s'}});\n"
    for lang, want in (("it-IT", "en"), ("fr-FR", "fr"), ("de-AT", "de"), ("en-GB", "en")):
        out = subprocess.run([exe, "-e", pre % lang + src + "\nconsole.log(LANG)"], capture_output=True, text=True, check=True)
        assert out.stdout.strip() == want
