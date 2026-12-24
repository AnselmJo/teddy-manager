#!/bin/sh
# Removes Teddy Manager completely and puts TeddyCloud back to how it was:
#
#   curl -fsSLO https://raw.githubusercontent.com/AnselmJo/teddy-manager/main/uninstall.sh
#   sh uninstall.sh
#
# 1. Your tonies get back what they had in TeddyCloud before Teddy Manager changed them; entries, menu item and box settings are removed.
# 2. Containers, network, cron entries and the image are removed.
# 3. Only if you say so: your songs, pictures and the database.
# TeddyCloud itself, original tonies and certificates are not touched.
#
# Options:  -n  only show what would happen     -y  don't ask, keep songs and database     -a  with -y: delete songs and database as well
set -eu

YES=; DRY=; ALL=
while getopts "ynah" o; do
  case $o in y) YES=1 ;; n) DRY=1 ;; a) ALL=1 ;; *) sed -n '2,13p' "$0"; exit 2 ;; esac
done
case ${LANG:-} in de*) DE=1 ;; *) DE= ;; esac
say() { if [ -n "$DE" ]; then echo "$2"; else echo "$1"; fi; }
ask() { # <en> <de>; yes = 0
  [ -z "$YES" ] || return 1
  if [ -n "$DE" ]; then printf '%s [j/N] ' "$2"; else printf '%s [y/N] ' "$1"; fi
  read -r a </dev/tty || a=n
  case $a in y*|Y*|j*|J*) return 0 ;; *) return 1 ;; esac
}
run() { if [ -n "$DRY" ]; then echo "would run: $*"; else "$@" >/dev/null || true; fi; }
exists() { docker container inspect "$1" >/dev/null 2>&1; }
MARK="# teddy-manager autoupdate"

docker info >/dev/null 2>&1 || { say "Docker can't be used. Is it running? Otherwise try: sudo sh uninstall.sh" "Docker lässt sich nicht benutzen. Läuft es? Sonst: sudo sh uninstall.sh"; exit 1; }
if ! exists teddy-manager; then
  say "There is no container called teddy-manager." "Es gibt keinen Container namens teddy-manager."
else
  [ -n "$YES$DRY" ] || ask "Remove Teddy Manager from this machine?" "Teddy Manager von diesem Gerät entfernen?" || exit 1
  if [ -z "$YES$DRY" ]; then ALL=; fi         # what counts is the answer to the next question
  if [ -z "$YES$DRY" ] && ask "Delete your songs, pictures and playlists as well? This cannot be undone." \
    "Auch deine Lieder, Bilder und Playlists löschen? Das lässt sich nicht rückgängig machen."; then ALL=1; fi

  # ---- 1. TeddyCloud
  say "Restoring TeddyCloud …" "TeddyCloud wird zurückgesetzt …"
  if [ "$(docker inspect -f '{{.State.Running}}' teddy-manager)" != true ]; then
    run docker start teddy-manager
    i=0         # wait until it is up: while starting it would set up the tonies again
    until [ -n "$DRY" ] || [ $i -ge 60 ] || docker exec teddy-manager python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/api/health', timeout=4)" 2>/dev/null; do
      i=$((i + 1)); sleep 1
    done
  fi
  if ! docker exec teddy-manager python -m app.uninstall ${DRY:+--dry-run} ${ALL:+--files}; then
    say "TeddyCloud could not be restored completely (is it running?). Nothing has been removed yet." \
      "TeddyCloud ließ sich nicht vollständig zurücksetzen (läuft sie?). Entfernt wurde noch nichts."
    ask "Remove Teddy Manager anyway?" "Teddy Manager trotzdem entfernen?" || exit 1
  fi
fi

# ---- 2. containers, network, cron, image
VOLUME=$(docker inspect -f '{{range .Mounts}}{{if and (eq .Destination "/data") (eq .Type "volume")}}{{.Name}}{{end}}{{end}}' teddy-manager 2>/dev/null || true)
FOLDER=$(docker inspect -f '{{range .Mounts}}{{if and (eq .Destination "/data") (eq .Type "bind")}}{{.Source}}{{end}}{{end}}' teddy-manager 2>/dev/null || true)
FILES=$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project.config_files"}}' teddy-manager 2>/dev/null || true)
IMAGE=$(docker inspect -f '{{.Config.Image}}' teddy-manager 2>/dev/null || true)
for c in teddy-manager-update teddy-manager-logs teddy-manager; do
  if exists "$c"; then echo "- $c"; run docker rm -f "$c"; fi
done
for n in $(docker network ls -q --filter label=com.docker.compose.project=teddy-manager); do run docker network rm "$n"; done
if crontab -l 2>/dev/null | grep -qF "$MARK"; then
  echo "- cron"
  [ -n "$DRY" ] || crontab -l | grep -vF "$MARK" | crontab -
fi
[ -z "$IMAGE" ] || run docker image rm "$IMAGE" 2>/dev/null

# ---- 3. database
if [ -n "$ALL" ]; then
  [ -z "$VOLUME" ] || { echo "- volume $VOLUME"; run docker volume rm "$VOLUME"; }
fi

echo
say "Done. Still there, because it is yours:" "Fertig. Noch da, weil es dir gehört:"
[ -n "$ALL" ] || say "  - songs and pictures: library/_teddy-manager and custom_img/teddy-manager in TeddyCloud's folders" \
  "  - Lieder und Bilder: library/_teddy-manager und custom_img/teddy-manager in TeddyClouds Ordnern"
[ -n "$ALL" ] || [ -z "$VOLUME" ] || say "  - database: docker volume $VOLUME" "  - Datenbank: Docker-Volume $VOLUME"
[ -z "$FOLDER" ] || say "  - database and backups: $FOLDER" "  - Datenbank und Sicherungen: $FOLDER"
for f in $(echo "$FILES" | tr ',' ' '); do
  case $f in
    *override*) say "  - $f: please delete it, otherwise the next “docker compose up” in that folder starts Teddy Manager again" \
      "  - $f: bitte löschen, sonst startet das nächste „docker compose up“ dort den Teddy Manager wieder" ;;
    *) [ ! -f "$f" ] || say "  - $f" "  - $f" ;;
  esac
done
exit 0
