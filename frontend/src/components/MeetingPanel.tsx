import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ApiClientError,
  api,
  newOperationId,
  type Candidate,
  type HostMeetingView,
  type InviteeMeetingView,
  type LocalTimeInput,
  type MeetingContent,
  type MeetingView,
  type MyMeetingsResponse,
  type OffsetTable,
  type ProjectionView,
  type ResponseStatus,
  type SeatView,
} from '../api/client';
import { getZone, resolveDateTime, utcToLocal, type Choice } from '../core/tz';
import { hhmmToMin, minToHHMM } from '../utils/date';

interface Props {
  table: OffsetTable | null;
  defaultZoneId: string;
  onClose: () => void;
  notify: (text: string, kind?: 'info' | 'success' | 'error') => void;
}

interface ConflictLog {
  id: number;
  at: string;
  kind: string;
  meeting: string;
  detail: string;
}

const STATUS_LABEL: Record<ResponseStatus, string> = {
  pending: '待答复',
  accepted: '已接受',
  declined: '已拒绝',
  needs_reanswer: '待重答',
  revoked: '已撤销（移出）',
  canceled: '已取消',
};

const STATUS_CLASS: Record<ResponseStatus, string> = {
  pending: 'st-pending',
  accepted: 'st-accepted',
  declined: 'st-declined',
  needs_reanswer: 'st-reanswer',
  revoked: 'st-revoked',
  canceled: 'st-canceled',
};

function statusBadge(s: ResponseStatus) {
  return <span className={`inv-status ${STATUS_CLASS[s]}`}>{STATUS_LABEL[s]}</span>;
}

function timeLine(m: MeetingContent) {
  return `${m.start_local_label ?? m.start_utc_label} → ${m.end_local_label ?? m.end_utc_label} · ${m.zone_id} · 时间版本 r${m.time_revision_no}`;
}

type Endpoint = { date: string; time: string; choice: Choice | null };
type EndpointState = { status: 'ok' | 'zero' | 'ambiguous'; candidates: Candidate[]; candidate?: Candidate };

function evaluate(cands: Candidate[], choice: Choice | null): EndpointState {
  if (cands.length === 0) return { status: 'zero', candidates: cands };
  if (cands.length === 1) return { status: 'ok', candidates: cands, candidate: cands[0] };
  if (choice == null) return { status: 'ambiguous', candidates: cands };
  const c = choice === 'earlier' ? cands[0] : cands[cands.length - 1];
  return { status: 'ok', candidates: cands, candidate: c };
}

function toInput(ep: Endpoint, state: EndpointState): LocalTimeInput {
  return {
    date: ep.date,
    minute_of_day: hhmmToMin(ep.time),
    ...(state.candidates.length === 2 ? { choice: state.candidate!.utc_min } : {}),
  };
}

function initEndpoint(table: OffsetTable | null, zoneId: string, utcMin?: number, fallbackDate?: string): Endpoint {
  if (table && utcMin !== undefined) {
    try {
      const loc = utcToLocal(getZone(table, zoneId), utcMin, table);
      return { date: loc.date, time: minToHHMM(loc.minute_of_day), choice: utcMin };
    } catch {
      /* ignore */
    }
  }
  return { date: fallbackDate ?? '2026-01-01', time: '10:00', choice: null };
}

