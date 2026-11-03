from django.test import TestCase
from django.urls import reverse
from django.contrib.auth import get_user_model
from portal.models import School, GradeDefinition, StreamDefinition, Student, GradeCategory

User = get_user_model()

class StudentPromotionTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name="Promotion School", code="PROM001",
            approval_status=School.ApprovalStatus.APPROVED,
        )
        self.admin_user = User.objects.create_user(
            username="admin@prom001", password="password",
            role=User.Role.ADMIN, school=self.school
        )
        self.client.login(username="admin@prom001", password="password")

        # Setup grades
        self.cat = GradeCategory.objects.create(name="Primary", code="PRI")
        self.grade1 = GradeDefinition.objects.create(school=self.school, name="Grade 1", sequence=1, category=self.cat)
        self.grade2 = GradeDefinition.objects.create(school=self.school, name="Grade 2", sequence=2, category=self.cat)

        self.stream1 = StreamDefinition.objects.create(school=self.school, grade=self.grade1, name="North")
        self.stream2 = StreamDefinition.objects.create(school=self.school, grade=self.grade2, name="North")

        # Create students
        self.student1 = Student.objects.create(
            school=self.school, first_name="John", last_name="Doe",
            admission_number="ADM001", grade=self.grade1, stream=self.stream1
        )
        self.student2 = Student.objects.create(
            school=self.school, first_name="Jane", last_name="Doe",
            admission_number="ADM002", grade=self.grade2, stream=self.stream2
        )

    def test_promotion_wizard_get(self):
        """GET renders the destination-picker form with one row per class."""
        response = self.client.get(reverse('portal:promote_students'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'name="dest_{self.grade1.id}_{self.stream1.id}"')
        self.assertContains(response, f'name="dest_{self.grade2.id}_{self.stream2.id}"')
        # Defaults follow the legacy rule: G1 -> G2 North, G2 -> alumni
        self.assertContains(response, f'value="stream_{self.stream2.id}" selected')
        self.assertContains(response, 'value="alumni" selected')

    def test_promote_students(self):
        """Bare POST still applies the default next-grade rule (legacy behaviour)."""
        response = self.client.post(reverse('portal:promote_students'))
        self.assertEqual(response.status_code, 302)

        self.student1.refresh_from_db()
        self.student2.refresh_from_db()

        # Student 1 should be promoted to Grade 2
        self.assertEqual(self.student1.grade, self.grade2)
        self.assertEqual(self.student1.previous_grade, self.grade1)
        self.assertFalse(self.student1.is_alumni)

        # Student 2 should be marked as Alumni since there is no Grade 3
        self.assertTrue(self.student2.is_alumni)
        self.assertEqual(self.student2.previous_grade, self.grade2)
        self.assertIsNone(self.student2.grade)

    def test_promotion_with_chosen_target(self):
        """The admin can pick any destination stream for each class."""
        other = StreamDefinition.objects.create(school=self.school, grade=self.grade2, name="South")

        response = self.client.post(reverse('portal:promote_students'), {
            f'dest_{self.grade1.id}_{self.stream1.id}': f'stream_{other.id}',
            f'dest_{self.grade2.id}_{self.stream2.id}': 'stay',
        })
        self.assertEqual(response.status_code, 302)

        self.student1.refresh_from_db()
        self.student2.refresh_from_db()
        self.assertEqual(self.student1.stream, other)
        self.assertEqual(self.student1.previous_stream, self.stream1)
        # Student 2 was told to stay
        self.assertEqual(self.student2.stream, self.stream2)
        self.assertFalse(self.student2.is_alumni)

    def test_conflict_requires_confirmation(self):
        """Targeting an occupied stream asks the admin to resolve it first."""
        response = self.client.post(reverse('portal:promote_students'), {
            f'dest_{self.grade1.id}_{self.stream1.id}': f'stream_{self.stream2.id}',
            f'dest_{self.grade2.id}_{self.stream2.id}': 'stay',
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'name="res_{self.stream2.id}"')
        # Nobody moved yet
        self.student1.refresh_from_db()
        self.assertEqual(self.student1.stream, self.stream1)

    def test_conflict_merge(self):
        """Merge places incoming students alongside the current occupants."""
        self.client.post(reverse('portal:promote_students'), {
            'step': 'confirm',
            f'dest_{self.grade1.id}_{self.stream1.id}': f'stream_{self.stream2.id}',
            f'dest_{self.grade2.id}_{self.stream2.id}': 'stay',
            f'res_{self.stream2.id}': 'merge',
        })
        self.student1.refresh_from_db()
        self.student2.refresh_from_db()
        self.assertEqual(self.student1.stream, self.stream2)
        self.assertEqual(self.student2.stream, self.stream2)
        self.assertFalse(self.student2.is_alumni)

    def test_conflict_cancel_move(self):
        """'Cancel this move' leaves the incoming group where it is."""
        self.client.post(reverse('portal:promote_students'), {
            'step': 'confirm',
            f'dest_{self.grade1.id}_{self.stream1.id}': f'stream_{self.stream2.id}',
            f'dest_{self.grade2.id}_{self.stream2.id}': 'stay',
            f'res_{self.stream2.id}': 'skip',
        })
        self.student1.refresh_from_db()
        self.student2.refresh_from_db()
        self.assertEqual(self.student1.stream, self.stream1)
        self.assertEqual(self.student2.stream, self.stream2)

    def test_conflict_promote_existing_first(self):
        """'Promote existing first' moves occupants up, then brings in the new group."""
        self.client.post(reverse('portal:promote_students'), {
            'step': 'confirm',
            f'dest_{self.grade1.id}_{self.stream1.id}': f'stream_{self.stream2.id}',
            f'dest_{self.grade2.id}_{self.stream2.id}': 'stay',
            f'res_{self.stream2.id}': 'evict',
        })
        self.student1.refresh_from_db()
        self.student2.refresh_from_db()
        # Occupant promoted by the default rule -> no Grade 3, so alumni
        self.assertTrue(self.student2.is_alumni)
        self.assertIsNone(self.student2.stream)
        # Incoming group takes the vacated stream
        self.assertEqual(self.student1.stream, self.stream2)

    def test_revert_promotions(self):
        # First promote
        self.client.post(reverse('portal:promote_students'))

        # Then revert
        response = self.client.post(reverse('portal:revert_promotions'))
        self.assertEqual(response.status_code, 302)

        self.student1.refresh_from_db()
        self.student2.refresh_from_db()

        self.assertEqual(self.student1.grade, self.grade1)
        self.assertIsNone(self.student1.previous_grade)

        self.assertEqual(self.student2.grade, self.grade2)
        self.assertFalse(self.student2.is_alumni)
        self.assertIsNone(self.student2.previous_grade)

    def test_alumni_list_view(self):
        # Promote to create alumni
        self.client.post(reverse('portal:promote_students'))

        response = self.client.get(reverse('portal:alumni_list'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Jane Doe")
        self.assertNotContains(response, "John Doe")
