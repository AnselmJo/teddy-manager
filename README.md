# Teddy Manager

[![CI](https://github.com/AnselmJo/teddy-manager/actions/workflows/ci.yml/badge.svg)](https://github.com/AnselmJo/teddy-manager/actions/workflows/ci.yml)
[![TeddyCloud](https://github.com/AnselmJo/teddy-manager/actions/workflows/e2e.yml/badge.svg)](https://github.com/AnselmJo/teddy-manager/actions/workflows/e2e.yml)
[![Release](https://img.shields.io/github/v/release/AnselmJo/teddy-manager)](https://github.com/AnselmJo/teddy-manager/releases)
[![License: GPL v3](https://img.shields.io/badge/license-GPL--3.0-blue)](LICENSE)
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/AnselmJo/teddy-manager/badge)](https://scorecard.dev/viewer/?uri=github.com/AnselmJo/teddy-manager)

Fill your own Tonies from your phone. Teddy Manager is a small web app that runs next to
[TeddyCloud](https://github.com/toniebox-reverse-engineering/teddycloud): upload songs and stories, sort them with drag and
drop, tap “Load onto Tonie” – and put the figure on the box.

![Overview, playlist, library and kids view](docs/screenshots/overview-en.webp)

> Deutsche Anleitung: [README.de.md](README.de.md)

> **Not affiliated with Boxine GmbH / tonies®.** “Tonie” and “Toniebox” are trademarks of Boxine GmbH. This is an
> independent hobby project for use with your own boxes, your own tags and your own audio files.

## Quick start

You need a running TeddyCloud (0.7.0 or newer).

**TeddyCloud runs in Docker on this machine** (recommended):

```bash
curl -fsSLO https://raw.githubusercontent.com/AnselmJo/teddy-manager/main/install.sh
sh install.sh
```

The script asks Docker which folders, volumes and network your TeddyCloud uses, shows them, and after your OK writes
`teddy-manager/docker-compose.yml` and starts it. TeddyCloud only gets a menu entry “Teddy Manager” (a small plugin). Then open `http://<server>:8090/` on your
phone: the start page checks the connection and leads you to your first tonie.

**Anywhere else**, even on another machine, TeddyCloud's address is enough:

```bash
docker run -d --name teddy-manager -p 8090:8000 -p 8490:8443 -v teddy-manager:/data --restart unless-stopped ghcr.io/anselmjo/teddy-manager
```

There are templates for **[Home Assistant, Unraid, CasaOS, Portainer and others](deploy/README.md)**, too.

**Update:** *Settings → Updates* in the app, or `docker compose pull && docker compose up -d` in the `teddy-manager` folder.

**Remove:** [`uninstall.sh`](uninstall.sh) gives every figure back what it had before, removes everything that was installed and asks
before deleting your songs. `sh uninstall.sh -n` only shows what would happen.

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
- **Record** a bedtime story or a hello from grandma right in the app (needs [HTTPS](#https)).
- Upload Opus, MP3, M4A/M4B, FLAC, WAV and TAF, multi-part stories included. Trim with a waveform, find duplicates, see what is
  not used yet.
- Your own categories, sorted by keywords, offline. Optional AI sorting: by copy and paste with any free chat, or with
  [Ollama](https://ollama.com) or another OpenAI-compatible API. Only title, artist and album are sent. Off by default.
- Take over figures that already have content in TeddyCloud, without building them again.
- Import by link (optional, off by default, see the [legal note](#import-by-link--legal-note)).

**On the phone**
- Play every custom tonie, and original ones whose content is on the server, with chapters, lock-screen controls and sleep timer.
- **Kids view** with big tiles that children can't leave by accident.
- Download single chapters (TeddyCloud 0.7.1+), or save a tonie to the phone for the road (needs [HTTPS](#https)).
- Read a figure with an Android phone instead of putting it on a box (experimental, needs HTTPS and Chrome).
- Installable as an app, light and dark mode, optional PIN. English, German, French, Spanish and Dutch.

**Boxes and server**
- Shows which figure was placed last on which box, the favourites of the last 30 days, and whether a box already has the current
  version of a tonie (this one reads TeddyCloud's log, optional).
- Shows which original tonies are stored on your server, so you know what still plays without the internet, and switches the
  connection to the Tonies cloud on and off.
- Volume, tap direction and LED per box, plus an evening schedule.
- Old content stays until the new one is built and checked. If TeddyCloud can't build a file, Teddy Manager does it itself.
- Tells you when something is stuck, in the app, on your phone ([ntfy](https://ntfy.sh)) or through a webhook, e.g. to Home Assistant.
  Metrics for Prometheus, off by default.
- Daily database backups, one encrypted file for moving to another machine, update from the app or by itself at night, with an automatic way back.

## What is installed where

| | What | Goes away with |
|---|---|---|
| Docker | containers `teddy-manager` and `teddy-manager-logs`, a network, a volume `teddy-manager_data` (or the folder `data/`) | `uninstall.sh` |
| TeddyCloud's library | folder `_teddy-manager/` with your songs and the built tonies | `uninstall.sh`, asks first |
| TeddyCloud's `custom_img` | folder `teddy-manager/` with pictures | `uninstall.sh`, asks first |
| TeddyCloud's plugins | folder `teddy-manager/`, the menu entry | `uninstall.sh` |
| TeddyCloud's data, through its API | source, title and picture of the figures **you** set up, entries `tm-…` in `tonies.custom.json`, volume and light per box if you change them | `uninstall.sh` restores the state from before |
| The machine itself | nothing. Only if you run `scripts/autoupdate.sh on`: two lines in your crontab | `scripts/autoupdate.sh off` or `uninstall.sh` |

Original tonies and certificates are never changed, and of TeddyCloud's own settings only the Tonies cloud, if you switch it. Everything Teddy Manager changes about a figure is
listed under *Settings → Status → Changes in TeddyCloud*. Nothing runs without the container: stop it, and nothing is changed any more.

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
| `HTTPS_PORT` | `8490` | Port for HTTPS |
| `PUBLIC_URL` | – | Address your phone uses (written into the HTTP Shortcuts file) |
| `ALLOWED_HOSTS` | – | Own domain names, separated by commas, e.g. `teddy.example.com` or `*.example.com` ([why](#security)) |
| `TC_WEB_URL` | `https://<this address>:8443` | TeddyCloud's web interface, for the link in the settings |
| `TEDDYCLOUD_DATA` | `../teddycloud/data` | Folder containing TeddyCloud's `library/`, `custom_img/`, `config/` |
| `TEDDYCLOUD_NETWORK` | `teddynet` | External Docker network TeddyCloud is attached to |
| `TC_URL` | – | TeddyCloud's address as seen from the container. Empty: it is searched for, or entered in the app |
| `TEDDYCLOUD_CONTAINER` | `teddycloud` | Container name, used to read its log for “last placed” |
| `TC_LOG_URL` | (log service) | Set to empty to disable log reading (then also remove the `teddy-manager-logs` service) |
| `IMAGE` | – | Use a published image instead of building locally |
| `UPDATES` | `1` | `0` switches off updates from the app |
| `TLS_CERT` / `TLS_KEY` | – | Your own certificate instead of the generated one (paths inside the container) |
| `TM_FOLDER` / `IMG_FOLDER` | `_teddy-manager` / `teddy-manager` | Own folders inside TeddyCloud's `library/` and `custom_img/` |
| `UPDATE_REPO` | `AnselmJo/teddy-manager` | Shows a notice in the settings when a newer release exists (empty = off) |
| `TC_USER` / `TC_PASS` | – | Only if TeddyCloud's web login is switched on (can also be entered in the app) |

**About the Docker socket:** only `teddy-manager-logs` has access to Docker ([source](app/helper.py)). It can do two things and takes
no parameters for them: give out the log lines of the TeddyCloud container (“last placed”), and load the newest version of its own
image and restart Teddy Manager with it. Only the manager can reach it, not your network. Without it (`install.sh -l`, or remove the
service and set `TC_LOG_URL=`) only two things are missing: updates from the app, and whether a box already has the current version.

TeddyCloud may run without root (`PUID`/`PGID`): the manager gives its folders in the library to the same user.

Don't let another tool (e.g. a sync script) manage the same tags at the same time, they would overwrite each other.

## HTTPS

Browsers only allow some things over a secure connection: installing the app on a phone, listening without a network, reading figures
with NFC. Teddy Manager brings its own certificate for this. *Settings → Secure connection* leads through it in two steps, for iPhone,
Android and computers. The certificate authority is created on your server, is only valid for addresses in a home network, and its key
never leaves the server.

If you have a reverse proxy or a domain of your own, use that instead (and add the name to `ALLOWED_HOSTS`), or give Teddy Manager your
certificate with `TLS_CERT` and `TLS_KEY`. HTTP on port 8090 keeps working.

## Security

Teddy Manager is made for the home network. Don't open it to the internet; use a VPN such as WireGuard or Tailscale on the road.

- Everybody in your network can use it. A PIN keeps children out, it does not stop an attacker.
- Other websites can't reach it through your browser: requests from other pages and unknown host names are refused. IP addresses,
  plain names and local endings (`.local`, `.lan`, `.home.arpa`, `.fritz.box`, `.ts.net` …) always work, everything else has to be
  listed in `ALLOWED_HOSTS`. The same goes for pages on other machines that embed it, e.g. a Home Assistant dashboard.
- The container runs without extra privileges and only writes to its own folders. Uploads are read as audio and nothing else.
- Passwords and keys (TeddyCloud, AI, YouTube, ntfy) are encrypted in the database, the key is in a file of its own in the data folder.
  Downloaded backups never contain them, and can be encrypted with a password.
- Images are built by GitHub, with a list of their contents and proof of origin:
  `gh attestation verify oci://ghcr.io/anselmjo/teddy-manager:latest --owner AnselmJo`

**Privacy:** no account, no telemetry. Teddy Manager only contacts others for things you use: GitHub (is there a new version, can be
switched off with `UPDATE_REPO=`), the podcast search, feeds, radio stations and pictures you enter, and the optional import, AI and
notifications.

Found something? See [SECURITY.md](SECURITY.md).

## How it works

```
Phone ──HTTP──▶ teddy-manager (FastAPI + SQLite) ──HTTP──▶ TeddyCloud web API
                    └── writes TAFs to library/_teddy-manager/build/
```

1. Songs are cut and evened out with ffmpeg into a cache.
2. TeddyCloud's encoder (`/api/fileEncode`) or our own builds the TAF next to the old one. It is checked and then takes its place.
3. The figure gets the new source, title, picture and track list. What it had before is recorded.

Which parts of TeddyCloud's API are used, and what happens when a new version changes them: [docs/teddycloud-api.md](docs/teddycloud-api.md).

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

The easiest way is *Settings → Updates* in the app: it loads the new version, starts it, and goes back to the old one if it doesn't
answer. *Settings → Storage* saves everything into one file (with or without songs, encrypted if you like) and restores it, on this or
another machine.

With a clone of this repository you can also use the scripts:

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

Daily database backups are stored in `data/backups/`. A damaged database is replaced by the last good one on its own.

## Development

Plain Python (FastAPI) and vanilla JavaScript, no frontend build step. How to run and test it: [CONTRIBUTING.md](CONTRIBUTING.md).
Questions and problems: [SUPPORT.md](SUPPORT.md).

## Roadmap

What is planned next, and how Teddy Manager and TeddyCloud can grow closer: [ROADMAP.md](ROADMAP.md). Ideas and votes are welcome
in the [issues](https://github.com/AnselmJo/teddy-manager/issues).

## TeddyCloud wishlist

Issues and ideas we found while building on TeddyCloud's API are collected in
[docs/teddycloud-requests.md](docs/teddycloud-requests.md).

## License

[GNU GPL v3.0](LICENSE). Bundled third-party assets (MIT, ISC, BSD-3-Clause – all GPL-compatible) are listed in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
