import json
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from core.security import verify_internal_key
from schemas.chat import ChatRequest, ChatResponse
from services.chat_service import generate_chat_reply, stream_chat_reply
from services.ollama_service import OllamaUnavailableError, ensure_ollama_available

router = APIRouter(prefix="/v1/chat", tags=["chat"])


@router.post(
    "",
    response_model=ChatResponse,
    dependencies=[Depends(verify_internal_key)],
)
async def chat_endpoint(payload: ChatRequest) -> ChatResponse:
    try:
        await ensure_ollama_available()
        return await generate_chat_reply(payload)
    except OllamaUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc


@router.post(
    "/stream",
    dependencies=[Depends(verify_internal_key)],
)
async def chat_stream_endpoint(payload: ChatRequest) -> StreamingResponse:
    try:
        await ensure_ollama_available()
    except OllamaUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    async def event_generator():
        try:
            async for event in stream_chat_reply(payload):
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
        except OllamaUnavailableError as exc:
            yield f"data: {json.dumps({'type': 'error', 'ai_offline': True, 'message': str(exc)}, ensure_ascii=False)}\n\n"
        except Exception as exc:
            yield f"data: {json.dumps({'type': 'error', 'ai_offline': False, 'message': str(exc) or 'Streaming failed'}, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
