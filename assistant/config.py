"""Paths and settings. Everything runs locally, so model hub access is switched off."""
import os
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TQDM_DISABLE", "1")  # no progress bars

ROOT = Path(__file__).resolve().parent.parent
GUIDES_JSON = ROOT / "data" / "guides.json"
SERVERS_DIR = ROOT / "data" / "servers"
TICKETS_DB = ROOT / "data" / "tickets.db"
CHAT_PAGE = ROOT / "assistant" / "page.html"
EMBED_MODEL = ROOT / "models" / "bge-small-en-v1.5"
CHAT_MODEL = ROOT / "models" / "qwen2.5-1.5b-instruct"

# Made up for this demo. A real tool would read the current versions from HPE.
MINIMUM_ILO_VERSION = "1.60"
