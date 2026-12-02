"""ORM 模型：本地虚构账号、会话、日历、事件、幂等操作记录。"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_uid() -> str:
    return uuid.uuid4().hex


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    calendars: Mapped[list["Calendar"]] = relationship(
        back_populates="owner", cascade="all, delete-orphan"
    )


class SessionToken(Base):
    __tablename__ = "sessions"

    token: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class Calendar(Base):
    __tablename__ = "calendars"
    __table_args__ = (UniqueConstraint("owner_id", "name", name="uq_calendar_owner_name"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    color: Mapped[str] = mapped_column(String(16), default="#4f6ef7", nullable=False)
    is_visible: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    owner: Mapped[User] = relationship(back_populates="calendars")
    events: Mapped[list["Event"]] = relationship(
        back_populates="calendar", cascade="all, delete-orphan"
    )


class Event(Base):
    """单次会议。时间以 UTC 整数分钟存储；区间左闭右开且 end > start。"""

    __tablename__ = "events"
    __table_args__ = (
        CheckConstraint("end_utc_min > start_utc_min", name="ck_event_end_after_start"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    uid: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False, default=new_uid)
    calendar_id: Mapped[int] = mapped_column(
        ForeignKey("calendars.id", ondelete="CASCADE"), index=True, nullable=False
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # 创建时作者使用的虚构时区（仅用于详情回显与创作语境；投影随显示区改变）
    created_zone_id: Mapped[str] = mapped_column(String(64), nullable=False)
    start_utc_min: Mapped[int] = mapped_column(BigInteger, nullable=False)
    end_utc_min: Mapped[int] = mapped_column(BigInteger, nullable=False)
    duration_min: Mapped[int] = mapped_column(BigInteger, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    # 种子数据的确定性键（普通用户事件为空），保证 seed 幂等
    seed_key: Mapped[str | None] = mapped_column(String(80), unique=True, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )

    calendar: Mapped[Calendar] = relationship(back_populates="events")


class OperationRecord(Base):
    """幂等操作记录：同一 operation_id 的重试返回首次结果；响应未知时可按号查询。"""

    __tablename__ = "operations"

    operation_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status_code: Mapped[int] = mapped_column(Integer, nullable=False)
    response_json: Mapped[str] = mapped_column(Text, nullable=False)  # JSON 字符串
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


# ===========================================================================
# 会议邀请 / 出席响应
#
# 采用「分域修订」协议（题目允许实现者选择）：
#   * 时间域 time_revision：标题/描述/起止/受邀名单的每次「内容」变更都产生
#     一个不可变的时间版本，参会者看到的会议内容始终绑定某个 time_revision。
#   * 参与域 participation_revision：只记录「谁有资格响应、谁被移出、邀请
#     状态（open/revoked）」的变化；它对所有参与者共享，但在接受时以
#     「读-核-写」的短事务直接核验 time_revision_id + seat_id（不是只校个人
#     响应号），因此在同一时间版内多人可并行接受，时间版一变或移人/取消即
#     整体判定过期。
#   * 个人响应域 response_version：每位参与者自己的答复序号，独立递增，
#     不同同事互不覆盖；答复用 CAS（expected_response_version / 号）写入。
#   * 历史只追加：meeting_response_revisions 永不删除，当前答复是 view；
#     改时间后旧答复保留历史、当前状态降级为 needs_reanswer；
#     改标题只产生新时间版但不使该版时间答复失效（答复仍绑定同一
#     time_window_key）；移出即撤销「当前响应资格」，重新加入产生新的
#     seat（新邀请身份），旧接受不能复活。
# ===========================================================================


class Meeting(Base):
    """一次会议邀请（主办人控制标题、起止、受邀名单与名单可见性）。"""

    __tablename__ = "meetings"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    uid: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False, default=new_uid)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    calendar_id: Mapped[int | None] = mapped_column(
        ForeignKey("calendars.id", ondelete="SET NULL"), index=True, nullable=True
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    zone_id: Mapped[str] = mapped_column(String(64), nullable=False)
    start_utc_min: Mapped[int] = mapped_column(BigInteger, nullable=False)
    end_utc_min: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # 当前时间版本与当前参与版本（外键由 meeting_service 维护，建表顺序依赖先插版本）
    time_revision_id: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    time_revision_no: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    participation_revision_id: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    participation_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    # open=可答复；canceled=只读，不再接受响应；删除即物理删除（投影随之退出）
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="open")
    # 主办人对「是否展示他人名单/响应计数」的明确设置
    show_attendee_list: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # 为 1 时该会议是「恢复取消会议」产生的全新邀请（identity 与旧会不同）
    restored_from_uid: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )

    owner: Mapped[User] = relationship(foreign_keys=[owner_id])
    time_revisions: Mapped[list["MeetingTimeRevision"]] = relationship(
        back_populates="meeting", cascade="all, delete-orphan", order_by="MeetingTimeRevision.id"
    )
    seats: Mapped[list["MeetingSeat"]] = relationship(
        back_populates="meeting", cascade="all, delete-orphan", order_by="MeetingSeat.id"
    )


class MeetingTimeRevision(Base):
    """时间版本（不可变）：标题/描述/起止 + 该时间窗口的内容键。"""

    __tablename__ = "meeting_time_revisions"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    meeting_id: Mapped[int] = mapped_column(
        ForeignKey("meetings.id", ondelete="CASCADE"), index=True, nullable=False
    )
    revision_no: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    zone_id: Mapped[str] = mapped_column(String(64), nullable=False)
    start_utc_min: Mapped[int] = mapped_column(BigInteger, nullable=False)
    end_utc_min: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # 只把时间起止归一化后的键（改标题不改变它）——答复绑定的是「时间版」，
    # 因此改标题产生新时间版号、但不让已针对同一 time_window_key 的答复失效。
    time_window_key: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    meeting: Mapped[Meeting] = relationship(back_populates="time_revisions")


class MeetingParticipationRevision(Base):
    """参与版本（共享、只追加）：名单/资格变化即产生新版本。"""

    __tablename__ = "meeting_participation_revisions"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    meeting_id: Mapped[int] = mapped_column(
        ForeignKey("meetings.id", ondelete="CASCADE"), index=True, nullable=False
    )
    revision_no: Mapped[int] = mapped_column(Integer, nullable=False)
    change: Mapped[str] = mapped_column(String(32), nullable=False)  # created/roster_add/roster_remove/canceled/restored
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class MeetingSeat(Base):
    """受邀身份（"座位"）。同一用户移出后再加入 -> 新 seat，旧 seat 不会被复用。"""

    __tablename__ = "meeting_seats"
    __table_args__ = (
        UniqueConstraint("meeting_id", "user_id", "seat_epoch", name="uq_seat_meeting_user_epoch"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    meeting_id: Mapped[int] = mapped_column(
        ForeignKey("meetings.id", ondelete="CASCADE"), index=True, nullable=False
    )
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    # 同一用户在同一会议内的受邀次数（重新加入 -> 2,3,…），直接充当「邀请身份」
    seat_epoch: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    # active=在名单内，可答复；removed=已被移出（撤销当前响应资格，保留历史）
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    invited_participation_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    meeting: Mapped[Meeting] = relationship(back_populates="seats")
    user: Mapped[User] = relationship()
    responses: Mapped[list["MeetingResponseRevision"]] = relationship(
        back_populates="seat", cascade="all, delete-orphan", order_by="MeetingResponseRevision.id"
    )


def _response_effective_status() -> str:
    return "pending"


class MeetingResponseRevision(Base):
    """个人答复历史（只追加）。每次提交一个新的 response_version。

    view 状态：pending / accepted / declined / needs_reanswer
      * pending：尚在名单内、针对当前时间版未作答（含改时间后的初始状态）；
      * accepted/declined：已针对所绑定 time_window_key 明确答复；
      * needs_reanswer：改时间后旧答复虽保历史、但当前需重新作答；
      * revoked：被移出名单，撤销当前答复资格（历史保留）。
    """

    __tablename__ = "meeting_response_revisions"
    __table_args__ = (
        UniqueConstraint("seat_id", "response_version", name="uq_response_seat_version"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    meeting_id: Mapped[int] = mapped_column(
        ForeignKey("meetings.id", ondelete="CASCADE"), index=True, nullable=False
    )
    seat_id: Mapped[int] = mapped_column(
        ForeignKey("meeting_seats.id", ondelete="CASCADE"), index=True, nullable=False
    )
    responder_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    response_version: Mapped[int] = mapped_column(Integer, nullable=False)
    # 所答复绑定的会议时间版（time_revision_id 与其 time_window_key 冗余存储以便审计）
    time_revision_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    time_revision_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    time_window_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    participation_revision_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False)  # accepted/declined/needs_reanswer/pending/revoked
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # 有效答复自动生成「个人只读占位」的引用；撤销/失效时标记占用消失
    projection_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    source: Mapped[str] = mapped_column(String(24), nullable=False, default="respond")  # respond/system
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    seat: Mapped[MeetingSeat] = relationship(back_populates="responses")


def _projection_default_state() -> str:
    return "confirmed"


class MeetingProjection(Base):
    """受邀者的个人只读占位：每个（受邀者, 会议）至多一条。

    state:
      * confirmed：针对所接受时间版的确定占位（只读，不进入主办方日历）；
      * tentative：新时间只有「待确认」占位（改期后旧确定性占位退出、新时间只显示待确认）；
      * projected_pending：受邀者选择了「投影到个人日历」但尚未答复（占位为待答复）。
    删除投影 ≠ 拒绝（拒绝必须显式提交响应）。
    """

    __tablename__ = "meeting_projections"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    meeting_id: Mapped[int] = mapped_column(
        ForeignKey("meetings.id", ondelete="CASCADE"), index=True, nullable=False
    )
    seat_id: Mapped[int | None] = mapped_column(
        ForeignKey("meeting_seats.id", ondelete="CASCADE"), nullable=True
    )
    state: Mapped[str] = mapped_column(String(20), nullable=False, default=_projection_default_state)
    time_revision_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    time_window_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    start_utc_min: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    end_utc_min: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )


class MeetingNotice(Base):
    """应用内通知/待办（仅为应用内提醒；发送成功不代表对方已看或已接受）。"""

    __tablename__ = "meeting_notices"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    meeting_id: Mapped[int] = mapped_column(
        ForeignKey("meetings.id", ondelete="CASCADE"), index=True, nullable=False
    )
    seat_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)  # invited/time_changed/canceled/removed/restored
    text: Mapped[str] = mapped_column(String(400), nullable=False)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
