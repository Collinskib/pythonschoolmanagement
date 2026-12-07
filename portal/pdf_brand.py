"""Shared PDF branding: school-logo watermark + free/pro footer.

Every PDF document in the system carries the school's logo as a faint
centre watermark. Free accounts additionally get the "TEST ONLY" overlay
and upgrade footer; Pro accounts get the subtle "Powered by" footer.

Use `pdf_page_fn(school)` as the onFirstPage/onLaterPages callback for
platypus `doc.build(...)`, or call `add_pdf_watermark_and_footer` directly
on a canvas before each showPage/save.
"""
from reportlab.lib.units import inch
from reportlab.lib import colors


def _branding_for(school):
    if school is None:
        return None
    from .models import SchoolBranding
    return SchoolBranding.objects.filter(school=school).first()


def draw_school_logo_watermark(c, school=None, branding=None, alpha=0.05):
    """Faint centred school-logo watermark covering most of the page."""
    if branding is None:
        branding = _branding_for(school)
    logo = getattr(branding, 'logo', None) if branding else None
    if not logo:
        return
    try:
        width, height = c._pagesize
        size = min(width, height) * 0.55
        c.saveState()
        c.setFillAlpha(alpha)
        c.drawImage(
            logo.path,
            (width - size) / 2, (height - size) / 2,
            width=size, height=size,
            preserveAspectRatio=True, anchor='c', mask='auto',
        )
        c.restoreState()
    except Exception:
        pass


def add_pdf_watermark_and_footer(c, school, student=None, verify_url=None):
    """
    Adds the school-logo watermark, a 'TEST ONLY' watermark for free
    accounts and a marketing footer. For pro accounts, adds a subtle
    'Powered by' footer.
    Pass `student` for learner-scoped documents: an individually paid
    learner's paperwork prints clean even when the school is not Pro.
    Pass `verify_url` to stamp the public-verification QR bottom-left.
    """
    draw_school_logo_watermark(c, school=school)
    if verify_url:
        from .verifyqr import draw_verify_qr
        draw_verify_qr(c, verify_url, 0.55 * inch, 0.32 * inch, 0.5 * inch)
    width, height = c._pagesize
    paid = school.is_paid
    if not paid and student is not None:
        from .payments import student_is_pro
        paid = student_is_pro(student)
    if not paid:
        # Watermark
        c.saveState()
        c.setFont("Helvetica-Bold", 50)
        c.setStrokeColor(colors.lightgrey)
        c.setFillAlpha(0.1)
        c.translate(width/2, height/2)
        c.rotate(45)
        c.drawCentredString(0, 0, "TEST ONLY - FREE ACCOUNT")
        c.restoreState()

        # Footer message
        c.saveState()
        c.setFont("Helvetica-Oblique", 9)
        c.setFillAlpha(0.8)
        footer_msg = "Upgrade to Pro at mwalimuease.com to remove this watermark and unlock official reporting."
        c.drawCentredString(width/2, 0.4 * inch, footer_msg)
        c.restoreState()
    else:
        # Pro Footer
        c.saveState()
        c.setFont("Helvetica", 8)
        c.setFillAlpha(0.6)
        c.drawCentredString(width/2, 0.4 * inch, "Powered by Mwalimu Ease - The Future of Stress-Free School Management")
        c.restoreState()


def pdf_page_fn(school, student=None, branding=None):
    """onPage callback factory for platypus doc.build(): stamps the
    school-logo watermark + footer on every page."""
    def _page(c, doc):
        add_pdf_watermark_and_footer(c, school, student=student)
    return _page


def logo_watermark_page_fn(school, branding=None):
    """onPage callback factory that stamps ONLY the logo watermark —
    for documents that already draw their own footer."""
    def _page(c, doc):
        draw_school_logo_watermark(c, school=school, branding=branding)
    return _page
