import secrets
from typing import Any
import jwt
from fastapi import Header, HTTPException, Request, status
from core.config import INTERNAL_SERVICE_KEY, JWT_SECRET
from core.db import get_db_connection


async def verify_internal_key(
    x_internal_service_key: str | None = Header(default=None, alias="X-Internal-Service-Key"),
) -> None:
    if not x_internal_service_key or not secrets.compare_digest(
        x_internal_service_key, INTERNAL_SERVICE_KEY
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing internal service key",
        )


def get_current_user(request: Request) -> dict[str, Any]:
    token = request.cookies.get("token")
    if not token:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header.split(" ", 1)[1].strip()

    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Access token is required",
        )

    if not JWT_SECRET:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="JWT_SECRET is not configured on AI service",
        )

    try:
        decoded = jwt.decode(token, JWT_SECRET, algorithms=["HS256"])
        employee_id = int(decoded.get("employeeId"))
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
        ) from exc

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT employee_id, role, department, active
                FROM employees
                WHERE employee_id = %s
                """,
                (employee_id,),
            )
            employee = cur.fetchone()

    if not employee or not employee.get("active"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="This employee account is no longer active.",
        )

    return {
        "employeeId": int(employee["employee_id"]),
        "role": employee["role"],
        "department": employee.get("department"),
    }
