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


class MobileAdminToolsTests(MobileApiTestBase):
    def push(self, user, ops):
        resp = self.post("mobile_push", {"ops": ops}, **self.auth(user))
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.json()["results"]

    def test_admin_snapshot_section_only_for_admins(self):
        admin_data = json.loads(self.client.get(reverse("portal:mobile_sync"), **self.auth(self.admin)).content)["data"]
        self.assertEqual([t["id"] for t in admin_data["admin"]["teachers"]], [self.teacher.id])
        self.assertEqual(len(admin_data["admin"]["subject_assignments"]), 1)
        self.assertIn(str(self.grade.id), admin_data["admin"]["valid_subjects"])
        teacher_data = json.loads(
            self.client.get(reverse("portal:mobile_sync"), **self.auth(self.teacher.user)).content)["data"]
        self.assertIsNone(teacher_data["admin"])

    def test_create_teacher_is_idempotent_and_admin_only(self):
        payload = {"first_name": "Anne", "last_name": "Mwangi", "request_id": "req-1"}
        denied = self.post("mobile_teacher_create", payload, **self.auth(self.teacher.user))
        self.assertEqual(denied.status_code, 403)

        auth = self.auth(self.admin)
        resp = self.post("mobile_teacher_create", payload, **auth)
        self.assertEqual(resp.status_code, 201, resp.content)
        body = resp.json()
        self.assertEqual(body["username"], "anne.mwangi@mob001")
        self.assertEqual(body["password"], f"MOB001{timezone.now().year}")
        user = User.objects.get(username="anne.mwangi@mob001")
        self.assertTrue(user.check_password(body["password"]))
        self.assertEqual(user.school, self.school)
        self.assertTrue(user.teacher_profile.must_change_password)

        retry = self.post("mobile_teacher_create", payload, **auth)
        self.assertEqual(retry.status_code, 200)
        self.assertEqual(retry.json()["teacher"]["id"], body["teacher"]["id"])
        self.assertEqual(TeacherProfile.objects.filter(school=self.school, first_name="Anne").count(), 1)

        bad = self.post("mobile_teacher_create", {"first_name": "Anne Marie", "last_name": ""}, **auth)
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(set(bad.json()["fields"]), {"first_name", "last_name"})

    def test_update_and_delete_teacher_scoped_to_school(self):
        auth = self.auth(self.admin)
        url = reverse("portal:mobile_teacher_update", args=[self.teacher.id])
        resp = self.client.post(url, json.dumps({"last_name": "Teacher", "role": "ADMIN", "password": "newpass1"}),
                                content_type="application/json", **auth)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.last_name, "Teacher")
        self.assertEqual(self.teacher.user.role, User.Role.ADMIN)
        self.assertTrue(self.teacher.user.check_password("newpass1"))

        other = School.objects.create(name="Other", code="OTH", approval_status=School.ApprovalStatus.APPROVED)
        other_admin = User.objects.create_user(username="a@oth", password="x", role=User.Role.ADMIN, school=other)
        self.assertEqual(self.client.post(url, "{}", content_type="application/json",
                                          **self.auth(other_admin)).status_code, 404)
        self.client.post(reverse("portal:mobile_teacher_delete", args=[self.teacher.id]),
                         **self.auth(other_admin))
        self.assertTrue(TeacherProfile.objects.filter(pk=self.teacher.id).exists())

        resp = self.client.post(reverse("portal:mobile_teacher_delete", args=[self.teacher.id]), **auth)
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(TeacherProfile.objects.filter(pk=self.teacher.id).exists())

    def test_subject_and_class_teacher_ops(self):
        anne = TeacherProfile.objects.create(school=self.school, first_name="Anne", last_name="M")
        results = self.push(self.admin, [
            {"id": "sa-1", "type": "subject_assignment", "data": {
                "teacher_id": anne.id, "subject_id": self.math.id, "stream_id": self.east.id}},
            {"id": "ct-1", "type": "class_teacher", "data": {"teacher_id": anne.id, "stream_id": self.west.id}},
            {"id": "ct-2", "type": "class_teacher", "data": {"teacher_id": self.teacher.id, "stream_id": self.west.id}},
            {"id": "ct-3", "type": "class_teacher", "data": {"teacher_id": self.teacher.id, "grade_id": self.grade.id}},
        ])
        self.assertTrue(results[0]["ok"], results[0])
        self.assertFalse(results[0]["created"])
        self.assertEqual(SubjectAssignment.objects.get(subject=self.math, stream=self.east).teacher, anne)
        self.assertTrue(results[1]["ok"])
        self.assertIn("already has a class teacher", results[2]["error"])
        self.assertIn("has streams", results[3]["error"])
        anne.refresh_from_db()
        self.assertEqual((anne.is_class_teacher, anne.assigned_stream_id), (True, self.west.id))

        results = self.push(self.admin, [
            {"id": "sa-2", "type": "subject_assignment", "data": {
                "subject_id": self.math.id, "stream_id": self.east.id, "remove": True}},
            {"id": "ct-4", "type": "class_teacher", "data": {"teacher_id": anne.id}},
        ])
        self.assertEqual(results[0]["removed"], 1)
        anne.refresh_from_db()
        self.assertFalse(anne.is_class_teacher)

        denied = self.push(self.teacher.user, [{"id": "sa-3", "type": "subject_assignment", "data": {
            "teacher_id": self.teacher.id, "subject_id": self.eng.id, "stream_id": self.east.id}}])
        self.assertIn("Only administrators", denied[0]["error"])

    def test_assessment_create_update_delete(self):
        results = self.push(self.admin, [
            {"id": "as-1", "type": "assessment_create", "data": {
                "name": "Opener", "type": "SPECIFIC", "grade_ids": [self.grade.id], "deadline": "2026-02-01"}},
            {"id": "as-2", "type": "assessment_create", "data": {"name": "", "type": "ALL"}},
        ])
        self.assertTrue(results[0]["ok"], results[0])
        self.assertIn("required", results[1]["error"])
        created = Assessment.objects.get(pk=results[0]["assessment_id"])
        self.assertEqual((created.academic_term, created.term, str(created.deadline)), (self.term, "TERM_1", "2026-02-01"))
        self.assertEqual(list(created.applicable_grades.all()), [self.grade])

        again = self.push(self.admin, [{"id": "as-1", "type": "assessment_create", "data": {"name": "Opener"}}])
        self.assertTrue(again[0]["duplicate"])
        self.assertEqual(Assessment.objects.filter(school=self.school, name="Opener").count(), 1)

        self.push(self.admin, [{"id": "as-3", "type": "assessment_update", "data": {
            "assessment_id": created.id, "deadline": None}}])
        created.refresh_from_db()
        self.assertIsNone(created.deadline)

        denied = self.push(self.teacher.user, [{"id": "as-4", "type": "assessment_create", "data": {"name": "X"}}])
        self.assertIn("Only administrators", denied[0]["error"])

        Mark.objects.create(school=self.school, student=self.s1, subject=self.math, assessment=created,
                            score=40, max_score=100)
        url = reverse("portal:mobile_assessment_delete", args=[created.id])
        self.assertEqual(self.client.post(url, **self.auth(self.teacher.user)).status_code, 403)
        resp = self.client.post(url, **self.auth(self.admin))
        self.assertEqual(resp.json()["marks_deleted"], 1)
        self.assertFalse(Assessment.objects.filter(pk=created.id).exists())

    def test_report_card_pdf_permissions(self):
        Mark.objects.create(school=self.school, student=self.s1, subject=self.math, assessment=self.assessment,
                            score=70, max_score=100)
        url = reverse("portal:mobile_report_card")
        q = {"assessment_id": self.assessment.id}
        resp = self.client.get(url, {**q, "stream_id": self.east.id}, **self.auth(self.admin))
        self.assertEqual(resp.status_code, 200, resp.content[:300])
        self.assertEqual(resp["Content-Type"], "application/pdf")
        self.assertTrue(resp.content.startswith(b"%PDF"))

        teacher = self.auth(self.teacher.user)
        self.assertEqual(self.client.get(url, {**q, "stream_id": self.east.id}, **teacher).status_code, 403)
        self.assertEqual(self.client.get(url, {**q, "student_id": self.s1.id}, **teacher).status_code, 200)
        self.assertEqual(self.client.get(url, {**q, "student_id": self.s2.id}, **teacher).status_code, 403)
        self.assertEqual(self.client.get(url, {"assessment_id": 999999, "stream_id": self.east.id},
                                         **self.auth(self.admin)).status_code, 400)
