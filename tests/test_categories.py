"""Kategorien: Stichwort-Regeln, KI-Antworten (OpenAI-kompatibel) und die Hintergrund-Einordnung."""
import json
import time

import httpx
import pytest

from app import categories, db


@pytest.fixture()
def cats():
    with db.tx() as c:
        c.execute("DELETE FROM media_categories")
        c.execute("DELETE FROM categories")
        c.execute("DELETE FROM media")
    db.set_setting("cats_seeded", None)
    for k in ("ai_url", "ai_model", "ai_key"):
        db.set_setting(k, None)
    categories.seed("de")
    return {c["name"]: c["id"] for c in categories.categories()}


def add_media(title, artist="", kind="lied"):
    with db.tx() as c:
        return c.execute("INSERT INTO media(kind,title,artist,path,sha256,created) VALUES(?,?,?,?,?,?)",
                         (kind, title, artist, f"x/{title}.mp3", f"{title}-{time.time()}", time.time())).lastrowid


def names(cats, ids):
    rev = {v: k for k, v in cats.items()}
    return sorted(rev[i] for i in ids)


@pytest.mark.parametrize("title,expected", [
    ("Weißt du, wieviel Sternlein stehen", ["Schlaflieder"]),
    ("Einschlaflied für Mia", ["Schlaflieder"]),
    ("In der Weihnachtsbäckerei", ["Weihnachten"]),
    ("Das Fliegerlied", ["Tanzen & Bewegung"]),
    ("Alle meine Entchen", ["Tiere"]),
    ("Meine Rente ist sicher", []),            # „ente“ nur am Wortanfang
    ("Happy Birthday", ["Geburtstag"]),
    ("Paw Patrol Titelsong", ["Fernsehen & Film"]),
    ("Baby Shark", ["Tiere"]),
    ("Jeder muss auf's Klo", ["Lustig & Quatsch"]),
])
def test_rules(cats, title, expected):
    rows = categories.categories()
    assert names(cats, categories.rule_match(rows, categories.media_text({"title": title}))) == expected


@pytest.mark.parametrize("m,expected", [
    ({"title": "Bruder Jakob", "artist": "Simone Sommerland", "orig_name": "Simone Sommerland - Bruder Jakob.mp3"}, []),
    ({"title": "Moon Pillow", "artist": "Serene Soul, Lullaby"}, ["Schlaflieder"]),
    ({"title": "Pipikaka-Automat", "artist": "Eva mit Gitarre",
      "orig_name": "Eva mit Gitarre - Pipikaka-Automat (feat. Der Elefant).opus"}, ["Lustig & Quatsch", "Tiere"]),
    ({"title": "Colors of the Wind", "artist": "Pocahontas"}, ["Fernsehen & Film"]),
    ({"title": "Morgen, Kinder, wirds was geben", "artist": "Weihnachtslieder"}, ["Weihnachten"]),
])
def test_rules_artist_and_file(cats, m, expected):
    assert names(cats, categories.rule_match(categories.categories(), categories.media_text(m))) == expected


def test_seed_only_once(cats):
    with db.tx() as c:
        c.execute("DELETE FROM categories")
    categories.seed("de")
    assert categories.categories() == []    # gelöscht bleibt gelöscht


def test_guess_theme(cats):
    assert categories.guess_theme("Weihnachten") == cats["Weihnachten"]
    assert categories.guess_theme("Einschlaflieder") == cats["Schlaflieder"]
    assert categories.guess_theme("Quatschlieder") == cats["Lustig & Quatsch"]
    assert categories.guess_theme("Griechische Lieder") is None


def test_endpoint():
    assert categories.endpoint("http://pc:11434") == "http://pc:11434/v1/chat/completions"
    assert categories.endpoint("http://pc:11434/v1/") == "http://pc:11434/v1/chat/completions"
    assert categories.endpoint("https://x.example/api/v1/chat/completions") == "https://x.example/api/v1/chat/completions"


