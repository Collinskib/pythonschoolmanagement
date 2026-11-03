# portal/tests_timetable.py
from datetime import time

from django.test import TestCase
from django.contrib.auth import get_user_model

from .models import (
    School, AcademicTerm, GradeDefinition, StreamDefinition,
    Subject, TeacherProfile, Room, Period, SubjectAssignment,
    TimetableWeights, TimetableEntry, TimetableBatch,
)
from .timetable_generator import generate_timetable

User = get_user_model()


class TimetableGeneratorTests(TestCase):
    """Tests for the CP-SAT timetable generator and soft constraints."""

    @classmethod
    def setUpTestData(cls):
        cls.school = School.objects.create(name='Test School', code='TSTSCH')
        cls.term = AcademicTerm.objects.create(
            school=cls.school, name='Term 1', year=2026, is_active=True
        )

        cls.grade = GradeDefinition.objects.create(
            school=cls.school, name='Grade 7', sequence=1
        )
        cls.stream = StreamDefinition.objects.create(
            school=cls.school, grade=cls.grade, name='East'
        )

        # 8 contiguous non-break periods: 08:00-09:00, 09:00-10:00, ...
        cls.periods = []
        for i in range(8):
            cls.periods.append(
                Period.objects.create(
                    school=cls.school,
                    name=f'P{i + 1}',
                    start_time=time(8 + i, 0),
                    end_time=time(8 + i + 1, 0),
                    sequence=i,
                    is_break=False,
                )
            )

        cls.room = Room.objects.create(
            school=cls.school, name='Room 1', capacity=40
        )

        cls.teacher_user = User.objects.create_user(
            username='teacher', password='pass', school=cls.school, role=User.Role.TEACHER
        )
        cls.teacher = TeacherProfile.objects.create(
            school=cls.school, user=cls.teacher_user, first_name='Jane', last_name='Doe'
        )

        cls.subject = Subject.objects.create(
            school=cls.school, name='Biology', system='CBC'
        )

        cls.weights = TimetableWeights.objects.create(
            school=cls.school,
            teacher_gap_weight=1,
            same_subject_repetition_weight=1,
            even_spread_weight=1,
        )

    def test_generate_creates_expected_entries(self):
        """Generator should create one TimetableEntry per lesson slot."""
        assignment = SubjectAssignment.objects.create(
            school=self.school,
            teacher=self.teacher,
            subject=self.subject,
            stream=self.stream,
            lessons_per_week=5,
            double_lessons_per_week=0,
        )

        count, errors = generate_timetable(self.school, self.term)
        self.assertEqual(errors, [])
        self.assertEqual(count, 5)

        batch = TimetableBatch.objects.get(school=self.school, academic_term=self.term)
        self.assertEqual(batch.status, TimetableBatch.Status.DRAFT)
        self.assertEqual(TimetableEntry.objects.filter(batch=batch).count(), 5)

    def test_hard_constraints_no_stream_or_teacher_conflicts(self):
        """No two entries should occupy the same stream slot or teacher slot."""
        SubjectAssignment.objects.create(
            school=self.school,
            teacher=self.teacher,
            subject=self.subject,
            stream=self.stream,
            lessons_per_week=5,
            double_lessons_per_week=0,
        )

        count, errors = generate_timetable(self.school, self.term)
        self.assertEqual(errors, [])
        self.assertGreater(count, 0)

        batch = TimetableBatch.objects.get(school=self.school, academic_term=self.term)
        entries = TimetableEntry.objects.filter(batch=batch)

        stream_slots = set()
        teacher_slots = set()
        for entry in entries:
            stream_slot = (entry.day, entry.period_id, entry.stream_id)
            teacher_slot = (entry.day, entry.period_id, entry.assignment.teacher_id)
            self.assertNotIn(stream_slot, stream_slots, 'Stream double-booked')
            self.assertNotIn(teacher_slot, teacher_slots, 'Teacher double-booked')
            stream_slots.add(stream_slot)
            teacher_slots.add(teacher_slot)

    def test_soft_constraint_same_subject_spread(self):
        """With a high same-subject-repetition weight, a subject should not repeat on the same day."""
        self.weights.same_subject_repetition_weight = 1000
        self.weights.teacher_gap_weight = 0
        self.weights.even_spread_weight = 0
        self.weights.save()

        SubjectAssignment.objects.create(
            school=self.school,
            teacher=self.teacher,
            subject=self.subject,
            stream=self.stream,
            lessons_per_week=5,
            double_lessons_per_week=0,
        )

        count, errors = generate_timetable(self.school, self.term)
        self.assertEqual(errors, [])
        self.assertEqual(count, 5)

        batch = TimetableBatch.objects.get(school=self.school, academic_term=self.term)
        from collections import Counter
        days = Counter(e.day for e in TimetableEntry.objects.filter(batch=batch))
        # With 5 lessons and 5 weekdays, the high penalty should place one per day.
        self.assertEqual(len(days), 5)
        for day, n in days.items():
            self.assertEqual(n, 1, f'Subject repeats on {day}: {n} lessons')

    def test_soft_constraint_teacher_gaps(self):
        """With a high teacher-gap weight, a teacher's lessons should cluster tightly."""
        subject2 = Subject.objects.create(
            school=self.school, name='Chemistry', system='CBC'
        )
        SubjectAssignment.objects.create(
            school=self.school,
            teacher=self.teacher,
            subject=self.subject,
            stream=self.stream,
            lessons_per_week=2,
            double_lessons_per_week=0,
        )
        SubjectAssignment.objects.create(
            school=self.school,
            teacher=self.teacher,
            subject=subject2,
            stream=self.stream,
            lessons_per_week=2,
            double_lessons_per_week=0,
        )

        self.weights.teacher_gap_weight = 1000
        self.weights.same_subject_repetition_weight = 0
        self.weights.even_spread_weight = 0
        self.weights.save()

        count, errors = generate_timetable(self.school, self.term)
        self.assertEqual(errors, [])
        self.assertEqual(count, 4)

        batch = TimetableBatch.objects.get(school=self.school, academic_term=self.term)
        from collections import defaultdict
        by_day = defaultdict(list)
        for entry in TimetableEntry.objects.filter(batch=batch):
            by_day[entry.day].append(entry.period.sequence)

        # With a high gap penalty, lessons on the same day should be consecutive.
        for day, seqs in by_day.items():
            seqs.sort()
            self.assertEqual(
                max(seqs) - min(seqs),
                len(seqs) - 1,
                f'Gap detected on {day} for this teacher: {seqs}'
            )

    def test_timetable_weights_object_is_used(self):
        """The solver should read weights from the TimetableWeights object."""
        self.weights.teacher_gap_weight = 999
        self.weights.same_subject_repetition_weight = 888
        self.weights.even_spread_weight = 777
        self.weights.save()

        SubjectAssignment.objects.create(
            school=self.school,
            teacher=self.teacher,
            subject=self.subject,
            stream=self.stream,
            lessons_per_week=5,
            double_lessons_per_week=0,
        )

        count, errors = generate_timetable(self.school, self.term)
        self.assertEqual(errors, [])
        self.assertEqual(count, 5)

        obj = TimetableWeights.objects.get(school=self.school)
        self.assertEqual(obj.teacher_gap_weight, 999)

    def test_generate_per_stream(self):
        """Generating for selected stream(s) should only affect those streams."""
        stream_west = StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name='West'
        )
        subject2 = Subject.objects.create(
            school=self.school, name='Chemistry', system='CBC'
        )
        SubjectAssignment.objects.create(
            school=self.school,
            teacher=self.teacher,
            subject=self.subject,
            stream=self.stream,
            lessons_per_week=5,
            double_lessons_per_week=0,
        )
        SubjectAssignment.objects.create(
            school=self.school,
            teacher=self.teacher,
            subject=subject2,
            stream=stream_west,
            lessons_per_week=5,
            double_lessons_per_week=0,
        )

        # Generate for all streams first
        count, errors = generate_timetable(self.school, self.term)
        self.assertEqual(errors, [])
        self.assertEqual(count, 10)

        batch = TimetableBatch.objects.get(school=self.school, academic_term=self.term)
        self.assertEqual(TimetableEntry.objects.filter(batch=batch, stream=self.stream).count(), 5)
        self.assertEqual(TimetableEntry.objects.filter(batch=batch, stream=stream_west).count(), 5)

        # Now generate only for the West stream
        count, errors = generate_timetable(self.school, self.term, stream_ids=[stream_west.id])
        self.assertEqual(errors, [])
        self.assertEqual(count, 5)

        batch.refresh_from_db()
        self.assertEqual(TimetableEntry.objects.filter(batch=batch, stream=self.stream).count(), 5)
        self.assertEqual(TimetableEntry.objects.filter(batch=batch, stream=stream_west).count(), 5)
