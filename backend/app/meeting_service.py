"""会议邀请与出席响应的领域服务（分域修订协议）。

设计要点（与 README「会议邀请协议」一节对应）
--------------------------------------------
* **分域修订**：
  - 时间域 ``time_revision``：标题/描述/起止的每次内容变更生成新的不可变
    时间版本；查看者/答复者总能看到自己绑定的是第几版。
  - 参与域 ``participation_revision``：名单增减、取消、恢复生成新的共享
    参与版本。
  - 个人域 ``response_version``：每位受邀者自己的答复序号，独立递增，
    不同同事并发答复不会互相覆盖。
* **接受的跨域资格核验**：答复时在同一短事务内核对
  ①邀请未取消 ②seat 仍 active ③所见时间版仍是当前时间版（或仅标题变化、
  时间窗不变） ④个人响应版本 CAS。四项任一不满足就退回（不替人自动接受）。
* **改期后**：历史答复原样保留；当前答复降级为 needs_reanswer；个人占位由
  确定改为待确认（新时间只显示待确认）。改标题只产生新时间版本，
  ``time_window_key`` 不变，故既有时间答复不被判为过期。
* **移出/重新加入**：移出即追加 revoked 撤销当前响应资格；重新加入创建
  新的 seat（seat_epoch+1），旧接受不会复活。
* **取消**：状态改 canceled，追加 canceled 当前答复，全部拒绝新响应；
  恢复必须新建邀请（``restored_from_uid``），旧邀请只读。
* **名单可见性**：主办人用 ``show_attendee_list`` 明确设置；隐藏时对受邀者
  既不返回他人姓名也不返回任何计数，错误消息同样不泄露身份。
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import calendar_service as svc
from . import tzengine as tz
from .models import (
    Calendar,
    Meeting,
    MeetingNotice,
    MeetingParticipationRevision,
    MeetingProjection,
    MeetingResponseRevision,
    MeetingSeat,
    MeetingTimeRevision,
    User,
)
from .schemas import MeetingCreate, MeetingUpdate, LocalTimeInput

ACTIVE_SEAT = "active"
REMOVED_SEAT = "removed"
OPEN_MEETING = "open"
CANCELED_MEETING = "canceled"


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------

def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def time_window_key(start_utc_min: int, end_utc_min: int) -> str:
    """只看时间起止的稳定键；改标题不改变它。"""
    return f"{start_utc_min}:{end_utc_min}"


def _meeting_uid_error(uid: str) -> svc.ApiError:
    # 非参与者与不存在的会议给出同一种 404，不泄露邀请存在性/成员身份
    return svc.ApiError(404, "MEETING_NOT_FOUND", f"会议 {uid} 不存在或你无权查看")


def _zone(zone_id: str) -> tz.Zone:
    table = tz.load_table()
    try:
        return tz.get_zone(table, zone_id)
    except tz.UnknownZone as exc:
        raise svc.ApiError(400, "UNKNOWN_ZONE", str(exc)) from exc


def _resolve_time(zone_id: str, start: LocalTimeInput, end: LocalTimeInput) -> tuple[int, int]:
    table = tz.load_table()
    sc = svc.resolve_local_input(table, zone_id, start)
    ec = svc.resolve_local_input(table, zone_id, end)
    if ec.utc_min <= sc.utc_min:
        raise svc.ApiError(
            422,
            "END_NOT_AFTER_START",
            "会议终点的实际 UTC 时刻必须严格晚于起点（区间左闭右开）",
            extra={"start_utc_min": sc.utc_min, "end_utc_min": ec.utc_min},
        )
    return sc.utc_min, ec.utc_min


def _time_labels(zone_id: str, start_utc: int, end_utc: int) -> dict[str, Any]:
    try:
        zone = _zone(zone_id)
        s = tz.utc_to_local(zone, start_utc)
        e = tz.utc_to_local(zone, end_utc)
        return {
            "zone_id": zone_id,
            "start_utc_min": start_utc,
            "end_utc_min": end_utc,
            "start_local_label": s["local_label"],
            "end_local_label": e["local_label"],
            "start_utc_label": s["utc_label"],
            "end_utc_label": e["utc_label"],
        }
    except tz.TzError:
        return {
            "zone_id": zone_id,
            "start_utc_min": start_utc,
            "end_utc_min": end_utc,
            "start_local_label": None,
            "end_local_label": None,
            "start_utc_label": tz.format_utc_min(start_utc),
            "end_utc_label": tz.format_utc_min(end_utc),
        }


# ---------------------------------------------------------------------------
# 查询辅助
# ---------------------------------------------------------------------------

def get_meeting(db: Session, uid: str, for_update: bool = False) -> Meeting:
    stmt = select(Meeting).where(Meeting.uid == uid)
    if for_update:
        stmt = stmt.with_for_update()
    meeting = db.scalar(stmt)
    if meeting is None:
        raise _meeting_uid_error(uid)
    return meeting


def current_time_revision(db: Session, meeting: Meeting) -> MeetingTimeRevision:
    rev = db.scalar(
        select(MeetingTimeRevision)
        .where(MeetingTimeRevision.meeting_id == meeting.id)
        .order_by(MeetingTimeRevision.revision_no.desc())
        .limit(1)
    )
    if rev is None:  # pragma: no cover - 建会时必写
        raise svc.ApiError(500, "MEETING_TIME_REVISION_MISSING", "会议缺少时间版本")
    return rev


def time_revision_by_no(db: Session, meeting: Meeting, no: int) -> MeetingTimeRevision | None:
    return db.scalar(
        select(MeetingTimeRevision).where(
            MeetingTimeRevision.meeting_id == meeting.id,
            MeetingTimeRevision.revision_no == no,
        )
    )


def find_active_seat(db: Session, meeting: Meeting, user_id: int) -> MeetingSeat | None:
    return db.scalar(
        select(MeetingSeat)
        .where(
            MeetingSeat.meeting_id == meeting.id,
            MeetingSeat.user_id == user_id,
            MeetingSeat.status == ACTIVE_SEAT,
        )
        .order_by(MeetingSeat.seat_epoch.desc())
        .limit(1)
    )


def find_any_seat(db: Session, meeting: Meeting, user_id: int) -> MeetingSeat | None:
    """最近一次受邀身份（含已移出），用于向被移出者解释状态而不泄露他人。"""
    return db.scalar(
        select(MeetingSeat)
        .where(MeetingSeat.meeting_id == meeting.id, MeetingSeat.user_id == user_id)
        .order_by(MeetingSeat.seat_epoch.desc())
        .limit(1)
    )


def current_response(db: Session, seat: MeetingSeat) -> MeetingResponseRevision | None:
    return db.scalar(
        select(MeetingResponseRevision)
        .where(MeetingResponseRevision.seat_id == seat.id)
        .order_by(MeetingResponseRevision.response_version.desc())
        .limit(1)
    )


def response_version(db: Session, seat: MeetingSeat) -> int:
    cur = current_response(db, seat)
    return cur.response_version if cur else 0


def current_status(db: Session, seat: MeetingSeat) -> str:
    cur = current_response(db, seat)
    return cur.status if cur else "pending"


def projection_of(db: Session, meeting: Meeting, user_id: int) -> MeetingProjection | None:
    return db.scalar(
        select(MeetingProjection).where(
            MeetingProjection.meeting_id == meeting.id,
            MeetingProjection.user_id == user_id,
        )
    )


def _active_notice_kind(kind: str) -> bool:
    return kind in {"invited", "time_changed", "canceled", "removed", "restored"}


def _trim_username(name: str) -> str:
    return name.strip().lstrip("@")


def _existing_user(db: Session, username: str) -> User | None:
    return db.scalar(select(User).where(User.username == username))


# ---------------------------------------------------------------------------
# 序列化
# ---------------------------------------------------------------------------

def time_revision_dict(rev: MeetingTimeRevision) -> dict[str, Any]:
    d = _time_labels(rev.zone_id, rev.start_utc_min, rev.end_utc_min)
    d.update(
        {
            "revision_no": rev.revision_no,
            "title": rev.title,
            "description": rev.description or "",
            "time_window_key": rev.time_window_key,
            "created_at": rev.created_at.isoformat() if rev.created_at else None,
        }
    )
    return d


def response_dict(rev: MeetingResponseRevision | None) -> dict[str, Any]:
    if rev is None:
        return {
            "status": "pending",
            "response_version": 0,
            "time_revision_no": None,
            "time_window_key": None,
            "note": "",
            "source": "initial",
            "responded_at": None,
        }
    return {
        "status": rev.status,
        "response_version": rev.response_version,
        "time_revision_id": rev.time_revision_id,
        "time_revision_no": rev.time_revision_no,
        "time_window_key": rev.time_window_key,
        "note": rev.note or "",
        "source": rev.source,
        "responded_at": rev.created_at.isoformat() if rev.created_at else None,
    }


def seat_dict(db: Session, seat: MeetingSeat) -> dict[str, Any]:
    user = db.get(User, seat.user_id)
    cur = current_response(db, seat)
    return {
        "seat_id": seat.id,
        "seat_epoch": seat.seat_epoch,
        "status": seat.status,
        "user": svc.user_dict(user) if user else {"id": seat.user_id, "username": "?", "display_name": "?"},
        "response": response_dict(cur),
        "invited_participation_version": seat.invited_participation_version,
    }


def meeting_content(meeting: Meeting, rev: MeetingTimeRevision) -> dict[str, Any]:
    d = time_revision_dict(rev)
    d.update(
        {
            "meeting_uid": meeting.uid,
            "status": meeting.status,
            "show_attendee_list": meeting.show_attendee_list,
            "time_revision_no": meeting.time_revision_no,
            "participation_version": meeting.participation_version,
            "restored_from_uid": meeting.restored_from_uid,
            "created_at": meeting.created_at.isoformat() if meeting.created_at else None,
            "updated_at": meeting.updated_at.isoformat() if meeting.updated_at else None,
        }
    )
    # 用当前时间版本的内容覆盖（避免 title/description 取到历史值）
    d["title"] = rev.title
    d["description"] = rev.description or ""
    return d


def projection_dict(p: MeetingProjection | None) -> dict[str, Any] | None:
    if p is None:
        return None
    return {
        "state": p.state,
        "time_revision_id": p.time_revision_id,
        "time_window_key": p.time_window_key,
        "start_utc_min": p.start_utc_min,
        "end_utc_min": p.end_utc_min,
        "updated_at": p.updated_at.isoformat() if p.updated_at else None,
    }


def _notice_dict(n: MeetingNotice) -> dict[str, Any]:
    return {
        "id": n.id,
        "kind": n.kind,
        "meeting_id": n.meeting_id,
        "text": n.text,
        "read": n.read_at is not None,
        "created_at": n.created_at.isoformat() if n.created_at else None,
    }


# ---------------------------------------------------------------------------
# 通知与占位维护
# ---------------------------------------------------------------------------

def notify(db: Session, user_id: int, meeting: Meeting, kind: str, text: str, seat_id: int | None = None) -> None:
    db.add(MeetingNotice(user_id=user_id, meeting_id=meeting.id, seat_id=seat_id, kind=kind, text=text))


def _append_system_response(
    db: Session,
    meeting: Meeting,
    seat: MeetingSeat,
    status: str,
    rev: MeetingTimeRevision,
    note: str = "",
) -> MeetingResponseRevision:
    cur = current_response(db, seat)
    version = (cur.response_version if cur else 0) + 1
    row = MeetingResponseRevision(
        meeting_id=meeting.id,
        seat_id=seat.id,
        responder_id=seat.user_id,
        response_version=version,
        time_revision_id=rev.id,
        time_revision_no=rev.revision_no,
        time_window_key=rev.time_window_key,
        participation_revision_id=meeting.participation_revision_id,
        status=status,
        note=note,
        projection_active=False,
        source="system",
    )
    db.add(row)
    return row


def _set_projection_state(
    db: Session, meeting: Meeting, user_id: int, state: str, rev: MeetingTimeRevision | None
) -> None:
    p = projection_of(db, meeting, user_id)
    if p is None:
        return
    p.state = state
    if rev is not None:
        p.time_revision_id = rev.id
        p.time_window_key = rev.time_window_key
        p.start_utc_min = rev.start_utc_min
        p.end_utc_min = rev.end_utc_min


def _append_participation(db: Session, meeting: Meeting, change: str) -> MeetingParticipationRevision:
    row = MeetingParticipationRevision(
        meeting_id=meeting.id,
        revision_no=meeting.participation_version,
        change=change,
    )
    db.add(row)
    db.flush()
    meeting.participation_revision_id = row.id
    return row


def _append_time_revision(
    db: Session, meeting: Meeting, title: str, description: str, zone_id: str,
    start_utc: int, end_utc: int,
) -> MeetingTimeRevision:
    row = MeetingTimeRevision(
        meeting_id=meeting.id,
        revision_no=meeting.time_revision_no + 1,
        title=title,
        description=description or "",
        zone_id=zone_id,
        start_utc_min=start_utc,
        end_utc_min=end_utc,
        time_window_key=time_window_key(start_utc, end_utc),
    )
    db.add(row)
    db.flush()
    meeting.time_revision_id = row.id
    meeting.time_revision_no = row.revision_no
    meeting.title = title
    meeting.description = description or ""
    meeting.zone_id = zone_id
    meeting.start_utc_min = start_utc
    meeting.end_utc_min = end_utc
    return row


# ---------------------------------------------------------------------------
# 主办人：建会 / 修改 / 取消 / 恢复
# ---------------------------------------------------------------------------

def validate_invitees(db: Session, usernames: list[str], host: User) -> list[User]:
    seen: set[str] = set()
    users: list[User] = []
    for raw in usernames:
        name = _trim_username(raw)
        if not name or name in seen:
            continue
        if name == host.username:
            raise svc.ApiError(422, "CANNOT_INVITE_SELF", "受邀名单不能包含主办人自己")
        u = _existing_user(db, name)
        if u is None:
            raise svc.ApiError(
                422, "UNKNOWN_INVITEE", f"受邀账号 {name} 不存在（虚构账号见 README 测试账号）",
                extra={"username": name},
            )
        seen.add(name)
        users.append(u)
    return users


def create_meeting(db: Session, host: User, payload: MeetingCreate) -> tuple[Meeting, dict[str, Any]]:
    if payload.calendar_id is not None:
        svc.get_owned_calendar(db, host, payload.calendar_id)
    _zone(payload.zone_id)
    start_utc, end_utc = _resolve_time(payload.zone_id, payload.start, payload.end)
    invitees = validate_invitees(db, payload.invitee_usernames, host)

    meeting = Meeting(
        owner_id=host.id,
        calendar_id=payload.calendar_id,
        title=payload.title.strip(),
        description=payload.description or "",
        zone_id=payload.zone_id,
        start_utc_min=start_utc,
        end_utc_min=end_utc,
        status=OPEN_MEETING,
        show_attendee_list=payload.show_attendee_list,
        time_revision_no=1,
        participation_version=1,
    )
    db.add(meeting)
    db.flush()
    rev = MeetingTimeRevision(
        meeting_id=meeting.id,
        revision_no=1,
        title=meeting.title,
        description=meeting.description,
        zone_id=meeting.zone_id,
        start_utc_min=start_utc,
        end_utc_min=end_utc,
        time_window_key=time_window_key(start_utc, end_utc),
    )
    db.add(rev)
    db.flush()
    meeting.time_revision_id = rev.id
    _append_participation(db, meeting, "created")
    for u in invitees:
        seat = MeetingSeat(
            meeting_id=meeting.id,
            user_id=u.id,
            seat_epoch=1,
            status=ACTIVE_SEAT,
            invited_participation_version=meeting.participation_version,
        )
        db.add(seat)
        db.flush()
        notify(
            db, u.id, meeting, "invited",
            f"你被邀请参加「{meeting.title}」（{_time_labels(payload.zone_id, start_utc, end_utc)['start_local_label']} 起，"
            f"时间版本 r1）。请在应用内答复：待定 / 接受 / 拒绝。",
            seat.id,
        )
    db.commit()
    db.refresh(meeting)
    return meeting, build_host_payload(db, meeting)


def _host_conflict_check(meeting: Meeting, payload: MeetingUpdate) -> None:
    if (
        payload.expected_time_revision_no is not None
        and payload.expected_time_revision_no != meeting.time_revision_no
    ):
        raise svc.ApiError(
            409,
            "TIME_REVISION_CONFLICT",
            f"预期时间版本 r{payload.expected_time_revision_no} 与当前 r{meeting.time_revision_no} 不一致，"
            "旧标签保存被拒绝且未覆盖，请刷新后基于最新版本编辑",
            extra={
                "current_time_revision_no": meeting.time_revision_no,
                "current_participation_version": meeting.participation_version,
            },
        )
    if (
        payload.expected_participation_version is not None
        and payload.expected_participation_version != meeting.participation_version
    ):
        raise svc.ApiError(
            409,
            "PARTICIPATION_CONFLICT",
            f"预期参与版本 v{payload.expected_participation_version} 与当前 v{meeting.participation_version} 不一致，"
            "名单已被其他操作修改，请刷新后重试",
            extra={"current_participation_version": meeting.participation_version},
        )


def update_meeting(db: Session, host: User, uid: str, payload: MeetingUpdate) -> tuple[Meeting, dict[str, Any]]:
    meeting = get_meeting(db, uid)
    if meeting.owner_id != host.id:
        raise _meeting_uid_error(uid)
    if meeting.status == CANCELED_MEETING:
        raise svc.ApiError(
            409, "MEETING_CANCELED_READ_ONLY",
            "该邀请已取消，只读；恢复会议须新建邀请（POST /api/meetings/{uid}/recreate）",
        )
    _host_conflict_check(meeting, payload)
    current = current_time_revision(db, meeting)

    zone_id = payload.zone_id or current.zone_id
    if payload.zone_id is not None:
        _zone(payload.zone_id)

    start_utc = current.start_utc_min
    end_utc = current.end_utc_min
    if payload.start is not None or payload.end is not None:
        # 只改一个端点时，另一端按当前时间版本（结合用户给的时区）重新反解
        s_input = payload.start
        e_input = payload.end
        table = tz.load_table()
        zone = tz.get_zone(table, zone_id)
        if s_input is None:
            s_loc = tz.utc_to_local(zone, current.start_utc_min)
            s_input = LocalTimeInput(date=s_loc["date"], minute_of_day=s_loc["minute_of_day"])
        if e_input is None:
            e_loc = tz.utc_to_local(zone, current.end_utc_min)
            e_input = LocalTimeInput(date=e_loc["date"], minute_of_day=e_loc["minute_of_day"])
        start_utc, end_utc = _resolve_time(zone_id, s_input, e_input)

    title = payload.title.strip() if payload.title is not None else current.title
    description = payload.description if payload.description is not None else current.description
    content_changed = (
        title != current.title
        or description != current.description
        or start_utc != current.start_utc_min
        or end_utc != current.end_utc_min
        or zone_id != current.zone_id
    )
    window_changed = (start_utc, end_utc) != (current.start_utc_min, current.end_utc_min)

    new_rev = current
    if content_changed:
        new_rev = _append_time_revision(db, meeting, title, description, zone_id, start_utc, end_utc)
        if window_changed:
            # 改期：历史答复保历史，当前答复降级为待重答；占位改为待确认
            for seat in meeting.seats:
                if seat.status != ACTIVE_SEAT:
                    continue
                status = current_status(db, seat)
                if status in ("accepted", "declined"):
                    _append_system_response(
                        db, meeting, seat, "needs_reanswer", new_rev,
                        note=f"主办人把时间从 {current.time_window_key} 改为 {new_rev.time_window_key}，需重新答复",
                    )
                _set_projection_state(db, meeting, seat.user_id, "tentative", new_rev)
                notify(
                    db, seat.user_id, meeting, "time_changed",
                    f"「{meeting.title}」改期到时间版本 r{new_rev.revision_no}"
                    f"（{_time_labels(zone_id, start_utc, end_utc)['start_local_label']} 起），"
                    "你之前的答复已保留历史，当前需重新答复；旧确定占位已退出，新时间只显示待确认。",
                    seat.id,
                )
        else:
            # 仅标题/描述变化：不影响时间答复，但让受邀者看到内容已更新
            for seat in meeting.seats:
                if seat.status == ACTIVE_SEAT:
                    notify(
                        db, seat.user_id, meeting, "title_changed",
                        f"「{title}」的标题/描述更新为时间版本 r{new_rev.revision_no}；你的时间答复不受影响。",
                        seat.id,
                    )

    # ---- 名单变化：先移除，再加入（重新加入 -> 新 seat 身份，旧接受不复活）----
    roster_changed = False
    removals = [_trim_username(x) for x in payload.remove_invitees if _trim_username(x)]
    additions = validate_invitees(db, payload.add_invitees, host) if payload.add_invitees else []
    if removals or additions:
        next_participation = meeting.participation_version + 1
        for name in removals:
            u = _existing_user(db, name)
            if u is None:
                raise svc.ApiError(422, "UNKNOWN_INVITEE", f"受邀账号 {name} 不存在", extra={"username": name})
            seat = find_active_seat(db, meeting, u.id)
            if seat is None:
                continue
            seat.status = REMOVED_SEAT
            seat.removed_at = _utcnow()
            _append_system_response(
                db, meeting, seat, "revoked", new_rev,
                note="被主办人移出名单，当前响应资格已撤销（历史保留）",
            )
            _set_projection_state(db, meeting, u.id, "removed", new_rev)
            notify(
                db, u.id, meeting, "removed",
                f"你已被移出「{meeting.title}」的受邀名单，当前响应资格已撤销。",
                seat.id,
            )
            roster_changed = True
        for u in additions:
            active = find_active_seat(db, meeting, u.id)
            if active is not None:
                continue
            max_epoch = db.scalar(
                select(func.max(MeetingSeat.seat_epoch)).where(
                    MeetingSeat.meeting_id == meeting.id, MeetingSeat.user_id == u.id
                )
            )
            seat = MeetingSeat(
                meeting_id=meeting.id,
                user_id=u.id,
                seat_epoch=int(max_epoch or 0) + 1,
                status=ACTIVE_SEAT,
                invited_participation_version=next_participation,
            )
            db.add(seat)
            db.flush()
            notify(
                db, u.id, meeting, "invited",
                f"你被重新邀请加入「{meeting.title}」（新的邀请身份，第 {seat.seat_epoch} 次受邀）。"
                "旧接受不会自动复活，请重新答复。",
                seat.id,
            )
            roster_changed = True

    if payload.show_attendee_list is not None and payload.show_attendee_list != meeting.show_attendee_list:
        meeting.show_attendee_list = payload.show_attendee_list

    if roster_changed:
        meeting.participation_version = next_participation
        _append_participation(db, meeting, "roster_change")

    db.commit()
    db.refresh(meeting)
    return meeting, build_host_payload(db, meeting)


def cancel_meeting(db: Session, host: User, uid: str, expected_time_revision_no: int | None,
                   expected_participation_version: int | None) -> tuple[Meeting, dict[str, Any]]:
    meeting = get_meeting(db, uid)
    if meeting.owner_id != host.id:
        raise _meeting_uid_error(uid)
    if meeting.status == CANCELED_MEETING:
        # 幂等：再次取消直接返回当前只读视图
        return meeting, build_host_payload(db, meeting)
    _host_conflict_check(
        meeting,
        MeetingUpdate(
            expected_time_revision_no=expected_time_revision_no,
            expected_participation_version=expected_participation_version,
        ),
    )
    rev = current_time_revision(db, meeting)
    meeting.status = CANCELED_MEETING
    meeting.participation_version = meeting.participation_version + 1
    _append_participation(db, meeting, "canceled")
    for seat in meeting.seats:
        if seat.status == ACTIVE_SEAT:
            _append_system_response(
                db, meeting, seat, "canceled", rev,
                note="主办人已取消会议，邀请只读，不再接受响应；恢复须新建邀请",
            )
            _set_projection_state(db, meeting, seat.user_id, "canceled", rev)
            notify(
                db, seat.user_id, meeting, "canceled",
                f"「{meeting.title}」已被取消，邀请只读；如需恢复将由主办人新建邀请。",
                seat.id,
            )
    db.commit()
    db.refresh(meeting)
    return meeting, build_host_payload(db, meeting)


def recreate_meeting(db: Session, host: User, uid: str) -> tuple[Meeting, dict[str, Any]]:
    """取消后恢复：必须新建邀请。旧邀请保持 canceled 只读，旧答复不复活。"""
    old = get_meeting(db, uid)
    if old.owner_id != host.id:
        raise _meeting_uid_error(uid)
    if old.status != CANCELED_MEETING:
        raise svc.ApiError(409, "MEETING_NOT_CANCELED", "只有已取消的邀请才能通过恢复新建会议")
    rev = current_time_revision(db, old)
    roster: list[str] = []
    for seat in old.seats:
        if seat.status == ACTIVE_SEAT:
            u = db.get(User, seat.user_id)
            if u:
                roster.append(u.username)
    new = Meeting(
        owner_id=host.id,
        calendar_id=old.calendar_id,
        title=rev.title,
        description=rev.description,
        zone_id=rev.zone_id,
        start_utc_min=rev.start_utc_min,
        end_utc_min=rev.end_utc_min,
        status=OPEN_MEETING,
        show_attendee_list=old.show_attendee_list,
        time_revision_no=1,
        participation_version=1,
        restored_from_uid=old.uid,
    )
    db.add(new)
    db.flush()
    new_rev = MeetingTimeRevision(
        meeting_id=new.id,
        revision_no=1,
        title=rev.title,
        description=rev.description,
        zone_id=rev.zone_id,
        start_utc_min=rev.start_utc_min,
        end_utc_min=rev.end_utc_min,
        time_window_key=rev.time_window_key,
    )
    db.add(new_rev)
    db.flush()
    new.time_revision_id = new_rev.id
    _append_participation(db, new, "restored")
    for name in roster:
        u = _existing_user(db, name)
        if u is None:
            continue
        seat = MeetingSeat(
            meeting_id=new.id, user_id=u.id, seat_epoch=1, status=ACTIVE_SEAT,
            invited_participation_version=1,
        )
        db.add(seat)
        db.flush()
        notify(
            db, u.id, new, "restored",
            f"「{new.title}」由已取消邀请恢复为新的邀请（新会议号 {new.uid}）；"
            "请按新的邀请身份重新答复，旧答复不复活。",
            seat.id,
        )
    db.commit()
    db.refresh(new)
    return new, build_host_payload(db, new)


# ---------------------------------------------------------------------------
# 受邀者：答复 / 投影
# ---------------------------------------------------------------------------

def respond(
    db: Session, user: User, uid: str, decision: str, seen_time_revision_no: int,
    expected_response_version: int | None, note: str,
) -> tuple[Meeting, MeetingSeat, dict[str, Any]]:
    meeting = get_meeting(db, uid, for_update=True)  # 短事务串行化资格核验
    if meeting.status == CANCELED_MEETING:
        raise svc.ApiError(
            409, "MEETING_CANCELED_READ_ONLY",
            "该邀请已取消，只读；不再接受任何响应（晚到的旧响应同样被拒绝）",
            extra={
                "meeting_uid": meeting.uid,
                "status": meeting.status,
                "time": _time_labels(meeting.zone_id, meeting.start_utc_min, meeting.end_utc_min),
            },
        )
    seat = find_active_seat(db, meeting, user.id)
    if seat is None:
        any_seat = find_any_seat(db, meeting, user.id)
        if any_seat is not None and any_seat.status == REMOVED_SEAT:
            raise svc.ApiError(
                403, "SEAT_REMOVED",
                "你已被移出受邀名单，当前不具响应资格；需主办人重新邀请（旧接受不会复活）",
            )
        raise svc.ApiError(403, "NOT_INVITED", "你不是该会议的受邀者，无法答复")

    current_rev = current_time_revision(db, meeting)
    seen = time_revision_by_no(db, meeting, seen_time_revision_no)
    if seen is None:
        raise svc.ApiError(
            409, "UNKNOWN_TIME_REVISION",
            f"会议不存在时间版本 r{seen_time_revision_no}，请刷新后按最新时间作答",
            extra={"current_time_revision_no": current_rev.revision_no,
                   "current_time": _time_labels(current_rev.zone_id, current_rev.start_utc_min, current_rev.end_utc_min)},
        )
    if seen.time_window_key != current_rev.time_window_key:
        # 过期响应退回并展示新时间；不替人自动接受
        raise svc.ApiError(
            409, "STALE_TIME_REVISION",
            f"你所见的 r{seen_time_revision_no} 时间（{seen.time_window_key}）已被改期，"
            f"当前为 r{current_rev.revision_no}；请确认新时间后重新提交，本次答复未记录",
            extra={
                "seen_time_revision_no": seen_time_revision_no,
                "current_time_revision_no": current_rev.revision_no,
                "current_time": _time_labels(
                    current_rev.zone_id, current_rev.start_utc_min, current_rev.end_utc_min
                ),
                "your_current_response": response_dict(current_response(db, seat)),
            },
        )
    # 仅是标题等非时间内容变化（时间窗不变）-> 时间答复有效，改绑到当前时间版本

    cur = current_response(db, seat)
    cur_version = cur.response_version if cur else 0
    if expected_response_version is not None and expected_response_version != cur_version:
        raise svc.ApiError(
            409, "RESPONSE_VERSION_CONFLICT",
            f"预期响应版本 {expected_response_version} 与当前 {cur_version} 不一致（同一账号的另一处答复已先提交），"
            "已拒绝覆盖，请刷新后重试",
            extra={"current_response_version": cur_version, "your_current_response": response_dict(cur)},
        )

    status = {"pending": "pending", "accepted": "accepted", "declined": "declined"}[decision]
    row = MeetingResponseRevision(
        meeting_id=meeting.id,
        seat_id=seat.id,
        responder_id=user.id,
        response_version=cur_version + 1,
        time_revision_id=current_rev.id,
        time_revision_no=current_rev.revision_no,
        time_window_key=current_rev.time_window_key,
        participation_revision_id=meeting.participation_revision_id,
        status=status,
        note=note or "",
        projection_active=(status == "accepted"),
        source="respond",
    )
    db.add(row)
    db.flush()

    # 个人占位随答复调整：接受->确定；拒绝->退出；重新待定->待确认。不自动创建占位。
    proj = projection_of(db, meeting, user.id)
    if proj is not None and proj.state not in ("removed", "canceled", "declined"):
        if status == "accepted":
            proj.state = "confirmed"
            proj.seat_id = seat.id
            proj.time_revision_id = current_rev.id
            proj.time_window_key = current_rev.time_window_key
            proj.start_utc_min = current_rev.start_utc_min
            proj.end_utc_min = current_rev.end_utc_min
        elif status == "declined":
            proj.state = "declined"
        else:
            proj.state = "tentative"

    # 通知主办人（仅应用内待办；发送成功不代表已看/已接受）
    notify(
        db, meeting.owner_id, meeting, "response",
        f"{user.display_name} 对「{meeting.title}」于时间版本 r{current_rev.revision_no} "
        f"答复为 { {'accepted': '接受', 'declined': '拒绝', 'pending': '待定'}[status] }。",
        seat.id,
    )
    db.commit()
    db.refresh(meeting)
    return meeting, seat, build_invitee_payload(db, meeting, user)


def modify_projection(db: Session, user: User, uid: str, action: str) -> tuple[Meeting, dict[str, Any]]:
    meeting = get_meeting(db, uid)
    if meeting.status == CANCELED_MEETING:
        raise svc.ApiError(409, "MEETING_CANCELED_READ_ONLY", "该邀请已取消，只读")
    seat = find_active_seat(db, meeting, user.id)
    if seat is None:
        any_seat = find_any_seat(db, meeting, user.id)
        if any_seat is not None and any_seat.status == REMOVED_SEAT:
            raise svc.ApiError(403, "SEAT_REMOVED", "你已被移出名单，无投影资格")
        raise svc.ApiError(403, "NOT_INVITED", "你不是该会议的受邀者")

    proj = projection_of(db, meeting, user.id)
    if action == "create":
        status = current_status(db, seat)
        if status != "accepted":
            raise svc.ApiError(
                409, "PROJECTION_REQUIRES_ACCEPT",
                "只有当前时间版本已接受后才能建立个人只读占位；请先明确提交「接受」",
                extra={"your_current_response": response_dict(current_response(db, seat))},
            )
        rev = current_time_revision(db, meeting)
        if proj is None:
            proj = MeetingProjection(
                user_id=user.id, meeting_id=meeting.id, seat_id=seat.id,
                state="confirmed", time_revision_id=rev.id,
                time_window_key=rev.time_window_key,
                start_utc_min=rev.start_utc_min, end_utc_min=rev.end_utc_min,
            )
            db.add(proj)
        else:
            proj.state = "confirmed"
            proj.seat_id = seat.id
            proj.time_revision_id = rev.id
            proj.time_window_key = rev.time_window_key
            proj.start_utc_min = rev.start_utc_min
            proj.end_utc_min = rev.end_utc_min
    elif action == "delete":
        if proj is not None:
            # 删除投影 ≠ 拒绝：只删占位，个人答复保持原样
            db.delete(proj)
    else:  # pragma: no cover - schema 已限制
        raise svc.ApiError(400, "INVALID_PROJECTION_ACTION", "action 只能是 create/delete")

    db.commit()
    db.refresh(meeting)
    return meeting, build_invitee_payload(db, meeting, user)


# ---------------------------------------------------------------------------
# 载荷组装
# ---------------------------------------------------------------------------

def build_host_payload(db: Session, meeting: Meeting) -> dict[str, Any]:
    rev = current_time_revision(db, meeting)
    seats = [seat_dict(db, s) for s in meeting.seats if s.status == ACTIVE_SEAT]
    needs_reanswer = [s["user"]["username"] for s in seats if s["response"]["status"] == "needs_reanswer"]
    accepted = [s for s in seats if s["response"]["status"] == "accepted"]
    declined = [s for s in seats if s["response"]["status"] == "declined"]
    pending = [
        s for s in seats if s["response"]["status"] in ("pending", "needs_reanswer")
    ]
    history_rows = db.scalars(
        select(MeetingResponseRevision)
        .where(MeetingResponseRevision.meeting_id == meeting.id)
        .order_by(MeetingResponseRevision.id)
    ).all()
    response_history = []
    for row in history_rows:
        u = db.get(User, row.responder_id)
        seat = db.get(MeetingSeat, row.seat_id)
        response_history.append(
            {
                "user": svc.user_dict(u) if u else {"id": row.responder_id, "username": "?", "display_name": "?"},
                "seat_epoch": seat.seat_epoch if seat else None,
                **response_dict(row),
            }
        )
    participation_history = db.scalars(
        select(MeetingParticipationRevision)
        .where(MeetingParticipationRevision.meeting_id == meeting.id)
        .order_by(MeetingParticipationRevision.id)
    ).all()
    return {
        "role": "host",
        "meeting": meeting_content(meeting, rev),
        "time_history": [time_revision_dict(r) for r in meeting.time_revisions],
        "participation_history": [
            {"revision_no": r.revision_no, "change": r.change,
             "created_at": r.created_at.isoformat() if r.created_at else None}
            for r in participation_history
        ],
        "attendance": seats,
        "attendance_summary": {
            "invited": len(seats),
            "accepted": len(accepted),
            "declined": len(declined),
            "pending": len(pending),
            "needs_reanswer": len(needs_reanswer),
        },
        "needs_reanswer": needs_reanswer,
        "removed_seats": [
            seat_dict(db, s) for s in meeting.seats if s.status == REMOVED_SEAT
        ],
        "response_history": response_history,
        # 主办方自己的出席表与当前响应一致；恢复/重开后可据此核对
        "now": _utcnow().isoformat(),
    }


def build_invitee_payload(db: Session, meeting: Meeting, user: User) -> dict[str, Any]:
    rev = current_time_revision(db, meeting)
    seat = find_active_seat(db, meeting, user.id) or find_any_seat(db, meeting, user.id)
    cur = current_response(db, seat) if seat else None
    hist = []
    if seat is not None:
        rows = db.scalars(
            select(MeetingResponseRevision)
            .where(MeetingResponseRevision.seat_id == seat.id)
            .order_by(MeetingResponseRevision.id)
        ).all()
        hist = [response_dict(r) for r in rows]
    proj = projection_of(db, meeting, user.id)
    my_response = response_dict(cur)
    if (
        cur is not None
        and cur.status in ("pending", "needs_reanswer")
        and cur.time_revision_no != rev.revision_no
    ):
        my_response["pending_current_revision_no"] = rev.revision_no
    payload: dict[str, Any] = {
        "role": "invitee",
        "meeting": meeting_content(meeting, rev),
        "my_seat": {
            "seat_id": seat.id if seat else None,
            "seat_epoch": seat.seat_epoch if seat else None,
            "status": seat.status if seat else None,
            "user": svc.user_dict(user),
            "response": my_response,
        },
        "my_response_history": hist,
        "projection": projection_dict(proj),
        "time_history": [time_revision_dict(r) for r in meeting.time_revisions],
        "notices": [
            _notice_dict(n)
            for n in db.scalars(
                select(MeetingNotice).where(
                    MeetingNotice.user_id == user.id, MeetingNotice.meeting_id == meeting.id
                ).order_by(MeetingNotice.id)
            ).all()
        ],
    }
    if meeting.show_attendee_list:
        seats = [seat_dict(db, s) for s in meeting.seats if s.status == ACTIVE_SEAT]
        payload["attendee_list"] = [s["user"] for s in seats]
        payload["attendee_summary"] = {
            "invited": len(seats),
            "accepted": sum(1 for s in seats if s["response"]["status"] == "accepted"),
            "declined": sum(1 for s in seats if s["response"]["status"] == "declined"),
            "pending": sum(
                1 for s in seats if s["response"]["status"] in ("pending", "needs_reanswer")
            ),
            "needs_reanswer": sum(1 for s in seats if s["response"]["status"] == "needs_reanswer"),
        }
    else:
        # 隐藏名单：不返回他人姓名，也不返回任何计数/身份可推断信息
        payload["attendee_list"] = None
        payload["attendee_summary"] = None
    return payload


def detail(db: Session, user: User, uid: str) -> dict[str, Any]:
    meeting = get_meeting(db, uid)
    if meeting.owner_id == user.id:
        return build_host_payload(db, meeting)
    seat = find_any_seat(db, meeting, user.id)
    if seat is None:
        raise _meeting_uid_error(uid)
    return build_invitee_payload(db, meeting, user)


def attendance(db: Session, user: User, uid: str) -> dict[str, Any]:
    meeting = get_meeting(db, uid)
    if meeting.owner_id != user.id:
        raise _meeting_uid_error(uid)
    return build_host_payload(db, meeting)


def my_meetings(db: Session, user: User) -> dict[str, Any]:
    hosted = db.scalars(
        select(Meeting).where(Meeting.owner_id == user.id).order_by(Meeting.updated_at.desc())
    ).all()
    hosted_rows = [build_host_payload(db, m) for m in hosted]

    seats = db.scalars(
        select(MeetingSeat).where(MeetingSeat.user_id == user.id).order_by(MeetingSeat.id.desc())
    ).all()
    invited_rows: list[dict[str, Any]] = []
    seen_meeting: set[int] = set()
    for seat in seats:
        if seat.meeting_id in seen_meeting:
            continue
        seen_meeting.add(seat.meeting_id)
        meeting = db.get(Meeting, seat.meeting_id)
        if meeting is None:
            continue
        row = build_invitee_payload(db, meeting, user)
        row["seat_status"] = seat.status
        row["seat_epoch"] = seat.seat_epoch
        invited_rows.append(row)

    todos = {
        "needs_reanswer": [
            {"meeting_uid": r["meeting"]["meeting_uid"], "title": r["meeting"]["title"],
             "time_revision_no": r["meeting"]["time_revision_no"]}
            for r in invited_rows
            if r["meeting"]["status"] == OPEN_MEETING
            and r["seat_status"] == ACTIVE_SEAT
            and r["my_seat"]["response"]["status"] == "needs_reanswer"
        ],
        "awaiting_response": [
            {"meeting_uid": r["meeting"]["meeting_uid"], "title": r["meeting"]["title"],
             "time_revision_no": r["meeting"]["time_revision_no"]}
            for r in invited_rows
            if r["meeting"]["status"] == OPEN_MEETING
            and r["seat_status"] == ACTIVE_SEAT
            and r["my_seat"]["response"]["status"] == "pending"
        ],
        "canceled_invitations": [
            {"meeting_uid": r["meeting"]["meeting_uid"], "title": r["meeting"]["title"]}
            for r in invited_rows
            if r["meeting"]["status"] == CANCELED_MEETING
        ],
        "removed_seats": [
            {"meeting_uid": r["meeting"]["meeting_uid"], "title": r["meeting"]["title"],
             "seat_epoch": r["seat_epoch"]}
            for r in invited_rows
            if r["seat_status"] == REMOVED_SEAT
        ],
        "projections": [
            {"meeting_uid": r["meeting"]["meeting_uid"], "title": r["meeting"]["title"],
             "projection": r["projection"]}
            for r in invited_rows
            if r["projection"] is not None and r["projection"]["state"] in ("confirmed", "tentative")
        ],
    }
    return {"hosted": hosted_rows, "invited": invited_rows, "todo": todos}


def mark_notices_read(db: Session, user: User, uid: str | None = None) -> int:
    stmt = select(MeetingNotice).where(
        MeetingNotice.user_id == user.id, MeetingNotice.read_at.is_(None)
    )
    if uid:
        meeting = get_meeting(db, uid)
        stmt = stmt.where(MeetingNotice.meeting_id == meeting.id)
    rows = db.scalars(stmt).all()
    now = _utcnow()
    for n in rows:
        n.read_at = now
    db.commit()
    return len(rows)
