import base64
import re
import zlib

from django.test import TestCase
from django.urls import reverse

from .models import (
    ExamDay, ExamPaper, ExamSchedule, ExamSession, GradeCategory,
    GradeDefinition, School, SchoolBranding, Subject, User,
)


class CustomPaperTests(TestCase):
    """FB-2026-00009: custom papers (e.g. 'English Paper 1') not tied to a
    Subject must be addable to an exam schedule and survive regeneration."""

    def setUp(self):
        self.school = School.objects.create(
            name="Sched School", code="SCH001",
            approval_status=School.ApprovalStatus.APPROVED, is_paid=True)
        self.admin = User.objects.create_user(
            username="admin@sch001", password="pw",
            role=User.Role.ADMIN, school=self.school)
        cat = GradeCategory.objects.create(name="Senior", code="SS2")
        self.grade = GradeDefinition.objects.create(
            school=self.school, name="Form 3", sequence=11, category=cat)
        self.subject = Subject.objects.create(
            school=self.school, name="Mathematics", code="MAT")
        self.sched = ExamSchedule.objects.create(
            school=self.school, name="Midterm", teachers_per_paper=1)
        self.sched.grades.set([self.grade])
        self.day = ExamDay.objects.create(
            school=self.school, schedule=self.sched, date="2026-11-20")
        self.sess = ExamSession.objects.create(
            school=self.school, schedule=self.sched, label="8-10 AM", order=0)
        self.client.force_login(self.admin)
        self.add_url = reverse("portal:schedule_add_paper", args=[self.sched.pk])

    def _add(self, name="English Paper 1"):
        return self.client.post(self.add_url, {
            "day_id": self.day.id, "session_id": self.sess.id,
            "grade_id": self.grade.id, "custom_name": name,
        }, HTTP_HOST="127.0.0.1")

    def test_add_custom_paper(self):
        resp = self._add()
        self.assertEqual(resp.status_code, 200, resp.content)
        paper = ExamPaper.objects.get()
        self.assertIsNone(paper.subject)
        self.assertEqual(paper.custom_name, "English Paper 1")
        self.assertEqual(paper.display_name, "English Paper 1")

    def test_add_paper_requires_name(self):
        resp = self._add("   ")
        self.assertEqual(resp.status_code, 400)

    def test_add_paper_rejects_occupied_slot(self):
        ExamPaper.objects.create(
            school=self.school, schedule=self.sched, day=self.day,
            session=self.sess, grade=self.grade, subject=self.subject)
        resp = self._add()
        self.assertEqual(resp.status_code, 400)

    def test_custom_paper_survives_regenerate(self):
        resp = self._add()
        self.assertEqual(resp.status_code, 200)
        custom = ExamPaper.objects.get()
        self.client.post(
            reverse("portal:schedule_generate", args=[self.sched.pk]),
            HTTP_HOST="127.0.0.1")
        self.assertTrue(ExamPaper.objects.filter(pk=custom.pk).exists())
        # Generated papers fill other slots without touching the custom one
        self.assertEqual(ExamPaper.objects.get(pk=custom.pk).custom_name,
                         "English Paper 1")

    def test_detail_page_renders_custom_paper(self):
        self._add()
        resp = self.client.get(
            reverse("portal:schedule_detail", args=[self.sched.pk]),
            HTTP_HOST="127.0.0.1")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "English Paper 1")
        self.assertContains(resp, "custom")

    def test_detail_page_shows_school_logo_watermark(self):
        # FB-2026-00153 — the schedule sheet carries the school logo as a
        # faint watermark behind the timetable.
        SchoolBranding.objects.create(
            school=self.school, logo='branding/logo.png')
        resp = self.client.get(
            reverse("portal:schedule_detail", args=[self.sched.pk]),
            HTTP_HOST="127.0.0.1")
        self.assertContains(resp, "wm-logo")
        self.assertContains(resp, "branding/logo.png")

    def test_timetable_pdf_includes_custom_paper(self):
        """FB-2026-00016: a custom paper's name must appear in the
        timetable PDF, and the PDF must not be served from cache."""
        self._add()
        resp = self.client.get(
            reverse("portal:schedule_pdf", args=[self.sched.pk]),
            HTTP_HOST="127.0.0.1")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Cache-Control"], "no-store")
        # ReportLab compresses page streams (ASCII85 + Flate) — decode to
        # inspect the rendered text.
        text = b""
        for m in re.finditer(rb"stream\r?\n(.*?)endstream", resp.content, re.S):
            try:
                text += zlib.decompress(base64.a85decode(m.group(1).strip(), adobe=True))
            except Exception:
                pass
        self.assertIn(b"English Paper 1", text)


