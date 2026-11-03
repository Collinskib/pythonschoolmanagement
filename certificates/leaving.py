"""KPSEA / KJSEA leaving-certificate generator (kjsea blueprint v1.0).

Locked master PDF + overlay stamping: the master supplies all fixed artwork;
this module draws only the variable values and tick marks at measured
coordinates (spec §4/§5). Blueprint coordinates are points from the TOP-LEFT;
ReportLab measures from BOTTOM-LEFT, so each map stores (x0, y0_top, w) and the
renderer converts.

If no master is uploaded, values render on a blank page of the correct size —
usable for the calibration test (spec §8).
"""
import hashlib
import io

from django.utils import timezone
from reportlab.lib.colors import black
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas as rl_canvas

PAGE = {'KPSEA': (595.6, 842.0), 'KJSEA': (612.0, 792.0)}

# ---------------------------------------------------------------------------
# Field maps — (key, x0, y_top, width, font, size, min_size, align)
# y_top = distance from page TOP to the text baseline. Fonts: KPSEA spec is
# Verdana; fallback Helvetica (closest built-in) — register real TTFs to exact.
# ---------------------------------------------------------------------------
KPSEA_FIELDS = [
    ('assessment_no',   24, 313, 148, 'B', 12, 9, 'center'),   # inside ASS. NO. box
    ('learner_name',   185, 353, 334, 'R', 12, 9, 'left'),     # THIS IS TO CERTIFY THAT
    ('dob',            122, 393, 94,  'R', 12, 8, 'left'),     # DATE OF BIRTH
    ('entered_school', 290, 393, 110, 'R', 12, 8, 'left'),     # ENTERED ___ SCHOOL
    ('enrolled_on',    114, 437, 103, 'R', 12, 8, 'left'),
    ('in_grade',       287, 437, 150, 'R', 12, 8, 'left'),     # value only ("1")
    ('left_on',         50, 463, 116, 'R', 12, 8, 'left'),     # AND LEFT ON
    ('at_grade',       237, 463, 128, 'R', 12, 8, 'left'),     # AT GRADE 6
    ('course_text',    299, 486, 278, 'R', 12, 9, 'left'),     # COMPLETED THE APPROVED COURSE FOR
    ('hoi_name',       181, 763, 239, 'R', 12, 8, 'left'),     # HEADTEACHER'S NAME
    ('issue_date',     470, 763, 79,  'R', 12, 8, 'left'),     # DATE next to name
]
KPSEA_MULTILINE = [   # first line sits on the first dotted line of each zone
    ('cc_report',       20, 537, 557, 'R', 11, 9, 2),          # dots at 536.9 / 559.9
    ('social_report',   20, 604, 557, 'R', 11, 9, 2),          # dots at 604.3 / 626.8
    ('csl_report',      20, 674, 557, 'R', 11, 9, 2),          # dots at 673.5 / 695.5
]
KPSEA_SIG = (128, 814, 187)          # headteacher signature img (x, y_top, w)
KPSEA_STAMP = (358, 800, 213)        # stamp img zone (above underline y 813)

# KJSEA — details table value cells + blank-line paragraph + tick boxes + PCI
KJSEA_FIELDS = [
    ('school_blank',    254, 203, 160, 'B', 11, 8, 'left'),    # blank line y≈205, x 252-413
    ('learner_name',    322, 246, 242, 'B', 12, 9, 'left'),    # rows measured from master
    ('upi',             322, 265, 242, 'R', 11, 8, 'left'),
    ('dob',             322, 285, 242, 'R', 11, 8, 'left'),
    ('assessment_no',   322, 314, 242, 'R', 11, 8, 'left'),    # taller two-line row
    ('year_done',       322, 343, 242, 'R', 11, 8, 'left'),
    ('hoi_name',        322, 363, 242, 'R', 11, 8, 'left'),
    ('cocurricular',    242, 688, 318, 'R', 10, 8, 'left'),    # dotted line 1
    ('cocurricular2',   63, 704, 497, 'R', 10, 8, 'left'),     # dotted line 2
]
# competencies: (x = box left edge, y_top = box top edge) measured from master
KJSEA_COMPETENCY_BOXES = [
    ('communication_collaboration', 238, 393), ('creativity_imagination', 238, 418),
    ('digital_literacy', 238, 444), ('self_efficacy', 238, 468),
    ('critical_thinking', 473, 389), ('citizenship', 473, 415), ('learning_to_learn', 473, 441),
]
KJSEA_VALUE_BOXES = [  # two rows of four tick boxes, measured from master
    ('love', 130, 504), ('responsibility', 272, 504), ('respect', 398, 504), ('unity', 516, 504),
    ('peace', 130, 530), ('patriotism', 272, 530), ('social_justice', 398, 530), ('integrity', 516, 530),
]
KJSEA_TICK_LABELS = {
    'communication_collaboration': 'Communication and Collaboration',
    'creativity_imagination': 'Creativity and Imagination',
    'digital_literacy': 'Digital Literacy', 'self_efficacy': 'Self-efficacy',
    'critical_thinking': 'Critical Thinking and Problem Solving',
    'citizenship': 'Citizenship', 'learning_to_learn': 'Learning to Learn',
    'love': 'Love', 'responsibility': 'Responsibility', 'respect': 'Respect',
    'unity': 'Unity', 'peace': 'Peace', 'patriotism': 'Patriotism',
    'social_justice': 'Social Justice', 'integrity': 'Integrity',
}
KJSEA_PCI_ROWS = [     # comment column, baselines centered in measured row bands
    ('citizenship', 603), ('health_education', 615),
    ('life_skills_values', 628), ('social_economic_issues', 645),
]
KJSEA_PCI_COMMENT = (390, 168, 9, 7)   # x, width, font, min_size (y per row)
KJSEA_SIG = (62, 763, 133)             # HOI sign zone
KJSEA_STAMP = (327, 750, 167)          # stamp/seal zone
KJSEA_DATE = (327, 763, 167)           # optional issue date on right line

