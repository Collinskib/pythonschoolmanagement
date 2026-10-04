import NetInfo from '@react-native-community/netinfo';
import { randomUUID } from 'expo-crypto';
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { AppState, Platform } from 'react-native';

import * as api from './api';
import { applyOptimistic } from './data';
import { clearReportFiles } from './reportFiles';
import { clearToken, getToken, setToken } from './secure';
import { getJSON, removeKey, setJSON } from './storage';
import type { Op, QueuedOp, School, Session, Snapshot, User } from './types';

const PUSH_BATCH = 20;
const AUTO_SYNC_MS = 3 * 60 * 1000;
const MAX_BACKOFF_MS = 5 * 60 * 1000;

interface Cache {
  snapshot: Snapshot | null;
  serverTime: string | null;
  etag: string | null;
  lastSyncedAt: string | null;
}

interface State extends Cache {
  ready: boolean;
  online: boolean;
  syncing: boolean;
  syncError: string | null;
  session: Session | null;
  outbox: QueuedOp[];
  failed: QueuedOp[];
  notices: string[];
}

const emptyCache: Cache = { snapshot: null, serverTime: null, etag: null, lastSyncedAt: null };
const initialState: State = {
  ...emptyCache,
  ready: false,
  online: true,
  syncing: false,
  syncError: null,
  session: null,
  outbox: [],
  failed: [],
  notices: [],
};

type StoredSession = Omit<Session, 'token'>;

export const isApproved = (school?: School | null) => school?.approval_status === 'APPROVED';

interface Store extends State {
  signIn: (apiUrl: string, username: string, password: string, schoolCode: string) => Promise<void>;
  signUp: (apiUrl: string, input: api.RegisterInput) => Promise<void>;
  signOut: () => Promise<void>;
  refreshStatus: () => Promise<void>;
  syncNow: () => Promise<void>;
  enqueue: (op: Op, label: string) => Promise<void>;
  dismissFailed: (id: string) => Promise<void>;
  clearNotices: () => Promise<void>;
  /** Run an online-only server action, then refresh the snapshot. */
  runOnline: <T>(fn: (apiUrl: string, token: string) => Promise<T>) => Promise<T>;
}

const StoreContext = createContext<Store | null>(null);

export function useStore() {
  const store = useContext(StoreContext);
  if (!store) throw new Error('useStore must be used inside <StoreProvider>');
  return store;
}

