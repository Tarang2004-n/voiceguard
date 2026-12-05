"""ASGI entrypoint: `uvicorn voiceguard.api.main:app`."""

from voiceguard.api.app import create_app

app = create_app()
