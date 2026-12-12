import os
from pathlib import Path
from dotenv import load_dotenv

# Reads key=value pairs from .env into os.environ
load_dotenv()

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
RUNS_DIR = DATA_DIR / "runs"
DB_PATH = DATA_DIR / "pipeline.db"

# API credentials
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
CLOUDFLARE_ACCOUNT_ID = os.getenv("CLOUDFLARE_ACCOUNT_ID", "")
CLOUDFLARE_API_TOKEN = os.getenv("CLOUDFLARE_API_TOKEN", "")

# Behavior settings
STYLE_PRESET = os.getenv("STYLE_PRESET", "3d_explainer")
CLEANUP_POLICY = os.getenv("CLEANUP_POLICY", "keep_final")

# Safety ceilings just below official free-tier daily limits
MAX_CLOUDFLARE_NEURONS_PER_DAY = 9500
MAX_YOUTUBE_UPLOADS_PER_DAY = 95
