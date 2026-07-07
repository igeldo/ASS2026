"""Service entry point: ``python -m solar`` (REQUIREMENTS §2, §11, §15).

Loads and validates config (failing fast on bad config, §11), configures logging, builds the
app, and runs it under uvicorn. Choose the config with ``--config PATH`` or the ``SOLAR_CONFIG``
environment variable; otherwise it defaults to ``config.toml`` (§15).

Demo mode example:  ``python -m solar --config config.demo.toml``
"""

import argparse
import logging
from pathlib import Path

import uvicorn

from solar.api.app import create_app
from solar.config import load_config
from solar.errors import ConfigError

logger = logging.getLogger("solar")

# Console-only logging (stdlib logging, never print — NFR6). On the Pi the service runs under
# systemd, whose journal captures and rotates stdout for us (§14), so no log files here.
_LOG_FORMAT = "%(asctime)s %(levelname)-8s %(name)s: %(message)s"


def main() -> None:
    logging.basicConfig(level=logging.INFO, format=_LOG_FORMAT)
    parser = argparse.ArgumentParser(prog="solar", description="Solar Orientation Assistant")
    parser.add_argument("--config", type=Path, default=None,
                        help="path to the config file (overrides SOLAR_CONFIG / config.toml)")
    args = parser.parse_args()

    try:
        config = load_config(args.config)
    except ConfigError as exc:
        logger.error("configuration error: %s", exc)
        raise SystemExit(1) from exc

    app = create_app(config)
    logger.info("starting API on http://%s:%d (mode=%s)",
                config.api.host, config.api.port, config.mode.value)
    uvicorn.run(app, host=config.api.host, port=config.api.port)


if __name__ == "__main__":
    main()
