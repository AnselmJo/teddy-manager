# Other ways to install

`install.sh` is still the best choice if TeddyCloud runs in Docker on the same machine: both share TeddyCloud's folders, and updates can
be installed from the app. Everything here needs only TeddyCloud's **address**: Teddy Manager keeps the songs itself, builds the tonies
itself and uploads the finished files through TeddyCloud's own interface. It can run on a different machine, too.

TeddyCloud is found if it is in the same Docker network, or on the same machine with its web interface on port 80 or 8443. Otherwise the
start page asks for its address: the one you open TeddyCloud with in the browser.

| Where | How |
|---|---|
| **Any Docker** | `docker run -d --name teddy-manager -p 8090:8000 -p 8490:8443 -v teddy-manager:/data --restart unless-stopped ghcr.io/anselmjo/teddy-manager` |
| **Portainer** | *Stacks → Add stack → Repository*, URL `https://github.com/AnselmJo/teddy-manager`, compose path `deploy/docker-compose.yml`. Or paste [the file](docker-compose.yml) into the web editor. |
| **Dockge, Synology, TrueNAS** | paste [docker-compose.yml](docker-compose.yml) |
| **CasaOS, ZimaOS** | *App Store → Custom Install → Import*, paste [this file](casaos/docker-compose.yml) |
| **Unraid** | copy [teddy-manager.xml](unraid/teddy-manager.xml) to `/boot/config/plugins/dockerMan/templates-user/`, then *Docker → Add container* and pick the template |
| **Home Assistant** | *Settings → Apps (Add-ons) → Store → ⋮ → Repositories*, add `https://github.com/AnselmJo/teddy-manager` |

Then open `http://<server>:8090/`.

**Tested:** the Docker command and the compose file, in CI with every supported TeddyCloud. The files for CasaOS, Unraid and Home Assistant
follow the official formats and are checked against them, but have not been tried on a real system yet. Please
[tell me](https://github.com/AnselmJo/teddy-manager/issues) if something is off.

**What is different without shared folders:** songs and finished tonies are both stored, so they need about twice the space. Music that
is already in TeddyCloud's library can't be picked from there. Whether a box already has the newest version is not shown.

**Remove:** `docker exec teddy-manager python -m app.uninstall --files` gives every figure back what it had before and deletes what was
uploaded. Then remove the container and its data.
