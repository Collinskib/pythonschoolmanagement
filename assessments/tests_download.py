import io
import zipfile

from django.test import TestCase
from django.urls import reverse

from portal.models import (
    GradeCategory, GradeDefinition, School, StreamDefinition, Student,
    Subject, User,
)
from assessments.models import (
    AssessmentPaper, PaperDownload, PaperItem, PaperSection, Question,
)


class DownloadTestBase(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name='DL School', code='DLS01', approval_status='APPROVED', is_paid=True,
        )
        self.t_user = User.objects.create_user(
            username='teacher@dls', password='password',
            role=User.Role.TEACHER, school=self.school,
            first_name='Teach', last_name='Er',
        )
        self.cat = GradeCategory.objects.create(name='Junior', code='JNR')
        self.grade = GradeDefinition.objects.create(
            school=self.school, name='Grade 7', sequence=7, category=self.cat,
        )
        self.math = Subject.objects.create(
            school=self.school, name='Mathematics', code='MAT',
        )
        self.paper = AssessmentPaper.objects.create(
            school=self.school, title='Maths End Term 1', subject=self.math,
            grade=self.grade, status='PUBLISHED', duration_minutes=90,
            created_by=self.t_user,
        )
        section = PaperSection.objects.create(
            school=self.school, paper=self.paper, title='Section A', order=1,
        )
        mcq = Question.objects.create(
            school=self.school, subject=self.math, grade=self.grade,
            qtype='MCQ', text='Renewable energy?', options=['Coal', 'Solar'],
            correct_option=1, marks=1,
        )
        essay = Question.objects.create(
            school=self.school, subject=self.math, grade=self.grade,
            qtype='ESSAY', text='Discuss fractions', expected_answer='Rubric text',
            marks=5,
        )
        match = Question.objects.create(
            school=self.school, subject=self.math, grade=self.grade,
            qtype='MATCHING', text='Match',
            pairs=[{'left': 'a', 'right': '1'}, {'left': 'b', 'right': '2'}], marks=2,
        )
        PaperItem.objects.create(paper=self.paper, section=section, question=mcq, order=1, marks=1)
        PaperItem.objects.create(paper=self.paper, section=section, question=match, order=2, marks=2)
        PaperItem.objects.create(paper=self.paper, question=essay, order=3, marks=5)
        self.client.force_login(self.t_user)

    def dl(self, **params):
        return self.client.post(
            reverse('assessments:paper_download_go', args=[self.paper.pk]), params,
        )


class DownloadTests(DownloadTestBase):
    def test_paper_pdf(self):
        resp = self.dl(kind='PAPER', format='PDF')
        self.assertEqual(resp.status_code, 200)
        data = b''.join(resp.streaming_content)
        self.assertTrue(data.startswith(b'%PDF'))
        self.assertIn(b'ME-MAT-G7-T1-A.pdf', resp['Content-Disposition'].encode() if isinstance(resp['Content-Disposition'], str) else b'')
        d = PaperDownload.objects.get()
        self.assertEqual(d.kind, 'PAPER')
        self.assertTrue(d.watermark_id.startswith('DL-'))

    def test_scheme_pdf(self):
        resp = self.dl(kind='SCHEME', format='PDF')
        data = b''.join(resp.streaming_content)
        self.assertTrue(data.startswith(b'%PDF'))

    def test_paper_docx(self):
        resp = self.dl(kind='PAPER', format='DOCX')
        data = b''.join(resp.streaming_content)
        self.assertTrue(data.startswith(b'PK'))  # docx is a zip

    def test_both_zip(self):
        resp = self.dl(kind='BOTH', format='PDF')
        data = b''.join(resp.streaming_content)
        self.assertTrue(data.startswith(b'PK'))
        z = zipfile.ZipFile(io.BytesIO(data))
        names = z.namelist()
        self.assertEqual(len(names), 2)
        self.assertTrue(any('MS' in n for n in names))
        self.assertTrue(all(n.endswith('.pdf') for n in names))

    def test_grayscale_variant(self):
        resp = self.dl(kind='PAPER', format='PDF', grayscale='1')
        self.assertTrue(b''.join(resp.streaming_content).startswith(b'%PDF'))
        self.assertTrue(PaperDownload.objects.get().grayscale)

    def test_download_logged(self):
        self.dl(kind='SCHEME', format='PDF')
        resp = self.client.get(reverse('assessments:download_log'))
        self.assertContains(resp, 'ME-MAT-G7-T1-A')
        self.assertContains(resp, PaperDownload.objects.get().watermark_id)

    def test_options_page_renders(self):
        resp = self.client.get(reverse('assessments:paper_download', args=[self.paper.pk]))
        self.assertContains(resp, 'Download options')
        self.assertContains(resp, 'Marking scheme')

    def test_unauthenticated_cannot_download(self):
        self.client.logout()
        resp = self.client.get(reverse('assessments:paper_download', args=[self.paper.pk]))
        self.assertEqual(resp.status_code, 302)
        resp = self.dl(kind='PAPER', format='PDF')
        self.assertEqual(resp.status_code, 302)


class VerifyTests(DownloadTestBase):
    def test_verify_page_public(self):
        self.client.logout()
        url = reverse('assessments:verify_paper', args=['DLS01', self.paper.paper_code])
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Genuine Mwalimu Ease paper')
        self.assertContains(resp, 'ME-MAT-G7-T1-A')
        # never leaks questions
        self.assertNotContains(resp, 'Renewable energy?')

    def test_verify_wrong_school(self):
        resp = self.client.get(reverse('assessments:verify_paper',
                                       args=['WRONG', self.paper.paper_code]))
        self.assertEqual(resp.status_code, 404)

    def test_verify_bad_code(self):
        resp = self.client.get(reverse('assessments:verify_paper',
                                       args=['DLS01', 'ME-XXX-G0-T0-Z']))
        self.assertEqual(resp.status_code, 404)
