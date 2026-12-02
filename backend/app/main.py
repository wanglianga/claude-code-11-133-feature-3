"""多时区虚构日历应用 —— FastAPI 入口。

启动（本地开发）：
    cd backend && ../.venv/bin/uvicorn app.main:app --reload --port 8000
"""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from . import calendar_service as svc
from .config import settings
from .database import engine, init_db
from .routers import auth, calendars, calendar_view, events, meetings, operations, tz as tz_router
from . import tzengine

app = FastAPI(
    title="Fictional TZ Calendar API",
    description=(
        "跨地区多时区日历：虚构偏移表驱动的本地/UTC 换算、零解拒绝与两解选择、"
        "按显示区本地日切片、区间分栏布局、冲突提示、乐观修订与操作号幂等；"
        "会议邀请/出席响应采用分域修订（时间/参与/个人响应）与跨域资格核验。"
    ),
    version="1.1.0",
)


@app.exception_handler(svc.ApiError)
async def _api_error_handler(request: Request, exc: svc.ApiError) -> JSONResponse:
    # 统一错误信封为 {"detail": {"error": ..., "message": ..., ...}}，
    # 与路由内抛 HTTPException(detail=...) 的写路径保持一致。
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.to_http().detail})

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_origins),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(calendars.router)
app.include_router(tz_router.router)
app.include_router(events.router)
app.include_router(calendar_view.router)
app.include_router(meetings.router)
app.include_router(operations.router)


@app.on_event("startup")
def _startup() -> None:
    init_db()


@app.get("/api/health", tags=["meta"])
def health():
    db_ok = True
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        db_ok = False
        db_error = str(exc)
    else:
        db_error = None
    table = tzengine.load_table()
    return {
        "status": "ok" if db_ok else "degraded",
        "database": "ok" if db_ok else f"error: {db_error}",
        "tz_table_schema": table["schema"],
        "tz_zones": [z["id"] for z in table["zones"]],
        "epoch_utc": table["epoch_utc"],
    }


@app.get("/", tags=["meta"])
def root():
    return {
        "app": "fictional-tz-calendar",
        "docs": "/docs",
        "health": "/api/health",
        "note": "时区仅依据 tz/offset_table.json 虚构偏移表，不使用浏览器时区。",
    }
