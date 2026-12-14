from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from portal.models import ClearanceSession, SchoolBranding
from portal.tests_clearance import ClearanceTestBase


_GIF = (
    b'\x47\x49\x46\x38\x39\x61\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00'
    b'\xff\xff\xff\x21\xf9\x04\x01\x00\x00\x00\x00\x2c\x00\x00\x00\x00'
    b'\x01\x00\x01\x00\x00\x02\x02\x44\x01\x00\x3b'
)


class LogoWatermarkFeedbackTests(ClearanceTestBase):
    """Regression coverage for FB-2026-00173 / FB-2026-00175."""


    def _open_session(self):
        self.login_admin()
        self.initiate(self.student)
        self.client.logout()
        return ClearanceSession.objects.get(student=self.student)

    def _branding(self):
        logo = SimpleUploadedFile('logo.gif', _GIF, content_type='image/gif')
        branding = SchoolBranding.objects.create(school=self.school, logo=logo)
        self.addCleanup(lambda: branding.logo.delete(save=False))
        return branding

    def test_clearance_certificate_has_school_logo_watermark(self):
        branding = self._branding()
        session = self._open_session()
        self.login_admin()

        resp = self.client.get(reverse('portal:clearance_print', args=[session.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'watermark-logo')
        self.assertContains(resp, branding.logo.url)
        self.assertContains(resp, 'opacity:.065')

    def test_bulk_clearance_certificates_have_school_logo_watermark(self):
        branding = self._branding()
        session = self._open_session()
        session.status = 'APPROVED'
        session.save(update_fields=['status'])
        self.login_admin()

        resp = self.client.get(reverse('portal:clearance_certificates_all'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'watermark-logo')
        self.assertContains(resp, branding.logo.url)

    def test_merit_list_pdf_generator_draws_logo_watermark_on_pages(self):
        branding = self._branding()
        self.login_admin()

        resp = self.client.get(reverse('portal:view_rankings'))
        self.assertEqual(resp.status_code, 200)
        content = resp.content.decode()
        self.assertIn(branding.logo.url, content)
        self.assertIn('const rasterizeImageAsPng = (img) =>', content)
        self.assertIn("canvas.toDataURL('image/png')", content)
        self.assertIn('const addWatermark = () =>', content)
        self.assertIn("doc.addImage(logoDataUrl, 'PNG'", content)
        self.assertIn('opacity: 0.07', content)
        self.assertNotIn("doc.addImage(logoDataUrl, 'PNG', logoX, currentY, logoSize, logoSize);", content)
        self.assertIn('didDrawPage: (dataArg) =>', content)
        self.assertIn('addWatermark();', content)

    def test_raw_marks_pdf_watermark_is_painted_before_table_content(self):
        """FB-2026-00203 — jsPDF draws in insertion order, so the logo
        watermark must use the pre-table hook rather than didDrawPage."""
        self.login_admin()

        resp = self.client.get(reverse('portal:raw_marks'))
        self.assertEqual(resp.status_code, 200)
        content = resp.content.decode()
        self.assertIn('jspdf-autotable/3.5.31/', content)
        self.assertEqual(
            content.count('willDrawPage: (data) => drawWatermark(data.doc),'), 2)
        header_start = content.index('function drawHeader')
        header_end = content.index("if (mode === 'per_subject')", header_start)
        self.assertNotIn('drawWatermark(doc);', content[header_start:header_end])

    # FB-2026-00184 — every clearance-page document carries the logo watermark.
    def test_printable_clearance_register_has_school_logo_watermark(self):
        branding = self._branding()
        self._open_session()
        self.login_admin()

        resp = self.client.get(reverse('portal:clearance_print_list'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'class="watermark-logo"')
        self.assertContains(resp, branding.logo.url)

    def test_clearance_register_pdf_draws_school_logo_watermark(self):
        from unittest import mock
        branding = self._branding()
        self._open_session()
        self.school.is_paid = True
        self.school.save(update_fields=['is_paid'])
        self.login_admin()

        with mock.patch('portal.views.draw_school_logo_watermark') as wm:
            resp = self.client.get(reverse('portal:clearance_pdf'))
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.content.startswith(b'%PDF'))
        self.assertTrue(wm.called)
        self.assertEqual(wm.call_args.kwargs.get('branding'), branding)

    def test_parents_list_pdf_includes_logo_in_header(self):
        """FB-2026-00225 — the parents register uses the same branded header
        as other official PDFs, including the crisp school logo."""
        from unittest import mock

        self._branding()
        self.login_admin()
        with mock.patch('portal.views._draw_timetable_branding_header') as header:
            resp = self.client.get(reverse('portal:parent_list_pdf'))

        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.content.startswith(b'%PDF'))
        self.assertTrue(header.called)
        self.assertTrue(header.call_args.kwargs.get('include_logo'))

    def test_timetable_pages_include_logo_in_header_and_watermark(self):
        """FB-2026-00220 — timetable PDFs keep the faint watermark and also
        show the crisp school logo in the official header."""
        from unittest import mock
        from portal import views as portal_views

        branding = self._branding()
        canvas = mock.Mock()
        doc = mock.Mock()
        with mock.patch.object(portal_views, '_draw_timetable_branding_header') as header:
            with mock.patch.object(portal_views, '_draw_pdf_signature_footer'):
                portal_views._timetable_page(
                    canvas, doc, school=self.school, branding=branding)
        self.assertTrue(header.called)
        self.assertTrue(header.call_args.kwargs.get('include_logo'))

    def test_timetable_branding_header_draws_crisp_logo_and_school_details(self):
        from unittest import mock
        from portal import views as portal_views

        branding = self._branding()
        canvas = mock.Mock()
        doc = mock.Mock()
        doc.pagesize = (842, 595)
        with mock.patch.object(portal_views, 'draw_school_logo_watermark'):
            portal_views._draw_timetable_branding_header(
                canvas, doc, self.school, branding, include_logo=True)

        self.assertTrue(canvas.drawImage.called)
        self.assertLessEqual(canvas.drawImage.call_args.kwargs['width'], 1.8 * 72)
        self.assertLessEqual(canvas.drawImage.call_args.kwargs['height'], 0.85 * 72)
        self.assertEqual(canvas.drawCentredString.call_args_list[0].args[2], self.school.name.upper())
