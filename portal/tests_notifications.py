from datetime import date, timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from django.contrib.auth import get_user_model

from portal.models import (
    School, GradeDefinition, StreamDefinition, Student, GradeCategory,
    Subject, TeacherProfile, SubjectAssignment, Assessment, Mark, Notification,
    AcademicTerm,
)
from portal.notifications import (
    notify, send_assessment_deadline_reminders,
)

User = get_user_model()


class NotificationTestBase(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name="Notify School", code="NTF01", approval_status='APPROVED',
        )
        self.admin = User.objects.create_user(
            username="admin@ntf", password="password",
            role=User.Role.ADMIN, school=self.school,
        )
        self.cat = GradeCategory.objects.create(name="Primary", code="PRI")
        self.grade = GradeDefinition.objects.create(
            school=self.school, name="Grade 5", sequence=5, category=self.cat,
        )
        self.grade2 = GradeDefinition.objects.create(
            school=self.school, name="Grade 6", sequence=6, category=self.cat,
        )
        self.stream = StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name="North",
        )
        self.stream2 = StreamDefinition.objects.create(
            school=self.school, grade=self.grade2, name="West",
        )
        self.math = Subject.objects.create(school=self.school, name="Mathematics")

        # Teacher teaching math in stream (grade 5)
        self.t_user = User.objects.create_user(
            username="teacher@ntf", password="password",
            role=User.Role.TEACHER, school=self.school,
        )
        self.teacher = TeacherProfile.objects.create(
            school=self.school, user=self.t_user,
            first_name="T", last_name="Eacher",
        )
        SubjectAssignment.objects.create(
            school=self.school, teacher=self.teacher,
            subject=self.math, stream=self.stream,
        )

        # Teacher in a different grade (grade 6)
        self.t2_user = User.objects.create_user(
            username="teacher2@ntf", password="password",
            role=User.Role.TEACHER, school=self.school,
        )
        self.teacher2 = TeacherProfile.objects.create(
            school=self.school, user=self.t2_user,
            first_name="T2", last_name="Eacher",
        )
        SubjectAssignment.objects.create(
            school=self.school, teacher=self.teacher2,
            subject=self.math, stream=self.stream2,
        )

        self.student = Student.objects.create(
            school=self.school, first_name="Stu", last_name="Dent",
            admission_number="N1", grade=self.grade, stream=self.stream,
        )
        self.student2 = Student.objects.create(
            school=self.school, first_name="Stu2", last_name="Dent",
            admission_number="N2", grade=self.grade2, stream=self.stream2,
        )

        # Creating the first teacher + learner fires check_activation, which
        # now sends admins a "School activated" notification. Remove it so
        # the tests below only count the notifications they trigger.
        Notification.objects.filter(
            school=self.school,
            dedupe_key=f'school-activated-{self.school.pk}',
        ).delete()

        self.term = AcademicTerm.objects.create(
            school=self.school, name="Term 1", year=2026, is_active=True,
            start_date=date(2026, 1, 6), end_date=date(2026, 4, 4),
        )

    def _create_assessment(self, a_type='ALL', deadline=None, grades=None):
        self.client.login(username="admin@ntf", password="password")
        data = {
            'name': 'Midterm CAT', 'type': a_type,
            'academic_term': self.term.id, 'academic_year': 2026,
            'deadline': deadline or '',
        }
        if grades:
            data['grades'] = [str(g) for g in grades]
        return self.client.post(reverse('portal:assessment_settings'), data)


class NotifyHelperTests(NotificationTestBase):
    def test_dedupe_and_actor_skip(self):
        n1 = notify(self.school, [self.t_user], title="Hello", dedupe_key="k1")
        n2 = notify(self.school, [self.t_user], title="Hello again", dedupe_key="k1")
        self.assertEqual((n1, n2), (1, 0))
        self.assertEqual(Notification.objects.count(), 1)

        # actor never notified about own action
        n3 = notify(self.school, [self.t_user], title="Self", actor=self.t_user)
        self.assertEqual(n3, 0)

    def test_wrong_school_recipient_skipped(self):
        outsider = User.objects.create_user(
            username="out@x", password="x", role=User.Role.TEACHER,
            school=School.objects.create(name="X", code="X1", approval_status='APPROVED'),
        )
        self.assertEqual(notify(self.school, [outsider], title="Nope"), 0)


