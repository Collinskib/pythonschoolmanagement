import Constants from 'expo-constants';
import { Platform } from 'react-native';

import type { QueuedOp, School, Snapshot, TeacherInfo, User } from './types';

export const DEFAULT_API_URL: string =
  (Constants.expoConfig?.extra?.apiUrl as string | undefined) ?? 'https://mwalimuease.com';

export class ApiError extends Error {
  status: number;
  code?: string;
  fields?: Record<string, string>;
  network: boolean;

  constructor(message: string, opts: { status?: number; code?: string; fields?: Record<string, string>; network?: boolean } = {}) {
    super(message);
    this.status = opts.status ?? 0;
    this.code = opts.code;
    this.fields = opts.fields;
    this.network = opts.network ?? false;
  }
}

interface RequestOpts {
  method?: 'GET' | 'POST';
  token?: string | null;
  body?: unknown;
  etag?: string | null;
  timeoutMs?: number;
}

export function normalizeUrl(url: string) {
  return url.trim().replace(/\/+$/, '');
}

async function request(baseUrl: string, path: string, opts: RequestOpts = {}) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), opts.timeoutMs ?? 30000);
  const headers: Record<string, string> = { Accept: 'application/json' };
  if (opts.body !== undefined) headers['Content-Type'] = 'application/json';
  if (opts.token) headers.Authorization = `Bearer ${opts.token}`;
  if (opts.etag) headers['If-None-Match'] = opts.etag;

  let res: Response;
  try {
    res = await fetch(`${normalizeUrl(baseUrl)}/api/mobile/${path}/`, {
      method: opts.method ?? 'GET',
      headers,
      body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
      signal: controller.signal,
    });
  } catch {
    throw new ApiError('No connection to the server. Check your internet and try again.', { network: true });
  } finally {
    clearTimeout(timer);
  }

  if (res.status === 304) return { res, json: null };
  let json: any = null;
  try {
    json = await res.json();
  } catch {
    if (res.ok) throw new ApiError('Unexpected response from server.', { status: res.status });
  }
  if (!res.ok) {
    throw new ApiError(json?.error ?? `Server error (${res.status})`, {
      status: res.status,
      code: json?.code,
      fields: json?.fields,
    });
  }
  return { res, json };
}

export interface AuthResult {
  token: string;
  user: User;
  school: School;
}

const deviceName = () => `${Platform.OS} ${Constants.deviceName ?? ''}`.trim();

export async function login(baseUrl: string, username: string, password: string, schoolCode: string): Promise<AuthResult> {
  const { json } = await request(baseUrl, 'login', {
    method: 'POST',
    body: { username, password, school_code: schoolCode, device_name: deviceName() },
  });
  return json;
}

export interface RegisterInput {
  school_name: string;
  school_code: string;
  full_name: string;
  email: string;
  phone: string;
  password: string;
  referral_code: string;
}

export async function register(baseUrl: string, input: RegisterInput): Promise<AuthResult> {
  const { json } = await request(baseUrl, 'register', {
    method: 'POST',
    body: { ...input, device_name: deviceName() },
  });
  return json;
}

export async function me(baseUrl: string, token: string): Promise<{ user: User; school: School }> {
  const { json } = await request(baseUrl, 'me', { token });
  return json;
}

export async function logout(baseUrl: string, token: string) {
  await request(baseUrl, 'logout', { method: 'POST', token, body: {}, timeoutMs: 8000 });
}

export type SyncResult =
  | { notModified: true; etag: string | null }
  | { notModified: false; etag: string | null; serverTime: string; data: Snapshot };

export async function pullSnapshot(baseUrl: string, token: string, etag: string | null): Promise<SyncResult> {
  const { res, json } = await request(baseUrl, 'sync', { token, etag, timeoutMs: 90000 });
  const newEtag = res.headers.get('ETag');
  if (res.status === 304) return { notModified: true, etag: newEtag ?? etag };
  return { notModified: false, etag: newEtag, serverTime: json.server_time, data: json.data };
}

export interface PushResult {
  id: string;
  ok?: boolean;
  duplicate?: boolean;
  error?: string;
  conflicts?: number[];
  rejected?: number[];
}

export async function pushOps(baseUrl: string, token: string, ops: QueuedOp[]): Promise<PushResult[]> {
  const { json } = await request(baseUrl, 'push', {
    method: 'POST',
    token,
    body: { ops: ops.map(({ id, type, data }) => ({ id, type, data })) },
    timeoutMs: 45000,
  });
  return json.results;
}

export interface TeacherInput {
  first_name?: string;
  last_name?: string;
  role?: string;
  password?: string;
}

export interface CreatedTeacher {
  teacher: TeacherInfo;
  username: string;
  password: string;
}

/** `requestId` lets a retry after a dropped response return the same teacher instead of a duplicate. */
export async function createTeacher(baseUrl: string, token: string, input: TeacherInput, requestId: string): Promise<CreatedTeacher> {
  const { json } = await request(baseUrl, 'teachers/create', {
    method: 'POST', token, body: { ...input, request_id: requestId },
  });
  return json;
}

export async function updateTeacher(baseUrl: string, token: string, id: number, input: TeacherInput): Promise<TeacherInfo> {
  const { json } = await request(baseUrl, `teachers/${id}/update`, { method: 'POST', token, body: input });
  return json.teacher;
}

export async function deleteTeacher(baseUrl: string, token: string, id: number) {
  await request(baseUrl, `teachers/${id}/delete`, { method: 'POST', token, body: {} });
}

export async function deleteAssessment(baseUrl: string, token: string, id: number): Promise<{ marks_deleted?: number }> {
  const { json } = await request(baseUrl, `assessments/${id}/delete`, { method: 'POST', token, body: {} });
  return json;
}

export interface ReportCardParams {
  assessment_id: number;
  system: 'CBC' | '844';
  stream_id?: number;
  grade_id?: number;
  student_id?: number;
}

/** Downloads a report-card PDF built by the web report generator. */
export async function downloadReportCard(baseUrl: string, token: string, params: ReportCardParams): Promise<ArrayBuffer> {
  const query = Object.entries(params)
    .filter(([, v]) => v !== undefined)
    .map(([k, v]) => `${k}=${encodeURIComponent(String(v))}`)
    .join('&');
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 120000);
  let res: Response;
  try {
    res = await fetch(`${normalizeUrl(baseUrl)}/api/mobile/reports/report-card/?${query}`, {
      headers: { Authorization: `Bearer ${token}`, Accept: 'application/pdf' },
      signal: controller.signal,
    });
  } catch {
    throw new ApiError('No connection to the server. Check your internet and try again.', { network: true });
  } finally {
    clearTimeout(timer);
  }
  if (!res.ok) {
    let json: any = null;
    try { json = await res.json(); } catch { /* not JSON */ }
    throw new ApiError(json?.error ?? `Server error (${res.status})`, { status: res.status, code: json?.code });
  }
  return res.arrayBuffer();
}
