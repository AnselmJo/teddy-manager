"""Eintrag „Teddy Manager“ im Menü der TeddyCloud: ein kleines TeddyCloud-Plugin, das hierher weiterleitet.

Nur wenn TeddyClouds Plugin-Ordner unter /plugins eingebunden ist. Geschrieben wird ausschließlich plugins/teddy-manager/.
"""
import json
import logging
import os

from . import config, media

log = logging.getLogger("plugin")

PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Teddy Manager</title></head>
<body style="font: 16px/1.5 system-ui, sans-serif; padding: 1em; color: gray">
<p><a id="go" target="_top" style="color: #1677ff">Teddy Manager</a></p>
<script>
const url = %s || `http://${location.hostname}:%d/`;
document.getElementById("go").href = url;
try { top.location.replace(url); } catch (e) { /* dann bleibt der Link */ }
</script></body></html>
"""


def files(version):
    meta = {"pluginName": "Teddy Manager", "description": "Fill your own tonies from your phone / Eigene Tonies am Handy befüllen",
            "author": "AnselmJo", "version": version, "pluginHomepage": "https://github.com/AnselmJo/teddy-manager",
            "teddyCloudSection": "tonies", "icon": "MobileOutlined", "standalone": True}
    url = json.dumps(config.PUBLIC_URL + "/" if config.PUBLIC_URL else "").replace("<", "\\u003c")
    return {"plugin.json": json.dumps(meta, ensure_ascii=False, indent=2) + "\n", "index.html": PAGE % (url, config.PUBLIC_PORT)}


def install(version):
    if not os.path.isdir(config.PLUGIN_DIR):
        return False
    folder = os.path.join(config.PLUGIN_DIR, "teddy-manager")
    try:
        media.make_dir(folder)
        for name, text in files(version).items():
            path = os.path.join(folder, name)
            if os.path.exists(path):
                with open(path, encoding="utf-8") as f:
                    if f.read() == text:
                        continue
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        return True
    except OSError as e:
        log.warning("Menüeintrag in TeddyCloud nicht angelegt: %s", e)
        return False