class AssessmentNotificationTests(NotificationTestBase):
    def test_create_all_classes_notifies_all_teachers(self):
        self._create_assessment()
        self.assertTrue(
            Notification.objects.filter(recipient=self.t_user, kind='ASSESSMENT').exists()
        )
        self.assertTrue(
            Notification.objects.filter(recipient=self.t2_user, kind='ASSESSMENT').exists()
        )
        # Admin who created it is not notified
        self.assertFalse(
            Notification.objects.filter(recipient=self.admin).exists()
        )

    def test_create_specific_scopes_recipients(self):
        self._create_assessment(a_type='SPECIFIC', grades=[self.grade.id])
        self.assertTrue(
            Notification.objects.filter(recipient=self.t_user).exists()
        )
        self.assertFalse(
            Notification.objects.filter(recipient=self.t2_user).exists()
        )

    def test_deadline_update_notifies(self):
        self._create_assessment()
        assessment = Assessment.objects.get()
        Notification.objects.all().delete()

        self.client.post(
            reverse('portal:update_assessment_deadline', args=[assessment.pk]),
            {'deadline': '2026-03-01'},
        )
        n = Notification.objects.get(recipient=self.t_user)
        self.assertIn('Deadline updated', n.title)


class DeadlineReminderTests(NotificationTestBase):
    def setUp(self):
        super().setUp()
        self.assessment = Assessment.objects.create(
            school=self.school, name="CAT 1", academic_term=self.term,
            academic_year=2026, term='TERM_1', type='ALL',
            deadline=timezone.now().date() + timedelta(days=2),
        )

    def test_teacher_with_missing_marks_notified(self):
        sent, seen = send_assessment_deadline_reminders(days_ahead=3)
        self.assertEqual(seen, 1)
        # Both teachers have students without marks
        self.assertEqual(sent, 2)
        n = Notification.objects.get(recipient=self.t_user)
        self.assertEqual(n.kind, Notification.Kind.ASSESSMENT_DEADLINE)
        self.assertIn('CAT 1', n.title)
        self.assertTrue(
            Notification.objects.filter(recipient=self.t2_user).exists()
        )

    def test_fully_marked_teacher_not_notified(self):
        Mark.objects.create(
            school=self.school, student=self.student,
            assessment=self.assessment, subject=self.math, score=70,
        )
        Mark.objects.create(
            school=self.school, student=self.student2,
            assessment=self.assessment, subject=self.math, score=80,
        )
        sent, _ = send_assessment_deadline_reminders(days_ahead=3)
        self.assertEqual(sent, 0)
        self.assertEqual(Notification.objects.count(), 0)

    def test_idempotent_reruns(self):
        send_assessment_deadline_reminders(days_ahead=3)
        sent2, _ = send_assessment_deadline_reminders(days_ahead=3)
        self.assertEqual(sent2, 0)
        self.assertEqual(Notification.objects.count(), 2)

    def test_out_of_window_ignored(self):
        self.assessment.deadline = timezone.now().date() + timedelta(days=10)
        self.assessment.save()
        sent, seen = send_assessment_deadline_reminders(days_ahead=3)
        self.assertEqual((sent, seen), (0, 0))

    def test_completion_page_notify_button(self):
        self.client.login(username="admin@ntf", password="password")
        resp = self.client.post(reverse('portal:marks_completion'), {
            'action': 'notify_teachers', 'days': '3',
        })
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(
            Notification.objects.filter(
                kind=Notification.Kind.ASSESSMENT_DEADLINE
            ).count(),
            2,
        )

    def test_completion_page_notify_requires_admin(self):
        self.client.login(username="teacher@ntf", password="password")
        self.client.post(reverse('portal:marks_completion'), {
            'action': 'notify_teachers', 'days': '3',
        })
        self.assertEqual(Notification.objects.count(), 0)


