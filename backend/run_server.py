"""Canonical HTTP startup; logging is configured before loading the ASGI app."""

import uvicorn

from core.logging_config import configure_logging


def main() -> None:
    configure_logging()
    # Keep the existing host/port and one-worker deployment. Uvicorn must not
    # replace the application/server logging policy with its default config.
    uvicorn.run('main:app', host='0.0.0.0', port=8000, log_config=None)


if __name__ == '__main__':
    main()
