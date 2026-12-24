# Changelog

All notable changes to Teddy Manager. Versions follow [Semantic Versioning](https://semver.org).

## 0.2.0

**Please update.** This release closes several security holes. In 0.1.x, a website opened by anybody in your home network could
have triggered actions in Teddy Manager, up to installing software in its container.

**Security**

- Requests from other websites and unknown host names are refused. If you use your own domain name, add it to `ALLOWED_HOSTS`.
- The importer's update only installs its fixed list of packages. Before, a request could name any package.
- With a PIN set, sharing files to the app needs the PIN too.
- TeddyCloud's password and the keys for AI, YouTube and notifications are encrypted in the database.
- The downloaded backup no longer contains the PIN, TeddyCloud's password, the AI key or the import token.
- Addresses of podcasts, stations and pictures can't point to the container itself or to its log service. Playlists disguised as
  audio files can't pull in other files. Size limits for uploads, episodes and pictures.
- The AI key and TeddyCloud's password are not sent to a new address unless you enter them again.
- The container runs with fewer privileges. “Last placed” uses a small service of its own that only gives out TeddyCloud's log,
  instead of a proxy that could read the settings of all containers.
- Updated libraries (FastAPI, Pillow and others) with fixes for known vulnerabilities.

**New**

- **TeddyCloud's address is enough.** If the folders aren't shared, Teddy Manager builds the tonies itself and uploads them through
  TeddyCloud's interface. It finds TeddyCloud on its own or asks for the address. That makes it run on another machine, too, and there
  are templates for Home Assistant, Unraid, CasaOS, Portainer and others ([deploy](deploy/README.md)).
- **Record** stories, songs and greetings in the app.
- **Which figure, on which box, without access to Docker**, and the favourites of the last 30 days.
- See which **original tonies** are stored on your server, and switch the Tonies cloud on and off.
- **Update from the app** or by itself at night, with an automatic way back if the new version doesn't start.
- Open the app on your phone with a QR code.
- **Works with new versions of TeddyCloud, or stops in time.** Teddy Manager checks after every update of TeddyCloud whether it still
  answers as expected and changes nothing if it doesn't. It has its own TAF encoder and uses it when TeddyCloud can't build a file.
- **Undo for everything.** What a figure had before is recorded and comes back when you delete the tonie. `uninstall.sh` removes Teddy
  Manager and restores all figures.
- **HTTPS** with a certificate of its own, set up in two steps. That makes the app installable on a phone, usable without a network,
  and lets an Android phone read figures (experimental).
- **Status page** with notifications on your phone (ntfy) or through a webhook, an error report without private data, and metrics for
  Prometheus.
- **Backup as one file**, with songs and encrypted if you like, and **restore in the app**. A damaged database repairs itself from the
  last good backup.
- **Take over figures** that already have content in TeddyCloud.
- French, Spanish and Dutch (translated by machine and proofread, corrections welcome).
- `install.sh` finds your TeddyCloud, its folders and its network by itself and sets Teddy Manager up next to it. It works with
  volumes, folders and containers started without compose.
- The start page checks the connection, the shared folders and the encoder, says what is wrong and how to fix it, and leads to the
  first tonie in three steps. The same check is under *Settings → TeddyCloud*.
- TeddyCloud's menu gets an entry “Teddy Manager” when its plugin folder is shared (the installer does that).
- Installation by hand with a single file next to TeddyCloud's own compose file (`docker-compose.addon.yml`).
- The app starts in the language of the browser (German or English, English for all others). Messages from the server, such as
  errors while building, are now shown in English too.

**Faster**

- Large libraries open at once: with 2000 tracks the list takes 0.1 s instead of 2.4 s, or nothing when unchanged, and needs a fifteenth
  of the data. Several devices at the same time no longer slow each other down.
- Changing one song in a long tonie only prepares that song again.

**Fixed**

- A playlist changed while its tonie was being built stayed on the old version, and “Load onto tonie” did nothing.
- Changing one part of a split video from song to story made the other parts unplayable.
- The start page no longer stays empty for several seconds while TeddyCloud is unreachable.
- The podcast search uses the country of your device instead of always Germany.
- Setting up a tonie could fail with “Internal Server Error” when its default picture was created twice at the same time.
- A tag TeddyCloud does not know, for example after reinstalling TeddyCloud, no longer keeps a tonie in the error state; it is
  created again.
- Building works when TeddyCloud runs without root (`PUID`/`PGID`).
- Single chapters can be downloaded with development builds of TeddyCloud (version `vX.X.X`).
- After five wrong PINs you have to wait before the next try.
- If TeddyCloud is unreachable while playing or loading chapters, the app says so.

**Development**

- CI installs Teddy Manager next to the TeddyCloud release and its `develop` branch, also without root, and checks everything
  from upload to playback.

## 0.1.1

**TeddyCloud connection and updates**

- Teddy Manager keeps talking to TeddyCloud: one shared connection with automatic retries, a status check every
  30 seconds, a warning bar with a link when TeddyCloud is unreachable, and tonies that failed because of the
  connection are rebuilt as soon as it is back.
- Works with TeddyCloud's optional web login (0.7.1): enter user and password in the settings or in `.env`.
- New settings page “TeddyCloud”: status, version, sync all boxes, update the tonie list, login.
- Monthly automatic updates for Teddy Manager and TeddyCloud, switched on with one command
  (`scripts/autoupdate.sh on`). Each update makes a backup first, checks that everything works afterwards
  (for TeddyCloud: reachable and able to encode) and otherwise goes back to the previous version by itself.
  New settings page “Updates” shows the last runs and how to switch it on.
- `update.sh` can load the ready-made image from GitHub (`IMAGE=ghcr.io/anselmjo/teddy-manager:latest`).
- Box settings now survive TeddyCloud restarts: values set through the API were only kept in memory, so e.g. the
  tap direction fell back to the default after the next restart. Teddy Manager now saves TeddyCloud's config.

**New**

- Single chapters: for every figure, play from any chapter or download selected chapters unchanged (one as Ogg,
  several as ZIP). Downloading needs TeddyCloud 0.7.1 or newer.
- Categories: songs are sorted into your own categories – by hand, by keywords (free, offline) or by AI. The AI
  works by copy & paste with the free ChatGPT, Claude or Gemini (no account link, no API key) or optionally through
  an OpenAI-compatible API such as Ollama. The AI may suggest new categories when none fits. Priority: by hand >
  keywords > AI.
- Adding tracks: “Unused” filter, a badge with the number of tonies a song is on, category chips behind a toggle.
- Duplicate songs: find and merge.
- Phone player: lock-screen / headphone controls, sleep timer, tonies saved to the phone play without a connection.
- Kids view: full screen, reliable “hold to exit” button.
- Song editor and trimmer: ±5 s, zoom, clearer layout on phones.
- New app and browser icon: a teddy face.

**TeddyCloud 0.7.1**

- Its new “listened” side files (`<file>.json`) are removed together with Teddy Manager's own old TAFs.
- Raspberry Pi 4: the standard 0.7.1 image does not start there (TeddyCloud issue #589) and the `latest_alpine`
  image crashes when encoding. The update script detects both and stays on the previous version.

## 0.1.0 – first public release

- Custom tonies: learn by placing on a box, name, colour (palette or colour wheel), picture or generated coin image.
- Playlists with drag and drop, draft mode (“Load onto Tonie”), shuffle, swap, copy, even volume, sleep mode.
- Library: songs, stories (multi-part, chapters), podcasts, trimmer, unused filter, which tonies use a track.
- Radio stations and podcast subscriptions (auto-filled tonies).
- Toniebox settings per box (volume, tap, LED) with evening mode.
- Last placed figure and history from TeddyCloud's log; “box up to date?” per tonie.
- Play tonies on the phone with chapters and resume; optional kids view.
- Optional link import from YouTube / YouTube Music with search, preview, SponsorBlock and song-version detection.
- German and English UI, PWA, optional PIN, daily backups, update script, release images for amd64/arm64.