class ScheduleDeleteTests(TestCase):
    """FB-2026-00176 — admins can permanently delete an assessment schedule,
    but only after typing DELETE through the serious confirmation flow."""

    def setUp(self):
        self.school = School.objects.create(
            name="Delete Sched School", code="SCHDEL",
            approval_status=School.ApprovalStatus.APPROVED, is_paid=True)
        self.admin = User.objects.create_user(
            username="admin@schdel", password="pw",
            role=User.Role.ADMIN, school=self.school)
        self.grade = GradeDefinition.objects.create(
            school=self.school, name="Grade 9", sequence=9)
        self.subject = Subject.objects.create(
            school=self.school, name="Mathematics", code="MAT")
        self.sched = ExamSchedule.objects.create(
            school=self.school, name="End Term", teachers_per_paper=1)
        self.sched.grades.set([self.grade])
        self.day = ExamDay.objects.create(
            school=self.school, schedule=self.sched, date="2026-12-01")
        self.sess = ExamSession.objects.create(
            school=self.school, schedule=self.sched, label="8.00", order=0)
        self.paper = ExamPaper.objects.create(
            school=self.school, schedule=self.sched, day=self.day,
            session=self.sess, grade=self.grade, subject=self.subject)
        self.client.force_login(self.admin)
        self.url = reverse("portal:schedule_delete", args=[self.sched.pk])

    def test_list_shows_admin_delete_action_with_serious_prompt(self):
        resp = self.client.get(reverse("portal:schedule_list"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, self.url)
        self.assertContains(resp, "js-serious-delete")
        self.assertContains(resp, "FINAL WARNING")
        self.assertContains(resp, "Type DELETE in capital letters")

    def test_delete_requires_exact_confirmation_text(self):
        resp = self.client.post(self.url, {"confirm_text": "delete"})
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(ExamSchedule.objects.filter(pk=self.sched.pk).exists())

    def test_confirmed_delete_cascades_schedule_children(self):
        resp = self.client.post(self.url, {"confirm_text": "DELETE"})
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(ExamSchedule.objects.filter(pk=self.sched.pk).exists())
        self.assertFalse(ExamDay.objects.filter(pk=self.day.pk).exists())
        self.assertFalse(ExamSession.objects.filter(pk=self.sess.pk).exists())
        self.assertFalse(ExamPaper.objects.filter(pk=self.paper.pk).exists())

    def test_non_admin_cannot_delete_schedule(self):
        teacher = User.objects.create_user(
            username="teacher@schdel", password="pw",
            role=User.Role.TEACHER, school=self.school)
        self.client.force_login(teacher)
        resp = self.client.post(self.url, {"confirm_text": "DELETE"})
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(ExamSchedule.objects.filter(pk=self.sched.pk).exists())

    def test_cannot_delete_other_schools_schedule(self):
        other_school = School.objects.create(
            name="Other School", code="OTH001",
            approval_status=School.ApprovalStatus.APPROVED)
        other = ExamSchedule.objects.create(school=other_school, name="Other")
        resp = self.client.post(
            reverse("portal:schedule_delete", args=[other.pk]),
            {"confirm_text": "DELETE"})
        self.assertEqual(resp.status_code, 404)
        self.assertTrue(ExamSchedule.objects.filter(pk=other.pk).exists())