export function StoreProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<State>(initialState);
  const ref = useRef<State>(initialState);
  const syncing = useRef(false);
  const backoff = useRef(0);
  const retryTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const syncRef = useRef<() => Promise<void>>(async () => {});

  const update = useCallback((patch: Partial<State>) => {
    ref.current = { ...ref.current, ...patch };
    setState(ref.current);
  }, []);

  const saveCache = useCallback(async (patch: Partial<Cache>) => {
    update(patch);
    const { snapshot, serverTime, etag, lastSyncedAt } = ref.current;
    await setJSON('cache', { snapshot, serverTime, etag, lastSyncedAt });
  }, [update]);

  const saveSession = useCallback(async (session: Session | null) => {
    update({ session });
    if (session) {
      const { token: _token, ...stored } = session;
      await setJSON('session', stored);
    }
  }, [update]);

  const saveQueues = useCallback(async (patch: Partial<Pick<State, 'outbox' | 'failed' | 'notices'>>) => {
    update(patch);
    await Promise.all(Object.entries(patch).map(([k, v]) => setJSON(k, v)));
  }, [update]);

  // Load everything cached on the device so the app opens instantly, even with no signal.
  useEffect(() => {
    (async () => {
      const [stored, token, cache, outbox, failed, notices] = await Promise.all([
        getJSON<StoredSession>('session'),
        getToken().catch(() => null),
        getJSON<Cache>('cache'),
        getJSON<QueuedOp[]>('outbox'),
        getJSON<QueuedOp[]>('failed'),
        getJSON<string[]>('notices'),
      ]);
      update({
        ...(cache ?? emptyCache),
        session: stored ? { ...stored, token } : null,
        outbox: outbox ?? [],
        failed: failed ?? [],
        notices: notices ?? [],
        ready: true,
      });
      syncRef.current();
    })();
  }, [update]);

  const handleAuthError = useCallback(async (e: unknown) => {
    if (!(e instanceof api.ApiError)) return false;
    const session = ref.current.session;
    if (e.status === 401 && session) {
      await clearToken();
      await saveSession({ ...session, token: null });
      return true;
    }
    if (e.code === 'pending_approval' && session) {
      await saveSession({ ...session, school: { ...session.school, approval_status: 'PENDING' } });
      return true;
    }
    return false;
  }, [saveSession]);

  const scheduleRetry = useCallback(() => {
    if (retryTimer.current) clearTimeout(retryTimer.current);
    backoff.current = Math.min(backoff.current ? backoff.current * 2 : 5000, MAX_BACKOFF_MS);
    retryTimer.current = setTimeout(() => syncRef.current(), backoff.current);
  }, []);

  const syncNow = useCallback(async () => {
    const session = ref.current.session;
    if (syncing.current || !session?.token || !isApproved(session.school)) return;
    syncing.current = true;
    update({ syncing: true, syncError: null });
    try {
      // 1. Upload offline changes in small batches (each batch survives a dropped connection).
      while (ref.current.outbox.length) {
        const batch = ref.current.outbox.slice(0, PUSH_BATCH);
        const results = await api.pushOps(session.apiUrl, session.token, batch);
        const byId = new Map(results.map((r) => [r.id, r]));
        const failed: QueuedOp[] = [];
        const notices: string[] = [];
        for (const op of batch) {
          const r = byId.get(op.id);
          if (!r) continue;
          if (r.ok === false) failed.push({ ...op, error: r.error ?? 'Rejected by server' });
          if (r.conflicts?.length) {
            notices.push(`${op.label}: ${r.conflicts.length} mark(s) were changed by someone else on the server, so your offline value was not applied.`);
          }
          if (r.rejected?.length) notices.push(`${op.label}: ${r.rejected.length} invalid mark(s) were skipped.`);
        }
        const done = new Set(byId.keys());
        if (!batch.some((op) => done.has(op.id))) break;
        await saveQueues({
          outbox: ref.current.outbox.filter((op) => !done.has(op.id)),
          failed: [...ref.current.failed, ...failed],
          notices: [...ref.current.notices, ...notices],
        });
        // Server state changed, so force a full download next.
        await saveCache({ etag: null });
      }

      // 2. Download the latest snapshot (304 when nothing changed).
      const result = await api.pullSnapshot(session.apiUrl, session.token, ref.current.etag);
      const now = new Date().toISOString();
      if (result.notModified) {
        await saveCache({ lastSyncedAt: now, etag: result.etag });
      } else {
        // Keep showing anything recorded while this download was in flight.
        const pending = ref.current.outbox;
        const snapshot = pending.reduce(applyOptimistic, result.data);
        await saveCache({
          snapshot,
          serverTime: result.serverTime,
          etag: pending.length ? null : result.etag,
          lastSyncedAt: now,
        });
        const { user, school } = result.data;
        await saveSession({ ...ref.current.session!, user, school });
      }
      backoff.current = 0;
    } catch (e) {
      if (!(await handleAuthError(e))) {
        const network = e instanceof api.ApiError && e.network;
        update({ syncError: network ? 'No connection — will retry automatically.' : (e as Error).message });
        scheduleRetry();
      }
    } finally {
      syncing.current = false;
      update({ syncing: false });
    }
  }, [handleAuthError, saveCache, saveQueues, saveSession, scheduleRetry, update]);

  useEffect(() => {
    syncRef.current = syncNow;
  }, [syncNow]);

  // Sync automatically when the signal comes back, when the app is reopened, and periodically.
  useEffect(() => {
    // Reachability probes hit a third-party URL that may be blocked or slow on poor
    // networks; rely on link state and let real API calls decide.
    NetInfo.configure({ reachabilityShouldRun: () => false });
    const unsubNet = NetInfo.addEventListener((net) => {
      const online = net.isConnected !== false;
      const wasOnline = ref.current.online;
      update({ online });
      if (online && !wasOnline) {
        backoff.current = 0;
        syncRef.current();
      }
    });
    // On web NetInfo only watches navigator.connection, which may not fire when the
    // link comes back; the window online/offline events are more reliable.
    const refreshNet = () => { NetInfo.refresh(); };
    const watchWindow = Platform.OS === 'web' && typeof window !== 'undefined';
    if (watchWindow) {
      window.addEventListener('online', refreshNet);
      window.addEventListener('offline', refreshNet);
    }
    const appState = AppState.addEventListener('change', (s) => {
      if (s === 'active') {
        refreshNet();
        syncRef.current();
      }
    });
    const interval = setInterval(() => {
      if (ref.current.online) syncRef.current();
      else refreshNet();
    }, AUTO_SYNC_MS);
    return () => {
      unsubNet();
      if (watchWindow) {
        window.removeEventListener('online', refreshNet);
        window.removeEventListener('offline', refreshNet);
      }
      appState.remove();
      clearInterval(interval);
      if (retryTimer.current) clearTimeout(retryTimer.current);
    };
  }, [update]);

  const startSession = useCallback(async (apiUrl: string, auth: api.AuthResult) => {
    const previous = ref.current.session;
    if (!previous || previous.user.id !== auth.user.id || previous.school.id !== auth.school.id) {
      // Different account on this device: never mix its cached data or queued changes.
      await Promise.all(['cache', 'outbox', 'failed', 'notices', 'reports'].map(removeKey));
      await clearReportFiles().catch(() => {});
      update({ ...emptyCache, outbox: [], failed: [], notices: [] });
    }
    await setToken(auth.token);
    await saveSession({ apiUrl: api.normalizeUrl(apiUrl), token: auth.token, user: auth.user, school: auth.school });
    syncRef.current();
  }, [saveSession, update]);

  const signIn = useCallback(async (apiUrl: string, username: string, password: string, schoolCode: string) => {
    const auth = await api.login(apiUrl, username, password, schoolCode);
    await startSession(apiUrl, auth);
  }, [startSession]);

  const signUp = useCallback(async (apiUrl: string, input: api.RegisterInput) => {
    const auth = await api.register(apiUrl, input);
    await startSession(apiUrl, auth);
  }, [startSession]);

  const signOut = useCallback(async () => {
    const session = ref.current.session;
    if (session?.token) api.logout(session.apiUrl, session.token).catch(() => {});
    await clearToken();
    await Promise.all(['session', 'cache', 'outbox', 'failed', 'notices', 'reports'].map(removeKey));
    await clearReportFiles().catch(() => {});
    update({ ...emptyCache, session: null, outbox: [], failed: [], notices: [], syncError: null });
  }, [update]);

  const refreshStatus = useCallback(async () => {
    const session = ref.current.session;
    if (!session?.token) return;
    try {
      const { user, school } = await api.me(session.apiUrl, session.token);
      await saveSession({ ...session, user, school });
      if (isApproved(school)) syncRef.current();
    } catch (e) {
      if (!(await handleAuthError(e))) throw e;
    }
  }, [handleAuthError, saveSession]);

  const enqueue = useCallback(async (op: Op, label: string) => {
    const queued = { ...op, id: randomUUID(), label, created_at: new Date().toISOString() } as QueuedOp;
    const snapshot = ref.current.snapshot ? applyOptimistic(ref.current.snapshot, op) : null;
    await saveCache({ snapshot, etag: null });
    await saveQueues({ outbox: [...ref.current.outbox, queued] });
    if (ref.current.online) setTimeout(() => syncRef.current(), 300);
  }, [saveCache, saveQueues]);

  const dismissFailed = useCallback(async (id: string) => {
    await saveQueues({ failed: ref.current.failed.filter((op) => op.id !== id) });
  }, [saveQueues]);

  const clearNotices = useCallback(async () => {
    await saveQueues({ notices: [] });
  }, [saveQueues]);

  const runOnline = useCallback(async <T,>(fn: (apiUrl: string, token: string) => Promise<T>) => {
    const session = ref.current.session;
    if (!session?.token) throw new api.ApiError('Please sign in again.', { status: 401 });
    try {
      const result = await fn(session.apiUrl, session.token);
      await saveCache({ etag: null });
      syncRef.current();
      return result;
    } catch (e) {
      await handleAuthError(e);
      throw e;
    }
  }, [handleAuthError, saveCache]);

  const value = useMemo<Store>(() => ({
    ...state, signIn, signUp, signOut, refreshStatus, syncNow, enqueue, dismissFailed, clearNotices, runOnline,
  }), [state, signIn, signUp, signOut, refreshStatus, syncNow, enqueue, dismissFailed, clearNotices, runOnline]);

  return <StoreContext.Provider value={value}>{children}</StoreContext.Provider>;
}

export type { User };