class NotificationPurgeTests(NotificationTestBase):
    def test_notifications_older_than_two_weeks_purged(self):
        old = Notification.objects.create(
            school=self.school, recipient=self.t_user, title="old",
        )
        Notification.objects.filter(pk=old.pk).update(
            created_at=timezone.now() - timedelta(days=15)
        )
        fresh = Notification.objects.create(
            school=self.school, recipient=self.t_user, title="fresh",
        )
        school2 = School.objects.create(
            name="Other", code="NTF02", approval_status='APPROVED',
        )
        admin2 = User.objects.create_user(
            username="admin@ntf2", password="password",
            role=User.Role.ADMIN, school=school2,
        )
        other_old = Notification.objects.create(
            school=school2, recipient=admin2, title="x",
        )
        Notification.objects.filter(pk=other_old.pk).update(
            created_at=timezone.now() - timedelta(days=30)
        )

        # view-triggered purge removes only this school's stale rows
        self.client.login(username="admin@ntf", password="password")
        self.client.get(reverse('portal:notifications'))
        self.assertFalse(Notification.objects.filter(pk=old.pk).exists())
        self.assertTrue(Notification.objects.filter(pk=fresh.pk).exists())
        self.assertTrue(Notification.objects.filter(pk=other_old.pk).exists())

    def test_command_purges_all_schools(self):
        from django.core.management import call_command
        stale = Notification.objects.create(
            school=self.school, recipient=self.t_user, title="stale",
        )
        Notification.objects.filter(pk=stale.pk).update(
            created_at=timezone.now() - timedelta(days=20)
        )
        call_command('purge_old_notifications')
        self.assertFalse(Notification.objects.filter(pk=stale.pk).exists())


class NotificationViewTests(NotificationTestBase):
    def setUp(self):
        super().setUp()
        self.n = Notification.objects.create(
            school=self.school, recipient=self.t_user,
            title="Test note", body="Body",
            kind=Notification.Kind.ASSESSMENT,
            link='/academics/assessments/',
        )

    def test_list_and_open(self):
        self.client.login(username="teacher@ntf", password="password")
        resp = self.client.get(reverse('portal:notifications'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Test note')

        resp = self.client.get(reverse('portal:notification_open', args=[self.n.pk]))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.url, '/academics/assessments/')
        self.n.refresh_from_db()
        self.assertTrue(self.n.is_read)

    def test_mark_all(self):
        self.client.login(username="teacher@ntf", password="password")
        self.client.post(reverse('portal:notifications_mark_all'))
        self.assertFalse(
            Notification.objects.filter(recipient=self.t_user, is_read=False).exists()
        )

    def test_cannot_open_others_notification(self):
        self.client.login(username="teacher2@ntf", password="password")
        resp = self.client.get(reverse('portal:notification_open', args=[self.n.pk]))
        self.assertEqual(resp.status_code, 404)
        self.n.refresh_from_db()
        self.assertFalse(self.n.is_read)

    def test_context_processor_bell(self):
        self.client.login(username="teacher@ntf", password="password")
        resp = self.client.get(reverse('portal:notifications'))
        self.assertEqual(resp.context['unread_notifications'], 1)
        self.assertContains(resp, 'mn-bell-badge')


class TimetableNotificationTests(NotificationTestBase):
    def setUp(self):
        super().setUp()
        from portal.models import TimetableBatch, TimetableEntry, Period, Day, LearningStage
        self.batch = TimetableBatch.objects.create(
            school=self.school, academic_term=self.term,
            learning_stage=LearningStage.PRIMARY,
        )
        self.period = Period.objects.create(
            school=self.school, name="P1", start_time="08:00", end_time="08:40",
            sequence=1, learning_stage=LearningStage.PRIMARY,
        )
        # Entry for teacher's assignment (grade 5 math); teacher2 has no entries
        assignment = SubjectAssignment.objects.get(teacher=self.teacher)
        TimetableEntry.objects.create(
            school=self.school, batch=self.batch, day=Day.MON,
            period=self.period, stream=self.stream, assignment=assignment,
        )

    def test_publish_notifies_teachers(self):
        self.client.login(username="admin@ntf", password="password")
        resp = self.client.post(reverse('portal:publish_timetable', args=[self.batch.pk]))
        self.assertEqual(resp.status_code, 302)

        n = Notification.objects.get(recipient=self.t_user)
        self.assertEqual(n.kind, Notification.Kind.TIMETABLE)
        self.assertIn('Your timetable is available', n.title)
        self.assertEqual(n.link, f'/timetable/teacher/{self.teacher.pk}/')

        # Teacher with no entries gets the generic note
        n2 = Notification.objects.get(recipient=self.t2_user)
        self.assertIn('New timetable published', n2.title)

        # Re-publish is deduped
        Notification.objects.all().delete()
        self.batch.status = 'DRAFT'
        self.batch.save()
        self.client.post(reverse('portal:publish_timetable', args=[self.batch.pk]))
        self.assertEqual(
            Notification.objects.filter(kind='TIMETABLE').count(), 2
        )
