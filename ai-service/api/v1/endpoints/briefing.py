from fastapi import APIRouter, Depends, HTTPException, Query, status
from core.security import get_current_user, verify_internal_key
from schemas.briefing import BriefingGenerateRequest, BriefingGenerateResponse
from services.ollama_service import OllamaUnavailableError
from services.ticket_briefing_service import (
    generate_briefing_from_ollama,
    get_briefing_for_user,
)

router = APIRouter(prefix="/v1/briefing", tags=["briefing"])


@router.get("")
async def get_my_briefing(
    scope: str = Query("default", pattern="^(default|my)$"),
    user: dict = Depends(get_current_user),
):
    return await get_briefing_for_user(
        employee_id=user["employeeId"],
        role=user["role"],
        department=user.get("department"),
        scope=scope,
    )


@router.post(
    "/generate",
    response_model=BriefingGenerateResponse,
    dependencies=[Depends(verify_internal_key)],
)
async def generate_briefing(payload: BriefingGenerateRequest) -> BriefingGenerateResponse:
    try:
        insights = await generate_briefing_from_ollama(payload)
    except OllamaUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    return BriefingGenerateResponse(role=payload.role, insights=insights)
