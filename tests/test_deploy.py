"""Vorlagen in deploy/: gültig, gleiche Version, nichts zeigt ins Leere."""
import os
import re
import xml.etree.ElementTree as ET

import pytest

from app import config

yaml = pytest.importorskip("yaml")
ROOT = os.path.dirname(os.path.dirname(__file__))


def read(*path):
    with open(os.path.join(ROOT, *path), encoding="utf-8") as f:
        return f.read()


VERSION = read("VERSION").strip()


def test_home_assistant():
    c = yaml.safe_load(read("deploy", "home-assistant", "config.yaml"))
    assert c["version"] == VERSION and c["slug"] == "teddy_manager" and c["ports"] == {"8000/tcp": 8090, "8443/tcp": 8490}
    assert set(yaml.safe_load(read("repository.yaml"))) == {"name", "url", "maintainer"}
    # Home Assistant hält jede config.yaml/.yml/.json im Projekt für eine App
    found = [os.path.relpath(os.path.join(d, f), ROOT) for d, dirs, files in os.walk(ROOT) for f in files
             if re.fullmatch(r"config\.(ya?ml|json)", f) and not any(p.startswith(".") for p in os.path.relpath(d, ROOT).split(os.sep) if p != ".")
             and "node_modules" not in d]
    assert found == [os.path.join("deploy", "home-assistant", "config.yaml")]


def test_casaos():
    c = yaml.safe_load(read("deploy", "casaos", "docker-compose.yml"))
    s, x = c["services"]["teddy-manager"], c["x-casaos"]
    assert s["image"].endswith(":" + VERSION) and x["version"] == VERSION and x["main"] in c["services"]
    assert x["port_map"] in [p["published"] for p in s["ports"]]


def test_compose_for_portainer():
    s = yaml.safe_load(read("deploy", "docker-compose.yml"))["services"]["teddy-manager"]
    assert s["volumes"] == ["data:/data"] and s["ports"] == ["8090:8000", "8490:8443"]


def test_unraid():
    r = ET.fromstring(read("deploy", "unraid", "teddy-manager.xml"))
    targets = {c.get("Target") for c in r.iter("Config")}
    assert {"8000", "8443", "/data", "TC_URL"} <= targets and r.findtext("Repository").startswith("ghcr.io/anselmjo/teddy-manager")


def test_links_lead_somewhere():
    text = "".join(read("deploy", *p) for p in (("README.md",), ("casaos", "docker-compose.yml"), ("unraid", "teddy-manager.xml")))
    for path in re.findall(r"raw\.githubusercontent\.com/AnselmJo/teddy-manager/main/([\w./-]+)", text):
        assert os.path.exists(os.path.join(ROOT, path)), path
    for path in re.findall(r"\]\((?!https?:)([\w./-]+)\)", read("deploy", "README.md")):
        assert os.path.exists(os.path.join(ROOT, "deploy", path)), path


@pytest.mark.parametrize("name", ["TC_URL", "PUBLIC_PORT", "PUBLIC_HTTPS_PORT", "UPDATES_BY"])
def test_settings_exist(name):
    assert hasattr(config, name)
