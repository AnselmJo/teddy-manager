#!/bin/sh
# Automatische Updates ein- oder ausschalten (monatlich, über die Crontab des aktuellen Benutzers).
#
#   scripts/autoupdate.sh on      Teddy Manager und TeddyCloud jeden Monat aktualisieren
#   scripts/autoupdate.sh on tm   nur den Teddy Manager
#   scripts/autoupdate.sh off     ausschalten
#   scripts/autoupdate.sh status  anzeigen, was eingerichtet ist
#
# Zeitpunkt: am 1. des Monats, 4:00 Uhr TeddyCloud, 4:30 Uhr Teddy Manager (änderbar mit AT_DAY / AT_HOUR).
# Damit der Teddy Manager von GitHub kommt, in .env IMAGE=ghcr.io/anselmjo/teddy-manager:latest setzen.
# Ergebnis und Protokoll: data/update.log, in der App unter Einstellungen → Updates.
set -eu
cd "$(dirname "$0")/.."
DIR=$(pwd)
MARK="# teddy-manager autoupdate"
DAY=${AT_DAY:-1}; HOUR=${AT_HOUR:-4}
STATE=data/autoupdate.json

current() { crontab -l 2>/dev/null || true; }
without() { current | grep -vF "$MARK" || true; }

case "${1:-status}" in
  on)
    mkdir -p data 2>/dev/null || true
    if ! [ -w data ]; then
      echo "Der Ordner $DIR/data ist nicht beschreibbar. Einmalig:  sudo chown $(id -un) $DIR/data"; exit 1
    fi
    command -v crontab >/dev/null || { echo "crontab fehlt (Paket cron installieren)."; exit 1; }
    what=${2:-all}
    lines="30 $HOUR $DAY * * $DIR/update.sh --auto $MARK"
    if [ "$what" = all ]; then
      lines="0 $HOUR $DAY * * $DIR/scripts/update-teddycloud.sh --auto $MARK
$lines"
    fi
    { without; echo "$lines"; } | crontab -
    tc=false; [ "$what" = all ] && tc=true
    printf '{"teddy_manager": true, "teddycloud": %s, "day": %s, "hour": %s}\n' "$tc" "$DAY" "$HOUR" >"$STATE"
    if ! grep -qE '^IMAGE=.+/' .env 2>/dev/null && ! [ -d .git ]; then
      echo "Hinweis: Für Updates von GitHub in .env IMAGE=ghcr.io/anselmjo/teddy-manager:latest setzen."
    fi
    echo "Automatische Updates eingeschaltet (am $DAY. jedes Monats ab $HOUR:00 Uhr)."
    ;;
  off)
    without | crontab -
    printf '{"teddy_manager": false, "teddycloud": false}\n' >"$STATE" 2>/dev/null || true
    echo "Automatische Updates ausgeschaltet."
    ;;
  status)
    current | grep -F "$MARK" || echo "Keine automatischen Updates eingerichtet."
    ;;
  *)
    echo "Aufruf: $0 on [tm] | off | status"; exit 2 ;;
esac
