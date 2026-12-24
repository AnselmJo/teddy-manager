#!/bin/sh
# Installs Teddy Manager next to a TeddyCloud that already runs in Docker on this machine:
#
#   curl -fsSLO https://raw.githubusercontent.com/AnselmJo/teddy-manager/main/install.sh
#   sh install.sh
#
# It asks Docker which folders, volumes and network your TeddyCloud container uses, writes ./teddy-manager/docker-compose.yml
# with exactly those and starts it. TeddyCloud's container and settings are not changed. Running it again is safe: it asks before replacing.
#
# Options (all optional):  sh install.sh [-y] [-c teddycloud-container] [-p port] [-s https-port] [-d folder]
#   -y  don't ask        -n  only write the file, don't start
#   -l  leave out the helper service (it reads TeddyCloud's log for "last placed" and installs updates from the app; it needs Docker's socket)
#
# Remove everything again: uninstall.sh
set -eu

IMAGE=${TEDDY_MANAGER_IMAGE:-ghcr.io/anselmjo/teddy-manager:latest}
PORT=; SPORT=; DIR=teddy-manager; TC=; YES=; START=1; HELPER=1
while getopts "yc:p:s:d:nlh" o; do
  case $o in
    y) YES=1 ;; c) TC=$OPTARG ;; p) PORT=$OPTARG ;; s) SPORT=$OPTARG ;; l) HELPER= ;; d) DIR=$OPTARG ;; n) START= ;;
    *) sed -n '2,15p' "$0"; exit 2 ;;
  esac
done
case ${LANG:-} in de*) DE=1 ;; *) DE= ;; esac
say() { if [ -n "$DE" ]; then echo "$2"; else echo "$1"; fi; }
die() { say "$1" "$2" >&2; exit 1; }
case $PORT$SPORT in *[!0-9]*) die "The port has to be a number." "Der Port muss eine Zahl sein." ;; esac

command -v docker >/dev/null || die "Docker was not found on this machine." "Docker wurde auf diesem Gerät nicht gefunden."
docker info >/dev/null 2>&1 || die "Docker can't be used. Is it running? Otherwise try: sudo sh install.sh" \
  "Docker lässt sich nicht benutzen. Läuft es? Sonst: sudo sh install.sh"
docker compose version >/dev/null 2>&1 || die "The Docker Compose plugin is missing (docker compose)." "Das Compose-Plugin fehlt (docker compose)."

# ---- find TeddyCloud
if [ -z "$TC" ]; then
  TC=$(docker ps --format '{{.Names}} {{.Image}}' | awk '$2 ~ /teddycloud/ {print $1}')
  case $(echo "$TC" | grep -c .) in
    0) die "No running TeddyCloud container found. Start it first, or name it: sh install.sh -c <container>" \
           "Kein laufender TeddyCloud-Container gefunden. Erst starten oder angeben: sh install.sh -c <Container>" ;;
    1) ;;
    *) die "Several TeddyCloud containers are running. Choose one: sh install.sh -c <container>  ($(echo $TC))" \
           "Es laufen mehrere TeddyCloud-Container. Bitte einen wählen: sh install.sh -c <Container>  ($(echo $TC))" ;;
  esac
fi
docker inspect "$TC" >/dev/null 2>&1 || die "There is no container called $TC." "Es gibt keinen Container namens $TC."

# mount <path in TeddyCloud> -> "volume NAME" or "bind /folder"; a mount of a parent folder counts as well
mount() {
  docker inspect -f '{{range .Mounts}}{{.Destination}}|{{.Type}}|{{.Name}}|{{.Source}}{{"\n"}}{{end}}' "$TC" |
    awk -F'|' -v want="$1" '
      $1 == want || index(want, $1 "/") == 1 { if (length($1) > best) { best = length($1); type = $2; name = $3; src = $4; rest = substr(want, length($1) + 1) } }
      END { if (!best) exit; if (type == "volume" && rest == "") print "volume " name; else print "bind " src rest }'
}
LIB=$(mount /teddycloud/data/library); IMG=$(mount /teddycloud/data/www/custom_img); CFG=$(mount /teddycloud/config); PLUG=$(mount /teddycloud/data/www/plugins)
[ -n "$LIB" ] || die "TeddyCloud's folder /teddycloud/data/library is not a volume, so it can't be shared. Compare with TeddyCloud's docker-compose.yaml." \
  "Der Ordner /teddycloud/data/library von TeddyCloud ist kein Volume und lässt sich nicht teilen. Vergleiche mit TeddyClouds docker-compose.yaml."
