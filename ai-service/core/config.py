import os
from pathlib import Path
from dotenv import load_dotenv

AI_SERVICE_DIR = Path(__file__).resolve().parent.parent
BACKEND_ENV = AI_SERVICE_DIR.parent / "backend" / ".env"

# Load ai-service/.env first, then fill missing DB/JWT vars from backend/.env
load_dotenv(AI_SERVICE_DIR / ".env", override=False)
if BACKEND_ENV.exists():
    load_dotenv(BACKEND_ENV, override=False)

OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "gemma4:e2b")
OLLAMA_TIMEOUT_SECONDS = float(os.getenv("OLLAMA_TIMEOUT_SECONDS", "120.0"))
INTERNAL_SERVICE_KEY = os.getenv("INTERNAL_SERVICE_KEY", "tms-internal-ai-dev-key-change-me")

FRONTEND_URL = os.getenv("FRONTEND_URL", "http://localhost:3000")
JWT_SECRET = os.getenv("JWT_SECRET", "")

DB_HOST = os.getenv("DB_HOST", "localhost")
DB_PORT = int(os.getenv("DB_PORT", "5432"))
DB_NAME = os.getenv("DB_NAME", "ticket-management")
DB_USER = os.getenv("DB_USER", "postgres")
DB_PASSWORD = os.getenv("DB_PASSWORD", "")
