"""``python -m app`` runs the server (equivalent to ``uvicorn app.main:app``)."""

from __future__ import annotations

import uvicorn

from .config import cached_settings


def main() -> None:
    settings = cached_settings()
    uvicorn.run("app.main:app", host="0.0.0.0", port=settings.port, log_level=settings.log_level.lower())


if __name__ == "__main__":
    main()