@pytest.mark.parametrize("text", [
    '{"songs": [{"id": 5, "categories": [1, 99]}]}',
    '```json\n{"songs": [{"id": 5, "categories": [1, 99]}]}\n```',
    'Hier: {"5": [1, 99]}',
    '[{"id": "5", "categories": ["1"]}]',
])
def test_ai_answers(monkeypatch, text):
    def fake_post(url, json=None, headers=None, timeout=None):
        assert url.endswith("/v1/chat/completions") and json["model"] == "m"
        return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})
    monkeypatch.setattr(categories.httpx, "post", fake_post)
    out = categories.ai_classify([{"id": 1, "name": "A", "words": ""}], [{"id": 5, "title": "x"}, {"id": 6, "title": "y"}],
                                 {"url": "http://pc:11434", "model": "m", "key": ""})
    assert out == {5: [1]}     # unbekannte Kategorie 99 und fremde IDs fallen weg


def test_ai_without_json_mode(monkeypatch):
    calls = []

    def fake_post(url, json=None, headers=None, timeout=None):
        calls.append("response_format" in json)
        if "response_format" in json:
            return httpx.Response(400, text="unknown field response_format")
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"songs": []}'}}]})
    monkeypatch.setattr(categories.httpx, "post", fake_post)
    assert categories.ai_classify([{"id": 1, "name": "A", "words": ""}], [{"id": 5, "title": "x"}],
                                  {"url": "http://pc/v1", "model": "m", "key": "k"}) == {}
    assert calls == [True, False]


def test_run_rules_ai_and_manual(cats, monkeypatch):
    a = add_media("Schlaf, Kindlein, schlaf")
    b = add_media("Ein Lied ohne Hinweis")
    p = add_media("Folge 12", kind="podcast")
    db.set_setting("ai_url", "http://pc:11434")
    db.set_setting("ai_model", "m")

    def fake_post(url, json=None, headers=None, timeout=None):
        songs = __import__("json").loads(json["messages"][1]["content"])["songs"]
        assert {s["id"] for s in songs} == {b}     # nur ohne Stichwort-Treffer; Podcasts werden nicht eingeordnet
        return httpx.Response(200, json={"choices": [{"message": {"content": __import__("json").dumps(
            {"songs": [{"id": b, "categories": [cats["Lustig & Quatsch"]]}]})}}]})
    monkeypatch.setattr(categories.httpx, "post", fake_post)
    categories.run_pending()
    got = {r["media_id"]: (r["category_id"], r["source"]) for r in db.q("SELECT * FROM media_categories")}
    assert got == {a: (cats["Schlaflieder"], "rule"), b: (cats["Lustig & Quatsch"], "ai")}
    assert categories.pending_count() == 0 and db.q1("SELECT cat_at FROM media WHERE id=?", (p,))["cat_at"] is None

    # von Hand gesetzt → Neu-Einordnen lässt den Titel in Ruhe
    with db.tx() as c:
        c.execute("DELETE FROM media_categories WHERE media_id=?", (a,))
        c.execute("INSERT INTO media_categories VALUES(?,?, 'manual')", (a, cats["Tiere"]))
        c.execute("UPDATE media SET cat_manual=1 WHERE id=?", (a,))
    monkeypatch.setattr(categories.httpx, "post", lambda *x, **k: (_ for _ in ()).throw(httpx.ConnectError("aus")))
    categories.rerun_all()
    categories.run_pending()
    got = {r["media_id"]: (r["category_id"], r["source"]) for r in db.q("SELECT * FROM media_categories")}
    # a: von Hand bleibt; b: KI gerade weg → früheres KI-Ergebnis bleibt
    assert got == {a: (cats["Tiere"], "manual"), b: (cats["Lustig & Quatsch"], "ai")}
    assert "aus" in categories.STATE["error"]


