# Mwalimu Ease mobile (Expo)

Offline-first companion app for the Mwalimu Ease Django portal, built for teachers and
school admins with poor or intermittent network.

- **Online only:** school registration and sign-in (`/api/mobile/register|login/`).
- **Works offline after the first sync:** learners, fee balances, marks, attendance (last 30 days)
  and the published timetable are cached on the device.
- **Recorded offline, uploaded later:** attendance, marks (single-paper) and fee payments go into an
  on-device outbox and upload automatically when signal returns (on reconnect, app resume, and every
  few minutes). Each change carries a unique id so retries never double-post a payment.
- **Admin tools:** subject/class-teacher assignments, new assessments and deadline changes are
  queued offline like marks. Adding/editing/removing a teacher (creates a login) and deleting an
  assessment need a connection.
- **Report cards:** the web report-card PDF is downloaded while online and saved on the device
  (`expo-file-system`; Cache Storage on web), then opened/shared offline via `expo-sharing`.
- **Small downloads:** `/api/mobile/sync/` returns one gzip'd snapshot with an ETag; when nothing
  changed the server answers `304` with no body.

## Run

```bash
npm install
npx expo start          # scan the QR code with a development build / Expo Go, or press w for web
```

The server URL defaults to `extra.apiUrl` in `app.json` (`https://mwalimuease.com`) and can be
changed on the sign-in screen under **Server settings** (e.g. `http://192.168.x.x:8000` for a local
Django server).

## Checks

```bash
npx tsc --noEmit
npx expo lint
```

## Layout

- `src/app/` — screens (Expo Router): `login`, `register`, `pending`, `(tabs)/` (home, learners,
  attendance, marks, timetable), `student/[id]`, `manage/` (teachers, assessments), `reports`.
- `src/lib/api.ts` — HTTP client for `/api/mobile/*`.
- `src/lib/store.tsx` — session, offline cache, outbox and automatic sync.
- `src/lib/data.ts` — selectors and optimistic updates applied to the cached snapshot.
- `src/lib/reportFiles*.ts` — downloaded report PDFs kept on the device.
- `src/lib/storage*.ts`, `src/lib/secure*.ts` — on-device storage (files / SecureStore; localStorage on web).
