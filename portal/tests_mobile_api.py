import json
from datetime import timedelta
from decimal import Decimal

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from portal.models import (
    AcademicTerm, Assessment, Attendance, FeeCategory, FeeStructure, GradeDefinition, Mark,
    MobileAuthToken, MobileSyncOp, School, StreamDefinition, Student, StudentFee, Subject,
    SubjectAssignment, TeacherProfile, Transaction, User,
)


class MobileApiTestBase(TestCase):
    def setUp(self):
        cache.clear()
        self.school = School.objects.create(
            name="Mobile School", code="MOB001", approval_status=School.ApprovalStatus.APPROVED,
        )
        self.admin = User.objects.create_user(
            username="admin@mob001", password="password123", role=User.Role.ADMIN, school=self.school,
        )
        self.term = AcademicTerm.objects.create(school=self.school, name="Term 1", year=2026, is_active=True)
        self.grade = GradeDefinition.objects.create(school=self.school, name="Grade 7", sequence=7)
        self.east = StreamDefinition.objects.create(school=self.school, name="East", grade=self.grade)
        self.west = StreamDefinition.objects.create(school=self.school, name="West", grade=self.grade)
        self.math = Subject.objects.create(school=self.school, name="Mathematics")
        self.eng = Subject.objects.create(school=self.school, name="English")
        self.s1 = Student.objects.create(school=self.school, first_name="Jane", last_name="W",
                                         admission_number="A1", grade=self.grade, stream=self.east)
        self.s2 = Student.objects.create(school=self.school, first_name="Peter", last_name="K",
                                         admission_number="A2", grade=self.grade, stream=self.west)
        self.assessment = Assessment.objects.create(school=self.school, name="CAT 1", academic_term=self.term)

        self.teacher = TeacherProfile.objects.create(school=self.school, first_name="Tom", last_name="Teach")
        self.teacher.user.set_password("password123")
        self.teacher.user.save()
        SubjectAssignment.objects.create(school=self.school, teacher=self.teacher,
                                         subject=self.math, stream=self.east)

    def auth(self, user):
        return {"HTTP_AUTHORIZATION": f"Bearer {MobileAuthToken.issue(user)}"}

    def post(self, name, payload, **extra):
        return self.client.post(reverse(f"portal:{name}"), json.dumps(payload),
                                content_type="application/json", **extra)


class MobileAuthTests(MobileApiTestBase):
    def test_register_creates_pending_school_and_token(self):
        resp = self.post("mobile_register", {
            "school_name": "New Academy", "school_code": "newac", "email": "Head@New.ac.ke",
            "password": "supersecret", "full_name": "Mary Head",
        })
        self.assertEqual(resp.status_code, 201, resp.content)
        body = resp.json()
        school = School.objects.get(code="NEWAC")
        self.assertEqual(school.approval_status, School.ApprovalStatus.PENDING)
        admin = User.objects.get(username="head@new.ac.ke")
        self.assertEqual(admin.role, User.Role.ADMIN)
        self.assertTrue(admin.check_password("supersecret"))
        self.assertEqual(body["school"]["approval_status"], "PENDING")

        auth = {"HTTP_AUTHORIZATION": f"Bearer {body['token']}"}
        self.assertEqual(self.client.get(reverse("portal:mobile_me"), **auth).status_code, 200)
        sync = self.client.get(reverse("portal:mobile_sync"), **auth)
        self.assertEqual(sync.status_code, 403)
        self.assertEqual(sync.json()["code"], "pending_approval")

    def test_register_rejects_taken_code(self):
        resp = self.post("mobile_register", {
            "school_name": "X", "school_code": "MOB001", "email": "a@b.co", "password": "longenough",
        })
        self.assertEqual(resp.status_code, 400)
        self.assertIn("school_code", resp.json()["fields"])

    def test_login_requires_matching_school_code(self):
        bad = self.post("mobile_login", {"username": "admin@mob001", "password": "password123",
                                         "school_code": "WRONG"})
        self.assertEqual(bad.status_code, 403)
        ok = self.post("mobile_login", {"username": "admin@mob001", "password": "password123",
                                        "school_code": "mob001"})
        self.assertEqual(ok.status_code, 200)
        token = ok.json()["token"]
        self.assertTrue(MobileAuthToken.objects.filter(key_hash=MobileAuthToken.hash_key(token)).exists())

    def test_invalid_token_and_logout(self):
        self.assertEqual(self.client.get(reverse("portal:mobile_me"),
                                         HTTP_AUTHORIZATION="Bearer nope").status_code, 401)
        auth = self.auth(self.admin)
        self.assertEqual(self.post("mobile_logout", {}, **auth).status_code, 200)
        self.assertEqual(self.client.get(reverse("portal:mobile_me"), **auth).status_code, 401)


