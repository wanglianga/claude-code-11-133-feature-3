"""会议邀请与出席响应路由。

所有写操作携带 operation_id（请求号）幂等；响应未知时可按号查询：
``GET /api/operations/{operation_id}``。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from .. import meeting_service as ms
from ..database import get_db
from ..deps import get_current_user
from ..models import User
from ..operations import finish_operation, prepare_operation
from ..schemas import (
    MeetingCancel,
    MeetingCreate,
    MeetingProjectionAction,
    MeetingRecreate,
    MeetingRespond,
    MeetingUpdate,
)
from ..security import new_operation_id

router = APIRouter(prefix="/api/meetings", tags=["meetings"])


def _op_id(body_op: str | None, request: Request) -> str:
    return body_op or request.headers.get("x-operation-id") or new_operation_id()


def _begin(db: Session, user: User, op_id: str, kind: str, payload: dict):
    try:
        return prepare_operation(db, op_id, user.id, kind, payload)
    except ValueError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "OPERATION_ID_REUSED_WITH_DIFFERENT_PAYLOAD",
                "message": "同一 operation_id 携带了不同请求体，拒绝执行以避免歧义",
                "operation_id": op_id,
            },
        ) from exc
    except KeyError as exc:
        raise HTTPException(
            status_code=404, detail={"error": "OPERATION_NOT_FOUND", "message": "操作号不存在"}
        ) from exc


def _finish_error(db: Session, rec, exc: ms.svc.ApiError) -> None:
    detail = exc.to_http().detail
    finish_operation(db, rec, exc.status_code, {"detail": detail})


# ---------------------------------------------------------------------------
# 读取
# ---------------------------------------------------------------------------

@router.get("")
def list_my_meetings(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """主办视图（我组织的）+ 受邀视图（我受邀的，含自己响应/占位）+ 应用内待办。"""
    return ms.my_meetings(db, user)


@router.get("/{uid}")
def meeting_detail(uid: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """服务端投影：主办人得到出席表；受邀者只得到会议内容 + 自己的响应（+ 名单，主办允许时）。"""
    return ms.detail(db, user, uid)


@router.get("/{uid}/attendance")
def meeting_attendance(uid: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """主办人当前出席表（含每位受邀者当前响应与所绑定时版本）。"""
    return ms.attendance(db, user, uid)


# ---------------------------------------------------------------------------
# 主办人写操作
# ---------------------------------------------------------------------------

@router.post("", status_code=201)
def create_meeting(
    body: MeetingCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    op_id = _op_id(body.operation_id, request)
    payload = {"path": "POST /api/meetings", "body": body.model_dump(mode="json")}
    cached, rec = _begin(db, user, op_id, "meeting.create", payload)
    if cached is not None:
        return cached
    try:
        meeting, view = ms.create_meeting(db, user, body)
    except ms.svc.ApiError as exc:
        _finish_error(db, rec, exc)
        raise exc.to_http() from exc
    result = {**view, "operation_id": op_id}
    finish_operation(db, rec, 201, result)
    return result


@router.patch("/{uid}")
def update_meeting(
    uid: str,
    body: MeetingUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    op_id = _op_id(body.operation_id, request)
    payload = {"path": f"PATCH /api/meetings/{uid}", "body": body.model_dump(mode="json")}
    cached, rec = _begin(db, user, op_id, "meeting.update", payload)
    if cached is not None:
        return cached
    try:
        meeting, view = ms.update_meeting(db, user, uid, body)
    except ms.svc.ApiError as exc:
        _finish_error(db, rec, exc)
        raise exc.to_http() from exc
    result = {**view, "operation_id": op_id}
    finish_operation(db, rec, 200, result)
    return result


@router.post("/{uid}/cancel")
def cancel_meeting(
    uid: str,
    body: MeetingCancel,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    op_id = _op_id(body.operation_id, request)
    payload = {"path": f"POST /api/meetings/{uid}/cancel", "body": body.model_dump(mode="json")}
    cached, rec = _begin(db, user, op_id, "meeting.cancel", payload)
    if cached is not None:
        return cached
    try:
        meeting, view = ms.cancel_meeting(
            db, user, uid, body.expected_time_revision_no, body.expected_participation_version
        )
    except ms.svc.ApiError as exc:
        _finish_error(db, rec, exc)
        raise exc.to_http() from exc
    result = {**view, "operation_id": op_id}
    finish_operation(db, rec, 200, result)
    return result


@router.post("/{uid}/recreate", status_code=201)
def recreate_meeting(
    uid: str,
    body: MeetingRecreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """取消后恢复：必须新建邀请；原邀请保持只读，旧答复不会复活。"""
    op_id = _op_id(body.operation_id, request)
    payload = {"path": f"POST /api/meetings/{uid}/recreate", "body": body.model_dump(mode="json")}
    cached, rec = _begin(db, user, op_id, "meeting.recreate", payload)
    if cached is not None:
        return cached
    try:
        meeting, view = ms.recreate_meeting(db, user, uid)
    except ms.svc.ApiError as exc:
        _finish_error(db, rec, exc)
        raise exc.to_http() from exc
    result = {**view, "operation_id": op_id}
    finish_operation(db, rec, 201, result)
    return result


# ---------------------------------------------------------------------------
# 受邀者写操作
# ---------------------------------------------------------------------------

@router.post("/{uid}/responses")
def respond(
    uid: str,
    body: MeetingRespond,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    op_id = _op_id(body.operation_id, request)
    payload = {"path": f"POST /api/meetings/{uid}/responses", "body": body.model_dump(mode="json")}
    cached, rec = _begin(db, user, op_id, "meeting.respond", payload)
    if cached is not None:
        return cached
    try:
        meeting, seat, view = ms.respond(
            db, user, uid, body.decision, body.seen_time_revision_no,
            body.expected_response_version, body.note,
        )
    except ms.svc.ApiError as exc:
        _finish_error(db, rec, exc)
        raise exc.to_http() from exc
    result = {**view, "operation_id": op_id}
    finish_operation(db, rec, 200, result)
    return result


@router.post("/{uid}/projection")
def projection_action(
    uid: str,
    body: MeetingProjectionAction,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    op_id = _op_id(body.operation_id, request)
    payload = {"path": f"POST /api/meetings/{uid}/projection", "body": body.model_dump(mode="json")}
    cached, rec = _begin(db, user, op_id, "meeting.projection", payload)
    if cached is not None:
        return cached
    try:
        meeting, view = ms.modify_projection(db, user, uid, body.action)
    except ms.svc.ApiError as exc:
        _finish_error(db, rec, exc)
        raise exc.to_http() from exc
    result = {**view, "operation_id": op_id}
    finish_operation(db, rec, 200, result)
    return result


@router.post("/{uid}/notices/read")
def read_notices(uid: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return {"ok": True, "marked": ms.mark_notices_read(db, user, uid)}
