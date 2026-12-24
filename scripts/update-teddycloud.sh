#!/bin/sh
# TeddyCloud aktualisieren: Sicherung -> neues Image laden -> neu starten -> prüfen -> bei Fehler zurück.
#
# Aufruf (im Teddy-Manager-Ordner):  scripts/update-teddycloud.sh [--auto]
#   --auto   für den monatlichen Cron-Lauf: schreibt ins Log data/update.log statt auf den Bildschirm
#
# Geprüft wird über den Teddy Manager: Erst wenn er TeddyCloud wieder erreicht und ein kurzer Kodier-Test klappt
# (eine Sekunde Stille zu TAF), gilt das Update als gelungen. Sonst wird das vorherige Image wieder gestartet. Nichts außer dem TeddyCloud-Container wird verändert;
# gesichert werden TeddyClouds config/ und certs/ nach BACKUP_DIR (die letzten 6 bleiben).
#
# Einstellungen (Umgebung oder .env des Teddy Managers):
#   TEDDYCLOUD_DIR        Ordner mit TeddyClouds docker-compose-Datei   (Standard: ../teddycloud)
#   TEDDYCLOUD_CONTAINER  Name des Containers                            (Standard: teddycloud)
#   TEDDYCLOUD_DATA       TeddyClouds Datenordner                        (Standard: $TEDDYCLOUD_DIR/data)
#   BACKUP_DIR            Ziel für Sicherungen                           (Standard: data/backups-teddycloud)
#
# Hinweis Raspberry Pi 4: Das Standard-Image ab 0.7.1 startet dort nicht (AddressSanitizer, TeddyCloud-Issue #589).
# Das Image mit dem Tag „latest_alpine“ startet, stürzt in 0.7.1 aber beim Kodieren ab. In beiden Fällen bleibt
# automatisch die vorherige Version.
set -eu
cd "$(dirname "$0")/.."
TM_DIR=$(pwd)

envval() { grep -E "^$1=" .env 2>/dev/null | tail -1 | cut -d= -f2- || true; }
PORT=$(envval PORT); PORT=${PORT:-8090}
TEDDYCLOUD_DIR=${TEDDYCLOUD_DIR:-$(envval TEDDYCLOUD_DIR)}; TEDDYCLOUD_DIR=${TEDDYCLOUD_DIR:-../teddycloud}
TEDDYCLOUD_CONTAINER=${TEDDYCLOUD_CONTAINER:-$(envval TEDDYCLOUD_CONTAINER)}; TEDDYCLOUD_CONTAINER=${TEDDYCLOUD_CONTAINER:-teddycloud}
TEDDYCLOUD_DATA=${TEDDYCLOUD_DATA:-$(envval TEDDYCLOUD_DATA)}; TEDDYCLOUD_DATA=${TEDDYCLOUD_DATA:-$TEDDYCLOUD_DIR/data}
BACKUP_DIR=${BACKUP_DIR:-$TM_DIR/data/backups-teddycloud}
STATUS=$TM_DIR/data/update-teddycloud.json
case "$TEDDYCLOUD_DIR" in /*) ;; *) TEDDYCLOUD_DIR=$TM_DIR/$TEDDYCLOUD_DIR ;; esac
case "$TEDDYCLOUD_DATA" in /*) ;; *) TEDDYCLOUD_DATA=$TM_DIR/$TEDDYCLOUD_DATA ;; esac

mkdir -p data 2>/dev/null || true
if ! [ -w data ]; then
  echo "Der Ordner $TM_DIR/data ist nicht beschreibbar. Einmalig:  sudo chown $(id -un) $TM_DIR/data" >&2
  exit 1
fi
if [ "${1:-}" = "--auto" ]; then
  # Teddy Manager entfernt, aber der Cron-Eintrag noch da: nichts anfassen und den Eintrag löschen
  if ! docker container inspect teddy-manager >/dev/null 2>&1; then
    crontab -l 2>/dev/null | grep -vF "# teddy-manager autoupdate" | crontab - || true
    exit 0
  fi
  exec >>data/update.log 2>&1
  echo; echo "#### $(date '+%Y-%m-%d %H:%M') TeddyCloud (automatisch)"
fi
say() { printf '== %s\n' "$*"; }
status() {   # status <ergebnis> <text>
  printf '{"time": %s, "result": "%s", "message": "%s", "version": "%s"}\n' "$(date +%s)" "$1" "$2" "$(tc_version)" >"$STATUS" || true
}
tc_version() {
  curl -fsS --max-time 15 "http://127.0.0.1:$PORT/api/health?tc=1" 2>/dev/null \
    | sed -n 's/.*"tc_version": *"\([^"]*\)".*/\1/p'
}
tc_ok() { [ -n "$(tc_version)" ]; }
encode_ok() { timeout 200 docker exec teddy-manager python -m app.selftest; }

