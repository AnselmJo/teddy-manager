"""Menüeintrag in TeddyCloud."""
import json
import os

from app import config, plugin


def test_plugin_files(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "PLUGIN_DIR", str(tmp_path))
    monkeypatch.setattr(config, "PUBLIC_PORT", 8123)
    assert plugin.install("1.2.3") and os.listdir(tmp_path) == ["teddy-manager"]
    meta = json.loads((tmp_path / "teddy-manager" / "plugin.json").read_text("utf-8"))
    assert meta["pluginName"] == "Teddy Manager" and meta["version"] == "1.2.3" and meta["standalone"]
    assert ":8123/`" in (tmp_path / "teddy-manager" / "index.html").read_text("utf-8")
    monkeypatch.setattr(config, "PUBLIC_URL", "https://teddy.example.com")
    plugin.install("1.2.3")
    assert '"https://teddy.example.com/" ||' in (tmp_path / "teddy-manager" / "index.html").read_text("utf-8")


def test_without_the_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "PLUGIN_DIR", str(tmp_path / "gibt-es-nicht"))
    assert plugin.install("1") is False and not os.listdir(tmp_path)
