"""Run one LagWatch worker with its background monitor."""

import os

import uvicorn

from .api import app, settings


def main() -> None:
    os.umask(0o077)
    uvicorn.run(
        app, host=settings.host, port=settings.port, workers=1,
        proxy_headers=False, access_log=False,
    )


if __name__ == "__main__":
    main()
