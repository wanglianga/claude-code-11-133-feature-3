/** 后端 API 客户端：token 管理、operation_id 注入、统一错误。 */

export const TOKEN_KEY = 'ftc_token_v1';
export const USER_KEY = 'ftc_user_v1';
export const ZONE_KEY = 'ftc_zone_v1';
export const VIEW_KEY = 'ftc_view_v1';

export interface UserInfo {
  id: number;
  username: string;
  display_name: string;
}

export interface CalendarInfo {
  id: number;
  owner_id: number;
  name: string;
  color: string;
  is_visible: boolean;
  created_at?: string | null;
}

export interface EventInfo {
  id: number;
  uid: string;
  calendar_id: number;
  title: string;
  description: string;
  created_zone_id: string;
  start_utc_min: number;
  end_utc_min: number;
  duration_min: number;
  revision: number;
  seed_key?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface Candidate {
  utc_min: number;
  offset_min: number;
  segment_index: number;
  utc_label: string;
  local_label: string;
}

export interface OffsetTable {
  schema: string;
  epoch_utc: string;
  zones: Array<{
    id: string;
    name: string;
    description?: string;
    segments: Array<{ start_utc_min: number; end_utc_min: number; offset_min: number }>;
  }>;
}

export interface GeometryPiece {
  start_utc_min: number;
  end_utc_min: number;
  start_local_min: number;
  end_local_min: number;
  offset_min: number;
}

export interface Slice {
  key: string;
  is_projection?: boolean;
  projection_state?: 'confirmed' | 'tentative';
  meeting_uid?: string;
  event_uid: string;
  event_no: number;
  calendar_id: number;
  calendar_name: string;
  color: string;
  title: string;
  description: string;
  created_zone_id: string;
  revision: number;
  date: string;
  start_utc_min: number;
  end_utc_min: number;
  start_local_min: number;
  end_local_min: number;
  layout_start: number;
  layout_end: number;
  geometry: GeometryPiece[];
}

export interface Anomaly {
  kind: 'gap' | 'fold';
  start_min: number;
  end_min: number;
  segments?: number[];
  candidates?: Candidate[];
}

export interface LayoutAssignment {
  key: string;
  event_uid: string;
  event_no: number;
  group_id: number;
  col: number;
  cols: number;
  start: number;
  end: number;
}

export interface LayoutGroup {
  group_id: number;
  item_keys: string[];
  event_uids: string[];
  max_columns: number;
  range_start: number;
  range_end: number;
}

export interface DayPayload {
  date: string;
  anomalies: Anomaly[];
  slices: Slice[];
  projection_slices?: Slice[];
  layout: {
    items: Array<Record<string, unknown>>;
    groups: LayoutGroup[];
    assignments: Record<string, LayoutAssignment>;
  };
  layout_problems: string[];
}

export interface GridResponse {
  zone: { id: string; name: string };
  start_date: string;
  days: number;
  end_date: string;
  table_epoch_utc: string;
  days_payload: DayPayload[];
  events: EventInfo[];
  conflict_pairs: Array<{ event_uid_a: string; event_uid_b: string }>;
}

export interface LocalTimeInput {
  date: string;
  minute_of_day: number;
  choice?: 'earlier' | 'later' | number | null;
}

export interface EventCreateBody {
  calendar_id: number;
  title: string;
  description?: string;
  created_zone_id: string;
  start: LocalTimeInput;
  end: LocalTimeInput;
  operation_id?: string;
}

export interface EventUpdateBody {
  title?: string;
  description?: string;
  calendar_id?: number;
  created_zone_id?: string;
  start?: LocalTimeInput;
  end?: LocalTimeInput;
  start_utc_min?: number;
  end_utc_min?: number;
  expected_revision?: number;
  operation_id?: string;
}

export interface MutationResult {
  event: EventInfo;
  conflicts?: EventInfo[];
  conflict_count?: number;
  operation_id?: string;
}

export class ApiClientError extends Error {
  status: number;
  detail: unknown;
  constructor(status: number, detail: unknown) {
    const d = detail as { message?: string; error?: string } | null;
    super(d?.message || `请求失败 (${status})`);
    this.name = 'ApiClientError';
    this.status = status;
    this.detail = detail;
  }
  get errorCode(): string | undefined {
    return (this.detail as { error?: string } | null)?.error;
  }
}

export interface MeetingUserInfo {
  id: number;
  username: string;
  display_name: string;
}

export interface MeetingTimeView {
  revision_no: number;
  title: string;
  description: string;
  zone_id: string;
  start_utc_min: number;
  end_utc_min: number;
  start_local_label: string | null;
  end_local_label: string | null;
  start_utc_label: string;
  end_utc_label: string;
  time_window_key: string;
  created_at?: string | null;
}

export interface MeetingContent extends MeetingTimeView {
  meeting_uid: string;
  status: 'open' | 'canceled';
  show_attendee_list: boolean;
  time_revision_no: number;
  participation_version: number;
  restored_from_uid: string | null;
  created_at?: string | null;
  updated_at?: string | null;
}

export type ResponseStatus =
  | 'pending'
  | 'accepted'
  | 'declined'
  | 'needs_reanswer'
  | 'revoked'
  | 'canceled';

export interface ResponseView {
  status: ResponseStatus;
  response_version: number;
  time_revision_id?: number | null;
  time_revision_no: number | null;
  time_window_key: string | null;
  note: string;
  source: string;
  responded_at: string | null;
}

export interface SeatView {
  seat_id: number;
  seat_epoch: number;
  status: 'active' | 'removed';
  user: MeetingUserInfo;
  response: ResponseView;
  invited_participation_version: number;
}

export interface ProjectionView {
  state: 'confirmed' | 'tentative' | 'declined' | 'removed' | 'canceled' | 'projected_pending';
  time_revision_id: number | null;
  time_window_key: string | null;
  start_utc_min: number | null;
  end_utc_min: number | null;
  updated_at?: string | null;
}

export interface AttendanceSummary {
  invited: number;
  accepted: number;
  declined: number;
  pending: number;
  needs_reanswer: number;
}

export interface MeetingNotice {
  id: number;
  kind: string;
  meeting_id: number;
  text: string;
  read: boolean;
  created_at: string | null;
}

export interface HostMeetingView {
  role: 'host';
  meeting: MeetingContent;
  time_history: MeetingTimeView[];
  participation_history: Array<{ revision_no: number; change: string; created_at: string | null }>;
  attendance: SeatView[];
  attendance_summary: AttendanceSummary;
  needs_reanswer: string[];
  removed_seats: SeatView[];
  response_history: Array<ResponseView & { user: MeetingUserInfo; seat_epoch: number | null }>;
  now: string;
}

export interface InviteeMeetingView {
  role: 'invitee';
  meeting: MeetingContent;
  my_seat: {
    seat_id: number | null;
    seat_epoch: number | null;
    status: 'active' | 'removed' | null;
    user: MeetingUserInfo;
    response: ResponseView;
  };
  my_response_history: ResponseView[];
  projection: ProjectionView | null;
  time_history: MeetingTimeView[];
  notices: MeetingNotice[];
  attendee_list: MeetingUserInfo[] | null;
  attendee_summary: AttendanceSummary | null;
}

export type MeetingView = HostMeetingView | InviteeMeetingView;

export interface MyMeetingsResponse {
  hosted: HostMeetingView[];
  invited: InviteeMeetingView[];
  todo: {
    needs_reanswer: Array<{ meeting_uid: string; title: string; time_revision_no: number }>;
    awaiting_response: Array<{ meeting_uid: string; title: string; time_revision_no: number }>;
    canceled_invitations: Array<{ meeting_uid: string; title: string }>;
    removed_seats: Array<{ meeting_uid: string; title: string; seat_epoch: number }>;
    projections: Array<{ meeting_uid: string; title: string; projection: ProjectionView }>;
  };
}

export interface MeetingCreateBody {
  title: string;
  description?: string;
  zone_id: string;
  start: LocalTimeInput;
  end: LocalTimeInput;
  invitee_usernames: string[];
  show_attendee_list: boolean;
  operation_id?: string;
}

export interface MeetingUpdateBody {
  title?: string;
  description?: string;
  zone_id?: string;
  start?: LocalTimeInput;
  end?: LocalTimeInput;
  add_invitees?: string[];
  remove_invitees?: string[];
  show_attendee_list?: boolean;
  expected_time_revision_no?: number;
  expected_participation_version?: number;
  operation_id?: string;
}

export function newOperationId(): string {
  const rnd =
    typeof crypto !== 'undefined' && 'randomUUID' in crypto
      ? crypto.randomUUID().replace(/-/g, '')
      : `${Date.now().toString(16)}${Math.random().toString(16).slice(2)}`;
  return `op-${rnd}`;
}

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}
export function saveAuth(token: string, user: UserInfo): void {
  localStorage.setItem(TOKEN_KEY, token);
  localStorage.setItem(USER_KEY, JSON.stringify(user));
}
export function loadUser(): UserInfo | null {
  try {
    const raw = localStorage.getItem(USER_KEY);
    return raw ? (JSON.parse(raw) as UserInfo) : null;
  } catch {
    return null;
  }
}
export function clearAuth(): void {
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(USER_KEY);
}

