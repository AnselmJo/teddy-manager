# What Teddy Manager uses of TeddyCloud

TeddyCloud's web API has no version of its own. This list says what we rely on, how we notice a change and what happens then.
Tested with 0.7.0, 0.7.1 and the `develop` branch (CI runs every week).

| Endpoint | For | If it is missing or different |
|---|---|---|
| `GET /api/getTagIndex` | list of figures | nothing is written, status “New TeddyCloud version” |
| `GET /api/getTagInfo?ruid=` | state of one figure, before and after every change | the same |
| `POST /content/json/set/<ruid>` | what a figure plays | read back after writing; a refused change is reported and repeated |
| `POST /api/fileEncode` | building the TAF | our own encoder (`app/taf.py`) takes over |
| `GET /api/fileIndexV2` | are the folders shared? what has been uploaded? | tonies wait, status “TeddyCloud answers differently” |
| `POST /api/fileUpload`, `dirCreate`, `fileMove`, `fileDelete`, `dirDelete` | only without shared folders: finished tonies and pictures | that tonie waits, the old one keeps playing |
| `GET /content/download/…` | only without shared folders: taking over a figure | the figure isn't taken over |
| `GET /api/toniesJson` | only if `/tc-config` is not shared: list of original tonies | they have no names |
| `POST /api/toniesCustomJsonUpsert`, `…Delete`, `GET /api/toniesJsonReload` | title, picture and track names | the figure plays anyway, retried later |
| `GET /api/toniesJsonUpdate` | update of the list of original tonies, on request | only that button fails |
| `GET /api/getBoxes`, `/api/settings/get`, `/set/<name>?overlay=` | volume, light, tap direction per box | only that page fails |
| `GET /api/settings/get/internal.last_ruid`, `last_ruid_time`, `last_connection` (per box) | last placed figure, last contact of a box | the log is read instead (`teddy-manager-logs`) |
| `GET /api/settings/get/cloud.enabled`, `/set/…` | Tonies cloud on or off | only that switch is missing |
| `GET /api/sse` | last placed figure, live | TeddyCloud is asked every few seconds |
| `GET /api/jsonStore/…` | only tells whether `/api/sse` is safe: in releases up to 0.7.1 a permanent connection can block TeddyCloud | the log is read |
| `POST /api/auth/login` | if TeddyCloud asks for a login | the settings ask for it |

## How it stays robust

- **Check before writing.** After every start or update of TeddyCloud, `app/compat.py` compares the answers with what we know.
  If they don't fit, Teddy Manager stays readable but changes nothing. What is on the figures keeps playing.
- **Files that don't depend on TeddyCloud.** Tonies are ordinary TAF files in the library. They keep working without Teddy Manager.
- **Record of every change.** Before a figure is changed, its state is stored (*Settings → Status → Changes in TeddyCloud*).
  Deleting a tonie or running `uninstall.sh` brings it back.
- **New first, old later.** A new TAF is built next to the old one, checked, and only then takes its place.
- **Way back.** If a new version of TeddyCloud or Teddy Manager doesn't start, the update scripts and the update in the app go back
  to the previous one.

## Things to know about TeddyCloud's interface

- Asking `fileIndexV2` for a folder that doesn't exist closes the connection without an answer. Ask from the top down.
- Up to 0.7.1, `fileUpload` creates an empty file if the multipart header and the start of the file arrive in separate packets. Send both
  together (fixed in `develop`).
- `<file>.taf.json` next to a file is only listed once the file itself is gone.
- Up to 0.7.1, a setting changed twice within about a tenth of a second can jump back. Read it again after saving (fixed in `develop`).
- `internal.last_ruid` only changes when a *different* figure is placed, and is forgotten when TeddyCloud restarts.
- The image `0.7.1_alpine` crashes with every `fileEncode` (0.7.0, the normal 0.7.1 and `develop` don't). Teddy Manager notices the lost
  connection and uses its own encoder from then on.
