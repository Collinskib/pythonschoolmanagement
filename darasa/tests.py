"""Darasa core-logic tests — clash detection, attendance, spaces, notes."""
from datetime import timedelta

from django.test import RequestFactory, TestCase
from django.utils import timezone

from portal.models import (
    AcademicTerm, GradeCategory, GradeDefinition, School,
    StreamDefinition, Student, Subject, SubjectAssignment, TeacherProfile,
    User,
)

from .access import actor_kind, can_manage_space, student_spaces
from .models import (
    Assignment, DarasaSettings, Item, Note, SubjectSpace, Unit,
    VcAttendance, VcParticipantLog, VcSession,
)
from .services import (
    finalize_attendance, ensure_spaces, missing_students, publish_note,
    session_conflicts, snapshot_version,
)


class DarasaTestBase(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name='Darasa School', code='DRS01', approval_status='APPROVED',
            is_paid=True)
        self.other = School.objects.create(
            name='Other', code='DRS02', approval_status='APPROVED',
            is_paid=True)
        self.admin = User.objects.create_user(
            username='a@drs', password='x',
            role=User.Role.ADMIN, school=self.school)
        t_user = User.objects.create_user(
            username='t@drs', password='x',
            role=User.Role.TEACHER, school=self.school)
        self.teacher = TeacherProfile.objects.create(
            school=self.school, user=t_user,
            first_name='T', last_name='Eacher')
        self.cat = GradeCategory.objects.create(name='Junior', code='JNR')
        self.grade = GradeDefinition.objects.create(
            school=self.school, name='G7', sequence=7, category=self.cat)
        self.stream = StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name='East')
        self.math = Subject.objects.create(
            school=self.school, name='Maths', code='MAT')
        self.term = AcademicTerm.objects.create(
            school=self.school, name='Term 1', year=2025,
            start_date=timezone.localdate(),
            end_date=timezone.localdate() + timedelta(days=90),
            is_active=True)
        self.student = Student.objects.create(
            school=self.school, first_name='K', last_name='Id',
            admission_number='ADM1', grade=self.grade, stream=self.stream)
        SubjectAssignment.objects.create(
            school=self.school, teacher=self.teacher,
            stream=self.stream, subject=self.math)


class ClashTests(DarasaTestBase):
    def _mk(self, start_hour, end_hour, **kw):
        day = (timezone.now().replace(hour=0, minute=0, second=0,
                                      microsecond=0) + timedelta(days=1))
        return VcSession.objects.create(
            school=self.school, stream=self.stream, subject=self.math,
            host=self.teacher, title='Cls',
            status=VcSession.Status.SCHEDULED,
            start_at=day.replace(hour=start_hour),
            end_at=day.replace(hour=end_hour), **kw)

    def test_same_stream_overlap_conflicts(self):
        s1 = self._mk(9, 10)
        self.assertTrue(session_conflicts(
            self.school, stream=self.stream, host=self.teacher,
            start_at=s1.start_at, end_at=s1.end_at).exists())
        # Adjacent, not overlapping → no clash
        self.assertFalse(session_conflicts(
            self.school, stream=self.stream, host=self.teacher,
            start_at=s1.end_at,
            end_at=s1.end_at + timedelta(hours=1)).exists())

    def test_drafts_do_not_clash(self):
        day = (timezone.now().replace(hour=0, minute=0, second=0,
                                      microsecond=0) + timedelta(days=1))
        draft = VcSession.objects.create(
            school=self.school, stream=self.stream, host=self.teacher,
            title='Draft', status=VcSession.Status.DRAFT,
            start_at=day.replace(hour=9), end_at=day.replace(hour=10))
        self.assertFalse(session_conflicts(
            self.school, stream=self.stream, host=self.teacher,
            start_at=draft.start_at, end_at=draft.end_at).exists())

    def test_exclude_self(self):
        s1 = self._mk(9, 10)
        self.assertFalse(session_conflicts(
            self.school, stream=self.stream, host=self.teacher,
            start_at=s1.start_at, end_at=s1.end_at,
            exclude_pk=s1.pk).exists())

    def test_other_school_hidden(self):
        s1 = self._mk(9, 10)
        self.assertFalse(session_conflicts(
            self.other, stream=None, host=None,
            start_at=s1.start_at, end_at=s1.end_at).exists())


