export type ApprovalStatus = 'PENDING' | 'APPROVED' | 'REJECTED' | string;

export interface School {
  id: number;
  name: string;
  code: string;
  approval_status: ApprovalStatus;
  is_paid: boolean;
  pro_expiry_date: string | null;
}

export interface User {
  id: number;
  username: string;
  name: string;
  role: string;
  is_admin: boolean;
  teacher: {
    id: number;
    is_class_teacher: boolean;
    assigned_grade_id: number | null;
    assigned_stream_id: number | null;
  } | null;
}

export interface Grade { id: number; name: string; sequence: number; category_code: string }
export interface Stream { id: number; name: string; grade_id: number }
export interface Subject { id: number; name: string; code: string; category_codes: string[] }
export interface Assignment { subject_id: number; grade_id: number | null; stream_id: number | null }
export interface Assessment {
  id: number;
  name: string;
  type: string;
  deadline: string | null;
  grade_ids: number[];
  max_scores: Record<string, { max: number; multi: boolean }>;
  /** Created offline; marks can be entered once the server has it. */
  pending?: boolean;
}
export interface Student {
  id: number;
  first_name: string;
  last_name: string;
  admission_number: string;
  gender: string;
  grade_id: number | null;
  stream_id: number | null;
}
export interface Fee { id: number; student_id: number; label: string; due: number; paid: number; status: string }
export interface Period { id: number; name: string; start: string; end: string; is_break: boolean; sequence: number }
export interface TimetableEntry {
  day: string;
  period_id: number;
  stream_id: number | null;
  grade_id: number | null;
  subject: string;
  teacher: string;
  room: string;
  mine: boolean;
}

export type AttendanceStatus = 'P' | 'A' | 'L';
/** [student_id, assessment_id, subject_id, score, max_score] */
export type MarkRow = [number, number, number, number | null, number];
/** [student_id, iso_date, status] */
export type AttendanceRow = [number, string, AttendanceStatus];

export interface Snapshot {
  school: School;
  user: User;
  active_term: { id: number; name: string; year: number } | null;
  grades: Grade[];
  streams: Stream[];
  subjects: Subject[];
  assignments: Assignment[];
  assessments: Assessment[];
  students: Student[];
  marks: MarkRow[];
  attendance: AttendanceRow[];
  fees: Fee[];
  timetable: { periods: Period[]; entries: TimetableEntry[] };
  /** Only sent to admins. */
  admin: AdminData | null;
}

export interface TeacherInfo {
  id: number;
  first_name: string;
  last_name: string;
  username: string;
  role: string;
  is_class_teacher: boolean;
  assigned_grade_id: number | null;
  assigned_stream_id: number | null;
}
export interface SubjectAssignmentRow {
  id: number;
  teacher_id: number;
  subject_id: number;
  grade_id: number | null;
  stream_id: number | null;
}
export interface AdminData {
  teachers: TeacherInfo[];
  subject_assignments: SubjectAssignmentRow[];
  /** grade_id -> subject ids allowed for that grade */
  valid_subjects: Record<string, number[]>;
  /** assessment_id -> number of marks entered */
  mark_counts: Record<string, number>;
}

export interface AttendanceOpData {
  stream_id: number;
  date: string;
  records: { student_id: number; status: AttendanceStatus }[];
}
export interface MarksOpData {
  assessment_id: number;
  subject_id: number;
  max_score: number;
  synced_at: string | null;
  scores: { student_id: number; score: number | null }[];
}
export interface PaymentOpData {
  student_fee_id: number;
  amount: number;
  method: 'CASH' | 'MPESA' | 'BANK';
  reference: string;
}

/** A class is a stream, or a grade that has no streams. */
export interface ClassRef { stream_id?: number | null; grade_id?: number | null }
export interface SubjectAssignmentOpData extends ClassRef {
  subject_id: number;
  teacher_id?: number;
  remove?: boolean;
}
export interface ClassTeacherOpData extends ClassRef { teacher_id: number }
export interface AssessmentCreateOpData {
  /** Negative id used locally until the server assigns a real one. */
  temp_id: number;
  name: string;
  type: 'ALL' | 'SPECIFIC';
  grade_ids: number[];
  deadline: string | null;
}
export interface AssessmentUpdateOpData { assessment_id: number; deadline: string | null }

export type Op =
  | { type: 'attendance'; data: AttendanceOpData }
  | { type: 'marks'; data: MarksOpData }
  | { type: 'payment'; data: PaymentOpData }
  | { type: 'subject_assignment'; data: SubjectAssignmentOpData }
  | { type: 'class_teacher'; data: ClassTeacherOpData }
  | { type: 'assessment_create'; data: AssessmentCreateOpData }
  | { type: 'assessment_update'; data: AssessmentUpdateOpData };

export type QueuedOp = Op & { id: string; label: string; created_at: string; error?: string };

export interface Session {
  apiUrl: string;
  token: string | null;
  user: User;
  school: School;
}