async function request<T>(method: string, path: string, body?: unknown, operationId?: string): Promise<T> {
  const headers: Record<string, string> = {};
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  if (operationId) headers['X-Operation-Id'] = operationId;
  let res: Response;
  try {
    res = await fetch(`/api${path}`, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch (networkErr) {
    throw new ApiClientError(0, { error: 'NETWORK_ERROR', message: `网络请求失败：${(networkErr as Error).message}` });
  }
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    // 令牌失效：清理本地会话并通知 App 回到登录页（登录/注册接口的 401 除外）
    if (res.status === 401 && !path.startsWith('/auth/')) {
      clearAuth();
      if (typeof window !== 'undefined') {
        window.dispatchEvent(new Event('ftc:unauthorized'));
      }
    }
    throw new ApiClientError(res.status, data?.detail ?? data);
  }
  return data as T;
}

export const api = {
  register: (username: string, displayName: string, password: string) =>
    request<{ token: string; user: UserInfo }>('POST', '/auth/register', {
      username,
      display_name: displayName,
      password,
    }),
  login: (username: string, password: string) =>
    request<{ token: string; user: UserInfo }>('POST', '/auth/login', { username, password }),
  me: () => request<UserInfo>('GET', '/auth/me'),
  logout: () => request<{ ok: boolean }>('POST', '/auth/logout'),

  table: () => request<OffsetTable>('GET', '/tz/table'),
  resolveLocal: (zoneId: string, date: string, minuteOfDay: number) =>
    request<{ count: number; status: string; solutions: Candidate[] }>('POST', '/tz/resolve-local', {
      zone_id: zoneId,
      date,
      minute_of_day: minuteOfDay,
    }),

  calendars: () => request<{ calendars: CalendarInfo[] }>('GET', '/calendars'),
  createCalendar: (name: string, color: string) =>
    request<{ calendar: CalendarInfo }>('POST', '/calendars', { name, color }),
  updateCalendar: (id: number, patch: Partial<Pick<CalendarInfo, 'name' | 'color' | 'is_visible'>>) =>
    request<{ calendar: CalendarInfo }>('PATCH', `/calendars/${id}`, patch),
  deleteCalendar: (id: number) => request<{ ok: boolean }>('DELETE', `/calendars/${id}`),

  events: (params?: Record<string, number>) => {
    const qs = params ? '?' + new URLSearchParams(Object.entries(params).map(([k, v]) => [k, String(v)])).toString() : '';
    return request<{ events: EventInfo[] }>('GET', `/events${qs}`);
  },
  event: (uid: string) => request<{ event: EventInfo; conflicts: EventInfo[] }>('GET', `/events/${uid}`),
  createEvent: (body: EventCreateBody, opId?: string) =>
    request<MutationResult>('POST', '/events', body, opId ?? body.operation_id),
  updateEvent: (uid: string, body: EventUpdateBody, opId?: string) =>
    request<MutationResult>('PATCH', `/events/${uid}`, body, opId ?? body.operation_id),
  moveEvent: (uid: string, body: { start_utc_min: number; duration_min?: number; expected_revision?: number; operation_id?: string }, opId?: string) =>
    request<MutationResult>('POST', `/events/${uid}/move`, body, opId ?? body.operation_id),
  deleteEvent: (uid: string, operationId?: string, expectedRevision?: number) =>
    request<{ ok: boolean; deleted_uid: string; operation_id: string }>(
      'DELETE',
      `/events/${uid}${expectedRevision !== undefined ? `?expected_revision=${expectedRevision}` : ''}`,
      undefined,
      operationId,
    ),
  operation: (opId: string) =>
    request<{ operation_id: string; kind: string; status_code: number; completed: boolean; response: unknown }>(
      'GET',
      `/operations/${encodeURIComponent(opId)}`,
    ),

  grid: (zoneId: string, startDate: string, days: number, calendarId?: number | null) => {
    const p = new URLSearchParams({ zone_id: zoneId, start_date: startDate, days: String(days) });
    if (calendarId != null) p.set('calendar_id', String(calendarId));
    return request<GridResponse>('GET', `/calendar/grid?${p.toString()}`);
  },
  dayLayout: (zoneId: string, date: string, calendarId?: number | null) => {
    const p = new URLSearchParams({ zone_id: zoneId, date });
    if (calendarId != null) p.set('calendar_id', String(calendarId));
    return request<{ zone: { id: string; name: string }; day: DayPayload; conflict_pairs: unknown[] }>(
      'GET',
      `/calendar/day-layout?${p.toString()}`,
    );
  },

  // ---- 会议邀请 / 出席响应 ----
  meetings: () => request<MyMeetingsResponse>('GET', '/meetings'),
  meeting: (uid: string) => request<MeetingView>('GET', `/meetings/${uid}`),
  attendance: (uid: string) => request<HostMeetingView>('GET', `/meetings/${uid}/attendance`),
  createMeeting: (body: MeetingCreateBody, opId?: string) =>
    request<HostMeetingView & { operation_id: string }>('POST', '/meetings', body, opId ?? body.operation_id),
  updateMeeting: (uid: string, body: MeetingUpdateBody, opId?: string) =>
    request<HostMeetingView & { operation_id: string }>('PATCH', `/meetings/${uid}`, body, opId ?? body.operation_id),
  cancelMeeting: (
    uid: string,
    body: { expected_time_revision_no?: number; expected_participation_version?: number; operation_id?: string },
  ) => request<HostMeetingView & { operation_id: string }>('POST', `/meetings/${uid}/cancel`, body, body.operation_id),
  recreateMeeting: (uid: string, opId: string) =>
    request<HostMeetingView & { operation_id: string }>('POST', `/meetings/${uid}/recreate`, { operation_id: opId }, opId),
  respondMeeting: (
    uid: string,
    body: {
      decision: 'pending' | 'accepted' | 'declined';
      seen_time_revision_no: number;
      expected_response_version?: number;
      note?: string;
      operation_id: string;
    },
  ) => request<InviteeMeetingView & { operation_id: string }>('POST', `/meetings/${uid}/responses`, body, body.operation_id),
  projectionAction: (uid: string, action: 'create' | 'delete', opId: string) =>
    request<InviteeMeetingView & { operation_id: string }>(
      'POST',
      `/meetings/${uid}/projection`,
      { action, operation_id: opId },
      opId,
    ),
  readMeetingNotices: (uid: string) => request<{ ok: boolean; marked: number }>('POST', `/meetings/${uid}/notices/read`),
};
