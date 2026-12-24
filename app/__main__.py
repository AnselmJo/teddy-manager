"""Start: python -m app – HTTP auf Port 8000 und HTTPS auf 8443, beide mit derselben App."""
import asyncio
import logging
import os
import signal

import uvicorn

from . import tls


def server(**kw):
    cfg = uvicorn.Config("app.main:app", host=os.environ.get("HOST", "0.0.0.0"), log_level=os.environ.get("LOG_LEVEL", "info"),
                         access_log=False, timeout_graceful_shutdown=8, **kw)
    s = uvicorn.Server(cfg)
    s.install_signal_handlers = lambda: None
    s.capture_signals = _no_signals
    return s


class _no_signals:
    """Beide Server beenden wir selbst, sonst nimmt sich jeder das Signal."""
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


async def main():
    servers = [server(port=int(os.environ.get("HTTP_PORT", "8000")), proxy_headers=True, forwarded_allow_ips="*")]
    try:
        secure = server(port=int(os.environ.get("HTTPS_PORT_INTERNAL", "8443")), lifespan="off", proxy_headers=False,
                        ssl_certfile="-", ssl_context_factory=tls.context)
        secure.config.load()
        servers.append(secure)
    except Exception as e:          # ohne HTTPS geht alles außer Installieren, offline und NFC
        logging.getLogger("tls").error("HTTPS nicht verfügbar: %s", e)

    def stop():
        for s in servers:
            s.should_exit = True
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop)
    tasks = [asyncio.create_task(servers[0].serve())]
    while not servers[0].started and not tasks[0].done():       # erst wenn die App bereit ist
        await asyncio.sleep(0.05)
    if len(servers) > 1 and not tasks[0].done():
        tasks.append(asyncio.create_task(_quiet(servers[1])))
    await tasks[0]
    stop()
    await asyncio.gather(*tasks[1:], return_exceptions=True)


async def _quiet(s):
    try:
        await s.serve()
    except (Exception, SystemExit) as e:        # z. B. Port belegt: HTTP läuft weiter
        logging.getLogger("tls").error("HTTPS nicht verfügbar: %s", e)


if __name__ == "__main__":
    asyncio.run(main())
