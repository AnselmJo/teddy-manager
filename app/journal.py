"""Merkt sich jede Änderung an den Figuren in TeddyCloud samt dem Stand davor. Damit ist immer nachvollziehbar, was der
Teddy Manager verändert hat, und es lässt sich zurücknehmen – einzeln oder bei der Deinstallation für alle Figuren."""
import json
import time

from . import db

KEEP_S = 365 * 86400


def add(ruid, action, before, after):
    with db.tx() as c:
        first = action != "release" and not c.execute("SELECT 1 FROM journal WHERE ruid=? AND first=1", (ruid,)).fetchone()
        c.execute("INSERT INTO journal(ts,ruid,action,before,after,first) VALUES(?,?,?,?,?,?)",
                  (time.time(), ruid, action, json.dumps(before), json.dumps(after), int(first)))


def released(ruid):
    """Die Figur gehört uns nicht mehr. Wird sie später neu eingerichtet, zählt, was sie dann hatte."""
    with db.tx() as c:
        c.execute("UPDATE journal SET first=0 WHERE ruid=?", (ruid,))


def original(ruid):
    """Stand, bevor der Teddy Manager die Figur zum ersten Mal geändert hat, oder None."""
    r = db.q1("SELECT before FROM journal WHERE ruid=? AND first=1", (ruid,))
    return json.loads(r["before"]) if r else None


def entries(limit=100):
    return [{**r, "before": json.loads(r["before"]), "after": json.loads(r["after"])}
            for r in db.q("SELECT * FROM journal ORDER BY id DESC LIMIT ?", (limit,))]


def prune():
    """Der Stand vor der ersten Änderung bleibt immer erhalten."""
    with db.tx() as c:
        c.execute("DELETE FROM journal WHERE first=0 AND ts<?", (time.time() - KEEP_S,))
