from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from api.v1.endpoints.briefing import router as briefing_router
from core.config import FRONTEND_URL
from core.db import check_db_health
from services.ollama_service import check_ollama_health

app = FastAPI(
    title="TMS AI Service",
    version="1.0.0",
    docs_url=None,
    redoc_url=None,
)

allowed_origins = list({
    FRONTEND_URL.rstrip("/"),
    "http://localhost:3000",
    "http://127.0.0.1:3000",
})

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)

app.include_router(briefing_router)


@app.get("/health")
async def health():
    db_ok = check_db_health()
    ollama_status = await check_ollama_health()
    return {
        "status": "ok" if (db_ok and ollama_status.get("model_ready")) else "degraded",
        "database_connected": db_ok,
        **ollama_status,
    }