cd "$TEDDYCLOUD_DIR"
# Image laut Compose-Datei (kann sich geändert haben, z. B. auf latest_alpine), sonst das des laufenden Containers
IMAGE=$(docker compose config --images 2>/dev/null | grep -i teddycloud | head -1 || true)
[ -n "$IMAGE" ] || IMAGE=$(docker inspect -f '{{.Config.Image}}' "$TEDDYCLOUD_CONTAINER")
OLD_ID=$(docker inspect -f '{{.Image}}' "$TEDDYCLOUD_CONTAINER")
OLD_VER=$(tc_version)
say "TeddyCloud ${OLD_VER:-?} ($IMAGE)"

# Rückfall jetzt markieren: Docker verwirft ein Image, sobald sein Name auf ein neues zeigt (containerd-Speicher)
PREV="${IMAGE%:*}:previous"
docker image tag "$OLD_ID" "$PREV" 2>/dev/null || docker image tag "$IMAGE" "$PREV"
OLD_ID=$(docker image inspect -f '{{.Id}}' "$PREV")

say "Neues Image suchen"
if ! timeout 900 docker pull -q "$IMAGE" >/dev/null; then
  say "Laden fehlgeschlagen – TeddyCloud bleibt wie sie ist."
  status failed "Neues Image konnte nicht geladen werden"
  exit 1
fi
NEW_ID=$(docker image inspect -f '{{.Id}}' "$IMAGE")
RUNNING_ID=$(docker inspect -f '{{.Image}}' "$TEDDYCLOUD_CONTAINER")
if [ "$NEW_ID" = "$OLD_ID" ] && [ "$RUNNING_ID" = "$NEW_ID" ]; then
  say "Schon aktuell."
  status current "aktuell"
  exit 0
fi

say "Sicherung von config/ und certs/"
mkdir -p "$BACKUP_DIR"
STAMP=$(date +%Y%m%d-%H%M%S)
# Dateien gehören root (Schlüssel nur für root lesbar) -> mit einem kurzen Hilfscontainer packen
if ! docker run --rm -v "$TEDDYCLOUD_DATA:/d:ro" -v "$BACKUP_DIR:/b" alpine:3.20 \
    tar czf "/b/teddycloud-$STAMP.tgz" -C /d config certs; then
  say "Sicherung fehlgeschlagen – kein Update."
  status failed "Sicherung fehlgeschlagen, nichts geändert"
  exit 1
fi
ls -1t "$BACKUP_DIR"/teddycloud-*.tgz 2>/dev/null | tail -n +7 | xargs -r rm -f

rollback() {   # rollback <grund>
  say "$1 – zurück zur vorherigen Version"
  docker logs --tail 15 "$TEDDYCLOUD_CONTAINER" 2>&1 || true
  HINT=""
  if docker logs --tail 80 "$TEDDYCLOUD_CONTAINER" 2>&1 | grep -q "AddressSanitizer"; then
    HINT=" (AddressSanitizer-Absturz, bekannt auf dem Raspberry Pi 4: TeddyCloud-Issue 589)"
  fi
  docker tag "$PREV" "$IMAGE"
  timeout 300 docker compose up -d || true
  i=0; while [ $i -lt 12 ] && ! tc_ok; do sleep 5; i=$((i + 1)); done
  status failed "$1$HINT. Vorherige Version ${OLD_VER:-} läuft wieder."
  exit 1
}

say "Neu starten"
timeout 300 docker compose up -d || rollback "Start fehlgeschlagen"

say "Prüfen (bis 2 Minuten)"
i=0
while ! tc_ok; do
  i=$((i + 1)); [ $i -le 24 ] || rollback "Neue Version antwortet nicht"
  sleep 5
done
say "Läuft: $(tc_version). Kodier-Test"
encode_ok || rollback "Neue Version kann nicht kodieren"
sleep 3
restarts=$(docker inspect -f '{{.RestartCount}}' "$TEDDYCLOUD_CONTAINER" 2>/dev/null || echo 0)
{ tc_ok && [ "${restarts:-0}" = 0 ]; } || rollback "Neue Version ist abgestürzt"
say "Fertig: $(tc_version) – Teddy Manager ist verbunden, Kodieren geht."
status ok "aktualisiert von ${OLD_VER:-?}"
exit 0
