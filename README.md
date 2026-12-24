# Teddy Manager

Fill your own Tonies from your phone. Teddy Manager is a small web app that runs next to
[TeddyCloud](https://github.com/toniebox-reverse-engineering/teddycloud): upload songs and stories, sort them with drag and
drop, tap “Load onto Tonie” – and put the figure on the box.

![Overview, playlist, library and kids view](docs/screenshots/overview-en.webp)

> Deutsche Anleitung: [README.de.md](README.de.md)

> **Not affiliated with Boxine GmbH / tonies®.** “Tonie” and “Toniebox” are trademarks of Boxine GmbH. This is an
> independent hobby project for use with your own boxes, your own tags and your own audio files.

## Quick start

You need a running TeddyCloud (0.7.0 or newer) in Docker. On that machine:

```bash
curl -fsSLO https://raw.githubusercontent.com/AnselmJo/teddy-manager/main/install.sh
sh install.sh
```

The script asks Docker which folders, volumes and network your TeddyCloud uses, shows them, and after your OK writes
`teddy-manager/docker-compose.yml` and starts it. TeddyCloud only gets a menu entry “Teddy Manager” (a small plugin). Then open `http://<server>:8090/` on your
phone: the start page checks the connection and leads you to your first tonie.

To update later, in the `teddy-manager` folder: `docker compose pull && docker compose up -d`.

<details><summary>By hand, without the script</summary>

In the folder with TeddyCloud's `docker-compose.yaml`:

```bash
curl -fL -o docker-compose.override.yml https://raw.githubusercontent.com/AnselmJo/teddy-manager/main/docker-compose.addon.yml
docker compose up -d
```

This works with the volumes of TeddyCloud's own compose file. If you already have a `docker-compose.override.yml`, copy the
`teddy-manager` service into it. If TeddyCloud's data is in folders instead of volumes, change the left side of the volume
lines in the file.

</details>

## What it does

**Fill tonies**
- Learn a new tag by placing it on a box, give it a name, colour and picture. Original and Creative Tonies are only listed,
  never changed.
- Playlists with drag and drop, shuffle, swap and copy. Changes stay a **draft** until you tap “Load onto Tonie”. One chapter
  per track, so tapping the box skips.
- Even volume (EBU R128) and a **sleep mode** that gets quieter over 15–90 minutes and then stops.
- Internet radio, and podcasts that fill a tonie with the newest episodes by themselves.

**Library**
- Upload Opus, MP3, M4A/M4B, FLAC, WAV and TAF, multi-part stories included. Trim with a waveform, find duplicates, see what is
  not used yet.
- Your own categories, sorted by keywords, offline. Optional AI sorting: by copy and paste with any free chat, or with
  [Ollama](https://ollama.com) or another OpenAI-compatible API. Only title, artist and album are sent. Off by default.
- Import by link (optional, off by default, see the [legal note](#import-by-link--legal-note)).

**On the phone**
- Play every custom tonie, and original ones whose content is on the server, with chapters, lock-screen controls and sleep timer.
- **Kids view** with big tiles that children can't leave by accident.
- Download single chapters (TeddyCloud 0.7.1+), or save a tonie to the phone for the road (needs https).
- Installable as an app, light and dark mode, German and English, optional PIN.

**Boxes and server**
- Shows whether a box already has the current version of a tonie, and which figure was placed last (optional, reads TeddyCloud's log).
- Volume, tap direction and LED per box, plus an evening schedule.
- Old content stays until the new one is built and checked. Daily database backups, optional monthly updates with rollback.

## Installation from a clone

Use this if you want the automatic updates or to change the code. You need access to TeddyCloud's
`library/`, `custom_img/` and `config/` folders and a Docker network that TeddyCloud is attached to. Runs fine on a Raspberry Pi 4.

```bash
git clone https://github.com/AnselmJo/teddy-manager.git
cd teddy-manager
cp .env.example .env        # adjust TEDDYCLOUD_DATA, TEDDYCLOUD_NETWORK, PUBLIC_URL, PORT
docker compose pull && docker compose up -d
```

`docker network ls` shows the name for `TEDDYCLOUD_NETWORK`; for TeddyCloud's own compose file it is usually `teddycloud_default`.
`.env.example` uses the ready-made image (amd64 and arm64). To build it yourself, set `IMAGE=` and run `docker compose up -d --build`.

| Variable | Default | Meaning |
|---|---|---|
| `PORT` | `8090` | Port in your home network |
| `PUBLIC_URL` | – | Address your phone uses (written into the HTTP Shortcuts file) |
| `ALLOWED_HOSTS` | – | Own domain names, separated by commas, e.g. `teddy.example.com` or `*.example.com` ([why](#security)) |
| `TC_WEB_URL` | `https://<this address>:8443` | TeddyCloud's web interface, for the link in the settings |
| `TEDDYCLOUD_DATA` | `../teddycloud/data` | Folder containing TeddyCloud's `library/`, `custom_img/`, `config/` |
| `TEDDYCLOUD_NETWORK` | `teddynet` | External Docker network TeddyCloud is attached to |
| `TC_URL` | `http://teddycloud:80` | TeddyCloud web API as seen from the container |
| `TEDDYCLOUD_CONTAINER` | `teddycloud` | Container name, used to read its log for “last placed” |
| `TC_LOG_URL` | (log service) | Set to empty to disable log reading (then also remove the `teddy-manager-logs` service) |
| `IMAGE` | – | Use a published image instead of building locally |
| `TM_FOLDER` / `IMG_FOLDER` | `_teddy-manager` / `teddy-manager` | Own folders inside TeddyCloud's `library/` and `custom_img/` |
| `UPDATE_REPO` | `AnselmJo/teddy-manager` | Shows a notice in the settings when a newer release exists (empty = off) |
| `TC_USER` / `TC_PASS` | – | Only if TeddyCloud's web login is switched on (can also be entered in the app) |

**About the Docker socket:** “last placed” needs TeddyCloud's log. The compose file adds `teddy-manager-logs`, a very small
service ([source](app/logproxy.py)) that gives out the log lines of the TeddyCloud container and nothing else, on an internal
network that only the manager can reach. If you don't want that, remove the service and set `TC_LOG_URL=`.

TeddyCloud may run without root (`PUID`/`PGID`): the manager gives its folders in the library to the same user.

The manager only writes to `library/_teddy-manager/`, `custom_img/teddy-manager/` and, if shared, `plugins/teddy-manager/`; it changes TeddyCloud content
records and `tonies.custom.json` only for the tags you set up as custom tonies. Don't let another tool (e.g. a sync
script) manage the same tags at the same time – they would overwrite each other.

**Migrating existing tags** (optional): tags whose UID starts with a given prefix and already point to a single TAF
can be adopted without re-encoding:

```bash
docker exec teddy-manager python -m app.importer --prefix E0040350ABCD --dry-run
```

**HTTPS** (needed to install the PWA on Android) works through any reverse proxy, e.g. Caddy with `tls internal`. If you use
your own domain name, add it to `ALLOWED_HOSTS`.

## Security

Teddy Manager is made for the home network. Don't open it to the internet; use a VPN such as WireGuard or Tailscale on the road.

- Everybody in your network can use it. A PIN keeps children out, it does not stop an attacker.
- Other websites can't reach it through your browser: requests from other pages and unknown host names are refused. IP addresses,
  plain names and local endings (`.local`, `.lan`, `.home.arpa`, `.fritz.box`, `.ts.net` …) always work, everything else has to be
  listed in `ALLOWED_HOSTS`. The same goes for pages on other machines that embed it, e.g. a Home Assistant dashboard.
- The container runs without extra privileges and only writes to its own folders. Uploads are read as audio and nothing else.
- The downloaded backup contains no passwords or keys. The daily copies in the data folder do.

Found something? See [SECURITY.md](SECURITY.md).

## How it works

```
Phone ──HTTP──▶ teddy-manager (FastAPI + SQLite) ──HTTP──▶ TeddyCloud web API
                    └── writes TAFs to library/_teddy-manager/build/
```

1. Units (whole file, chapter or clip) are cut / loudness-normalised with ffmpeg into a cache.
2. `POST /api/fileEncode` – TeddyCloud's own encoder builds the TAF (one chapter per unit, new audio ID) into a
   temporary file, which is verified via `/api/fileIndexV2` and then atomically renamed.
3. `POST /content/json/set/<ruid>` sets the source, `POST /api/toniesCustomJsonUpsert` the title, picture and track
   list, `GET /api/toniesJsonReload` reloads.

TeddyCloud endpoints used: `getTagIndex`, `getTagInfo`, `content/json/set`, `fileEncode`, `fileIndexV2`,
`toniesCustomJsonUpsert/Delete`, `toniesJsonReload`, `settings/get|set` (per-box overlay), `getBoxes`.

Known limits: the box only fetches new content when the audio ID changes (every build creates a new one); box
settings are applied when the box next wakes up; max. 99 chapters per tonie. No battery level (TeddyCloud doesn't expose it without RTNL).

## Import by link – legal note

Downloading from YouTube violates YouTube's terms of service and may not be legal where you live. The module is
**disabled by default** and shows this notice when enabled. Use it only for private purposes, at your own risk, and
don't redistribute anything. There is no support for DRM-protected services (e.g. Spotify), and content that YouTube
Music only serves to Premium subscribers (many audio-drama labels) can't be loaded.

yt-dlp (with matching yt-dlp-ejs and Deno) and ytmusicapi run in a separate virtualenv under `data/ytdlp/`, are updated
daily and only switched over after a self-test succeeds.

## Versioning

The version lives in [`VERSION`](VERSION) and follows [Semantic Versioning](https://semver.org). Changes are listed in
[CHANGELOG.md](CHANGELOG.md); a tag `vX.Y.Z` builds the release image.

## Updating, backup

```bash
./update.sh                     # Teddy Manager: backup DB, get the new version, start, health check, roll back on failure
scripts/update-teddycloud.sh    # TeddyCloud: backup config + certs, pull, restart, check, roll back on failure
```

`update.sh` takes the new version from the image in `IMAGE` (recommended: `ghcr.io/anselmjo/teddy-manager:latest`),
otherwise from `git pull` in a cloned folder, otherwise it builds the code that is there.

**Automatic updates** – once, in the Teddy Manager folder:

```bash
echo "IMAGE=ghcr.io/anselmjo/teddy-manager:latest" >> .env    # skip if you build yourself from a git clone
scripts/autoupdate.sh on        # monthly: TeddyCloud on the 1st at 4:00, Teddy Manager at 4:30
scripts/autoupdate.sh on tm     # … or only Teddy Manager
scripts/autoupdate.sh off       # switch off again
```

This adds two lines to your user's crontab (the user needs Docker access). An update only counts as done when
the app answers and – for TeddyCloud – Teddy Manager reaches it and a short encoding test (one second of silence)
works; otherwise the previous version is started again. Results: `data/update.log` and *Settings → Updates*.
TeddyCloud's folder is expected at `../teddycloud` (set `TEDDYCLOUD_DIR` in `.env` otherwise).

> **Raspberry Pi 4 and TeddyCloud 0.7.1:** the standard image does not start there
> ([teddycloud#589](https://github.com/toniebox-reverse-engineering/teddycloud/issues/589)) and the `latest_alpine`
> image crashes when encoding. The update script notices both and keeps 0.7.0 running; it tries again next month.

The settings page shows when a newer release is available. Releases are built by
`.github/workflows/release.yml` when you push a tag like `v0.1.1`.

Daily database backups are stored in `data/backups/`; the settings page also offers a download.

## Development

Plain Python (FastAPI) and vanilla JavaScript – no frontend build step. Tests (Python 3.12):
`pip install -r requirements.txt -r requirements-dev.txt && pytest`. `tests/e2e/run.py` checks the whole way from upload to
playback against a real TeddyCloud; CI runs it every week against the TeddyCloud release and its `develop` branch.
See [CONTRIBUTING.md](CONTRIBUTING.md).


## Roadmap

What is planned next, and how Teddy Manager and TeddyCloud can grow closer: [ROADMAP.md](ROADMAP.md). Ideas and votes are welcome
in the [issues](https://github.com/AnselmJo/teddy-manager/issues).

## TeddyCloud wishlist

Issues and ideas we found while building on TeddyCloud's API are collected in
[docs/teddycloud-requests.md](docs/teddycloud-requests.md).

## License

[GNU GPL v3.0](LICENSE). Bundled third-party assets (MIT, ISC, BSD-3-Clause – all GPL-compatible) are listed in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
