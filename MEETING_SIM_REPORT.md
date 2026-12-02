# 会议邀请/出席响应 双浏览器模拟报告

- 执行时间：2026-12-02 10:10:17 UTC
- 目标服务：`http://127.0.0.1:8000`
- 结果：**23 通过 / 0 失败**

| # | 检查项 | 结果 | 细节 |
| --- | --- | --- | --- |
| 1 | 双/三浏览器会话各自登录成功 | ✅ PASS | 组织者浏览器、bo 浏览器、chen 浏览器 |
| 2 | A｜bo 浏览器 接受时间版本 r1 | ✅ PASS | {"role":"invitee","meeting":{"zone_id":"FIC-ALPHA","start_utc_min":20700,"end_utc_min":20760,"start_local_label":"2026-0 |
| 3 | A｜chen 浏览器 接受时间版本 r1 | ✅ PASS | {"role":"invitee","meeting":{"zone_id":"FIC-ALPHA","start_utc_min":20700,"end_utc_min":20760,"start_local_label":"2026-0 |
| 4 | A｜carol 浏览器 接受时间版本 r1 | ✅ PASS | {"role":"invitee","meeting":{"zone_id":"FIC-ALPHA","start_utc_min":20700,"end_utc_min":20760,"start_local_label":"2026-0 |
| 5 | A｜三人同时接受同一时间版（无需重试，互不覆盖） | ✅ PASS | accepted=3 retries=0 |
| 6 | B｜主办人改期发布时间版本 r2 | ✅ PASS | rev=2 |
| 7 | B｜晚到的 r1 答复被退回并展示新时间（不替人自动接受） | ✅ PASS | status=409 rev=2 |
| 8 | B｜chen 按新时间版本 r2 重新接受 | ✅ PASS | accepted |
| 9 | B｜改期后原接受者当前为待重答（不自动接受新时间） | ✅ PASS | needs_reanswer=['bo'] |
| 10 | C｜移出后 bo 当前状态 revoked（撤销响应资格） | ✅ PASS | removed seat status=revoked |
| 11 | C｜被移出后不能答复（403 SEAT_REMOVED） | ✅ PASS | status=403 err=SEAT_REMOVED |
| 12 | C｜重新加入产生新邀请身份且旧接受不复活 | ✅ PASS | seat_epoch=2 status=pending |
| 13 | C｜新身份需显式重新答复才恢复接受 | ✅ PASS | accepted |
| 14 | D｜主办人取消会议 | ✅ PASS |  |
| 15 | D｜取消后旧响应晚到被拒（只读） | ✅ PASS | status=409 |
| 16 | D｜恢复须新建邀请、旧答复不复活 | ✅ PASS | new_uid=d0fdee9d status=pending |
| 17 | E｜改标题产生新时间版本但不使已接受答复失效 | ✅ PASS | rev=2 resp=accepted |
| 18 | F｜隐藏名单时受邀者拿不到他人名单/计数 | ✅ PASS | list=None summary=None |
| 19 | F｜非受邀者错误消息不泄露他人身份 | ✅ PASS | status=403 leaked=False |
| 20 | G｜建占位后删除投影 ≠ 拒绝（答复仍 accepted） | ✅ PASS | proj=None resp=accepted |
| 21 | G｜重开后邀请史 / 个人占位 / 主办当前出席表一致（占位出现在个人网格） | ✅ PASS | host_rev=1 proj_slices=1 |
| 22 | H｜响应未知可按操作号查询首次结果 | ✅ PASS | status=200 |
| 23 | H｜模拟记录冲突重试并输出当前待重答集合 | ✅ PASS | retries=1 reanswer=1 |
