"""Der Dienst mit Zugang zu Docker: Was er durchlässt, und dass ein Update entweder ganz klappt oder ganz zurückgeht."""
import json

import pytest

from app import helper

REF = "ghcr.io/x/teddy-manager:latest"


@pytest.mark.parametrize("path", ["/containers/other/logs", "/containers/teddycloud/json", "/containers/teddycloud/logs/../json", "/containers/json",
                                  "/containers/teddycloud/logs?since=1%26follow=1", "/containers/teddycloud/logs?since=abc", "/images/json", "/"])
def test_only_the_log_of_one_container(path):
    assert helper.docker_path(path) is None


def test_log_parameters_are_ours():
    assert helper.docker_path("/containers/teddycloud/logs?since=5&follow=1&tail=all") == "/containers/teddycloud/logs?stdout=1&stderr=1&timestamps=1&since=5"


@pytest.mark.parametrize("ref,parts,ok", [("ghcr.io/a/b:latest", ("ghcr.io/a/b", "latest"), True), ("ghcr.io/a/b", ("ghcr.io/a/b", "latest"), True),
                                          ("localhost:5055/a/b:1", ("localhost:5055/a/b", "1"), True), ("localhost:5055/a/b", ("localhost:5055/a/b", "latest"), True),
                                          ("teddy-manager:local", ("teddy-manager", "local"), False), ("a/b@sha256:00", None, False)])
def test_image_names(ref, parts, ok):
    assert helper.updatable(ref) is ok
    if parts:
        assert helper.split_ref(ref) == parts


class Docker:
    """Gerade so viel Docker, wie ein Tausch braucht."""

    def __init__(self, broken=()):
        self.images = {"old": {"Id": "old", "Config": {"Cmd": ["alt"], "Env": ["PATH=/bin", "V=1"], "Labels": {"v": "1"}}},
                       "new": {"Id": "new", "Config": {"Cmd": ["neu"], "Env": ["PATH=/bin", "V=2"], "Labels": {"v": "2"}}}}
        self.broken, self.n, self.c = broken, 0, {}
        for name, cmd in (("teddy-manager", ["alt"]), ("teddy-manager-logs", ["python", "-m", "app.helper"])):
            self.add(name, {"Image": REF, "Cmd": cmd, "Env": ["PATH=/bin", "V=1", "TZ=Europe/Berlin"], "Labels": {"v": "1", "com.docker.compose.image": "old"},
                            "Hostname": ""}, "old", True)

    def add(self, name, config, image, running):
        self.n += 1
        cid = f"id{self.n}"
        self.c[cid] = {"Id": cid, "Name": "/" + name, "Image": image, "Config": config, "RestartCount": 0, "State": {"Running": running},
                       "HostConfig": {"NetworkMode": "tm_default", "Binds": ["data:/data"]},
                       "NetworkSettings": {"Networks": {"tm_default": {"Aliases": [cid, name]}, "tc": {"Aliases": [name]}}}}
        return cid

    def by(self, key):
        return self.c.get(key) or next((c for c in self.c.values() if c["Name"] == "/" + key), None)

    def __call__(self, method, path, body=None, timeout=60, ok=()):
        path, _, query = path.partition("?")
        p = path.strip("/").split("/")
        if p[0] == "images":
            return self.images["new" if "teddy-manager" in path else p[1]]
        if path == "/containers/json":
            return [{"Id": c["Id"], "Image": REF, "ImageID": c["Image"]} for c in self.c.values() if c["State"]["Running"]]
        if path == "/containers/create":
            return {"Id": self.add(query.split("=")[1], {**body, "Cmd": body.get("Cmd") or ["neu"]}, "new", False)}
        if p[0] == "exec":
            return {"ExitCode": 0} if p[-1] == "json" else None
        if p[0] == "networks":
            return None
        c = self.by(p[1])
        if method == "DELETE":
            if c:
                del self.c[c["Id"]]
        elif p[-1] == "json":
            return c
        elif p[-1] == "rename":
            c["Name"] = "/" + query.split("=")[1]
        elif p[-1] == "stop":
            c["State"]["Running"] = False
        elif p[-1] == "start":
            c["State"]["Running"] = not (c["Image"] == "new" and c["Name"].strip("/") in self.broken)
        elif p[-1] == "exec":
            return {"Id": "x"}


def swap(monkeypatch, capsys, broken=()):
    d = Docker(broken)
    monkeypatch.setattr(helper, "docker", d)
    monkeypatch.setattr(helper.time, "sleep", lambda s: None)
    code = helper.replace(REF)
    return d, code, json.loads(capsys.readouterr().out)


def state(d):
    return {c["Name"].strip("/"): (c["Image"], c["State"]["Running"]) for c in d.c.values()}


def test_update_replaces_both_and_keeps_the_settings(monkeypatch, capsys):
    d, code, out = swap(monkeypatch, capsys)
    assert code == 0 and out == {"step": "done"}
    assert state(d) == {"teddy-manager": ("new", True), "teddy-manager-logs": ("new", True)}
    c = d.by("teddy-manager")["Config"]
    assert c["Cmd"] == ["neu"]                                      # stammte aus dem alten Image
    assert c["Env"] == ["V=1", "TZ=Europe/Berlin"] or c["Env"] == ["TZ=Europe/Berlin"]
    assert c["Labels"]["com.docker.compose.image"] == "new" and c["HostConfig"]["Binds"] == ["data:/data"]


@pytest.mark.parametrize("broken", [("teddy-manager",), ("teddy-manager-logs",)])
def test_failed_update_brings_everything_back(monkeypatch, capsys, broken):
    d, code, out = swap(monkeypatch, capsys, broken)
    assert code == 1 and out["step"] == "error"
    assert state(d) == {"teddy-manager": ("old", True), "teddy-manager-logs": ("old", True)}


def test_rollback_goes_on_when_docker_fails(monkeypatch, capsys):
    """Auf einer langsamen SD-Karte läuft das Löschen in eine Zeitüberschreitung: Der alte Container muss trotzdem wieder laufen."""
    d = Docker(("teddy-manager",))

    def slow(method, path, *a, **kw):
        if method == "DELETE" and "-old" not in path:
            raise TimeoutError("timed out")
        return d(method, path, *a, **kw)
    monkeypatch.setattr(helper, "docker", slow)
    monkeypatch.setattr(helper.time, "sleep", lambda s: None)
    assert helper.replace(REF) == 1
    assert state(d)["teddy-manager"] == ("old", True) and state(d)["teddy-manager-logs"] == ("old", True)


def test_leftover_of_a_good_update_is_no_reason_to_go_back(monkeypatch, capsys):
    d = Docker()

    def slow(method, path, *a, **kw):
        if method == "DELETE" and "-old" not in path:
            raise TimeoutError("timed out")
        return d(method, path, *a, **kw)
    monkeypatch.setattr(helper, "docker", slow)
    monkeypatch.setattr(helper.time, "sleep", lambda s: None)
    assert helper.replace(REF) == 0
    assert state(d)["teddy-manager"] == ("new", True) and state(d)["teddy-manager-logs"] == ("new", True)
