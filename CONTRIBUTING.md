# Contributing

Thanks for your interest in Teddy Manager! Bug reports, translations, ideas and code are all welcome, in English or German.
Keep it simple: the app is meant to stay small, robust and easy to use on a phone. For larger changes please open an issue first.

## Run it

You need Python 3.12 or newer, ffmpeg and, for the text tests, Node.js. There is no frontend build step.

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt && pip install -r requirements-dev.txt
ruff check . && pytest
```

```bash
DATA_DIR=/tmp/tm/data LIB_DIR=/tmp/tm/library IMG_DIR=/tmp/tm/img/teddy-manager TC_CONFIG_DIR=/tmp/tm TC_URL=http://localhost:80 python -m app
```

Then open <http://localhost:8000>. `tests/test_whole_way.py` does the same against a small stand-in for TeddyCloud
(`tests/fake_teddycloud.py`), so most things can be tested without Docker. With a real TeddyCloud (a test installation, not your own one):

- `python tests/e2e/run.py http://localhost:8090` goes from upload to playback, with both encoders, backup and restore
- `sh tests/e2e/update.sh <image> <teddycloud container> <empty folder>` covers installer, update from the app, way back, uninstaller

CI runs all of this against TeddyCloud's release and its `develop` branch.

## Where things are

| | |
|---|---|
| `app/main.py`, `app/admin.py` | HTTP API; `admin.py` has status, backup, HTTPS, update |
| `app/tc.py`, `app/compat.py` | the only places that talk to TeddyCloud, and the check whether it answers as expected ([endpoints](docs/teddycloud-api.md)) |
| `app/builder.py`, `app/taf.py` | builds tonies in the background; our own TAF encoder |
| `app/db.py`, `app/journal.py`, `app/backup.py`, `app/vault.py` | SQLite, record of changes in TeddyCloud, backup, encryption |
| `app/watch.py`, `app/boxlog.py`, `app/helper.py` | notifications, last placed figure, the service with access to Docker |
| `static/` | `app.js` (tonies, library, radio), `admin.js` (settings), `i18n.js` (texts), `sw.js` (offline) |

## Rules

- Only use TeddyCloud's HTTP API and our own folders, never edit TeddyCloud's files. Every change to a tag goes through
  `tc.content_set`, which records the state before, so that everything can be undone.
- Never trust the shape of an answer from TeddyCloud: check it and raise `Unexpected` instead of writing something wrong.
- Texts of the interface go into `static/i18n.js` in German and English. Messages of the server are German and need an English
  version in `SERVER_EN`. The tests tell you if one is missing.
- Icons come from the Lucide sprite in `static/vendor/icons.svg`; please no emoji in the UI.
- Comments in the code are German, documentation is English (plus `README.de.md`). English comments are fine too.
- A changed database needs a higher `SCHEMA_VERSION` in `app/db.py` and has to open databases of every older version.
- Please don't add features that help copy content you don't own or that circumvent DRM.

## Translations

Each language is one file, `static/lang/<code>.json`, with the same keys as the English texts. To add one, copy the English texts,
translate them and add the language to `LANGS` in `static/i18n.js`. French, Spanish and Dutch were translated by machine: if you
speak one of them, corrections are very welcome, even for a single word.

## Dependencies

`requirements.in` lists what we use directly, `requirements.txt` pins everything with hashes:
`pip-compile --generate-hashes --strip-extras --allow-unsafe requirements.in`. Think twice before adding one.

## Release

1. `VERSION` and a section `## x.y.z` in `CHANGELOG.md`, merged into `main` with green checks.
2. `git tag vx.y.z && git push origin vx.y.z`. The workflow builds and signs the image and creates the GitHub release.

By contributing you agree that your work is published under the [GPL 3.0](LICENSE).
