import type {
  AttendanceStatus, Fee, Op, Snapshot, Student, Subject,
} from './types';


export interface ClassOption {
  key: string;
  grade_id: number;
  stream_id: number | null;
  label: string;
}

export const fullName = (s: Pick<Student, 'first_name' | 'last_name'>) => `${s.first_name} ${s.last_name}`.trim();

export function localISODate(d = new Date()) {
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

export function shiftISODate(iso: string, days: number) {
  const [y, m, d] = iso.split('-').map(Number);
  return localISODate(new Date(y, m - 1, d + days));
}

export function formatMoney(n: number) {
  return `KSH ${Math.round(n).toLocaleString()}`;
}

export function timeAgo(iso: string | null) {
  if (!iso) return 'never';
  const secs = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (secs < 60) return 'just now';
  if (secs < 3600) return `${Math.floor(secs / 60)} min ago`;
  if (secs < 86400) return `${Math.floor(secs / 3600)} h ago`;
  return `${Math.floor(secs / 86400)} d ago`;
}

export function classLabel(snap: Snapshot, gradeId: number | null, streamId: number | null) {
  const grade = snap.grades.find((g) => g.id === gradeId);
  const stream = snap.streams.find((s) => s.id === streamId);
  if (grade && stream) return `${grade.name} ${stream.name}`;
  return grade?.name ?? 'No class';
}

/** Streams, plus grades that have no streams. */
export function allClasses(snap: Snapshot): ClassOption[] {
  const out: ClassOption[] = [];
  for (const g of [...snap.grades].sort((a, b) => a.sequence - b.sequence)) {
    const streams = snap.streams.filter((s) => s.grade_id === g.id);
    if (!streams.length) {
      out.push({ key: `g${g.id}`, grade_id: g.id, stream_id: null, label: g.name });
    }
    for (const s of streams) {
      out.push({ key: `s${s.id}`, grade_id: g.id, stream_id: s.id, label: `${g.name} ${s.name}` });
    }
  }
  return out;
}

export function studentsInClass(snap: Snapshot, c: ClassOption) {
  return snap.students.filter((s) =>
    c.stream_id ? s.stream_id === c.stream_id : s.grade_id === c.grade_id && !s.stream_id,
  );
}

export function attendanceClasses(snap: Snapshot): ClassOption[] {
  const streams = allClasses(snap).filter((c) => c.stream_id !== null);
  if (snap.user.is_admin) return streams;
  const t = snap.user.teacher;
  return streams.filter((c) => {
    if (t?.is_class_teacher && (t.assigned_stream_id === c.stream_id
      || (t.assigned_stream_id === null && t.assigned_grade_id === c.grade_id))) {
      return true;
    }
    return snap.assignments.some((a) => a.stream_id === c.stream_id
      || (a.stream_id === null && a.grade_id === c.grade_id));
  });
}

export function subjectsForClass(snap: Snapshot, c: ClassOption): Subject[] {
  if (snap.user.is_admin) {
    const category = snap.grades.find((g) => g.id === c.grade_id)?.category_code ?? '';
    return snap.subjects.filter((s) => !s.category_codes.length || s.category_codes.includes(category));
  }
  const ids = new Set(
    snap.assignments
      .filter((a) => a.grade_id === c.grade_id && (a.stream_id === null || a.stream_id === c.stream_id))
      .map((a) => a.subject_id),
  );
  return snap.subjects.filter((s) => ids.has(s.id));
}

export function markingClasses(snap: Snapshot) {
  return allClasses(snap).filter((c) => subjectsForClass(snap, c).length > 0 && studentsInClass(snap, c).length > 0);
}

export function assessmentsForGrade(snap: Snapshot, gradeId: number) {
  return snap.assessments.filter((a) => !a.pending && (!a.grade_ids.length || a.grade_ids.includes(gradeId)));
}

export function feeStatus(fee: Pick<Fee, 'due' | 'paid'>) {
  if (fee.paid > fee.due) return 'OVERPAID';
  if (fee.paid === fee.due && fee.due > 0) return 'PAID';
  if (fee.paid > 0) return 'PARTIAL';
  return 'UNPAID';
}

export const ATTENDANCE_LABELS: Record<AttendanceStatus, string> = { P: 'Present', A: 'Absent', L: 'Late' };

/** Show an offline change in the cached data right away; the next sync replaces it with server truth. */
export function applyOptimistic(snap: Snapshot, op: Op): Snapshot {
  switch (op.type) {
    case 'attendance': {
      const ids = new Set(op.data.records.map((r) => r.student_id));
      return {
        ...snap,
        attendance: [
          ...snap.attendance.filter(([sid, date]) => !(ids.has(sid) && date === op.data.date)),
          ...op.data.records.map((r) => [r.student_id, op.data.date, r.status] as [number, string, AttendanceStatus]),
        ],
      };
    }
    case 'marks': {
      const { assessment_id, subject_id, max_score, scores } = op.data;
      const ids = new Set(scores.map((s) => s.student_id));
      return {
        ...snap,
        marks: [
          ...snap.marks.filter(([sid, aid, subj]) => !(ids.has(sid) && aid === assessment_id && subj === subject_id)),
          ...scores
            .filter((s) => s.score !== null)
            .map((s) => [s.student_id, assessment_id, subject_id, s.score, max_score] as Snapshot['marks'][number]),
        ],
      };
    }
    case 'payment':
      return {
        ...snap,
        fees: snap.fees.map((f) => {
          if (f.id !== op.data.student_fee_id) return f;
          const paid = f.paid + op.data.amount;
          return { ...f, paid, status: feeStatus({ due: f.due, paid }) };
        }),
      };
    case 'subject_assignment': {
      if (!snap.admin) return snap;
      const { subject_id, teacher_id, remove } = op.data;
      const stream_id = op.data.stream_id ?? null;
      const grade_id = stream_id ? snap.streams.find((s) => s.id === stream_id)?.grade_id ?? null : op.data.grade_id ?? null;
      const rows = snap.admin.subject_assignments.filter((a) =>
        !(a.subject_id === subject_id && a.stream_id === stream_id && a.grade_id === grade_id));
      if (!remove && teacher_id) rows.push({ id: -Date.now(), teacher_id, subject_id, grade_id, stream_id });
      return { ...snap, admin: { ...snap.admin, subject_assignments: rows } };
    }
    case 'class_teacher': {
      if (!snap.admin) return snap;
      const stream_id = op.data.stream_id ?? null;
      const grade_id = stream_id ? snap.streams.find((s) => s.id === stream_id)?.grade_id ?? null : op.data.grade_id ?? null;
      const assigned = !!(stream_id || grade_id);
      return {
        ...snap,
        admin: {
          ...snap.admin,
          teachers: snap.admin.teachers.map((t) => t.id === op.data.teacher_id
            ? { ...t, is_class_teacher: assigned, assigned_grade_id: grade_id, assigned_stream_id: stream_id }
            : t),
        },
      };
    }
    case 'assessment_create': {
      const { temp_id, name, type, grade_ids, deadline } = op.data;
      if (snap.assessments.some((a) => a.id === temp_id)) return snap;
      return {
        ...snap,
        assessments: [
          { id: temp_id, name, type, deadline, grade_ids: type === 'SPECIFIC' ? grade_ids : [], max_scores: {}, pending: true },
          ...snap.assessments,
        ],
      };
    }
    case 'assessment_update':
      return {
        ...snap,
        assessments: snap.assessments.map((a) =>
          a.id === op.data.assessment_id ? { ...a, deadline: op.data.deadline } : a),
      };
  }
}

export const teacherName = (t: { first_name: string; last_name: string }) => `${t.first_name} ${t.last_name}`.trim();

/** Classes a teacher may download whole-class reports for (admins: all). */
export function reportClasses(snap: Snapshot): ClassOption[] {
  const classes = allClasses(snap);
  if (snap.user.is_admin) return classes;
  const t = snap.user.teacher;
  if (!t?.is_class_teacher) return [];
  return classes.filter((c) => t.assigned_stream_id
    ? c.stream_id === t.assigned_stream_id
    : c.stream_id === null && c.grade_id === t.assigned_grade_id);
}