TICK = 'bold'   # vector check inside rounded box


# ---------------------------------------------------------------------------
# Font handling — Verdana/Georgia/Arial Black need a licence; fall back to a
# registered TTF if present under static/fonts, else built-in Helvetica.
# ---------------------------------------------------------------------------
_fonts_ready = False

def _register_fonts():
    global _fonts_ready
    if _fonts_ready:
        return
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from django.contrib.staticfiles import finders
    for name, path in (('LCV', 'fonts/DejaVuSans.ttf'), ('LCVB', 'fonts/DejaVuSans-Bold.ttf'),
                       ('LCV', 'fonts/Verdana.ttf'), ('LCVB', 'fonts/Verdana-Bold.ttf')):
        found = finders.find(path)
        if found:
            try:
                pdfmetrics.registerFont(TTFont(name, found))
            except Exception:
                pass
    _fonts_ready = True


def _font(style):
    _register_fonts()
    return {'B': 'LCVB' if _font_exists('LCVB') else 'Helvetica-Bold',
            'R': 'LCV' if _font_exists('LCV') else 'Helvetica'}.get(style, 'Helvetica')


def _font_exists(name):
    from reportlab.pdfbase import pdfmetrics
    return name in pdfmetrics.getRegisteredFontNames()


def _fit(c, text, fname, size, min_size, width):
    """Shrink by 0.5pt until the string fits width or min_size is hit."""
    from reportlab.pdfbase import pdfmetrics
    s = size
    while s > min_size and pdfmetrics.stringWidth(text, fname, s) > width:
        s -= 0.5
    return s, pdfmetrics.stringWidth(text, fname, s) <= width


def _wrap(text, fname, size, width):
    """Greedy wrap to pixel width."""
    words, lines, cur = text.split(), [], ''
    for w in words:
        t = (cur + ' ' + w).strip()
        from reportlab.pdfbase import pdfmetrics
        if pdfmetrics.stringWidth(t, fname, size) <= width or not cur:
            cur = t
        else:
            lines.append(cur); cur = w
    if cur:
        lines.append(cur)
    return lines


def _draw_tick(c, x, y_top, size=22):
    """Bold vector check centred in the tick box (x is box left, box ~14pt)."""
    ph = _ph
    c.saveState()
    c.setStrokeColor(black); c.setLineWidth(2.4); c.setLineCap(1)
    x0, yb = x + 3, ph - y_top - 8
    c.line(x0, yb, x0 + 4, yb - 4)
    c.line(x0 + 4, yb - 4, x0 + 10, yb + 5)
    c.restoreState()


_ph = 0.0  # page height for current render (top-left → bottom-left conversion)

def _draw_fields(c, fields, data, ph):
    global _ph
    _ph = ph
    warnings = []
    for key, x, y_top, w, style, size, min_sz, align in fields:
        text = str(data.get(key) or '').strip()
        if not text:
            continue
        fname = _font(style)
        s, fits = _fit(c, text, fname, size, min_sz, w)
        if not fits:
            warnings.append(key)
            s = min_sz
        c.setFont(fname, s); c.setFillColor(black)
        y = ph - y_top
        if align == 'center':
            c.drawCentredString(x + w / 2, y, text)
        else:
            c.drawString(x, y, text)
    return warnings


