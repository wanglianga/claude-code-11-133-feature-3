"""请求/响应 Schema。本地时间输入只含日期与当日分钟（无浏览器时区）。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class LocalTimeInput(BaseModel):
    """作者在某个虚构时区里看到的本地墙钟时间。

    choice 仅在反解出两个实际时刻时使用："earlier"=早一次（UTC 较小），
    "later"=晚一次；也可直接传候选 utc_min 整数。零解时服务端拒绝。
    """

    date: str = Field(description="本地日期 YYYY-MM-DD（虚构偏移表轴）")
    minute_of_day: int = Field(ge=0, lt=1440, description="当日分钟 0..1439")
    choice: Literal["earlier", "later"] | int | None = None


class RegisterRequest(BaseModel):
    username: str = Field(min_length=2, max_length=64, pattern=r"^[A-Za-z0-9_.\-]+$")
    display_name: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=6, max_length=200)


class LoginRequest(BaseModel):
    username: str
    password: str


class CalendarCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    color: str = Field(default="#4f6ef7", max_length=16)


class CalendarUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    color: str | None = Field(default=None, max_length=16)
    is_visible: bool | None = None


class EventCreate(BaseModel):
    calendar_id: int
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=10000)
    created_zone_id: str
    start: LocalTimeInput
    end: LocalTimeInput
    operation_id: str | None = None


class EventUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=10000)
    calendar_id: int | None = None
    created_zone_id: str | None = None
    start: LocalTimeInput | None = None
    end: LocalTimeInput | None = None
    # 拖拽调整结束手柄时可直接给 UTC 整数分钟（服务端据此核正时长）；
    # 表单编辑走 start/end 本地反解。二者同时存在时本地字段优先。
    start_utc_min: int | None = None
    end_utc_min: int | None = None
    expected_revision: int | None = None
    operation_id: str | None = None


class EventMove(BaseModel):
    """拖拽移动：给出落点的 UTC 起始分钟；默认保留事件原 UTC 持续分钟。"""

    start_utc_min: int
    duration_min: int | None = None
    expected_revision: int | None = None
    operation_id: str | None = None


class ResolveLocalRequest(BaseModel):
    zone_id: str
    date: str
    minute_of_day: int = Field(ge=0, lt=1440)


class OperationQueryResponse(BaseModel):
    operation_id: str
    kind: str
    status_code: int
    response: dict | list | None = None


# ---------------------------------------------------------------------------
# 会议邀请 / 出席响应
# ---------------------------------------------------------------------------

class MeetingCreate(BaseModel):
    """主办人新建邀请：控制标题、起止、受邀名单与名单可见性。"""

    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=10000)
    zone_id: str = Field(description="主办人创作时区（虚构偏移表）")
    start: LocalTimeInput
    end: LocalTimeInput
    invitee_usernames: list[str] = Field(default_factory=list, max_length=200)
    show_attendee_list: bool = True
    calendar_id: int | None = None
    operation_id: str | None = None


class MeetingUpdate(BaseModel):
    """主办人修改：标题/起止/名单/名单可见性。

    * 标题、描述变化 -> 仅产生新时间版本，但不使既有时间答复失效；
    * 起止变化 -> 产生新时间版本，并把针对旧时间窗的当前答复降级为
      needs_reanswer（历史保留）；
    * 名单变化 -> 产生新的参与版本；被移出者撤销当前响应资格，
      重新加入另发新邀请身份（新 seat）。
    """

    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=10000)
    zone_id: str | None = None
    start: LocalTimeInput | None = None
    end: LocalTimeInput | None = None
    add_invitees: list[str] = Field(default_factory=list, max_length=200)
    remove_invitees: list[str] = Field(default_factory=list, max_length=200)
    show_attendee_list: bool | None = None
    expected_time_revision_no: int | None = Field(
        default=None, description="提交所见的会议时间版本号（改标题/时间时用于乐观冲突判断）"
    )
    expected_participation_version: int | None = Field(
        default=None, description="提交所见的参与版本号（改名单/取消时用于乐观冲突判断）"
    )
    operation_id: str | None = None


class MeetingRespond(BaseModel):
    """受邀者答复（只能答复自己）。所有提交携带请求号 + 所见时间版本号。"""

    decision: Literal["pending", "accepted", "declined"]
    seen_time_revision_no: int = Field(description="答复所绑定/所见的会议时间版本号")
    expected_response_version: int | None = Field(
        default=None, description="个人响应版本 CAS；别人答复不会改动你的版本"
    )
    note: str = Field(default="", max_length=2000)
    operation_id: str | None = None


class MeetingCancel(BaseModel):
    expected_time_revision_no: int | None = None
    expected_participation_version: int | None = None
    operation_id: str | None = None


class MeetingProjectionAction(BaseModel):
    action: Literal["create", "delete"]
    operation_id: str | None = None


class MeetingRecreate(BaseModel):
    """取消后恢复：必须新建邀请（不会复活原邀请的旧答复）。"""

    operation_id: str | None = None
