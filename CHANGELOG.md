# Changelog

All notable changes to Teddy Manager. Versions follow [Semantic Versioning](https://semver.org).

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