def _draw_multiline(c, zones, data, ph):
    global _ph
    _ph = ph
    warnings = []
    for key, x, y_top, w, style, size, min_sz, max_lines in zones:
        text = ' '.join(str(data.get(key) or '').split())
        if not text:
            continue
        fname = _font(style)
        s = size
        while s > min_sz:
            lines = _wrap(text, fname, s, w)
            if len(lines) <= max_lines:
                break
            s -= 0.5
        if len(_wrap(text, fname, s, w)) > max_lines:
            warnings.append(key)
            lines = _wrap(text, fname, s, w)[:max_lines]
        c.setFont(fname, s); c.setFillColor(black)
        for i, ln in enumerate(lines[:max_lines]):
            c.drawString(x, ph - (y_top - (i * s * 1.3)), ln)
    return warnings


def render_overlay(kind, data, ticks=None, pci=None, sig_img=None, stamp_img=None,
                   settings=None):
    """Return overlay PDF bytes (one page) for the given kind."""
    global _ph
    pw, ph = PAGE[kind]
    _ph = ph
    buf = io.BytesIO()
    c = rl_canvas.Canvas(buf, pagesize=(pw, ph))
    warnings = []

    if kind == 'KPSEA':
        warnings += _draw_fields(c, KPSEA_FIELDS, data, ph)
        warnings += _draw_multiline(c, KPSEA_MULTILINE, data, ph)
        if settings and getattr(settings, 'use_signature_image', False) and sig_img:
            x, yt, w = KPSEA_SIG
            c.drawImage(ImageReader(sig_img), x, ph - yt, w, 14, mask='auto', preserveAspectRatio=True)
        if settings and getattr(settings, 'use_stamp_image', False) and stamp_img:
            x, yt, w = KPSEA_STAMP
            c.drawImage(ImageReader(stamp_img), x, ph - yt, w, 26, mask='auto', preserveAspectRatio=True)
    else:
        warnings += _draw_fields(c, KJSEA_FIELDS, data, ph)
        ticks = set(ticks or [])
        for code, x, yt in KJSEA_COMPETENCY_BOXES + KJSEA_VALUE_BOXES:
            if code in ticks:
                _draw_tick(c, x, yt)
        pci = pci or {}
        fname = _font('R')
        for area, yt in KJSEA_PCI_ROWS:
            comment = str(pci.get(area) or '').strip()
            if not comment:
                continue
            x, w, size, min_sz = KJSEA_PCI_COMMENT
            s = size
            while s > min_sz:
                lines = _wrap(comment, fname, s, w)
                if len(lines) <= 2:
                    break
                s -= 0.5
            c.setFont(fname, s)
            for i, ln in enumerate(lines[:2]):
                c.drawString(x, ph - (yt + i * s * 1.2), ln)
        if settings and getattr(settings, 'use_signature_image', False) and sig_img:
            x, yt, w = KJSEA_SIG
            c.drawImage(ImageReader(sig_img), x, ph - yt, w, 14, mask='auto', preserveAspectRatio=True)
        if settings and getattr(settings, 'use_stamp_image', False) and stamp_img:
            x, yt, w = KJSEA_STAMP
            c.drawImage(ImageReader(stamp_img), x, ph - yt, w, 30, mask='auto', preserveAspectRatio=True)
        if data.get('issue_date'):
            fname = _font('R'); c.setFont(fname, 9)
            x, yt, w = KJSEA_DATE
            c.drawCentredString(x + w / 2, ph - yt, data['issue_date'])

    c.showPage(); c.save()
    return buf.getvalue(), warnings


def merge_with_master(kind, overlay_bytes, master_path=None, letter_to_a4=False):
    """Stamp overlay onto the locked master page. No master → plain page."""
    from pypdf import PdfReader, PdfWriter
    from reportlab.lib.pagesizes import A4
    pw, ph = PAGE[kind]
    writer = PdfWriter()
    overlay = PdfReader(io.BytesIO(overlay_bytes)).pages[0]
    if master_path:
        page = PdfReader(master_path).pages[0]
        page.merge_page(overlay)
    else:
        page = overlay
    if letter_to_a4 and kind == 'KJSEA':
        # Centre the Letter page on A4 at 100% — no scaling (blueprint §7).
        writer.add_blank_page(width=A4[0], height=A4[1])
        dst = writer.pages[-1]
        dx = (A4[0] - pw) / 2
        dy = (A4[1] - ph) / 2
        dst.merge_translated_page(page, dx, dy)
    else:
        writer.add_page(page)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


