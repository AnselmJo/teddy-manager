# What Teddy Manager uses of TeddyCloud

TeddyCloud's web API has no version of its own. This list says what we rely on, how we notice a change and what happens then.
Tested with 0.7.0, 0.7.1 and the `develop` branch (CI runs every week).

| Endpoint | For | If it is missing or different |
|---|---|---|
| `GET /api/getTagIndex` | list of figures | nothing is written, status “New TeddyCloud version” |
| `GET /api/getTagInfo?ruid=` | state of one figure, before and after every change | the same |
| `POST /content/json/set/<ruid>` | what a figure plays | read back after writing; a refused change is reported and repeated |
| `POST /api/fileEncode` | building the TAF | our own encoder (`app/taf.py`) takes over |
| `GET /api/fileIndexV2` | shared folder, check of the TAF header | our own check of the file |
| `POST /api/toniesCustomJsonUpsert`, `…Delete`, `GET /api/toniesJsonReload` | title, picture and track names | the figure plays anyway, retried later |
| `GET /api/toniesJsonUpdate` | update of the list of original tonies, on request | only that button fails |
| `GET /api/getBoxes`, `/api/settings/get`, `/set/<name>?overlay=` | volume, light, tap direction per box | only that page fails |
| `GET /api/sse` | last placed figure, live | the log is read instead (`teddy-manager-logs`) |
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