# TeddyCloud's image creates nameless volumes for folders nobody mapped. They are gone once the container is set up again.
nameless() { echo "$1" | grep -qE '^volume [0-9a-f]{64}$'; }
if nameless "$LIB"; then
  die "TeddyCloud's library is in a nameless volume and would be lost when its container is set up again. Add a line for /teddycloud/data/library to TeddyCloud's compose file first (see TeddyCloud's docker-compose.yaml), copy your files there, then run this again." \
    "Die Bibliothek von TeddyCloud liegt in einem namenlosen Volume und ginge beim Neuaufsetzen des Containers verloren. Bitte zuerst in TeddyClouds Compose-Datei eine Zeile für /teddycloud/data/library ergänzen (siehe TeddyClouds docker-compose.yaml), die Dateien dorthin kopieren und das Skript noch einmal starten."
fi
nameless "$IMG" && IMG=
nameless "$CFG" && CFG=
nameless "$PLUG" && PLUG=
[ -n "$IMG" ] || say "Note: /teddycloud/data/www/custom_img has no volume of its own. Everything works, but your pictures won't show up in TeddyCloud." \
  "Hinweis: /teddycloud/data/www/custom_img hat kein eigenes Volume. Alles geht, nur erscheinen deine Bilder nicht in TeddyCloud."

MODE=$(docker inspect -f '{{.HostConfig.NetworkMode}}' "$TC")
NET=$(docker inspect -f '{{range $k, $v := .NetworkSettings.Networks}}{{$k}}{{"\n"}}{{end}}' "$TC" | head -n1)
case $MODE in
  host) NET=; URL=http://host.docker.internal:80 ;;
  bridge|default) NET=; URL=http://host.docker.internal:$(docker port "$TC" 80/tcp 2>/dev/null | head -n1 | sed 's/.*://' | grep . || echo 80) ;;
  *) URL=http://$TC:80 ;;
esac
WEB=$(docker port "$TC" 8443/tcp 2>/dev/null | head -n1 | sed 's/.*://')
HOSTIP=$( (hostname -I 2>/dev/null || ipconfig getifaddr en0 2>/dev/null || true) | awk '{print $1}')

if docker ps -a --format '{{.Names}}' | grep -qx teddy-manager && ! [ -f "$DIR/docker-compose.yml" ]; then
  die "There already is a container called teddy-manager. To update it: docker compose pull && docker compose up -d in its folder." \
    "Es gibt schon einen Container namens teddy-manager. Zum Aktualisieren in seinem Ordner: docker compose pull && docker compose up -d"
fi

if [ -f "$DIR/docker-compose.yml" ] && ! grep -q '^# Written by install.sh' "$DIR/docker-compose.yml"; then
  die "$DIR/docker-compose.yml was not written by this script, so your data may be somewhere else. To update: docker compose pull && docker compose up -d in that folder. For a new installation choose another folder: sh install.sh -d <folder>" \
    "$DIR/docker-compose.yml stammt nicht von diesem Skript, deine Daten liegen also womöglich woanders. Zum Aktualisieren in dem Ordner: docker compose pull && docker compose up -d. Für eine neue Installation einen anderen Ordner wählen: sh install.sh -d <Ordner>"
fi

# ---- free ports (the ones of an existing Teddy Manager count as free)
taken() {
  docker ps --format '{{.Names}} {{.Ports}}' | grep -v '^teddy-manager ' | grep -q ":$1->" && return 0
  docker port teddy-manager 2>/dev/null | grep -q ":$1\$" && return 1
  command -v curl >/dev/null || return 1
  curl -s -o /dev/null -m 2 "http://127.0.0.1:$1/" && return 0
  [ $? -ne 7 ]        # 7 = nobody is listening
}
free() { p=$1; while taken "$p"; do p=$((p + 1)); done; echo "$p"; }
if [ -n "$PORT" ] && taken "$PORT"; then die "Port $PORT is already in use." "Port $PORT ist schon belegt."; fi
PORT=${PORT:-$(free 8090)}
SPORT=${SPORT:-$(free 8490)}