# ---------------------------------------------------------------------------
# Eligibility + auto-fill
# ---------------------------------------------------------------------------
def exit_grade(school, kind):
    """The exit grade for a national assessment: highest-sequence grade of the
    matching learning stage (KPSEA → Primary, KJSEA → Junior School). Works
    regardless of how the school names its grades."""
    from portal.models import GradeDefinition, LearningStage
    stage = {'KPSEA': LearningStage.PRIMARY,
             'KJSEA': LearningStage.JUNIOR_SCHOOL}.get(kind)
    if not stage:
        return None
    return (GradeDefinition.objects.filter(school=school, learning_stage=stage)
            .order_by('-sequence', '-id').first())


def eligibility(student, kind):
    """Blocking errors + warnings per blueprint §6."""
    errors, warnings = [], []
    if not (student.first_name and student.last_name):
        errors.append('Learner name missing')
    if not student.date_of_birth:
        errors.append('Date of birth missing')
    if kind == 'KJSEA':
        if not (student.assessment_number or '').strip():
            errors.append('Assessment number missing (required on the KJSEA certificate)')
    elif not student.assessment_number:
        errors.append('Assessment number missing (KPSEA/KJSEA index)')
    want = exit_grade(student.school, kind)
    if want and student.grade_id != want.id:
        errors.append(f'Learner must be in {want.name} for {kind}')
    return errors, warnings


def suggest_payload(student, school, branding, settings=None):
    """Auto-fill every printable value from learner/school records."""
    import re
    from portal.models import AcademicTerm, Mark
    y = timezone.localdate().year
    clean_school = re.sub(r'\s+(Junior\s+Secondary\s+)?School\s*$', '', school.name, flags=re.I)
    grade_no = (re.search(r'\d+', student.grade.name).group()
                if student.grade and re.search(r'\d+', student.grade.name or '') else '')
    prev_no = (re.search(r'\d+', student.previous_grade.name).group()
               if getattr(student, 'previous_grade', None)
               and re.search(r'\d+', student.previous_grade.name or '') else '1')

    # Leaving date defaults to the active term's closing date (editable).
    term = AcademicTerm.objects.filter(school=school, is_active=True).first()
    left_on = term.end_date.strftime('%d/%m/%Y') if term and term.end_date else ''

    # Suggested ticks / competency remark from the learner's CBC band —
    # the only proxy available (no per-competency rubric exists). The Head
    # confirms or edits every suggestion before approval.
    pcts = [float(m.score) / float(m.max_score) * 100
            for m in Mark.objects.filter(student=student)
            if m.max_score and m.score is not None and m.score >= 0]
    mean = sum(pcts) / len(pcts) if pcts else None
    band = 'EE' if mean and mean >= 80 else ('ME' if mean and mean >= 60
           else ('AE' if mean and mean >= 40 else 'BE')) if mean is not None else None
    ticks = ([c for c, _, _ in KJSEA_COMPETENCY_BOXES]
             + [c for c, _, _ in KJSEA_VALUE_BOXES]) if band in ('EE', 'ME') else []
    _CC = {
        'EE': 'Consistently demonstrates the core competencies at an excellent level.',
        'ME': 'Demonstrates most of the core competencies at a satisfactory level.',
        'AE': 'Demonstrates some core competencies; needs continued support.',
        'BE': 'Requires significant support across the core competencies.',
    }
    cc_report = _CC.get(band, '')
    pci = {a: (cc_report if band in ('EE', 'ME') else '') for a, _ in KJSEA_PCI_ROWS}

    return {
        'learner_name': f'{student.first_name} {student.last_name}'.upper(),
        'assessment_no': student.assessment_number or '',
        'upi': student.assessment_number or '',
        'dob': student.date_of_birth.strftime('%d/%m/%Y') if student.date_of_birth else '',
        'entered_school': clean_school.upper(),
        'school_blank': clean_school,
        'enrolled_on': student.created_at.strftime('%d/%m/%Y') if getattr(student, 'created_at', None) else '',
        'in_grade': prev_no,
        'left_on': left_on,
        'at_grade': grade_no,
        'ticks': ticks,
        'pci': pci,
        'course_text': getattr(settings, 'kpsea_course_text', '') or 'Primary Education under the Competency Based Curriculum',
        'hoi_name': getattr(branding, 'head_name', '') or '',
        'issue_date': '',
        'cc_report': cc_report, 'social_report': '', 'csl_report': '',
        'cocurricular': '', 'cocurricular2': '',
        'year_done': str(student.graduation_year or y),
    }
