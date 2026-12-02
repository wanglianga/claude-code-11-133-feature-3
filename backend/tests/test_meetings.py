"""会议邀请 / 出席响应：分域修订协议的接口级测试。

覆盖题目点名场景：
* 改期后昨天已接受者不会自动算作接受新时间（=> needs_reanswer，须重答）；
* 不同同事答复互不覆盖（个人响应域独立递增）；
* 三人同时接受同一时间版（时间域不变，多人可并行）；
* 接受与改期交叉：晚到的旧时间版答复被退回并展示新时间；
* 移出再加回：旧接受不复活，需以新邀请身份重新答复；
* 取消后旧响应晚到：只读拒绝，恢复须新建邀请且不复活旧答复；
* 改标题不使时间答复失效；
* 名单隐藏时不从计数/错误消息泄露身份；
* 删除投影 ≠ 拒绝；
* operation_id 幂等与按号查询。
"""

from __future__ import annotations

import uuid


def _register(client, username: str) -> dict:
    r = client.post("/api/auth/register", json={
        "username": username, "display_name": username.title(), "password": "pass1234"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _host_with_invitees(client, invitee_names: list[str]):
    h = _register(client, "host" + uuid.uuid4().hex[:5])
    invites = []
    for name in invitee_names:
        uname = name + uuid.uuid4().hex[:5]
        invites.append((uname, _register(client, uname)))
    return h, invites


def _create(client, h, invitees, *, title="季度同步会", date="2026-01-15", start=540, end=600,
            show_list=True, op=None):
    return client.post("/api/meetings", headers=h, json={
        "title": title, "description": "跨区同步",
        "zone_id": "FIC-ALPHA",
        "start": {"date": date, "minute_of_day": start},
        "end": {"date": date, "minute_of_day": end},
        "invitee_usernames": invitees,
        "show_attendee_list": show_list,
        "operation_id": op or "op-m-" + uuid.uuid4().hex,
    })


def _respond(client, h, uid, decision, rev, expected=None, op=None):
    body = {"decision": decision, "seen_time_revision_no": rev}
    if expected is not None:
        body["expected_response_version"] = expected
    return client.post(f"/api/meetings/{uid}/responses", headers=h, json={
        **body, "operation_id": op or "op-r-" + uuid.uuid4().hex,
    })


def _my_response(client, h, uid):
    return client.get(f"/api/meetings/{uid}", headers=h).json()["my_seat"]["response"]


def test_reschedule_demotes_accept_and_requires_reanswer(client):
    h, inv = _host_with_invitees(client, ["b", "c"])
    names = [n for n, _ in inv]
    r = _create(client, h, names)
    assert r.status_code == 201, r.text
    uid = r.json()["meeting"]["meeting_uid"]

    b_name, b = inv[0]
    c_name, c = inv[1]

    # 昨天：b、c 接受时间版本 r1
    assert _respond(client, b, uid, "accepted", 1).status_code == 200
    assert _respond(client, c, uid, "accepted", 1).status_code == 200
    # b 把已接受会议投影到自己的只读占位
    proj = client.post(f"/api/meetings/{uid}/projection", headers=b, json={
        "action": "create", "operation_id": "op-pp-" + uuid.uuid4().hex})
    assert proj.status_code == 200 and proj.json()["projection"]["state"] == "confirmed"
    att = client.get(f"/api/meetings/{uid}/attendance", headers=h).json()
    assert att["attendance_summary"]["accepted"] == 2

    # 主办人改期 -> 时间版本 r2，两位当前答复降级 needs_reanswer（不自动接受新时间）
    r2 = client.patch(f"/api/meetings/{uid}", headers=h, json={
        "start": {"date": "2026-01-15", "minute_of_day": 630},
        "end": {"date": "2026-01-15", "minute_of_day": 690},
        "expected_time_revision_no": 1,
        "operation_id": "op-upd-" + uuid.uuid4().hex,
    })
    assert r2.status_code == 200, r2.text
    assert r2.json()["meeting"]["time_revision_no"] == 2
    assert set(r2.json()["needs_reanswer"]) == {b_name, c_name}
    att2 = client.get(f"/api/meetings/{uid}/attendance", headers=h).json()
    assert att2["attendance_summary"]["needs_reanswer"] == 2
    assert att2["attendance_summary"]["accepted"] == 0

    # b 的当前响应是 needs_reanswer，但历史里仍保留两条 accepted 记录
    info = client.get(f"/api/meetings/{uid}", headers=b).json()
    assert info["my_seat"]["response"]["status"] == "needs_reanswer"
    hist = info["my_response_history"]
    assert [x["status"] for x in hist] == ["accepted", "needs_reanswer"]
    assert info["projection"]["state"] == "tentative"  # 新时间只显示待确认

    # b 用旧时间版 r1 答复 -> 过期退回并展示新时间，未记录
    stale = _respond(client, b, uid, "accepted", 1, expected=1)
    assert stale.status_code == 409
    assert stale.json()["detail"]["error"] == "STALE_TIME_REVISION"
    assert stale.json()["detail"]["current_time_revision_no"] == 2
    # FIC-ALPHA 2026-01-15 为 epoch 后第 14 天，10:30 本地 = 14*1440+630，偏移 +60
    assert stale.json()["detail"]["current_time"]["start_utc_min"] == 14 * 1440 + 630 - 60
    # 仍为 needs_reanswer，说明过期响应没有被记录、也没有替人自动接受
    assert _my_response(client, b, uid)["status"] == "needs_reanswer"

    # b 按 r2 重新接受 -> 有效
    ok = _respond(client, b, uid, "accepted", 2, expected=2)
    assert ok.status_code == 200
    assert _my_response(client, b, uid)["status"] == "accepted"
    assert _my_response(client, b, uid)["time_revision_no"] == 2


def test_colleagues_responses_do_not_overwrite_each_other(client):
    h, inv = _host_with_invitees(client, ["x", "y", "z"])
    names = [n for n, _ in inv]
    r = _create(client, h, names)
    uid = r.json()["meeting"]["meeting_uid"]

    # 三人各自答复、互不影响：b 接受、c 拒绝、d 待定
    assert _respond(client, inv[0][1], uid, "accepted", 1).status_code == 200
    assert _respond(client, inv[1][1], uid, "declined", 1).status_code == 200
    assert _respond(client, inv[2][1], uid, "pending", 1).status_code == 200

    att = client.get(f"/api/meetings/{uid}/attendance", headers=h).json()
    by_name = {a["user"]["username"]: a["response"] for a in att["attendance"]}
    assert by_name[names[0]]["status"] == "accepted"
    assert by_name[names[1]]["status"] == "declined"
    assert by_name[names[2]]["status"] == "pending"
    # 各自的个人响应版本均为 1，说明独立编号、未被他人覆盖
    assert all(a["response"]["response_version"] == 1 for a in att["attendance"])


def test_three_simultaneous_accepts_same_time_revision(client):
    """时间域不变 -> 三人可并行接受同一时间版，无需重试。"""
    h, inv = _host_with_invitees(client, ["p", "q", "r"])
    names = [n for n, _ in inv]
    r = _create(client, h, names)
    uid = r.json()["meeting"]["meeting_uid"]

    for _, hh in inv:
        assert _respond(client, hh, uid, "accepted", 1).status_code == 200
    att = client.get(f"/api/meetings/{uid}/attendance", headers=h).json()
    assert att["attendance_summary"]["accepted"] == 3
    assert all(a["response"]["time_revision_no"] == 1 for a in att["attendance"])


def test_accept_and_reschedule_interleave(client):
    """a 接受成功后主办人改期，b 仍拿旧版接受 -> 退回；随后 b 按新版接受。"""
    h, inv = _host_with_invitees(client, ["e", "f"])
    names = [n for n, _ in inv]
    r = _create(client, h, names)
    uid = r.json()["meeting"]["meeting_uid"]

    assert _respond(client, inv[0][1], uid, "accepted", 1).status_code == 200
    client.patch(f"/api/meetings/{uid}", headers=h, json={
        "start": {"date": "2026-01-15", "minute_of_day": 660},
        "end": {"date": "2026-01-15", "minute_of_day": 720},
        "operation_id": "op-in-" + uuid.uuid4().hex,
    })
    late = _respond(client, inv[1][1], uid, "accepted", 1)
    assert late.status_code == 409 and late.json()["detail"]["error"] == "STALE_TIME_REVISION"
    # b 再按 r2 接受
    assert _respond(client, inv[1][1], uid, "accepted", 2).status_code == 200
    att = client.get(f"/api/meetings/{uid}/attendance", headers=h).json()
    # a 因改期降级 needs_reanswer；只有 b 是新版的 accepted
    assert att["attendance_summary"]["needs_reanswer"] == 1
    assert att["attendance_summary"]["accepted"] == 1


def test_remove_then_readd_does_not_revive_accept(client):
    h, inv = _host_with_invitees(client, ["m"])
    (m_name, m), = inv
    r = _create(client, h, [m_name])
    uid = r.json()["meeting"]["meeting_uid"]
    assert _respond(client, m, uid, "accepted", 1).status_code == 200

    # 移出：撤销当前响应资格，状态 revoked
    rm = client.patch(f"/api/meetings/{uid}", headers=h, json={
        "remove_invitees": [m_name], "operation_id": "op-rm-" + uuid.uuid4().hex})
    assert rm.status_code == 200
    removed = client.get(f"/api/meetings/{uid}", headers=m).json()
    assert removed["my_seat"]["status"] == "removed"
    assert removed["my_seat"]["response"]["status"] == "revoked"
    # 被移出后不能再答复
    assert _respond(client, m, uid, "accepted", rm.json()["meeting"]["time_revision_no"]).status_code == 403

    # 重新加入：新 seat_epoch，旧接受不复活
    add = client.patch(f"/api/meetings/{uid}", headers=h, json={
        "add_invitees": [m_name], "operation_id": "op-add-" + uuid.uuid4().hex})
    assert add.status_code == 200
    re = client.get(f"/api/meetings/{uid}", headers=m).json()
    assert re["my_seat"]["status"] == "active"
    assert re["my_seat"]["seat_epoch"] == 2
    assert re["my_seat"]["response"]["status"] == "pending"  # 不复活旧 accepted
    att = client.get(f"/api/meetings/{uid}/attendance", headers=h).json()
    accepted_seats = [a for a in att["attendance"] if a["response"]["status"] == "accepted"]
    assert accepted_seats == []
    # 新身份需要显式重新接受
    assert _respond(client, m, uid, "accepted", re["meeting"]["time_revision_no"], expected=0).status_code == 200


def test_title_change_does_not_invalidate_time_response(client):
    h, inv = _host_with_invitees(client, ["n"])
    (n_name, n), = inv
    r = _create(client, h, [n_name])
    uid = r.json()["meeting"]["meeting_uid"]
    assert _respond(client, n, uid, "accepted", 1).status_code == 200

    upd = client.patch(f"/api/meetings/{uid}", headers=h, json={
        "title": "改标题后的同步会", "operation_id": "op-t-" + uuid.uuid4().hex})
    assert upd.status_code == 200
    assert upd.json()["meeting"]["time_revision_no"] == 2
    info = client.get(f"/api/meetings/{uid}", headers=n).json()
    # 改标题只产生新时间版本，通知时间答复仍有效
    assert info["my_seat"]["response"]["status"] == "accepted"
    assert info["meeting"]["title"] == "改标题后的同步会"


def test_cancel_makes_readonly_and_late_response_rejected(client):
    h, inv = _host_with_invitees(client, ["g"])
    (g_name, g), = inv
    r = _create(client, h, [g_name])
    uid = r.json()["meeting"]["meeting_uid"]
    assert _respond(client, g, uid, "accepted", 1).status_code == 200

    cancel = client.post(f"/api/meetings/{uid}/cancel", headers=h, json={
        "operation_id": "op-c-" + uuid.uuid4().hex})
    assert cancel.status_code == 200
    assert cancel.json()["meeting"]["status"] == "canceled"

    # 邀请只读：拒绝任何响应（含旧版本晚到的接受）
    late = _respond(client, g, uid, "accepted", 1)
    assert late.status_code == 409 and late.json()["detail"]["error"] == "MEETING_CANCELED_READ_ONLY"
    assert _my_response(client, g, uid)["status"] == "canceled"
    # 主办人也不能再改（只读）
    assert client.patch(f"/api/meetings/{uid}", headers=h, json={"title": "x"}).status_code == 409
    # 恢复须新建邀请：新会议号，旧答复不复活
    rec = client.post(f"/api/meetings/{uid}/recreate", headers=h, json={
        "operation_id": "op-rc-" + uuid.uuid4().hex})
    assert rec.status_code == 201
    new_uid = rec.json()["meeting"]["meeting_uid"]
    assert new_uid != uid
    assert rec.json()["meeting"]["restored_from_uid"] == uid
    newinfo = client.get(f"/api/meetings/{new_uid}", headers=g).json()
    assert newinfo["my_seat"]["response"]["status"] == "pending"  # 不复活
    # 旧邀请保持只读 canceled
    old = client.get(f"/api/meetings/{uid}", headers=h).json()
    assert old["meeting"]["status"] == "canceled"


def test_hidden_attendee_list_does_not_leak_identity(client):
    h, inv = _host_with_invitees(client, ["d1", "d2"])
    names = [n for n, _ in inv]
    r = _create(client, h, names, show_list=False)
    uid = r.json()["meeting"]["meeting_uid"]
    assert r.json()["meeting"]["show_attendee_list"] is False
    # 其中一人接受
    assert _respond(client, inv[0][1], uid, "accepted", 1).status_code == 200

    info = client.get(f"/api/meetings/{uid}", headers=inv[1][1]).json()
    assert info["attendee_list"] is None
    assert info["attendee_summary"] is None
    # 错误消息不泄露他人身份：非受邀者尝试答复 -> 通用 403，不含任何他人username
    outsider = _register(client, "out" + uuid.uuid4().hex[:5])
    err = _respond(client, outsider, uid, "accepted", 1)
    assert err.status_code == 403
    body = err.text
    for n in names:
        assert n not in body

    # 主办人可切换为显示名单
    upd = client.patch(f"/api/meetings/{uid}", headers=h, json={
        "show_attendee_list": True, "operation_id": "op-vis-" + uuid.uuid4().hex})
    assert upd.status_code == 200
    shown = client.get(f"/api/meetings/{uid}", headers=inv[1][1]).json()
    assert [u["username"] for u in shown["attendee_list"]] == names
    assert shown["attendee_summary"]["accepted"] == 1


def test_operation_idempotency_and_query_for_meetings(client):
    h, inv = _host_with_invitees(client, ["o"])
    (o_name, o), = inv
    op = "op-mk-" + uuid.uuid4().hex
    r1 = _create(client, h, [o_name], op=op)
    uid = r1.json()["meeting"]["meeting_uid"]
    r2 = _create(client, h, [o_name], op=op)  # 同号同载荷 -> 回放
    assert r2.status_code == 201 and r2.json()["meeting"]["meeting_uid"] == uid
    q = client.get(f"/api/operations/{op}", headers=h)
    assert q.status_code == 200 and q.json()["completed"] is True
    assert q.json()["response"]["meeting"]["meeting_uid"] == uid

    # 答复也幂等：同一 operation_id 重试返回同一结果，不新增历史
    rop = "op-resp-" + uuid.uuid4().hex
    a1 = _respond(client, o, uid, "accepted", 1, op=rop)
    a2 = _respond(client, o, uid, "accepted", 1, op=rop)
    assert a1.status_code == a2.status_code == 200
    hist = client.get(f"/api/meetings/{uid}", headers=o).json()["my_response_history"]
    assert len(hist) == 1


def test_projection_delete_is_not_decline(client):
    h, inv = _host_with_invitees(client, ["k"])
    (k_name, k), = inv
    r = _create(client, h, [k_name])
    uid = r.json()["meeting"]["meeting_uid"]
    assert _respond(client, k, uid, "accepted", 1).status_code == 200

    pr = client.post(f"/api/meetings/{uid}/projection", headers=k, json={
        "action": "create", "operation_id": "op-pj-" + uuid.uuid4().hex})
    assert pr.status_code == 200 and pr.json()["projection"]["state"] == "confirmed"

    # 删除投影 != 拒绝：答复仍为 accepted
    dele = client.post(f"/api/meetings/{uid}/projection", headers=k, json={
        "action": "delete", "operation_id": "op-pjd-" + uuid.uuid4().hex})
    assert dele.status_code == 200 and dele.json()["projection"] is None
    assert _my_response(client, k, uid)["status"] == "accepted"

    # 未接受前不得建占位（不会替人自动接受）
    h2, inv2 = _host_with_invitees(client, ["v"])
    (v_name, vv), = inv2
    r2 = _create(client, h2, [v_name])
    uid2 = r2.json()["meeting"]["meeting_uid"]
    blocked = client.post(f"/api/meetings/{uid2}/projection", headers=vv, json={
        "action": "create", "operation_id": "op-pj2-" + uuid.uuid4().hex})
    assert blocked.status_code == 409 and blocked.json()["detail"]["error"] == "PROJECTION_REQUIRES_ACCEPT"


def test_reschedule_moves_confirmed_projection_to_tentative(client):
    h, inv = _host_with_invitees(client, ["w"])
    (w_name, w), = inv
    r = _create(client, h, [w_name])
    uid = r.json()["meeting"]["meeting_uid"]
    assert _respond(client, w, uid, "accepted", 1).status_code == 200
    client.post(f"/api/meetings/{uid}/projection", headers=w, json={
        "action": "create", "operation_id": "op-pw-" + uuid.uuid4().hex})

    client.patch(f"/api/meetings/{uid}", headers=h, json={
        "start": {"date": "2026-01-16", "minute_of_day": 600},
        "end": {"date": "2026-01-16", "minute_of_day": 660},
        "operation_id": "op-w2-" + uuid.uuid4().hex})
    info = client.get(f"/api/meetings/{uid}", headers=w).json()
    assert info["projection"]["state"] == "tentative"
    # FIC-ALPHA 2026-01-16 为 epoch 后第 15 天，10:00 本地 = 15*1440+600，偏移 +60
    assert info["projection"]["start_utc_min"] == 15 * 1440 + 600 - 60
    assert info["my_seat"]["response"]["status"] == "needs_reanswer"


def test_projection_appears_in_invitee_grid_and_leaves_on_reschedule(client):
    """已接受会议投影到个人日历只读占位：出现在受邀者网格；改期后旧确定占位退出、新时间只待确认。"""
    h, inv = _host_with_invitees(client, ["z"])
    (z_name, z), = inv
    r = _create(client, h, [z_name], date="2026-01-20", start=600, end=660)
    uid = r.json()["meeting"]["meeting_uid"]
    assert _respond(client, z, uid, "accepted", 1).status_code == 200
    assert client.post(f"/api/meetings/{uid}/projection", headers=z, json={
        "action": "create", "operation_id": "op-gz-" + uuid.uuid4().hex}).status_code == 200

    grid = client.get("/api/calendar/grid", headers=z, params={
        "zone_id": "FIC-ALPHA", "start_date": "2026-01-20", "days": 1}).json()
    proj = grid["days_payload"][0]["projection_slices"]
    assert len(proj) == 1 and proj[0]["projection_state"] == "confirmed"
    assert proj[0]["start_utc_min"] == 19 * 1440 + 600 - 60
    # 占位没有混进日历事件列表
    assert not any(e["uid"].startswith("proj-") for e in grid["events"])

    client.patch(f"/api/meetings/{uid}", headers=h, json={
        "start": {"date": "2026-01-21", "minute_of_day": 600},
        "end": {"date": "2026-01-21", "minute_of_day": 660},
        "operation_id": "op-gz2-" + uuid.uuid4().hex})
    grid_old = client.get("/api/calendar/grid", headers=z, params={
        "zone_id": "FIC-ALPHA", "start_date": "2026-01-20", "days": 1}).json()
    assert grid_old["days_payload"][0]["projection_slices"] == []  # 旧确定占位退出
    grid_new = client.get("/api/calendar/grid", headers=z, params={
        "zone_id": "FIC-ALPHA", "start_date": "2026-01-21", "days": 1}).json()
    proj_new = grid_new["days_payload"][0]["projection_slices"]
    assert len(proj_new) == 1 and proj_new[0]["projection_state"] == "tentative"  # 新时间只待确认