# ---- write the compose file
vol() { # <"type source"> <target> [:ro]
  [ -n "$1" ] || return 0
  [ "${1%% *}" = bind ] && echo "      - {type: bind, source: \"${1#* }\", target: $2${3:+, read_only: true}}" || echo "      - tc-${2#/}:$2${3:+:ro}"
}
ext() { [ "${1%% *}" = volume ] && printf '  tc-%s:\n    external: true\n    name: "%s"\n' "$2" "${1#* }" || true; }
SOCK=$(docker context inspect -f '{{.Endpoints.docker.Host}}' 2>/dev/null || true)
case $SOCK in unix:///run/user/*|unix:///var/run/*) SOCK=${SOCK#unix://} ;; *) SOCK=/var/run/docker.sock ;; esac      # rootless Docker has its own
FILE=$(
  cat <<YAML
# Written by install.sh for the TeddyCloud container "$TC". Update: docker compose pull && docker compose up -d
name: teddy-manager
services:
  teddy-manager:
    container_name: teddy-manager
    image: $IMAGE
    ports: ["$PORT:8000", "$SPORT:8443"]      # http, https
    environment:
      TC_URL: $URL
      TC_WEB_URL: "${WEB:+${HOSTIP:+https://$HOSTIP:$WEB}}"
      PUBLIC_PORT: $PORT
      PUBLIC_HTTPS_PORT: $SPORT
      TZ: ${TZ:-$(cat /etc/timezone 2>/dev/null || echo Europe/Berlin)}
      ALLOWED_HOSTS: ""      # only for your own domain name, e.g. teddy.example.com
$([ -z "$HELPER" ] || echo "      TC_LOG_URL: http://teddy-manager-logs:2375/containers/$TC/logs")
    volumes:
      - data:/data
$(vol "$LIB" /library)
$(vol "$IMG" /custom_img)
$(vol "$CFG" /tc-config ro)
$(vol "$PLUG" /plugins)
    security_opt: ["no-new-privileges:true"]
    cap_drop: [ALL]
    cap_add: [CHOWN, DAC_OVERRIDE, FOWNER]
    restart: unless-stopped
    networks: [${NET:+teddycloud, }${HELPER:+logs, }default]
$([ -n "$NET" ] || echo "    extra_hosts: [\"host.docker.internal:host-gateway\"]")
$([ -z "$HELPER" ] || cat <<SVC
  # The only service that may talk to Docker. It can do two things: give out the log of "$TC" (for "last placed")
  # and install a new version of Teddy Manager when you ask for it in the app. Not reachable from your network.
  teddy-manager-logs:
    container_name: teddy-manager-logs
    image: $IMAGE
    command: ["python", "-m", "app.helper"]
    environment: {TEDDYCLOUD_CONTAINER: "$TC"}
    volumes: ["$SOCK:/var/run/docker.sock"]
    networks: [logs]
    security_opt: ["no-new-privileges:true"]
    cap_drop: [ALL]
    healthcheck: {disable: true}
    restart: unless-stopped
SVC
)
volumes:
  data:
$(ext "$LIB" library)
$(ext "$IMG" custom_img)
$(ext "$CFG" tc-config)
$(ext "$PLUG" plugins)
networks:
  default:
$([ -z "$HELPER" ] || printf '  logs:\n    internal: true\n')
$([ -z "$NET" ] || printf '  teddycloud:\n    external: true\n    name: "%s"\n' "$NET")
YAML
)
FILE=$(echo "$FILE" | grep .)

say "TeddyCloud: $TC" "TeddyCloud: $TC"
echo "  library     ${LIB#* }"; echo "  custom_img  ${IMG:+${IMG#* }}"; echo "  config      ${CFG:+${CFG#* }}"; echo "  network     ${NET:-$MODE}"
say "Teddy Manager will be set up in $DIR/ on port $PORT. TeddyCloud's container and settings are not changed." \
  "Der Teddy Manager kommt nach $DIR/ und läuft auf Port $PORT. Container und Einstellungen von TeddyCloud bleiben unverändert."
[ -z "$HELPER" ] || say "A second small service gets access to Docker: it reads TeddyCloud's log and installs updates, nothing else (leave out: -l)." \
  "Ein zweiter kleiner Dienst bekommt Zugang zu Docker: Er liest TeddyClouds Log und installiert Updates, sonst nichts (weglassen: -l)."
[ -z "$PLUG" ] || say "TeddyCloud's menu gets an entry “Teddy Manager”." "Im Menü der TeddyCloud erscheint ein Eintrag „Teddy Manager“."
if [ -z "$YES" ]; then
  if [ -f "$DIR/docker-compose.yml" ]; then say "$DIR/docker-compose.yml exists and will be replaced (copy: docker-compose.yml.bak)." \
    "$DIR/docker-compose.yml gibt es schon, sie wird ersetzt (Kopie: docker-compose.yml.bak)."; fi
  say "Continue? [y/N] " "Weiter? [j/N] "
  read -r a </dev/tty || a=n
  case $a in y*|Y*|j*|J*) ;; *) exit 1 ;; esac
fi
mkdir -p "$DIR"
[ -f "$DIR/docker-compose.yml" ] && cp "$DIR/docker-compose.yml" "$DIR/docker-compose.yml.bak"
echo "$FILE" >"$DIR/docker-compose.yml"
[ -n "$START" ] || exit 0
(cd "$DIR" && docker compose up -d)

i=0
until [ "$(docker inspect -f '{{.State.Running}}' teddy-manager 2>/dev/null)" = true ] &&
  docker exec teddy-manager python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/api/health', timeout=4)" 2>/dev/null; do
  i=$((i + 1)); [ $i -lt 30 ] || die "It does not start. Have a look at: docker logs teddy-manager" "Er startet nicht. Siehe: docker logs teddy-manager"
  sleep 1
done
say "Done. Open http://${HOSTIP:-<address of this machine>}:$PORT in your browser." "Fertig. Im Browser öffnen: http://${HOSTIP:-<Adresse dieses Geräts>}:$PORT"
if [ -n "$HOSTIP" ] && command -v qrencode >/dev/null; then qrencode -t ANSIUTF8 "http://$HOSTIP:$PORT"; fi
