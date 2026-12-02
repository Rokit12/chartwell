"""uvicorn chartwell.server:app --port 8006"""
from mekokit.web.server import make_app

from .app import build

core = build()
app = make_app(core)
