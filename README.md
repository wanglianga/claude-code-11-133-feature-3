# 虚构时区多时区日历（React + TypeScript + FastAPI + PostgreSQL）

跨地区团队安排会议的多时区日历应用。所有时区**完全依据随项目提供的虚构偏移表**
[`tz/offset_table.json`](tz/offset_table.json)，不读取/猜测浏览器时区；事件以
**UTC 整数分钟**与创建时区落库，区间左闭右开、终点严格晚于起点；显示时区切换
只改变投影。支持建日历、创建/拖拽单次会议、日/周视图、冲突提示、区间分栏布局、
零解拒绝与两解显式选择、乐观修订与 operation_id 幂等查询。账号为本地虚构账号，
不接真实邮箱。

**会议邀请与出席响应**是本次新增的核心能力：主办人控制标题、起止与受邀名单，
每位受邀者只能答复自己（待定 / 接受 / 拒绝），**所有响应都绑定所见的会议时间版本**。
服务端采用**分域修订协议**（时间域 / 参与域 / 个人响应域）：改期后旧答复保历史、
当前降为「待重答」，改标题不使时间答复失效；移出名单即撤销当前响应资格、重新加入
另发新邀请身份（旧接受不复活）；取消后邀请只读、恢复须新建邀请。详见
[§5.1](#51-会议邀请--出席响应协议分域修订)。

---

## 1. 一键启动（Docker Compose，推荐验收方式）

要求：Docker / Docker Compose v2。

```bash
cd /workspace/133-feature-3   # 仓库根目录（含 docker-compose.yml）
docker compose up --build
```

启动后：

| 服务 | 地址 | 说明 |
| --- | --- | --- |
| 前端（nginx 静态站 + `/api` 反代） | http://localhost:8080 | 应用入口 |
| 后端 FastAPI | http://localhost:8000 | 健康检查 `/api/health` |
| OpenAPI / Swagger UI | http://localhost:8000/docs | 全栈项目亦自带可运行文档 |
| PostgreSQL 18 | 容器内网 `db:5432` | 数据卷 `ftc_pgdata`；默认**不发布**宿主 5432，避免与本机已有 PG 冲突 |

后端容器入口会等待数据库健康、自动执行**幂等种子**（演示账号 + 题目场景数据），
然后启动 uvicorn。停止：`docker compose down`（加 `-v` 会清空数据卷）。

> 构建源已配置国内镜像：pip 走清华源、npm 走 npmmirror、Maven 不涉及。

---

## 2. 测试账号（本地虚构账号，密码均为 `fictional123`）

| 账号 | 显示名 | 内容 |
| --- | --- | --- |
| `ana` | Ana（跨区组织者） | 2 个日历、16 个种子事件，含全部题目场景（早晚密会组、贯穿长会、重复时刻双实例、跨午夜、跨区对照、今日会议）；并**主办 1 个种子会议邀请**「种子邀请｜跨区季度同步」 |
| `bo` | Bo（成员） | 1 个日历、2 个 FIC-GAMMA 事件；在种子邀请中**已接受** |
| `chen` | Chen（成员） | 1 个日历、1 个 FIC-DELTA 事件；在种子邀请中**待答复** |

也可以在登录页切换到「注册本地账号」创建新账号（用户名仅字母数字 `_.\-`，
密码 ≥6 位；注册即自动获得「我的日历」）。

**验收推荐路径**：用 `ana / fictional123` 登录 → 点右上角
「🎯 跳转 2026-01-01 锚点场景」（自动切到日视图 + `FIC-ALPHA` + 展开布局诊断）：

- 时间轴上可见红色斜纹 **不存在时段 03:00–04:00（本地 [180,240)）** 与橙色斜纹
  **重复时段 06:00–07:00（本地 [360,420)）**；
- 06:10–06:40 有两张同钟面的块：`A1 …选「早一次」`（UTC 250–280，偏移 +120）
  与 `A2 …选「晚一次」`（UTC 310–340，偏移 +60），它们在钟面投影上同格、
  被分栏算法分到不同列，互不遮挡；
- 贯穿长会「【贯穿长会】跨地区全天对齐会」UTC [0,1380) 桥接全天，
  当日布局为**单个冲突连通组、组宽 4 列**；早间 6 场、晚间 4 场密会按
  `(起点, 终点, 事件号)` 排序逐项取最小可用列；
- 跨午夜交接会 X1（23:30–次日 00:30）在 01-01 与 01-02 各有一个切片，
  两片指向同一 `uid`，UTC 在第 1380 分钟无缝拼接；
- 拖动任意会议块上下移动：开始时刻改变、**UTC 持续分钟数保持**，
  底部诊断面板记录重排片段与范围；拖动块底边可改结束时间（重新反解并核正时长）；
  若拖拽落点落在 06:00–07:00 重复窗口，同样会弹出「早一次/晚一次」选择框，
  明确选择后才提交（不会静默替你选解）；
- 空白网格按住拖出时间段 → 弹窗；把时间改成 `03:30` 会报「零解不存在」且禁止保存；
  改成 `06:30` 会出现「早一次 / 晚一次」两张候选卡，必须明确选择；
- 编辑弹窗左下角有「删除会议」（带确认与预期修订），删除后该事件所有日切片消失、
  详情接口 404，可对照 `scripts/verify_scenarios.py` 的删桥接长会一致性检查。

**会议邀请/出席响应验收路径**（用两个浏览器窗口并排，分别登录 `ana` 与 `bo`）：

- 任一端点右上角「✉️ 会议邀请」打开面板；`ana` 的「我组织的」可看到种子邀请
  「种子邀请｜跨区季度同步（Ana 主办）」——`bo` 已接受、`chen` 待定；
- `ana` 端「改期」（把开始/结束改为新钟面时间）→ 发布新时间版本 r2，出席表里
  `bo` 由「已接受」变为 **待重答**（不会自动算作接受了新时间），`chen` 若用旧版
  r1 答复会被 **退回并展示新时间**，未记录、也不替人自动接受；
- `ana` 端移出 `chen` 再「邀请/再加回」→ `chen` 获得新的邀请身份（第 2 次受邀），
  旧接受不复活，需重新显式接受；
- `ana` 端「取消会议」→ 邀请只读，`chen` 晚到的旧响应被拒；「恢复：新建邀请」
  生成新会议号，旧答复不复活；
- 右侧「待办与占位」列出**当前待重答集合**、待答复、我的只读占位；受邀者「接受」
  后可「投影到我的日历（只读）」，改期后旧确定占位退出、新时间只显示待确认。

---

## 3. 本地开发启动（本工作区已实际执行的方式）

容器内预装运行时：Python 3.12.10（`/opt/python-3.12/bin/python3`）、
Node 22.14 / npm 10.9.2（`/opt/node-22/bin/node`、`/opt/node-22/bin/npm`）、
PostgreSQL 18（`127.0.0.1:5432`，库/用户/密码均为 `ccdev`，库 `ccdev` 已存在）。

### 3.1 后端（FastAPI + SQLAlchemy + PostgreSQL）

```bash
cd /workspace/133-feature-3/backend

# 首次：创建项目专用 venv 并安装依赖（仓库内已建好 .venv 且依赖已装，可跳过）
/opt/python-3.12/bin/python3 -m venv ../.venv
../.venv/bin/pip install -r requirements.txt

# 初始化表结构并写入幂等种子（对 ccdev 库）
../.venv/bin/python -m app.seed
# 如需重建演示账号数据：../.venv/bin/python -m app.seed --reset

# 启动 API（http://127.0.0.1:8000，文档 /docs）
../.venv/bin/uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

可用环境变量覆盖：`DATABASE_URL`（默认
`postgresql+psycopg://ccdev:ccdev@127.0.0.1:5432/ccdev`）、
`TZ_TABLE_PATH`（默认自动定位仓库根 `tz/offset_table.json`）、`CORS_ORIGINS`。

### 3.2 前端（React 18 + TypeScript + Vite）

```bash
cd /workspace/133-feature-3/frontend

# 安装依赖（node_modules 已安装；若 npm 缓存目录 /home/node/.npm 因属主问题报 EACCES，
# 改用可写缓存：npm_config_cache=/tmp/npm-cache npm install）
/opt/node-22/bin/npm install

# 开发服务器 http://127.0.0.1:5173 ，/api 自动代理到 127.0.0.1:8000
/opt/node-22/bin/npm run dev

# 类型检查 + 生产构建（产物 frontend/dist）
/opt/node-22/bin/npm run build
```

生产形态也可用任意静态服务器托管 `frontend/dist`，并把 `/api` 反代到后端
（容器镜像已内置 nginx 配置 `frontend/nginx.conf`）。

---

## 4. 验证方式与实际执行结论

> 以下命令均在本容器内**实际运行过**，结论为真实输出；完整逐项报告见
> [`VERIFICATION_REPORT.md`](VERIFICATION_REPORT.md)（由脚本生成）。

### 4.1 后端自动化测试（41 项全部通过）

```bash
cd /workspace/133-feature-3/backend
DATABASE_URL=postgresql+psycopg://ccdev:ccdev@127.0.0.1:5432/ccdev_test \
  ../.venv/bin/python -m pytest tests/ -q
# 结果：41 passed
```

`tests/` 覆盖：偏移表两个锚点的精确反解（`[180,240)` 零解、
`[360,420)` 两解 UTC 270/330）、覆盖范围外不回退、跨午夜切片 UTC↔本地一致性、
布局排序/最小可用列/半开边界/组宽/删桥拆组/拖动重排、API 全流程
（注册登录、零解 422、两解 409+候选、修订冲突 409 不覆盖、operation_id
幂等回放与按号查询、拖动保时长、跨午夜两片、切时区投影不变、冲突不拒绝、
跨账号隔离）、种子场景与删除桥接长会一致性。测试使用独立库 `ccdev_test`，
每用例清表。

`tests/test_meetings.py`（新增 12 项）覆盖会议邀请分域修订协议：改期后原接受者
当前降为 needs_reanswer；不同同事答复互不覆盖（个人响应版本独立递增）；三人同时
接受同一时间版；接受与改期交叉时旧版答复被退回并展示新时间；移出再加回旧接受不复活；
取消后旧响应晚到被拒且恢复须新建邀请；改标题不使时间答复失效；名单隐藏时不泄露身份；
删除投影 ≠ 拒绝；占位出现在受邀者网格、改期后旧确定占位退出且新时间仅待确认；
operation_id 幂等与按号查询。

### 4.2 前端核心逻辑测试与构建（11 项全部通过）

```bash
cd /workspace/133-feature-3/frontend
./node_modules/.bin/vitest run      # 结果：Test Files 2 passed，Tests 12 passed
./node_modules/.bin/tsc --noEmit    # 结果：0 error
./node_modules/.bin/vite build      # 结果：built，dist 产出 index.html + assets
```

TS 引擎是 Python 引擎的同语义镜像，测试直接读取仓库根同一份
`tz/offset_table.json`，钉住锚点事实与布局拓扑；布局测试额外断言
「同一连通组内每条片段的渲染列分母 `cols` 必须等于组宽」并模拟渲染矩形
校验垂直交叠片段水平不重叠（回归曾出现先处理片段用未定型列数导致长会
全宽覆盖、A1/A2 重叠的问题）。

### 4.3 端到端场景脚本（对运行中的真实服务发 HTTP，37 项全部通过）

先按 3.1 启动后端并确保已 `python -m app.seed`，然后：

```bash
cd /workspace/133-feature-3
.venv/bin/python scripts/verify_scenarios.py
# 结果：SUMMARY: 37 passed, 0 failed；报告写入 VERIFICATION_REPORT.md
# 对 Docker/nginx 验收：BASE_URL=http://localhost:8080 .venv/bin/python scripts/verify_scenarios.py
```

脚本实测：锚点反解接口数值；种子日 13 切片/单组宽 4/零遮挡；A1/A2 保存的
实际 UTC；跨午夜两片在 1380 拼接；Alpha/Beta 投影差异而 UTC 不变；
临时拓扑上拖动 +60 分钟时长保持、拖动改结束后时长核正（60→105）、
逐列校验无遮挡并记录重排键；零解 422、两解 409 带候选、选早/晚写入 270/330；
预期修订匹配成功、旧修订 409 且标题不被覆盖；operation_id 重试回放同一 uid、
`GET /api/operations/{id}` 可查首次结果、同号不同载荷 409；删除桥接长会后
404、分组由 2 拆为 3 且零遮挡、剩余分片 UTC 全部落在事件记录内、跨午夜两片
一致；临时日历级联清理（跑完库内仍为 3 用户/4 日历/19 种子事件）。

### 4.4 会议邀请双浏览器模拟（对运行中的真实服务发 HTTP，23 项全部通过）

两个/三个独立登录会话模拟多个浏览器窗口协作（`ana` 主办、`bo`/`chen` 受邀、
脚本临时注册 `carol` 凑三人）：

```bash
cd /workspace/133-feature-3
PYTHONPATH=backend .venv/bin/python scripts/simulate_browser_meetings.py
# 结果：SUMMARY: 23 passed, 0 failed；报告写入 MEETING_SIM_REPORT.md
# 经 Docker/nginx：BASE_URL=http://localhost:8080 PYTHONPATH=backend .venv/bin/python scripts/simulate_browser_meetings.py
```

> 模拟会在**目标库**临时创建会议与临时账号（如 carol），用于多窗口协作。若想保留
> 干净的演示数据，请对独立测试库实例运行（例如用 `DATABASE_URL=…/ccdev_test`
> 另起一个 uvicorn 端口，再 `BASE_URL=http://127.0.0.1:8011` 运行），或之后清空数据卷
> `docker compose down -v` 重新 `up`（入口会自动幂等种子）。

实测场景与记录：**三人同时接受**同一时间版本 r1（个人响应版本均为 1、互不覆盖）；
**接受与改期交叉**（chen 的 r1 晚到接受被 409 `STALE_TIME_REVISION` 退回并展示新时间
r2，bo 的原接受降为待重答）；**移出再加回**（bo 第 2 次受邀身份、旧接受不复活，
被移出期间答复返回 403 `SEAT_REMOVED`）；**取消后旧响应晚到**被 409
`MEETING_CANCELED_READ_ONLY` 拒绝、恢复生成新会议号且旧答复不复活。脚本最终打印
**冲突重试次数**（本例 1 次）与 `bo` 的**当前待重答集合**，并核对改标题不失效、
名单隐藏不泄露身份、删除投影 ≠ 拒绝、重开后邀请史/个人占位/主办出席表一致、
未知响应可按操作号查询。

### 4.5 浏览器交互说明

本容器内没有可用的无头浏览器，因此**未执行真实鼠标点击的浏览器自动化**；
UI 的正确性由 `tsc` 严格类型检查、生产构建、Vite dev 服务与 `/api` 代理冒烟、
前后端同构的引擎/布局单测（12 项，含「组内 cols 必须统一为组宽、渲染矩形
两两不重叠」回归）、用真实服务网格数据驱动前端布局的一次性探针（结果与后端
Python 报告逐键一致：L=0/4、A1=1/4、A2=2/4）以及 37 项 HTTP E2E 共同保证。
独立代码审查曾发现前端布局镜像在组宽定型前写入 `cols` 导致长会全宽覆盖、
A1/A2 重叠的 P0 缺陷，已修复并由上述回归测试与探针锁定。建议验收方按第 2 节
路径在浏览器中手工拖拽确认（交互代码位于
`frontend/src/components/DayColumn.tsx`、`EventModal.tsx`、
`AmbiguousChoiceDialog.tsx`）。

**会议邀请面板的浏览器交互**同样未做真实鼠标点击自动化：`MeetingPanel.tsx`
只做视图切换与表单→API 调用，全部协议判定（时间版本过期、个人响应版本冲突、
取消只读、移人资格、名单隐藏）都由后端 `meeting_service.py` 在测试与
双浏览器 HTTP 模拟（4.4，23 项）中实际执行；前端构建通过 `tsc` 严格类型检查。
建议按第 2 节两个浏览器窗口路径手工验证。

---

## 5. 时区与布局模型（题目要点的实现位置）

- **唯一偏移表**：[`tz/offset_table.json`](tz/offset_table.json)。坐标为自
  `epoch_utc=2026-01-01T00:00Z` 起算的 UTC 整数分钟；段为左闭右开
  `[start_utc_min, end_utc_min)`，`offset_min` 为整数分钟偏移；
  本地墙钟坐标 `local = utc + offset`。
  - `FIC-ALPHA`：`[-720,120) +60`、`[120,300) +120`（UTC 120 跳变，
    本地 `[180,240)` 空缺）、`[300,1058400) +60`（UTC 300 回拨，
    本地 `[360,420)` 重复，390 → UTC 270/+120 与 330/+60）。
  - 另有 `FIC-BETA`（+420 恒定）、`FIC-GAMMA`（-300 恒定）、
    `FIC-DELTA`（600/1200 双跳变）。覆盖范围外抛 `OutOfCoverage`，
    前后端均不回退浏览器时区。
- **反解语义**（`backend/app/tzengine.py` 与 `frontend/src/core/tz.ts` 同构）：
  对每个偏移段求墙钟区间包含关系；0 解 → `422 LOCAL_TIME_NONEXISTENT`；
  2 解且未选择 → `409 LOCAL_TIME_AMBIGUOUS` 并返回候选；
  前端弹窗提供「早一次/晚一次」显式选择，保存所选实际 UTC。
- **存储**：`events` 表保存 `uid`（唯一身份）、数值 `id`（事件号）、
  `start_utc_min/end_utc_min/duration_min`（BigInteger 整数分钟，
  CHECK 由服务层保证 end>start）、`created_zone_id`、`revision`。
- **切片**：`slice_event_to_day` 按显示区本地日界把事件投影拆分；
  跨午夜产生多日切片、同一 `uid`；每个几何片段的 UTC 端点随墙钟裁剪严格反推，
  保证 `local - utc = offset` 一致；回拨导致同一日内两段投影保留在同一
  slice 的 `geometry` 中。`GET /api/calendar/grid?zone_id=&start_date=&days=`
  返回每日 `slices`、异常带 `anomalies`、服务端布局报告与 UTC 冲突对。
- **分栏布局**（`backend/app/layout.py` / `frontend/src/core/layout.ts`）：
  半开交叠 `a.start < b.end && b.start < a.end`（end==next.start 不交叠）；
  交叠图并查集得到冲突连通组；组内按 `(start, end, event_no, key)` 排序，
  逐项取最小可用列（某列末段终点 ≤ 当前起点即可复用）；组列宽 = 贪心列数
  = 最大同时占用；`validate_layout_no_occlusion` 校验同列不遮挡与列数一致；
  `relayout_diff` 记录拖动/删桥前后列、组与几何变化。前端采用
  「每日全算、拖动后整日重排」路线（题目允许），诊断面板展示分组与重排范围。
- **冲突提示**：创建/编辑/移动响应返回 `conflicts`，网格用 UTC 真实交叠对
  标记红色冲突块；冲突不拒绝保存。
- **并发与幂等**：写请求可带 `operation_id`（或 `X-Operation-Id` 头）；
  `operations` 表记录请求哈希与首次响应，同号同载荷回放、同号异载荷 409；
  响应未知时 `GET /api/operations/{operation_id}` 查询。编辑携带
  `expected_revision`，不匹配返回 `409 REVISION_CONFLICT` 与当前事件，
  不覆盖旧数据；前端弹窗据此提示并加载最新版本。

### 5.1 会议邀请 / 出席响应协议（分域修订）

实现位置：`backend/app/meeting_service.py`、`backend/app/routers/meetings.py`、
数据模型 `backend/app/models.py`（`Meeting*` 系列表），前端
`frontend/src/components/MeetingPanel.tsx`。

**选定的协议（分域修订）**：

- **时间域 `meeting_time_revisions`**：标题/描述/起止的每次内容变更生成一个
  不可变的时间版本，带 `revision_no` 与只看起止的 `time_window_key`。
  改标题产生新时间版本，但 `time_window_key` 不变，故既有**时间答复不失效**；
  真改期则 `time_window_key` 改变。
- **参与域 `meeting_participation_revisions`**：名单增减、取消、恢复生成共享的
  参与版本；被移出的 `seat` 置 `removed`，重新加入创建**新 seat**
  （`seat_epoch + 1`，即新的邀请身份），旧接受不会复活。
- **个人响应域 `meeting_response_revisions`**：每位受邀者自己的 `response_version`
  独立递增，只追加、不覆盖；不同同事并发答复互不影响。
- **答复跨域资格核验**（`respond()` 在短事务内 `FOR UPDATE`）：① 邀请未取消
  ② seat 仍 active ③ 所见 `seen_time_revision_no` 的 `time_window_key` 仍等于
  当前（否则 409 `STALE_TIME_REVISION` 并回带新时间）④ `expected_response_version`
  匹配（否则 409 `RESPONSE_VERSION_CONFLICT`）。任一不满足即退回，**绝不替人自动接受**。
  → 同一时间版内多人可**并行接受**（时间域不变、各自个人域独立），无需重试；
  时间版一变、移人或取消则必须重新核验资格，而不是只看个人响应号。
- **改期**：旧答复原样保留历史，当前答复降级为 `needs_reanswer`（待重答），
  个人占位由「确定」改为「待确认」（新时间只显示待确认，不会同时占两个确定会议）。
- **取消**：状态 `canceled`，全部当前答复追加 `canceled`，邀请只读，任何响应
  （含晚到的旧版接受）返回 409 `MEETING_CANCELED_READ_ONLY`；恢复须
  `POST /{uid}/recreate` 新建邀请（新 `meeting_uid`，`restored_from_uid` 记录来源），
  旧答复不复活。
- **通知**：`meeting_notices` 仅为应用内待办；发送成功不代表对方已看或已接受。
- **名单可见性**：主办人 `show_attendee_list` 明确设置。隐藏时**受邀者视图**不返回
  他人姓名，也不返回任何 `attendee_summary` 计数；非受邀者尝试答复返回通用 403，
  错误消息不含他人身份。
- **个人只读占位**：`meeting_projections`，每（受邀者, 会议）至多一条；仅在接受后
  可建立，**删除投影 ≠ 拒绝**（拒绝须显式提交 `decision=declined`）。
- **一致性**：重开（重新拉取）后 `GET /meetings/{uid}` 的主办出席表、`response_history`
  与受邀者 `my_seat`/`my_response_history` 指向同一时间版本；响应未知可按
  `operation_id` 查询 `GET /api/operations/{operation_id}`。

## 6. 主要 API（OpenAPI：http://localhost:8000/docs）

`POST /api/auth/register|login`、`GET /api/auth/me`、`POST /api/auth/logout`；
`GET/POST /api/calendars`、`PATCH/DELETE /api/calendars/{id}`；
`GET /api/tz/table`、`GET /api/tz/zones`、`POST /api/tz/resolve-local`、
`GET /api/tz/utc-to-local`；
`GET /api/events`、`GET/POST /api/events`、`PATCH /api/events/{uid}`、
`POST /api/events/{uid}/move`、`DELETE /api/events/{uid}`；
`GET /api/calendar/grid`、`GET /api/calendar/day-layout`；
`GET /api/meetings`（我组织的 + 我受邀的 + 待办）、`GET /api/meetings/{uid}`（主办人
出席表 / 受邀者投影视图）、`GET /api/meetings/{uid}/attendance`（主办方当前出席表）；
`POST /api/meetings`（建邀请）、`PATCH /api/meetings/{uid}`（改标题/起止/名单/可见性）、
`POST /api/meetings/{uid}/cancel`、`POST /api/meetings/{uid}/recreate`（恢复新建）、
`POST /api/meetings/{uid}/responses`（受邀者答复，绑定 `seen_time_revision_no`）、
`POST /api/meetings/{uid}/projection`（建立/删除个人只读占位）、
`POST /api/meetings/{uid}/notices/read`；
`GET /api/operations/{operation_id}`；`GET /api/health`。
除注册/登录/健康检查外均需 `Authorization: Bearer <token>`。

## 7. 目录结构

```
133-feature-3/
├── docker-compose.yml          # db + backend + frontend 一键编排
├── .dockerignore
├── tz/offset_table.json        # 唯一虚构偏移表（前后端共用的事实源）
├── scripts/verify_scenarios.py          # 37 项端到端场景验证，产出 VERIFICATION_REPORT.md
├── scripts/simulate_browser_meetings.py # 23 项双浏览器邀请/响应模拟，产出 MEETING_SIM_REPORT.md
├── VERIFICATION_REPORT.md      # 最近一次实际验证报告
├── MEETING_SIM_REPORT.md       # 双浏览器模拟报告
├── backend/
│   ├── Dockerfile  entrypoint.sh  requirements.txt
│   ├── tests/                  # pytest 41 项（引擎/布局/API/种子场景/会议邀请）
│   └── app/
│       ├── main.py config.py database.py models.py schemas.py
│       ├── security.py deps.py operations.py
│       ├── tzengine.py         # 时区引擎（权威）
│       ├── layout.py           # 分组分栏与重排差异
│       ├── calendar_service.py # 领域服务/切片/冲突/个人占位投影
│       ├── meeting_service.py  # 会议邀请/出席响应（分域修订协议）
│       ├── seed.py             # 幂等种子（--reset 重建演示账号）
│       └── routers/            # auth/calendars/tz/events/calendar_view/meetings/operations
└── frontend/
    ├── Dockerfile nginx.conf .dockerignore package.json vite.config.ts vitest.config.ts
    └── src/
        ├── main.tsx App.tsx styles.css
        ├── api/client.ts
        ├── core/tz.ts layout.ts        # 与 Python 同构的引擎/布局
        ├── core/*.test.ts              # vitest 12 项
        ├── calendar/viewUtils.ts
        ├── utils/date.ts
        └── components/                  # Login/TopBar/Sidebar/CalendarGrid/DayColumn/EventBlock/EventModal/Diagnostics/MeetingPanel
```
