#!/bin/sh
# Installer, update from the app, automatic way back and uninstaller, with real containers and a throwaway registry.
#   sh tests/e2e/update.sh <image> <teddycloud container> <empty folder>
# Needs a running TeddyCloud in Docker and no other Teddy Manager on this machine. Use a test installation, not your real one.
set -eu
IMAGE=$1; TC=$2; WORK=$3; HERE=$(cd "$(dirname "$0")/../.." && pwd)
REG=localhost:5055; REF=$REG/test/teddy-manager:latest
if docker container inspect teddy-manager >/dev/null 2>&1; then echo "There already is a container called teddy-manager."; exit 1; fi
ok() { echo "ok    $1"; }
fail() { echo "FAIL  $1"; docker logs --tail 30 teddy-manager 2>&1 || true; docker logs --tail 5 teddy-manager-update 2>&1 || true; exit 1; }
finish() { docker rm -fv tm-test-registry >/dev/null 2>&1 || true; docker image rm "$REF" "$REF-next" >/dev/null 2>&1 || true; }
trap finish EXIT
ask() { docker exec teddy-manager python -c "import sys, urllib.request as u; print(u.urlopen(u.Request('http://127.0.0.1:8000' + sys.argv[2], method=sys.argv[1]), timeout=20).read().decode())" "$@"; }
version() { ask GET /api/health 2>/dev/null | sed -n 's/.*"version": *"\([^"]*\)".*/\1/p'; }
# Built under another tag and only renamed in the registry: this machine must not know the new version before the update
build() {
  printf 'FROM %s\n%s\n' "$IMAGE" "$1" | docker build -q -t "$REF-next" - >/dev/null
  docker push -q "$REF-next" >/dev/null
  M=$(mktemp); T=$(curl -fsS -o "$M" -w '%{content_type}' -H "Accept: application/vnd.oci.image.index.v1+json" -H "Accept: application/vnd.oci.image.manifest.v1+json" \
    -H "Accept: application/vnd.docker.distribution.manifest.v2+json" "http://$REG/v2/test/teddy-manager/manifests/latest-next")
  curl -fsS -X PUT -H "Content-Type: $T" --data-binary "@$M" "http://$REG/v2/test/teddy-manager/manifests/latest"; rm "$M"
}
step() { ask GET /api/update 2>/dev/null | sed -n 's/.*"step": *"\([^"]*\)".*/\1/p'; }

docker run -d --name tm-test-registry -p 5055:5000 registry:2 >/dev/null
for _ in 1 2 3 4 5 6 7 8 9 10; do curl -fsS "http://$REG/v2/" >/dev/null 2>&1 && break; sleep 1; done
docker tag "$IMAGE" "$REF"; docker push -q "$REF" >/dev/null

mkdir -p "$WORK"; cd "$WORK"
TEDDY_MANAGER_IMAGE=$REF sh "$HERE/install.sh" -y -c "$TC" >install.log || { cat install.log; fail install; }
FIRST=$(version); [ -n "$FIRST" ] && ok "installed ($FIRST)" || fail "installed"
ask GET /api/update | grep -q '"possible": *true' && ok "update is possible" || fail "update is possible"

build 'RUN echo 99.0.0 > VERSION'
settings() { docker inspect -f '{{json .HostConfig.Binds}}{{json .HostConfig.Mounts}}{{json .HostConfig.PortBindings}}{{json .HostConfig.CapAdd}}{{json .HostConfig.CapDrop}}{{json .HostConfig.RestartPolicy}}{{len .NetworkSettings.Networks}}' "$1"; docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$1" | sort; }
BEFORE=$(settings teddy-manager)$(settings teddy-manager-logs)
ask POST /api/update >/dev/null
i=0; until [ "$(version)" = 99.0.0 ]; do i=$((i + 1)); [ $i -lt 60 ] || fail "update"; sleep 1; done
ok "updated from the app"
i=0; until [ "$(step)" = "done" ]; do i=$((i + 1)); [ $i -lt 60 ] || fail "both containers updated"; sleep 1; done
[ "$(docker inspect -f '{{.Image}}' teddy-manager)" = "$(docker inspect -f '{{.Image}}' teddy-manager-logs)" ] && ok "both containers updated" || fail "both containers updated"
[ "$BEFORE" = "$(settings teddy-manager)$(settings teddy-manager-logs)" ] && ok "same settings as before" || fail "same settings as before"
(cd teddy-manager && docker compose up -d 2>&1 | grep -qi recreat) && fail "compose sees no difference" || ok "compose sees no difference"

build 'CMD ["python", "-c", "raise SystemExit(3)"]'
sleep 1; ask POST /api/update >/dev/null
i=0; until [ "$(step)" = "error" ]; do i=$((i + 1)); [ $i -lt 90 ] || fail "broken version is noticed"; sleep 1; done
ok "broken version is noticed"
i=0; until [ "$(version)" = 99.0.0 ]; do i=$((i + 1)); [ $i -lt 30 ] || fail "previous version runs again"; sleep 1; done
ok "previous version runs again"
{ docker ps -a --format '{{.Names}}'; docker images --format '{{.Repository}}'; } | grep -E -- '-old$|teddy-manager-(update|previous)' && fail "nothing left over" || ok "nothing left over"

sh "$HERE/uninstall.sh" -n >dry.log && [ "$(version)" = 99.0.0 ] && ok "uninstall -n changes nothing" || { cat dry.log; fail "uninstall -n changes nothing"; }
sh "$HERE/uninstall.sh" -y -a >uninstall.log || { cat uninstall.log; fail uninstall; }
LEFT="$(docker ps -aq --filter name=teddy-manager)$(docker volume ls -q --filter label=com.docker.compose.project=teddy-manager)$(docker network ls -q --filter label=com.docker.compose.project=teddy-manager)"
[ -z "$LEFT" ] && ok "uninstalled completely" || { cat uninstall.log; echo "$LEFT"; fail "uninstalled completely"; }
docker exec "$TC" sh -c 'ls /teddycloud/data/library/_teddy-manager /teddycloud/data/www/plugins/teddy-manager 2>/dev/null' | grep . && fail "TeddyCloud is clean" || ok "TeddyCloud is clean"
echo; echo "all ok"