export default function MeetingPanel(p: Props) {
  const [tab, setTab] = useState<'hosted' | 'invited' | 'todo'>('hosted');
  const [data, setData] = useState<MyMeetingsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [selected, setSelected] = useState<MeetingView | null>(null);
  const [conflicts, setConflicts] = useState<ConflictLog[]>([]);
  const [creating, setCreating] = useState(false);

  const logConflict = useCallback((kind: string, meeting: string, detail: string) => {
    setConflicts((c) => [
      { id: Date.now() + Math.random(), at: new Date().toLocaleTimeString(), kind, meeting, detail },
      ...c,
    ].slice(0, 12));
  }, []);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const r = await api.meetings();
      setData(r);
      return r;
    } catch (e) {
      setError((e as Error).message);
      return null;
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function openMeeting(uid: string) {
    try {
      const v = await api.meeting(uid);
      setSelected(v);
    } catch (e) {
      p.notify((e as Error).message, 'error');
    }
  }

  async function refreshSelected(uid: string) {
    await load();
    try {
      setSelected(await api.meeting(uid));
    } catch {
      setSelected(null);
    }
  }

  const todo = data?.todo;
  const reanswerCount = todo?.needs_reanswer.length ?? 0;
  const pendingCount = todo?.awaiting_response.length ?? 0;

  return (
    <div className="meet-backdrop" onMouseDown={(e) => e.target === e.currentTarget && p.onClose()}>
      <div className="meet-panel">
        <div className="meet-head">
          <div>
            <h3>🗓️ 会议邀请与出席响应</h3>
            <div className="meet-sub">
              分域修订：时间版本 / 参与版本 / 个人响应版本。答复绑定所见时间版本；改期后旧答复保历史、当前待重答。
            </div>
          </div>
          <span className="spacer" />
          {reanswerCount > 0 && (
            <span className="meet-todo-pill" title="当前待重答集合">
              ⚠ 待重答 {reanswerCount}
            </span>
          )}
          {pendingCount > 0 && (
            <span className="meet-todo-pill" title="等待你答复">
              待答复 {pendingCount}
            </span>
          )}
          <button className="modal-close" onClick={p.onClose} aria-label="关闭">✕</button>
        </div>

        <div className="meet-toolbar">
          <div className="view-seg">
            <button className={tab === 'hosted' ? 'active' : ''} onClick={() => setTab('hosted')}>
              我组织的（{data?.hosted.length ?? 0}）
            </button>
            <button className={tab === 'invited' ? 'active' : ''} onClick={() => setTab('invited')}>
              我受邀的（{data?.invited.length ?? 0}）
            </button>
            <button className={tab === 'todo' ? 'active' : ''} onClick={() => setTab('todo')}>
              待办与占位（{reanswerCount + pendingCount}）
            </button>
          </div>
          <span className="spacer" />
          <button className="btn sm" onClick={() => setCreating((v) => !v)}>
            {creating ? '收起新建' : '＋ 新建邀请'}
          </button>
          <button className="btn ghost sm" onClick={() => void load()}>刷新</button>
        </div>

        {creating && (
          <CreateMeetingForm
            table={p.table}
            defaultZoneId={p.defaultZoneId}
            onCancel={() => setCreating(false)}
            onCreated={async () => {
              setCreating(false);
              await load();
            }}
            notify={p.notify}
            logConflict={logConflict}
          />
        )}

        {loading && <div className="meet-empty"><span className="spinner dark" /> 加载中…</div>}
        {error && <div className="grid-error meet-error">{error}</div>}

        {!loading && !error && (
          <div className="meet-body">
            {tab === 'hosted' && (
              <MeetingList
                empty="你还没有组织的会议邀请"
                rows={(data?.hosted ?? []).map((h) => ({
                  uid: h.meeting.meeting_uid,
                  title: h.meeting.title,
                  time: timeLine(h.meeting),
                  status: h.meeting.status,
                  extra: `接受 ${h.attendance_summary.accepted} · 拒绝 ${h.attendance_summary.declined} · 待重答 ${h.attendance_summary.needs_reanswer}`,
                }))}
                onOpen={openMeeting}
              />
            )}
            {tab === 'invited' && (
              <MeetingList
                empty="你还没有收到会议邀请"
                rows={(data?.invited ?? []).map((v) => ({
                  uid: v.meeting.meeting_uid,
                  title: v.meeting.title,
                  time: timeLine(v.meeting),
                  status: v.meeting.status,
                  extra: `${v.my_seat.status === 'removed' ? '已被移出名单' : STATUS_LABEL[v.my_seat.response.status]} · 第 ${v.my_seat.seat_epoch ?? 1} 次受邀`,
                }))}
                onOpen={openMeeting}
              />
            )}
            {tab === 'todo' && <TodoView data={data} onOpen={openMeeting} />}
          </div>
        )}

        {conflicts.length > 0 && (
          <div className="conflict-log">
            <div className="cl-head">冲突重试记录（本浏览器会话，最近 {conflicts.length} 条）</div>
            {conflicts.map((c) => (
              <div key={c.id} className="cl-row">
                <span className="cl-time">{c.at}</span>
                <span className="cl-kind">{c.kind}</span>
                <span className="cl-modal">{c.meeting}</span>
                <span className="cl-detail">{c.detail}</span>
              </div>
            ))}
          </div>
        )}

        {selected && (
          <MeetingDetail
            view={selected}
            table={p.table}
            notify={p.notify}
            logConflict={logConflict}
            onClose={() => setSelected(null)}
            onChanged={refreshSelected}
          />
        )}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------

function MeetingList(p: {
  empty: string;
  rows: Array<{ uid: string; title: string; time: string; status: string; extra: string }>;
  onOpen: (uid: string) => void;
}) {
  if (p.rows.length === 0) return <div className="meet-empty">{p.empty}</div>;
  return (
    <div className="meet-list">
      {p.rows.map((r) => (
        <button key={r.uid} className="meet-row" onClick={() => p.onOpen(r.uid)}>
          <div className="mr-main">
            <div className="mr-title">
              {r.title}
              {r.status === 'canceled' && <span className="inv-status st-canceled">已取消·只读</span>}
            </div>
            <div className="mr-time">{r.time}</div>
          </div>
          <div className="mr-extra">{r.extra}</div>
          <span className="mr-open">打开 ›</span>
        </button>
      ))}
    </div>
  );
}

function TodoView(p: { data: MyMeetingsResponse | null; onOpen: (uid: string) => void }) {
  const t = p.data?.todo;
  if (!t) return null;
  return (
    <div className="todo-view">
      <section>
        <h5>当前待重答集合（{t.needs_reanswer.length}）</h5>
        {t.needs_reanswer.length === 0 && <div className="meet-empty sm">没有需要重新答复的会议</div>}
        {t.needs_reanswer.map((m) => (
          <button key={m.meeting_uid} className="todo-row" onClick={() => p.onOpen(m.meeting_uid)}>
            <span className="inv-status st-reanswer">待重答</span>
            <span>{m.title}</span>
            <span className="muted">时间版本 r{m.time_revision_no} · 请确认新时间后答复</span>
          </button>
        ))}
      </section>
      <section>
        <h5>待答复（{t.awaiting_response.length}）</h5>
        {t.awaiting_response.length === 0 && <div className="meet-empty sm">没有等待答复的邀请</div>}
        {t.awaiting_response.map((m) => (
          <button key={m.meeting_uid} className="todo-row" onClick={() => p.onOpen(m.meeting_uid)}>
            <span className="inv-status st-pending">待答复</span>
            <span>{m.title}</span>
            <span className="muted">时间版本 r{m.time_revision_no} · 提交带所见时间版本</span>
          </button>
        ))}
      </section>
      <section>
        <h5>我的只读占位（{t.projections.length}）</h5>
        {t.projections.length === 0 && <div className="meet-empty sm">没有投影占位</div>}
        {t.projections.map((x) => (
          <button key={x.meeting_uid} className="todo-row" onClick={() => p.onOpen(x.meeting_uid)}>
            <span className={`inv-status ${x.projection.state === 'confirmed' ? 'st-accepted' : 'st-reanswer'}`}>
              {x.projection.state === 'confirmed' ? '确定占位' : '待确认占位'}
            </span>
            <span>{x.title}</span>
            <span className="muted">
              改期后旧确定占位退出，新时间仅显示待确认 · 同一会议只占一个
            </span>
          </button>
        ))}
      </section>
      {t.canceled_invitations.length > 0 && (
        <section>
          <h5>已取消（只读，须主办新建）</h5>
          {t.canceled_invitations.map((m) => (
            <button key={m.meeting_uid} className="todo-row" onClick={() => p.onOpen(m.meeting_uid)}>
              <span className="inv-status st-canceled">已取消</span>
              <span>{m.title}</span>
            </button>
          ))}
        </section>
      )}
      {t.removed_seats.length > 0 && (
        <section>
          <h5>已被移出（旧接受不复活）</h5>
          {t.removed_seats.map((m) => (
            <button key={m.meeting_uid} className="todo-row" onClick={() => p.onOpen(m.meeting_uid)}>
              <span className="inv-status st-revoked">已移出</span>
              <span>{m.title}</span>
              <span className="muted">第 {m.seat_epoch} 次受邀的身份已撤销</span>
            </button>
          ))}
        </section>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// 新建表单
// ---------------------------------------------------------------------------

function CreateMeetingForm(p: {
  table: OffsetTable | null;
  defaultZoneId: string;
  onCancel: () => void;
  onCreated: () => Promise<void>;
  notify: (text: string, kind?: 'info' | 'success' | 'error') => void;
  logConflict: (kind: string, meeting: string, detail: string) => void;
}) {
  const [title, setTitle] = useState('跨区协作同步会');
  const [description, setDescription] = useState('');
  const [zoneId, setZoneId] = useState(p.defaultZoneId);
  const [invitees, setInvitees] = useState('bo, chen');
  const [showList, setShowList] = useState(true);
  const [sEp, setSEp] = useState<Endpoint>(() => initEndpoint(p.table, p.defaultZoneId, undefined, '2026-01-15'));
  const [eEp, setEEp] = useState<Endpoint>({ date: '2026-01-15', time: '11:00', choice: null });
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState('');
  const opRef = useRef<string>(newOperationId());

  const zone = p.table ? getZone(p.table, zoneId) : null;
  const sCands = useMemo(() => {
    if (!p.table || !zone) return [];
    try { return resolveDateTime(zone, sEp.date, hhmmToMin(sEp.time), p.table); } catch { return []; }
  }, [p.table, zone, sEp.date, sEp.time]);
  const eCands = useMemo(() => {
    if (!p.table || !zone) return [];
    try { return resolveDateTime(zone, eEp.date, hhmmToMin(eEp.time), p.table); } catch { return []; }
  }, [p.table, zone, eEp.date, eEp.time]);
  const sState = evaluate(sCands, sEp.choice);
  const eState = evaluate(eCands, eEp.choice);
  const orderOk = sState.candidate && eState.candidate ? eState.candidate.utc_min > sState.candidate.utc_min : false;

  async function submit() {
    if (!p.table) return;
    setFormError('');
    if (sState.status !== 'ok' || eState.status !== 'ok' || !orderOk) {
      setFormError('起止时间需在虚构偏移表中存在且终点严格晚于起点；两解时请明确选择早/晚一次。');
      return;
    }
    setBusy(true);
    try {
      const names = invitees.split(/[,，\s]+/).map((x) => x.trim()).filter(Boolean);
      await api.createMeeting(
        {
          title: title.trim(),
          description,
          zone_id: zoneId,
          start: toInput(sEp, sState),
          end: toInput(eEp, eState),
          invitee_usernames: names,
          show_attendee_list: showList,
          operation_id: opRef.current,
        },
        opRef.current,
      );
      p.notify(`邀请「${title.trim()}」已创建，受邀者：${names.join('、') || '（无）'}`, 'success');
      await p.onCreated();
    } catch (e) {
      const ae = e as ApiClientError;
      if (ae.status === 409 && ae.errorCode === 'LOCAL_TIME_AMBIGUOUS') {
        setFormError('该本地时间在回拨窗口内有两个实际时刻，请在选择卡上明确选早/晚一次。');
      } else {
        setFormError(ae.message || '创建失败');
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="create-form">
      <div className="form-grid">
        <div className="field full">
          <label>会议标题</label>
          <input value={title} onChange={(e) => setTitle(e.target.value)} maxLength={200} />
        </div>
        <div className="field">
          <label>创作时区（虚构偏移表）</label>
          <select value={zoneId} onChange={(e) => { setZoneId(e.target.value); setSEp((x) => ({ ...x, choice: null })); setEEp((x) => ({ ...x, choice: null })); }}>
            {p.table?.zones.map((z) => <option key={z.id} value={z.id}>{z.id}</option>)}
          </select>
        </div>
        <div className="field">
          <label>受邀名单（虚构账号，逗号分隔）</label>
          <input value={invitees} onChange={(e) => setInvitees(e.target.value)} placeholder="bo, chen" />
        </div>
        <TimeEndpointInput label="开始" ep={sEp} setEp={setSEp} state={sState} table={p.table} />
        <TimeEndpointInput label="结束" ep={eEp} setEp={setEEp} state={eState} table={p.table} />
        <div className="field full">
          <label className="inline-check">
            <input type="checkbox" checked={showList} onChange={(e) => setShowList(e.target.checked)} />
            向受邀者展示他人名单与响应计数（关闭则隐藏，服务端不泄露身份）
          </label>
        </div>
        <div className="field full">
          <label>描述</label>
          <textarea rows={2} value={description} onChange={(e) => setDescription(e.target.value)} maxLength={10000} />
        </div>
        {formError && <div className="field full"><div className="conflict-banner">{formError}</div></div>}
      </div>
      <div className="create-foot">
        <span className="muted">提交携带请求号 {opRef.current.slice(0, 12)}…（幂等，响应未知可按号查询）</span>
        <span className="spacer" />
        <button className="btn ghost sm" onClick={p.onCancel} disabled={busy}>取消</button>
        <button className="btn sm" onClick={submit} disabled={busy || !orderOk}>
          {busy ? <span className="spinner" /> : null} 创建邀请
        </button>
      </div>
    </div>
  );
}

function TimeEndpointInput(p: {
  label: string;
  ep: Endpoint;
  setEp: (e: Endpoint) => void;
  state: EndpointState;
  table: OffsetTable | null;
}) {
  return (
    <div className="field">
      <label>{p.label}（本地钟面）</label>
      <div className="time-row">
        <input type="date" value={p.ep.date} onChange={(e) => p.setEp({ ...p.ep, date: e.target.value })} />
        <input type="time" step={60} value={p.ep.time} onChange={(e) => p.setEp({ ...p.ep, time: e.target.value })} />
      </div>
      {p.state.status === 'zero' && <div className="resolve-note err">该钟面时间不存在（零解），请改选。</div>}
      {p.state.status === 'ambiguous' && (
        <div className="choice-list">
          {p.state.candidates.map((c, i) => {
            const key = i === 0 ? 'earlier' : 'later';
            return (
              <button type="button" key={c.utc_min}
                className={`choice-card ${p.ep.choice === key ? 'active' : ''}`}
                onClick={() => p.setEp({ ...p.ep, choice: key as Choice })}>
                <span className="radio-dot" />
                <span>
                  <div className="cc-title">{i === 0 ? '早一次（UTC 较早）' : '晚一次（UTC 较晚）'}</div>
                  <div className="cc-sub">UTC {c.utc_label} · 偏移 {c.offset_min >= 0 ? '+' : ''}{c.offset_min} 分钟</div>
                </span>
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// 详情（主办人 / 受邀者）
// ---------------------------------------------------------------------------

function MeetingDetail(p: {
  view: MeetingView;
  table: OffsetTable | null;
  notify: (text: string, kind?: 'info' | 'success' | 'error') => void;
  logConflict: (kind: string, meeting: string, detail: string) => void;
  onClose: () => void;
  onChanged: (uid: string) => Promise<void>;
}) {
  const { view } = p;
  const uid = view.meeting.meeting_uid;
  useEffect(() => {
    // 打开详情即视为应用内通知已查看（不代表已答复/已接受）
    if (view.role === 'invitee' && view.notices.some((n) => !n.read)) {
      api.readMeetingNotices(uid).catch(() => undefined);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [uid]);
  return (
    <div className="meet-detail-backdrop" onMouseDown={(e) => e.target === e.currentTarget && p.onClose()}>
      <div className="meet-detail">
        <div className="modal-head">
          <h3>{view.meeting.title}</h3>
          <span className="spacer" />
          <button className="modal-close" onClick={p.onClose} aria-label="关闭详情">✕</button>
        </div>
        <div className="meet-detail-meta">
          <div>{timeLine(view.meeting)}</div>
          <div className="muted">
            {view.meeting.status === 'canceled' ? '已取消 · 只读，不再接受响应；恢复须新建邀请' : '进行中 · 可答复'}
            {' · '}参与版本 v{view.meeting.participation_version}
            {' · '}名单{view.meeting.show_attendee_list ? '对受邀者可见' : '对受邀者隐藏'}
          </div>
          {view.meeting.restored_from_uid && (
            <div className="notice-line">由已取消邀请恢复为全新邀请（原 {view.meeting.restored_from_uid.slice(0, 10)}…）</div>
          )}
        </div>
        {view.role === 'host' ? (
          <HostDetail view={view} table={p.table} notify={p.notify} logConflict={p.logConflict}
            onChanged={() => p.onChanged(uid)} />
        ) : (
          <InviteeDetail view={view} table={p.table} notify={p.notify} logConflict={p.logConflict}
            onChanged={() => p.onChanged(uid)} />
        )}
      </div>
    </div>
  );
}

function HostDetail(p: {
  view: HostMeetingView;
  table: OffsetTable | null;
  notify: Props['notify'];
  logConflict: (kind: string, meeting: string, detail: string) => void;
  onChanged: () => Promise<void>;
}) {
  const { view } = p;
  const m = view.meeting;
  const [title, setTitle] = useState(m.title);
  const [sEp, setSEp] = useState<Endpoint>(() => initEndpoint(p.table, m.zone_id, m.start_utc_min));
  const [eEp, setEEp] = useState<Endpoint>(() => initEndpoint(p.table, m.zone_id, m.end_utc_min));
  const [zoneId, setZoneId] = useState(m.zone_id);
  const [addName, setAddName] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');

  useEffect(() => {
    setTitle(m.title);
    setZoneId(m.zone_id);
    setSEp(initEndpoint(p.table, m.zone_id, m.start_utc_min));
    setEEp(initEndpoint(p.table, m.zone_id, m.end_utc_min));
  }, [m.meeting_uid, m.time_revision_no, m.zone_id, m.title, m.start_utc_min, m.end_utc_min, p.table]);

  const zone = p.table ? getZone(p.table, zoneId) : null;
  const sCands = useMemo(() => {
    if (!p.table || !zone) return [];
    try { return resolveDateTime(zone, sEp.date, hhmmToMin(sEp.time), p.table); } catch { return []; }
  }, [p.table, zone, sEp.date, sEp.time]);
  const eCands = useMemo(() => {
    if (!p.table || !zone) return [];
    try { return resolveDateTime(zone, eEp.date, hhmmToMin(eEp.time), p.table); } catch { return []; }
  }, [p.table, zone, eEp.date, eEp.time]);
  const sState = evaluate(sCands, sEp.choice);
  const eState = evaluate(eCands, eEp.choice);
  const editable = m.status !== 'canceled';

  function handleErr(e: unknown, op: string) {
    const ae = e as ApiClientError;
    if (ae.status === 409) {
      const code = ae.errorCode ?? 'CONFLICT';
      const detail = ae.detail as Record<string, unknown> | null;
      const cur = detail?.current_time_revision_no ?? detail?.current_participation_version ?? '';
      p.logConflict(code, m.title, `${op} 被拒：${ae.message}${cur ? `（当前 ${cur}）` : ''}`);
      p.notify(ae.message, 'error');
    } else {
      p.notify(ae.message || `${op}失败`, 'error');
    }
  }

  async function saveTitle() {
    if (!title.trim() || title.trim() === m.title) return;
    setBusy(true); setErr('');
    try {
      await api.updateMeeting(uid(), {
        title: title.trim(),
        expected_time_revision_no: m.time_revision_no,
        operation_id: newOperationId(),
      });
      p.notify('标题已更新（新时间版本，既有时间答复不受影响）', 'success');
      await p.onChanged();
    } catch (e) { handleErr(e, '改标题'); }
    finally { setBusy(false); }
  }

  async function reschedule() {
    if (sState.status !== 'ok' || eState.status !== 'ok' || !sState.candidate || !eState.candidate) {
      setErr('起止时间需有效并明确选择早/晚一次。'); return;
    }
    if (eState.candidate.utc_min <= sState.candidate.utc_min) { setErr('终点须严格晚于起点。'); return; }
    setBusy(true); setErr('');
    try {
      await api.updateMeeting(uid(), {
        zone_id: zoneId,
        start: toInput(sEp, sState),
        end: toInput(eEp, eState),
        expected_time_revision_no: m.time_revision_no,
        operation_id: newOperationId(),
      });
      p.notify('已改期：新时间版本已发布；原答复保历史，当前改为待重答（不会自动接受新时间）', 'success');
      await p.onChanged();
    } catch (e) { handleErr(e, '改期'); }
    finally { setBusy(false); }
  }

  async function rosterChange(name: string, remove: boolean) {
    if (!name.trim()) return;
    setBusy(true); setErr('');
    try {
      await api.updateMeeting(uid(), remove
        ? { remove_invitees: [name.trim()], operation_id: newOperationId() }
        : { add_invitees: [name.trim()], operation_id: newOperationId() });
      p.notify(remove ? `已移出 ${name.trim()}（撤销当前响应资格）` : `已重新邀请 ${name.trim()}（新邀请身份，旧接受不复活）`, 'success');
      if (!remove) setAddName('');
      await p.onChanged();
    } catch (e) { handleErr(e, '改名单'); }
    finally { setBusy(false); }
  }

  async function toggleList() {
    setBusy(true); setErr('');
    try {
      await api.updateMeeting(uid(), {
        show_attendee_list: !m.show_attendee_list,
        operation_id: newOperationId(),
      });
      p.notify(!m.show_attendee_list ? '已对受邀者显示名单与计数' : '已对受邀者隐藏名单与计数', 'success');
      await p.onChanged();
    } catch (e) { handleErr(e, '改可见性'); }
    finally { setBusy(false); }
  }

  async function cancel() {
    if (!window.confirm('取消会议？之后邀请只读、不再接受响应；恢复须新建邀请（旧答复不会复活）。')) return;
    setBusy(true); setErr('');
    try {
      await api.cancelMeeting(uid(), {
        expected_time_revision_no: m.time_revision_no,
        expected_participation_version: m.participation_version,
        operation_id: newOperationId(),
      });
      p.notify('会议已取消，邀请只读', 'success');
      await p.onChanged();
    } catch (e) { handleErr(e, '取消'); }
    finally { setBusy(false); }
  }

  async function recreate() {
    setBusy(true); setErr('');
    try {
      await api.recreateMeeting(uid(), newOperationId());
      p.notify('已新建恢复邀请（新会议号；受邀者须重新答复，旧答复不复活）', 'success');
      await p.onChanged();
    } catch (e) { handleErr(e, '恢复'); }
    finally { setBusy(false); }
  }

  function uid() { return m.meeting_uid; }

  return (
    <div className="meet-detail-body">
      <div className="host-grid">
        <div className="host-editor">
          <h5>主办人控制</h5>
          <div className="field">
            <label>标题（改标题不使时间答复失效）</label>
            <div className="inline-row">
              <input value={title} onChange={(e) => setTitle(e.target.value)} disabled={!editable} />
              <button className="btn sm" onClick={saveTitle} disabled={busy || !editable || title.trim() === m.title}>保存标题</button>
            </div>
          </div>
          <div className="field">
            <label>创作时区</label>
            <select value={zoneId} disabled={!editable}
              onChange={(e) => { setZoneId(e.target.value); setSEp((x) => ({ ...x, choice: null })); setEEp((x) => ({ ...x, choice: null })); }}>
              {p.table?.zones.map((z) => <option key={z.id} value={z.id}>{z.id}</option>)}
            </select>
          </div>
          <div className="two-col">
            <TimeEndpointInput label="新开始" ep={sEp} setEp={setSEp} state={sState} table={p.table} />
            <TimeEndpointInput label="新结束" ep={eEp} setEp={setEEp} state={eState} table={p.table} />
          </div>
          <div className="inline-row">
            <button className="btn sm" onClick={reschedule} disabled={busy || !editable}>提交改期（发布新时间版本）</button>
            <span className="muted">提交带所见时间版本 r{m.time_revision_no}</span>
          </div>

          <h5>受邀名单</h5>
          <div className="roster-actions">
            <input value={addName} onChange={(e) => setAddName(e.target.value)} placeholder="账号，如 bo" disabled={!editable} />
            <button className="btn ghost sm" onClick={() => rosterChange(addName, false)} disabled={busy || !editable || !addName.trim()}>邀请/再加回</button>
            <button className="btn ghost sm" onClick={toggleList} disabled={busy || !editable}>
              {m.show_attendee_list ? '对受邀者隐藏名单' : '对受邀者显示名单'}
            </button>
          </div>
          {err && <div className="conflict-banner">{err}</div>}

          <div className="danger-zone">
            {m.status === 'canceled' ? (
              <button className="btn sm" onClick={recreate} disabled={busy}>恢复：新建邀请</button>
            ) : (
              <button className="btn danger sm" onClick={cancel} disabled={busy}>取消会议（只读）</button>
            )}
          </div>
        </div>

        <div className="host-attendance">
          <h5>
            当前出席表 · 接受 {view.attendance_summary.accepted} / 拒绝 {view.attendance_summary.declined} / 待定{' '}
            {view.attendance_summary.pending}（含待重答 {view.attendance_summary.needs_reanswer}）
          </h5>
          <div className="attend-table">
            {view.attendance.length === 0 && <div className="meet-empty sm">暂无受邀者</div>}
            {view.attendance.map((s) => <AttendRow key={s.seat_id} seat={s} onRemove={() => rosterChange(s.user.username, true)} disabled={busy || !editable} />)}
          </div>
          {view.attendance_summary.needs_reanswer > 0 && (
            <div className="reanswer-banner">当前待重答集合：{view.needs_reanswer.join('、')}</div>
          )}

          <h5>时间版本历史</h5>
          <div className="history-block">
            {view.time_history.map((t) => (
              <div key={t.revision_no} className="hist-row">
                <span className="hist-r">r{t.revision_no}</span>
                <span>{t.title}</span>
                <span className="muted">{t.time_window_key}（{t.start_local_label}→{t.end_local_label}）</span>
              </div>
            ))}
          </div>

          <h5>答复历史（只追加，永不覆盖）</h5>
          <div className="history-block">
            {view.response_history.length === 0 && <div className="meet-empty sm">尚无答复</div>}
            {view.response_history.map((r, i) => (
              <div key={i} className="hist-row">
                <span className="hist-r">{r.user.username}#{r.seat_epoch ?? '-'}</span>
                {statusBadge(r.status)}
                <span className="muted">v{r.response_version} · 绑定 r{r.time_revision_no ?? '-'} · {r.source}</span>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}

function AttendRow(p: { seat: SeatView; onRemove: () => void; disabled: boolean }) {
  return (
    <div className="attend-row">
      <span className="attend-name">{p.seat.user.display_name}<span className="muted">@{p.seat.user.username} · 第 {p.seat.seat_epoch} 次受邀</span></span>
      {statusBadge(p.seat.response.status)}
      <span className="muted">v{p.seat.response.response_version} · r{p.seat.response.time_revision_no ?? '-'}</span>
      <button className="btn ghost sm" onClick={p.onRemove} disabled={p.disabled}>移出</button>
    </div>
  );
}

function InviteeDetail(p: {
  view: InviteeMeetingView;
  table: OffsetTable | null;
  notify: Props['notify'];
  logConflict: (kind: string, meeting: string, detail: string) => void;
  onChanged: () => Promise<void>;
}) {
  const { view } = p;
  const m = view.meeting;
  const seat = view.my_seat;
  const cur = seat.response;
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const canceled = m.status === 'canceled';
  const removed = seat.status === 'removed';

  async function respond(decision: 'pending' | 'accepted' | 'declined') {
    setBusy(true);
    try {
      await api.respondMeeting(m.meeting_uid, {
        decision,
        seen_time_revision_no: m.time_revision_no,
        expected_response_version: cur.response_version,
        note,
        operation_id: newOperationId(),
      });
      p.notify(`已提交答复：${STATUS_LABEL[decision === 'pending' ? 'pending' : decision === 'accepted' ? 'accepted' : 'declined']}（绑定时间版本 r${m.time_revision_no}）`, 'success');
      setNote('');
      await p.onChanged();
    } catch (e) {
      const ae = e as ApiClientError;
      if (ae.status === 409 && ae.errorCode === 'STALE_TIME_REVISION') {
        const d = ae.detail as { current_time_revision_no?: number; current_time?: { start_local_label?: string } } | null;
        p.logConflict('STALE_TIME_REVISION', m.title, `答复所见的 r${cur.time_revision_no ?? '?'} 已过期，退回；新时间 r${d?.current_time_revision_no} ${d?.current_time?.start_local_label ?? ''}`);
        p.notify(`答复已过期：会议已改期到 r${d?.current_time_revision_no}（${d?.current_time?.start_local_label ?? ''}）。已展示新时间，请确认后重新提交；未替你自动接受。`, 'error');
        await p.onChanged();
      } else if (ae.status === 409 && ae.errorCode === 'RESPONSE_VERSION_CONFLICT') {
        p.logConflict('RESPONSE_VERSION_CONFLICT', m.title, ae.message);
        p.notify('本账号另一处已先提交答复（个人响应版本冲突），已拒绝覆盖；已刷新，请重试。', 'error');
        await p.onChanged();
      } else if (ae.status === 409 && ae.errorCode === 'MEETING_CANCELED_READ_ONLY') {
        p.logConflict('MEETING_CANCELED_READ_ONLY', m.title, '晚到的响应被拒绝：邀请已只读');
        p.notify('邀请已取消，只读；不再接受响应（晚到的旧响应同样被拒）', 'error');
        await p.onChanged();
      } else {
        p.notify(ae.message || '答复失败', 'error');
      }
    } finally {
      setBusy(false);
    }
  }

  async function projection(action: 'create' | 'delete') {
    setBusy(true);
    try {
      await api.projectionAction(m.meeting_uid, action, newOperationId());
      p.notify(action === 'create' ? '已在个人日历建立只读确定占位' : '已删除投影（删除投影 ≠ 拒绝，你的答复保持不变）', 'success');
      await p.onChanged();
    } catch (e) {
      p.notify((e as Error).message, 'error');
    } finally {
      setBusy(false);
    }
  }

  const canRespond = !canceled && !removed;
  return (
    <div className="meet-detail-body">
      <div className="inv-layout">
        <div className="inv-main">
          <div className="inv-timecard">
            <div className="inv-time-big">{m.start_local_label} → {m.end_local_label}</div>
            <div className="muted">{m.zone_id} · UTC {m.start_utc_min}–{m.end_utc_min} 分钟坐标 · 时间版本 r{m.time_revision_no}</div>
            {m.description && <div className="inv-desc">{m.description}</div>}
          </div>

          {canceled && <div className="conflict-banner">该邀请已取消，只读；不再接受响应。如需恢复将由主办人新建邀请。</div>}
          {removed && <div className="revision-banner">你已被移出受邀名单（第 {seat.seat_epoch} 次身份），当前响应资格已撤销；需主办人重新邀请，旧接受不会复活。</div>}
          {cur.status === 'needs_reanswer' && !canceled && !removed && (
            <div className="revision-banner">
              主办人已改期。你之前针对 r{cur.time_revision_no ?? '?'} 的答复保留在历史中，当前状态为<b>待重答</b>；
              请确认下方新时间后重新答复（系统不会替人自动接受）。
            </div>
          )}

          <div className="respond-bar">
            <span>你的当前答复：{statusBadge(cur.status)}</span>
            <span className="muted">个人响应版本 v{cur.response_version}{cur.time_revision_no ? ` · 绑定时间版本 r${cur.time_revision_no}` : ''}</span>
          </div>
          <div className="inline-row">
            <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="可选备注（如：需 10 分钟后到）" maxLength={2000} disabled={!canRespond} />
          </div>
          <div className="respond-actions">
            <button className="btn ghost sm" onClick={() => respond('pending')} disabled={busy || !canRespond}>待定</button>
            <button className="btn sm" onClick={() => respond('accepted')} disabled={busy || !canRespond}>接受当前时间 r{m.time_revision_no}</button>
            <button className="btn danger sm" onClick={() => respond('declined')} disabled={busy || !canRespond}>拒绝</button>
            <span className="muted">提交带请求号与所见时间版本 r{m.time_revision_no}（过期会被退回）</span>
          </div>

          <h5>我的答复历史</h5>
          <div className="history-block">
            {view.my_response_history.length === 0 && <div className="meet-empty sm">尚无答复记录</div>}
            {view.my_response_history.map((r, i) => (
              <div key={i} className="hist-row">
                {statusBadge(r.status)}
                <span className="muted">响应版本 v{r.response_version} · 绑定时间版本 r{r.time_revision_no ?? '-'} · {r.source} · {r.note || '无备注'}</span>
              </div>
            ))}
          </div>
        </div>

        <div className="inv-aside">
          <h5>我的只读占位</h5>
          {view.projection ? (
            <ProjectionCard proj={view.projection} />
          ) : (
            <div className="meet-empty sm">尚无投影占位</div>
          )}
          <div className="projection-actions">
            {canRespond && cur.status === 'accepted' && (!view.projection || view.projection.state === 'declined') && (
              <button className="btn sm" onClick={() => projection('create')} disabled={busy}>投影到我的日历（只读）</button>
            )}
            {view.projection && (
              <button className="btn ghost sm" onClick={() => projection('delete')} disabled={busy}>删除投影（≠拒绝）</button>
            )}
            {cur.status !== 'accepted' && <span className="muted">只有当前时间版已接受后才能建立占位；不替你自动接受。</span>}
          </div>

          <h5>受邀名单 {m.show_attendee_list ? '' : '（主办人已隐藏）'}</h5>
          {m.show_attendee_list ? (
            <>
              <div className="history-block">
                {(view.attendee_list ?? []).map((u) => (
                  <div key={u.id} className="hist-row"><span className="attend-name">{u.display_name}</span><span className="muted">@{u.username}</span></div>
                ))}
              </div>
              {view.attendee_summary && (
                <div className="muted">
                  接受 {view.attendee_summary.accepted} · 拒绝 {view.attendee_summary.declined} · 待定 {view.attendee_summary.pending}
                </div>
              )}
            </>
          ) : (
            <div className="hidden-roster">仅显示你与主办方可见的信息；他人名单与响应计数已隐藏，不会从计数或错误消息泄露身份。</div>
          )}

          <h5>时间版本历史</h5>
          <div className="history-block">
            {view.time_history.map((t) => (
              <div key={t.revision_no} className="hist-row">
                <span className="hist-r">r{t.revision_no}</span>
                <span>{t.start_local_label}→{t.end_local_label}</span>
                {t.revision_no === m.time_revision_no && <span className="inv-status st-pending">当前</span>}
              </div>
            ))}
          </div>

          {view.notices.length > 0 && (
            <>
              <h5>应用内通知（仅提醒，不代表已看/已接受）</h5>
              <div className="history-block">
                {view.notices.slice(-4).reverse().map((n) => (
                  <div key={n.id} className="hist-row"><span className="muted">{n.read ? '已读' : '未读'} · {n.text}</span></div>
                ))}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

function ProjectionCard(p: { proj: ProjectionView }) {
  const stateText: Record<ProjectionView['state'], string> = {
    confirmed: '确定占位（只读）',
    tentative: '待确认占位（改期后旧占位已退出）',
    declined: '已拒绝，占位退出',
    removed: '被移出，占位退出',
    canceled: '会议已取消，占位退出',
    projected_pending: '待答复占位',
  };
  return (
    <div className="projection-card">
      <div className="pc-title">{stateText[p.proj.state]}</div>
      {p.proj.start_utc_min !== null && (
        <div className="muted">UTC {p.proj.start_utc_min}–{p.proj.end_utc_min ?? '?'} 分钟坐标 · {p.proj.time_window_key}</div>
      )}
      <div className="muted">同一会议最多一个占位；改期后旧确定占位退出、新时间只显示待确认，不会同时占两个确定会议。</div>
    </div>
  );
}