def test_hierarchy_keywords_beat_ai(cats, monkeypatch):
    a = add_media("Ein Lied ohne Hinweis")
    db.set_setting("ai_url", "http://pc:11434")
    db.set_setting("ai_model", "m")
    monkeypatch.setattr(categories.httpx, "post", lambda url, json=None, headers=None, timeout=None: httpx.Response(
        200, json={"choices": [{"message": {"content": __import__("json").dumps({"songs": [{"id": a, "categories": [cats["Tiere"]]}]})}}]}))
    categories.run_pending()
    assert [(r["category_id"], r["source"]) for r in db.q("SELECT * FROM media_categories")] == [(cats["Tiere"], "ai")]
    # Stichwort kommt dazu (Titel geändert) → Stichwörter ersetzen das KI-Ergebnis
    with db.tx() as c:
        c.execute("UPDATE media SET title='Weihnachtslied' WHERE id=?", (a,))
    categories.rerun_all()
    categories.run_pending()
    assert [(r["category_id"], r["source"]) for r in db.q("SELECT * FROM media_categories")] == [(cats["Weihnachten"], "rule")]


def test_copy_paste(cats):
    a = add_media("Schlaf, Kindlein, schlaf")        # Stichwort → nicht im Text
    b = add_media("Ein Lied ohne Hinweis")
    m = add_media("Noch eins")
    with db.tx() as c:
        c.execute("UPDATE media SET cat_manual=1 WHERE id=?", (m,))   # von Hand (ohne Kategorie) → nicht im Text
    categories.run_pending()
    p = categories.prompt("de")
    assert p["count"] == 1 and f"{b}: Ein Lied ohne Hinweis" in p["text"] and "Antworte NUR mit JSON" in p["text"]
    assert "Sort these" in categories.prompt("en")["text"]
    answer = ("Gern! Hier ist das Ergebnis:\n```json\n" + __import__("json").dumps({"songs": [
        {"id": b, "categories": [cats["Tiere"], 999]}, {"id": a, "categories": [cats["Tiere"]]},
        {"id": m, "categories": [cats["Tiere"]]}, {"id": 424242, "categories": [1]}]}) + "\n```")
    r = categories.apply_answer(answer)
    assert r["updated"] == 1 and r["sorted"] == 1 and r["left"] == 0
    got = {x["media_id"]: (x["category_id"], x["source"]) for x in db.q("SELECT * FROM media_categories")}
    assert got == {a: (cats["Schlaflieder"], "rule"), b: (cats["Tiere"], "ai")}
    with pytest.raises(ValueError):
        categories.apply_answer("Leider kann ich das nicht.")


def test_chat_creates_categories(cats):
    import json
    a = add_media("Der Bagger baggert")
    b = add_media("Tatütata die Feuerwehr")
    x = add_media("Ganz was anderes")
    categories.run_pending()
    p = categories.prompt("de")
    assert "new_categories" in p["text"] and "Tiere" in p["text"]
    answer = json.dumps({"new_categories": [
        {"key": "n1", "name": "Fahrzeuge", "words": ["bagger", "feuerwehr", "traktor"]},
        {"key": "n2", "name": "Ungenutzt", "words": "nichts"},
        {"key": "n3", "name": "tiere", "words": "doppelt"}],
        "songs": [{"id": a, "categories": ["n1"]}, {"id": b, "categories": ["N1", "Tiere"]}, {"id": x, "categories": ["n3"]}]})
    r = categories.apply_answer(answer)
    assert r["created"] == ["Fahrzeuge"]
    new = db.q1("SELECT * FROM categories WHERE name='Fahrzeuge'")
    assert new and "bagger" in new["words"]
    assert not db.q1("SELECT 1 FROM categories WHERE name IN ('Ungenutzt', 'tiere')")
    got = {}
    for row in db.q("SELECT * FROM media_categories"):
        got.setdefault(row["media_id"], set()).add(row["category_id"])
    assert got[a] == {new["id"]} and got[b] == {new["id"], cats["Tiere"]} and got[x] == {cats["Tiere"]}
    # Stichwörter der neuen Kategorie gelten danach als Regel (gehen vor KI)
    categories.run_pending()
    src = {r["media_id"]: r["source"] for r in db.q("SELECT * FROM media_categories WHERE category_id=?", (new["id"],))}
    assert src == {a: "rule", b: "rule"}


def test_prompt_without_categories(cats):
    with db.tx() as c:
        c.execute("DELETE FROM categories")
    add_media("Irgendein Lied")
    p = categories.prompt("de")
    assert p["count"] == 1 and "noch keine" in p["text"] and "höchstens 10" in p["text"]