class AttendanceTests(DarasaTestBase):
    def setUp(self):
        super().setUp()
        self.cfg = DarasaSettings.for_school(self.school)
        self.cfg.min_present_pct = 50
        self.cfg.late_after_minutes = 5
        self.cfg.save()
        now = timezone.now()
        self.sess = VcSession.objects.create(
            school=self.school, stream=self.stream, subject=self.math,
            host=self.teacher, title='Cls',
            start_at=now - timedelta(hours=1), end_at=now,
            status=VcSession.Status.ENDED)

    def _log(self, joined_offset_min, left_offset_min):
        return VcParticipantLog.objects.create(
            school=self.school, session=self.sess, student=self.student,
            name='K Id',
            joined_at=self.sess.start_at + timedelta(minutes=joined_offset_min),
            left_at=self.sess.start_at + timedelta(minutes=left_offset_min))

    def _finalize(self):
        finalize_attendance(self.sess)
        return VcAttendance.objects.get(
            session=self.sess, student=self.student)

    def test_present(self):
        self._log(2, 40)
        a = self._finalize()
        self.assertEqual(a.status, VcAttendance.Status.PRESENT)
        self.assertEqual(a.minutes_present, 38)

    def test_late(self):
        self._log(10, 45)
        a = self._finalize()
        self.assertEqual(a.status, VcAttendance.Status.LATE)
        self.assertEqual(a.late_minutes, 5)

    def test_absent_below_minimum(self):
        self._log(1, 8)
        a = self._finalize()
        self.assertEqual(a.status, VcAttendance.Status.ABSENT)

    def test_no_show_absent(self):
        a = self._finalize()
        self.assertEqual(a.status, VcAttendance.Status.ABSENT)
        self.assertEqual(a.minutes_present, 0)


class SpaceTests(DarasaTestBase):
    def test_ensure_spaces_creates_and_covers_stream(self):
        ensure_spaces(self.school)
        space = SubjectSpace.objects.get(
            school=self.school, stream=self.stream, subject=self.math)
        self.assertIn(space, list(student_spaces(self.student)))
        # Idempotent
        ensure_spaces(self.school)
        self.assertEqual(SubjectSpace.objects.filter(
            school=self.school).count(), 1)

    def test_admin_and_assigned_teacher_can_manage(self):
        ensure_spaces(self.school)
        space = SubjectSpace.objects.first()
        self.assertTrue(can_manage_space(self.admin, None, space))
        self.assertTrue(can_manage_space(
            self.teacher.user, self.teacher, space))


class NoteTests(DarasaTestBase):
    def setUp(self):
        super().setUp()
        ensure_spaces(self.school)
        self.space = SubjectSpace.objects.first()
        self.unit = Unit.objects.create(
            school=self.school, space=self.space, title='U1', position=1)
        self.item = Item.objects.create(
            school=self.school, unit=self.unit, kind=Item.Kind.NOTE,
            title='N1', position=1)
        self.note = Note.objects.create(
            school=self.school, item=self.item, body='<p>hi</p>')

    def test_publish_sets_published(self):
        publish_note(self.note, actor=self.admin)
        self.note.refresh_from_db()
        self.assertEqual(self.note.status, Note.Status.PUBLISHED)
        self.assertIsNotNone(self.note.published_at)

    def test_version_snapshot(self):
        snapshot_version(self.note, what_changed='first', minor=False,
                         editor=self.admin)
        self.assertEqual(self.note.versions.count(), 1)
        self.assertEqual(self.note.versions.first().version_no, 1)


class MissingTests(DarasaTestBase):
    def test_missing_students_counts_non_submitters(self):
        ensure_spaces(self.school)
        space = SubjectSpace.objects.first()
        unit = Unit.objects.create(
            school=self.school, space=space, title='U1', position=1)
        item = Item.objects.create(
            school=self.school, unit=unit, kind=Item.Kind.ASSIGNMENT,
            title='HW', position=1)
        a = Assignment.objects.create(
            school=self.school, item=item,
            due_at=timezone.now() + timedelta(days=2))
        self.assertEqual([s.pk for s in missing_students(a)],
                         [self.student.pk])


class ActorTests(DarasaTestBase):
    def test_actor_kind(self):
        rf = RequestFactory()
        req = rf.get('/')
        req.user = self.admin
        req.session = {}
        self.assertEqual(actor_kind(req), 'ADMIN')
        req.user = type('Anon', (), {'is_authenticated': False})()
        self.assertIsNone(actor_kind(req))
