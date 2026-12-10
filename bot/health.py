from __future__ import annotations

import logging

from aiohttp import web

logger = logging.getLogger("qarz.health")


async def _health_handler(_request: web.Request) -> web.Response:
    return web.json_response({"status": "ok", "service": "qarz-daftari-bot"})


async def start_health_server(port: int) -> web.AppRunner:
    """Render va UptimeRobot uchun yengil HTTP healthcheck serverini ishga tushiradi."""
    app = web.Application()
    # add_get sukut bo'yicha HEAD so'rovlarini ham qo'llab-quvvatlaydi (UptimeRobot uchun qulay).
    app.router.add_get("/", _health_handler)
    app.router.add_get("/health", _health_handler)

    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, host="0.0.0.0", port=port)
    await site.start()
    logger.info("Healthcheck HTTP server 0.0.0.0:%s portida ishga tushdi.", port)
    return runner


async def stop_health_server(runner: web.AppRunner | None) -> None:
    if runner is not None:
        await runner.cleanup()
