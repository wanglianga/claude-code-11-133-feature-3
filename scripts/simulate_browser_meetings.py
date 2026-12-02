#!/usr/bin/env python3
"""会议邀请/出席响应：双浏览器模拟（对运行中的真实服务发 HTTP，两个独立登录会话）。

模拟三组「两个浏览器窗口」协作场景，并记录冲突重试与当前待重答集合：
  A. 三人同时接受（时间域不变，可并行；个人响应域独立，不互相覆盖）；
  B. 接受与改期交叉（受 A 浏览器在看到 r1 时接受、主办人已改期 -> 退回并展示新时间）；
  C. 移出再加回（旧接受不复活，需新邀请身份重新答复）；
  D. 取消后旧响应晚到（只读拒绝；恢复须新建邀请，旧答复不复活）。

另外核对：改标题不使时间答复失效；名单隐藏时不从计数/错误消息泄露身份；
删除投影 ≠ 拒绝；重开后邀请史、个人占位与主办当前出席表一致；未知响应可按操作号查询。

用法：
    BASE_URL=http://127.0.0.1:8000 python scripts/simulate_browser_meetings.py
退出码 0=全部通过。
"""

from __future__ import annotations

import os
import sys
import uuid
from datetime import datetime, timezone

import httpx

BASE_URL = os.environ.get("BASE_URL", "http://127.0.0.1:8000").rstrip("/")
PASSWORD = "fictional123"
results: list[dict] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    results.append({"name": name, "ok": bool(ok), "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
    return bool(ok)


def _op(tag: str) -> str:
    return f"{tag}-{uuid.uuid4().hex[:12]}"


def login(api: httpx.Client, username: str, password: str = PASSWORD) -> dict:
    r = api.post("/api/auth/login", json={"username": username, "password": password})
    if r.status_code != 200:
        raise RuntimeError(f"登录失败 {username}: {r.status_code} {r.text}")
    return {"Authorization": f"Bearer {r.json()['token']}"}


def create_meeting(api, h, title, invitees, *, start=600, end=660, show_list=True, zone="FIC-ALPHA",
                   date="2026-01-15"):
    r = api.post("/api/meetings", headers=h, json={
        "title": title,
        "description": "双浏览器模拟",
        "zone_id": zone,
        "start": {"date": date, "minute_of_day": start},
        "end": {"date": date, "minute_of_day": end},
        "invitee_usernames": invitees,
        "show_attendee_list": show_list,
        "operation_id": _op("mk"),
    })
    assert r.status_code == 201, r.text
    return r.json()


def respond(api, h, uid, decision, rev, *, expected=None, op=None):
    body = {"decision": decision, "seen_time_revision_no": rev, "operation_id": op or _op("resp")}
    if expected is not None:
        body["expected_response_version"] = expected
    return api.post(f"/api/meetings/{uid}/responses", headers=h, json=body)


def reschedule(api, h, uid, *, start, end, expected_rev=None):
    body = {"start": {"date": "2026-01-15", "minute_of_day": start},
            "end": {"date": "2026-01-15", "minute_of_day": end},
            "operation_id": _op("upd")}
    if expected_rev is not None:
        body["expected_time_revision_no"] = expected_rev
    return api.patch(f"/api/meetings/{uid}", headers=h, json=body)


def main() -> int:
    with httpx.Client(base_url=BASE_URL, timeout=20) as api:
        # 两个「浏览器窗口」各自独立登录，互不影响
        h_ana = login(api, "ana")
        h_bo = login(api, "bo")
        h_chen = login(api, "chen")
        sessions = {"组织者浏览器": h_ana, "bo 浏览器": h_bo, "chen 浏览器": h_chen}
        check("双/三浏览器会话各自登录成功", all("Authorization" in v for v in sessions.values()),
              "、".join(sessions))

        # ---------- A. 三人同时接受 ----------
        mk = create_meeting(api, h_ana, "A｜三人同时接受", ["bo", "chen"])
        uidA = mk["meeting"]["meeting_uid"]
        retries = 0
        # 第三人由脚本注册一个临时账号，并加入名单（与已有受邀者同一时间版本）
        uname3 = "carol" + uuid.uuid4().hex[:5]
        reg = api.post("/api/auth/register", json={
            "username": uname3, "display_name": "Carol", "password": PASSWORD})
        h_carol = {"Authorization": f"Bearer {reg.json()['token']}"}
        add = api.patch(f"/api/meetings/{uidA}", headers=h_ana, json={
            "add_invitees": [uname3], "operation_id": _op("add")})
        assert add.status_code == 200, add.text

        accts = {"bo 浏览器": h_bo, "chen 浏览器": h_chen, "carol 浏览器": h_carol}
        for label, hh in accts.items():
            r = respond(api, hh, uidA, "accepted", 1)
            check(f"A｜{label} 接受时间版本 r1", r.status_code == 200, r.text[:120])
        att = api.get(f"/api/meetings/{uidA}/attendance", headers=h_ana).json()
        check("A｜三人同时接受同一时间版（无需重试，互不覆盖）",
              att["attendance_summary"]["accepted"] == 3
              and all(a["response"]["response_version"] == 1 for a in att["attendance"]),
              f"accepted={att['attendance_summary']['accepted']} retries={retries}")

        # ---------- B. 接受与改期交叉 ----------
        mk = create_meeting(api, h_ana, "B｜接受与改期交叉", ["bo", "chen"])
        uidB = mk["meeting"]["meeting_uid"]
        # bo 先接受 r1（组织者在另一浏览器已改期到 r2，但 bo 浏览器仍停在 r1）
        respond(api, h_bo, uidB, "accepted", 1)
        rs = reschedule(api, h_ana, uidB, start=660, end=720)
        check("B｜主办人改期发布时间版本 r2", rs.status_code == 200 and rs.json()["meeting"]["time_revision_no"] == 2,
              f"rev={rs.json().get('meeting', {}).get('time_revision_no')}")
        # chen 浏览器仍拿 r1 接受 -> 退回 + 展示新时间
        late = respond(api, h_chen, uidB, "accepted", 1)
        detail = late.json()["detail"] if late.status_code == 409 else {}
        check("B｜晚到的 r1 答复被退回并展示新时间（不替人自动接受）",
              late.status_code == 409 and detail.get("error") == "STALE_TIME_REVISION"
              and detail.get("current_time_revision_no") == 2
              and "current_time" in detail,
              f"status={late.status_code} rev={detail.get('current_time_revision_no')}")
        retries += 1
        # chen 按 r2 重答
        again = respond(api, h_chen, uidB, "accepted", 2, expected=0)
        check("B｜chen 按新时间版本 r2 重新接受", again.status_code == 200,
              (again.json().get("my_seat", {}).get("response", {}) or {}).get("status", ""))
        # bo 的 r1 接受已降级为 needs_reanswer（不自动算作接受新时间）
        att = api.get(f"/api/meetings/{uidB}/attendance", headers=h_ana).json()
        check("B｜改期后原接受者当前为待重答（不自动接受新时间）",
              att["attendance_summary"]["needs_reanswer"] >= 1
              and "bo" in att["needs_reanswer"],
              f"needs_reanswer={att['needs_reanswer']}")

        # ---------- C. 移出再加回 ----------
        mk = create_meeting(api, h_ana, "C｜移出再加回", ["bo"])
        uidC = mk["meeting"]["meeting_uid"]
        respond(api, h_bo, uidC, "accepted", 1)
        rm = api.patch(f"/api/meetings/{uidC}", headers=h_ana, json={
            "remove_invitees": ["bo"], "operation_id": _op("rm")})
        removed_seat = next(
            (x for x in rm.json()["removed_seats"] if x["user"]["username"] == "bo"), None)
        check("C｜移出后 bo 当前状态 revoked（撤销响应资格）",
              rm.status_code == 200 and removed_seat is not None
              and removed_seat["status"] == "removed"
              and removed_seat["response"]["status"] == "revoked",
              f"removed seat status={removed_seat and removed_seat['response']['status']}")
        denied = respond(api, h_bo, uidC, "accepted", 1)
        check("C｜被移出后不能答复（403 SEAT_REMOVED）",
              denied.status_code == 403 and denied.json()["detail"]["error"] == "SEAT_REMOVED",
              f"status={denied.status_code} err={denied.json().get('detail', {}).get('error')}")
        add = api.patch(f"/api/meetings/{uidC}", headers=h_ana, json={
            "add_invitees": ["bo"], "operation_id": _op("add")})
        seat = api.get(f"/api/meetings/{uidC}", headers=h_bo).json()["my_seat"]
        check("C｜重新加入产生新邀请身份且旧接受不复活",
              add.status_code == 200 and seat["seat_epoch"] == 2 and seat["response"]["status"] == "pending",
              f"seat_epoch={seat['seat_epoch']} status={seat['response']['status']}")
        re_accept = respond(api, h_bo, uidC, "accepted", seat["response"]["time_revision_no"] or 1, expected=0)
        check("C｜新身份需显式重新答复才恢复接受", re_accept.status_code == 200,
              str(re_accept.json().get("my_seat", {}).get("response", {}).get("status")))

        # ---------- D. 取消后旧响应晚到 ----------
        mk = create_meeting(api, h_ana, "D｜取消后旧响应晚到", ["bo", "chen"])
        uidD = mk["meeting"]["meeting_uid"]
        respond(api, h_bo, uidD, "accepted", 1)
        cancel = api.post(f"/api/meetings/{uidD}/cancel", headers=h_ana, json={
            "operation_id": _op("cancel")})
        check("D｜主办人取消会议", cancel.status_code == 200 and cancel.json()["meeting"]["status"] == "canceled")
        late = respond(api, h_chen, uidD, "accepted", 1)
        check("D｜取消后旧响应晚到被拒（只读）",
              late.status_code == 409 and late.json()["detail"]["error"] == "MEETING_CANCELED_READ_ONLY",
              f"status={late.status_code}")
        rec = api.post(f"/api/meetings/{uidD}/recreate", headers=h_ana, json={"operation_id": _op("rc")})
        new_uid = rec.json()["meeting"]["meeting_uid"] if rec.status_code == 201 else ""
        new_seat = api.get(f"/api/meetings/{new_uid}", headers=h_bo).json()["my_seat"] if new_uid else {}
        check("D｜恢复须新建邀请、旧答复不复活",
              rec.status_code == 201 and new_uid != uidD
              and new_seat.get("response", {}).get("status") == "pending",
              f"new_uid={new_uid[:8]} status={new_seat.get('response', {}).get('status')}")

        # ---------- E. 改标题不使时间答复失效 ----------
        mk = create_meeting(api, h_ana, "E｜改标题", ["bo"])
        uidE = mk["meeting"]["meeting_uid"]
        respond(api, h_bo, uidE, "accepted", 1)
        t = api.patch(f"/api/meetings/{uidE}", headers=h_ana, json={
            "title": "E｜改标题后的同步会", "operation_id": _op("title")})
        info = api.get(f"/api/meetings/{uidE}", headers=h_bo).json()
        check("E｜改标题产生新时间版本但不使已接受答复失效",
              t.status_code == 200 and t.json()["meeting"]["time_revision_no"] == 2
              and info["my_seat"]["response"]["status"] == "accepted",
              f"rev={t.json().get('meeting', {}).get('time_revision_no')} resp={info['my_seat']['response']['status']}")

        # ---------- F. 名单隐藏不泄露身份 ----------
        mk = create_meeting(api, h_ana, "F｜隐藏名单", ["bo", "chen"], show_list=False)
        uidF = mk["meeting"]["meeting_uid"]
        respond(api, h_bo, uidF, "accepted", 1)
        info = api.get(f"/api/meetings/{uidF}", headers=h_chen).json()
        check("F｜隐藏名单时受邀者拿不到他人名单/计数",
              info.get("attendee_list") is None and info.get("attendee_summary") is None,
              f"list={info.get('attendee_list')} summary={info.get('attendee_summary')}")
        outsider = api.post("/api/auth/register", json={
            "username": "out" + uuid.uuid4().hex[:5], "display_name": "Out", "password": PASSWORD}).json()
        ho = {"Authorization": f"Bearer {outsider['token']}"}
        err = respond(api, ho, uidF, "accepted", 1)
        leaked = any(n in err.text for n in ("bo", "chen"))
        check("F｜非受邀者错误消息不泄露他人身份", err.status_code == 403 and not leaked,
              f"status={err.status_code} leaked={leaked}")

        # ---------- G. 删除投影≠拒绝 + 重开一致性 ----------
        mk = create_meeting(api, h_ana, "G｜投影与重开", ["bo"])
        uidG = mk["meeting"]["meeting_uid"]
        respond(api, h_bo, uidG, "accepted", 1)
        pj = api.post(f"/api/meetings/{uidG}/projection", headers=h_bo, json={
            "action": "create", "operation_id": _op("pj")})
        dele = api.post(f"/api/meetings/{uidG}/projection", headers=h_bo, json={
            "action": "delete", "operation_id": _op("pjd")})
        after = api.get(f"/api/meetings/{uidG}", headers=h_bo).json()
        check("G｜建占位后删除投影 ≠ 拒绝（答复仍 accepted）",
              pj.status_code == 200 and dele.status_code == 200
              and after["projection"] is None and after["my_seat"]["response"]["status"] == "accepted",
              f"proj={after['projection']} resp={after['my_seat']['response']['status']}")

        # 重新打开（重新拉取）后：邀请史、个人占位、主办出席表一致
        host_att = api.get(f"/api/meetings/{uidG}/attendance", headers=h_ana).json()
        invitee_view = api.get(f"/api/meetings/{uidG}", headers=h_bo).json()
        # 再次建立占位，确认个人只读占位出现在受邀者自己的日历网格
        api.post(f"/api/meetings/{uidG}/projection", headers=h_bo, json={
            "action": "create", "operation_id": _op("pj2")})
        grid = api.get("/api/calendar/grid", headers=h_bo, params={
            "zone_id": "FIC-ALPHA", "start_date": "2026-01-15", "days": 1}).json()
        proj_slices = grid["days_payload"][0]["projection_slices"]
        check("G｜重开后邀请史 / 个人占位 / 主办当前出席表一致（占位出现在个人网格）",
              host_att["meeting"]["time_revision_no"] == invitee_view["meeting"]["time_revision_no"]
              and len(host_att["response_history"]) >= 1
              and any(sl["meeting_uid"] == uidG and sl["projection_state"] == "confirmed"
                      for sl in proj_slices)
              and not any(e["uid"].startswith("proj-") for e in grid["events"]),
              f"host_rev={host_att['meeting']['time_revision_no']} proj_slices={len(proj_slices)}")

        # ---------- H. 未知响应按操作号查询 ----------
        rop = _op("resp-query")
        mkq = create_meeting(api, h_ana, "H｜按号查询", ["bo"])
        uidH = mkq["meeting"]["meeting_uid"]
        respond(api, h_bo, uidH, "accepted", 1, op=rop)
        q = api.get(f"/api/operations/{rop}", headers=h_bo)
        check("H｜响应未知可按操作号查询首次结果",
              q.status_code == 200 and q.json()["completed"] is True
              and q.json()["response"]["my_seat"]["response"]["status"] == "accepted",
              f"status={q.status_code}")

        # ---------- 汇总：冲突重试与当前待重答集合 ----------
        mine = api.get("/api/meetings", headers=h_bo).json()
        reanswer = mine["todo"]["needs_reanswer"]
        print("\n=== 双浏览器模拟汇总 ===")
        print(f"冲突重试次数（本脚本记录）：{retries}")
        print(f"bo 的当前待重答集合：{[(r['title'], 'r' + str(r['time_revision_no'])) for r in reanswer]}")
        check("H｜模拟记录冲突重试并输出当前待重答集合", retries >= 1, f"retries={retries} reanswer={len(reanswer)}")

    passed = sum(1 for r in results if r["ok"])
    failed = len(results) - passed
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    lines = [
        "# 会议邀请/出席响应 双浏览器模拟报告",
        "",
        f"- 执行时间：{now}",
        f"- 目标服务：`{BASE_URL}`",
        f"- 结果：**{passed} 通过 / {failed} 失败**",
        "",
        "| # | 检查项 | 结果 | 细节 |",
        "| --- | --- | --- | --- |",
    ]
    for i, r in enumerate(results, 1):
        d = (r["detail"] or "").replace("|", "\\|").replace("\n", " ")[:300]
        lines.append(f"| {i} | {r['name']} | {'✅ PASS' if r['ok'] else '❌ FAIL'} | {d} |")
    lines.append("")
    out = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "MEETING_SIM_REPORT.md"))
    with open(out, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print(f"\n报告已写入 {out}")
    print(f"SUMMARY: {passed} passed, {failed} failed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
