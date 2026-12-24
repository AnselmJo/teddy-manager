#!/bin/sh
# Teddy Manager aktualisieren: Sicherung -> neue Version holen -> starten -> Healthcheck -> bei Fehler zurück.
#
# Aufruf im Projektordner:  ./update.sh [--auto] [--build]
#   --auto    für den monatlichen Cron-Lauf (scripts/autoupdate.sh): Ausgabe nach data/update.log, startet nur neu,
#             wenn es wirklich eine neue Version gibt
#   --build   Image aus dem vorhandenen Code bauen, auch wenn IMAGE gesetzt ist (z. B. nach rsync vom Rechner)
#
# Woher die neue Version kommt:
#   IMAGE=ghcr.io/anselmjo/teddy-manager:latest in .env  -> fertiges Image von GitHub laden (empfohlen)
#   Ordner ist ein Git-Klon                               -> git pull, dann bauen
#   sonst                                                 -> vorhandenen Code bauen
set -eu
cd "$(dirname "$0")"

AUTO=0; BUILD=0
for a in "$@"; do
  case "$a" in --auto) AUTO=1 ;; --build) BUILD=1 ;; esac
done
mkdir -p data 2>/dev/null || true
if ! [ -w data ]; then
  echo "Der Ordner $(pwd)/data ist nicht beschreibbar. Einmalig:  sudo chown $(id -un) $(pwd)/data" >&2
  exit 1
fi
if [ $AUTO = 1 ]; then
  # Teddy Manager entfernt, aber der Cron-Eintrag noch da: nichts anfassen und den Eintrag löschen
  if ! docker container inspect teddy-manager >/dev/null 2>&1; then
    crontab -l 2>/dev/null | grep -vF "# teddy-manager autoupdate" | crontab - || true
    exit 0
  fi
  exec >>data/update.log 2>&1
  echo; echo "#### $(date '+%Y-%m-%d %H:%M') Teddy Manager (automatisch)"
fi

say() { printf '\n== %s\n' "$*"; }
envval() { grep -E "^$1=" .env 2>/dev/null | tail -1 | cut -d= -f2- || true; }
PORT=$(envval PORT); PORT=${PORT:-8090}
IMAGE=$(envval IMAGE); IMAGE=${IMAGE:-teddy-manager:latest}
STATUS=data/update-teddy-manager.json
version() { curl -fsS --max-time 5 "http://127.0.0.1:$PORT/api/health" 2>/dev/null | sed -n 's/.*"version": *"\([^"]*\)".*/\1/p'; }
status() { printf '{"time": %s, "result": "%s", "message": "%s", "version": "%s"}\n' "$(date +%s)" "$1" "$2" "$(version)" >"$STATUS" 2>/dev/null || true; }

OLD_VER=$(version)
OLD_ID=$(docker inspect -f '{{.Image}}' teddy-manager 2>/dev/null || true)
# Rückfall jetzt markieren: Docker verwirft ein Image, sobald sein Name auf ein neues zeigt (containerd-Speicher)
PREV=""
if [ -n "$OLD_ID" ] && docker image tag "$OLD_ID" teddy-manager:previous 2>/dev/null; then PREV=teddy-manager:previous
elif docker image tag "$(docker inspect -f '{{.Config.Image}}' teddy-manager 2>/dev/null || echo none)" teddy-manager:previous 2>/dev/null; then
  PREV=teddy-manager:previous
fi

# ---- neue Version holen
if [ $BUILD = 0 ] && echo "$IMAGE" | grep -q /; then
  say "Neues Image laden ($IMAGE)"
  if ! timeout 900 docker pull -q "$IMAGE"; then
    say "Laden fehlgeschlagen – nichts geändert."
    status failed "Neues Image konnte nicht geladen werden"
    exit 1
  fi
elif [ -d .git ] && git remote | grep -q . && [ $BUILD = 0 ]; then
  say "Code holen"
  before=$(git rev-parse HEAD)
  git pull --ff-only
  if [ $AUTO = 1 ] && [ "$(git rev-parse HEAD)" = "$before" ]; then say "Schon aktuell."; status current "aktuell"; exit 0; fi
  BUILD=1
elif [ $AUTO = 1 ]; then
  say "Keine Update-Quelle (IMAGE in .env oder Git-Klon) – nichts zu tun."
  status none "keine Update-Quelle: IMAGE in .env setzen"
  exit 0
else
  BUILD=1
fi
if [ $BUILD = 1 ]; then
  IMAGE=teddy-manager:latest
  say "Neues Image bauen"
  # direkt mit docker build: „docker compose build“ läuft über buildx bake und bleibt auf dem Pi danach manchmal hängen
  docker build -q -t "$IMAGE" .
fi
NEW_ID=$(docker image inspect -f '{{.Id}}' "$IMAGE")
if [ "$NEW_ID" = "$OLD_ID" ]; then   # läuft schon genau dieses Image
  say "Schon aktuell (${OLD_VER:-?})."
  status current "aktuell"
  exit 0
fi

say "Sicherung der Datenbank"
mkdir -p data/backups
if [ -f data/db.sqlite ]; then
  # läuft der Container, sichert die App selbst (konsistent); sonst Kopie über einen kurzen Hilfscontainer (Dateien gehören root)
  docker exec teddy-manager python -c "from app import db; print(db.backup())" 2>/dev/null \
    || docker run --rm -v "$PWD/data:/d" alpine:3.20 cp /d/db.sqlite "/d/backups/db-before-update-$(date +%Y%m%d-%H%M%S).sqlite" \
    || echo "Warnung: keine Sicherung möglich"
fi

rollback() {
  say "$1 – zurück zur vorherigen Version"
  docker logs --tail 40 teddy-manager || true
  if [ -n "$PREV" ]; then
    docker image tag "$PREV" "$IMAGE"
    IMAGE=$IMAGE timeout 300 docker compose up -d --no-build || true
  fi
  status failed "$1, vorherige Version läuft wieder"
  exit 1
}

say "Starten"
IMAGE=$IMAGE timeout 300 docker compose up -d --no-build || rollback "Start fehlgeschlagen"

say "Healthcheck"
i=0
while [ $i -lt 45 ]; do
  if curl -fsS --max-time 5 "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1; then
    curl -fsS --max-time 5 "http://127.0.0.1:$PORT/api/health"; echo
    say "Fertig."
    status ok "aktualisiert von ${OLD_VER:-?}"
    exit 0
  fi
  i=$((i + 1)); sleep 2
done
rollback "Neue Version startet nicht"
