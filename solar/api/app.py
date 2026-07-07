"""FastAPI application factory + lifespan (REQUIREMENTS §2, §13).

``create_app`` wires the runtime objects onto ``app.state`` and registers the routes. The
**lifespan** starts the background sampler when the app boots and stops it cleanly on shutdown
(§2) — so the expensive sampling loop is tied to the app's life, not to any request.

🔑 **lifespan** — FastAPI's startup/shutdown hook: code before ``yield`` runs at boot, code
   after runs at shutdown. (See textbook: "Pydantic & FastAPI".)
"""

import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI

from solar import __version__
from solar.api.routes import demo_router, router
from solar.clock import Clock, SystemClock
from solar.config import Config
from solar.factory import build_components
from solar.domain.models import Mode

logger = logging.getLogger(__name__)


def create_app(config: Config, clock: Clock | None = None) -> FastAPI:
    """Build the FastAPI app for the given config. A clock can be injected for tests (§16)."""
    clock = clock or SystemClock()
    components = build_components(config, clock)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        components.sampler.start()
        try:
            yield
        finally:
            components.sampler.stop()

    app = FastAPI(title="Solar Orientation Assistant", version=__version__, lifespan=lifespan)
    app.state.config = config
    app.state.clock = clock
    app.state.sampler = components.sampler
    app.state.demo = components.demo

    app.include_router(router)
    if config.mode is Mode.DEMO:  # the scenario endpoint exists only in demo mode (§8)
        app.include_router(demo_router)
    return app