class MobileSyncTests(MobileApiTestBase):
    def test_admin_snapshot_and_etag(self):
        auth = self.auth(self.admin)
        resp = self.client.get(reverse("portal:mobile_sync"), **auth)
        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)["data"]
        self.assertEqual({s["id"] for s in data["students"]}, {self.s1.id, self.s2.id})
        self.assertEqual(data["active_term"]["name"], "Term 1")
        self.assertEqual([a["id"] for a in data["assessments"]], [self.assessment.id])

        again = self.client.get(reverse("portal:mobile_sync"), HTTP_IF_NONE_MATCH=resp["ETag"], **auth)
        self.assertEqual(again.status_code, 304)

    def test_teacher_snapshot_is_scoped(self):
        data = json.loads(self.client.get(reverse("portal:mobile_sync"), **self.auth(self.teacher.user)).content)["data"]
        self.assertEqual([s["id"] for s in data["students"]], [self.s1.id])
        self.assertEqual([s["id"] for s in data["subjects"]], [self.math.id])
        self.assertEqual(data["fees"], [])


class MobilePushTests(MobileApiTestBase):
    def push(self, user, ops):
        resp = self.post("mobile_push", {"ops": ops}, **self.auth(user))
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.json()["results"]

    def test_attendance_is_saved_and_scoped(self):
        today = timezone.now().date().isoformat()
        results = self.push(self.teacher.user, [
            {"id": "op-1", "type": "attendance", "data": {
                "stream_id": self.east.id, "date": today,
                "records": [{"student_id": self.s1.id, "status": "A"}]}},
            {"id": "op-2", "type": "attendance", "data": {
                "stream_id": self.west.id, "date": today,
                "records": [{"student_id": self.s2.id, "status": "A"}]}},
        ])
        self.assertTrue(results[0]["ok"])
        self.assertFalse(results[1]["ok"])
        self.assertEqual(Attendance.objects.get(student=self.s1).status, "A")
        self.assertFalse(Attendance.objects.filter(student=self.s2).exists())

    def test_marks_saved_and_permission_enforced(self):
        results = self.push(self.teacher.user, [
            {"id": "m-1", "type": "marks", "data": {
                "assessment_id": self.assessment.id, "subject_id": self.math.id, "max_score": 50,
                "scores": [{"student_id": self.s1.id, "score": 42}]}},
            {"id": "m-2", "type": "marks", "data": {
                "assessment_id": self.assessment.id, "subject_id": self.eng.id, "max_score": 50,
                "scores": [{"student_id": self.s1.id, "score": 30}]}},
        ])
        self.assertTrue(results[0]["ok"], results)
        self.assertFalse(results[1]["ok"])
        mark = Mark.objects.get(student=self.s1, subject=self.math)
        self.assertEqual(mark.score, Decimal("42"))
        self.assertEqual(mark.max_score, 50)

    def test_marks_out_of_range_rejected(self):
        results = self.push(self.admin, [{"id": "m-3", "type": "marks", "data": {
            "assessment_id": self.assessment.id, "subject_id": self.math.id, "max_score": 50,
            "scores": [{"student_id": self.s1.id, "score": 70}]}}])
        self.assertEqual(results[0]["rejected"], [self.s1.id])
        self.assertFalse(Mark.objects.exists())

    def test_marks_conflict_keeps_newer_server_value(self):
        Mark.objects.create(school=self.school, student=self.s1, assessment=self.assessment,
                            subject=self.math, score=10, max_score=50)
        stale = (timezone.now() - timedelta(hours=1)).isoformat()
        results = self.push(self.admin, [{"id": "m-4", "type": "marks", "data": {
            "assessment_id": self.assessment.id, "subject_id": self.math.id, "max_score": 50,
            "synced_at": stale, "scores": [{"student_id": self.s1.id, "score": 45}]}}])
        self.assertEqual(results[0]["conflicts"], [self.s1.id])
        self.assertEqual(Mark.objects.get(student=self.s1).score, Decimal("10"))

    def test_marks_rejected_for_inactive_term_assessment(self):
        old_term = AcademicTerm.objects.create(school=self.school, name="Term 3", year=2025)
        old = Assessment.objects.create(school=self.school, name="Old", academic_term=old_term)
        results = self.push(self.admin, [{"id": "m-5", "type": "marks", "data": {
            "assessment_id": old.id, "subject_id": self.math.id, "max_score": 50,
            "scores": [{"student_id": self.s1.id, "score": 20}]}}])
        self.assertFalse(results[0]["ok"])

    def test_payment_is_idempotent(self):
        cat = FeeCategory.objects.create(school=self.school, name="Tuition")
        fs = FeeStructure.objects.create(school=self.school, category=cat, grade=self.grade,
                                         amount=5000, term="Term 1, 2026")
        fee = StudentFee.objects.create(school=self.school, student=self.s1, fee_structure=fs, amount_due=5000)
        op = {"id": "pay-1", "type": "payment", "data": {
            "student_fee_id": fee.id, "amount": "1500", "method": "MPESA", "reference": "QWE123"}}
        first = self.push(self.admin, [op])
        second = self.push(self.admin, [op])
        self.assertTrue(first[0]["ok"])
        self.assertTrue(second[0]["duplicate"])
        self.assertEqual(Transaction.objects.count(), 1)
        fee.refresh_from_db()
        self.assertEqual(fee.amount_paid, Decimal("1500"))
        self.assertEqual(MobileSyncOp.objects.count(), 1)

    def test_teacher_without_class_cannot_record_payment(self):
        cat = FeeCategory.objects.create(school=self.school, name="Lunch")
        fs = FeeStructure.objects.create(school=self.school, category=cat, grade=self.grade,
                                         amount=100, term="Term 1, 2026")
        fee = StudentFee.objects.create(school=self.school, student=self.s1, fee_structure=fs, amount_due=100)
        results = self.push(self.teacher.user, [{"id": "pay-2", "type": "payment", "data": {
            "student_fee_id": fee.id, "amount": 50}}])
        self.assertFalse(results[0]["ok"])
        self.assertFalse(Transaction.objects.exists())


class MobileCorsTests(MobileApiTestBase):
    def test_preflight_and_weak_etag(self):
        pre = self.client.options(reverse("portal:mobile_sync"))
        self.assertEqual(pre.status_code, 204)
        self.assertEqual(pre["Access-Control-Allow-Origin"], "*")
        self.assertIn("Authorization", pre["Access-Control-Allow-Headers"])

        auth = self.auth(self.admin)
        resp = self.client.get(reverse("portal:mobile_sync"), **auth)
        self.assertIn("ETag", resp["Access-Control-Expose-Headers"])
        weak = self.client.get(reverse("portal:mobile_sync"), HTTP_IF_NONE_MATCH=f'W/{resp["ETag"]}', **auth)
        self.assertEqual(weak.status_code, 304)
