"""Official printable Progress Reports (update2 blueprint §1.1).

Three PDF bodies on one branded A4 portrait frame — logo + school name +
motto + administrative details on every page; signature lines, official stamp
area, page number and generated date in the footer:

- student   — one learner: per-subject performance across assessments,
              EE/ME/AE/BE levels, trend, class/stream position.
- class     — a class (stream or grade): summary page (class mean, subject
              means, top performers, learners needing support) and bulk mode
              (one learner per page, or a ZIP of single PDFs).
- subject   — one subject: mean over time, band distribution, top/lowest.

All branding comes from School + SchoolBranding — nothing hard-coded.
"""
import io
import zipfile
from collections import defaultdict
from datetime import date
from html import escape

from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (
    Flowable, Image, KeepInFrame, Paragraph, SimpleDocTemplate, Spacer, Table,
    TableStyle,
)
from reportlab.lib.utils import ImageReader

from .models import (
    AssessmentSubjectMaxScore, GradeDefinition, LearningStage, Mark,
    SchoolBranding, StreamDefinition, Student, Subject, TeacherProfile,
)

INK = colors.HexColor('#0f172a')
MUTED = colors.HexColor('#64748b')
FAINT = colors.HexColor('#94a3b8')
LINE = colors.HexColor('#cbd5e1')
ACCENT = colors.HexColor('#1e3a8a')
GOOD = colors.HexColor('#15803d')
WARN = colors.HexColor('#b45309')
BAD = colors.HexColor('#b91c1c')


# ----------------------------------------------------------------------
# Shared helpers
# ----------------------------------------------------------------------
def _img(field):
    try:
        if field and getattr(field, 'path', None):
            return ImageReader(field.path)
    except Exception:
        pass
    return None


def _band(pct):
    """CBC performance level."""
    from .views import get_cbc_grade
    code, label = get_cbc_grade(pct)
    return code, label


def _band_colour(code):
    if code.startswith('EE'):
        return GOOD
    if code.startswith('ME'):
        return ACCENT
    if code.startswith('AE'):
        return WARN
    return BAD


_FREEMAIL_DOMAINS = {
    'gmail.com', 'googlemail.com', 'yahoo.com', 'ymail.com', 'outlook.com',
    'hotmail.com', 'live.com', 'msn.com', 'icloud.com', 'me.com', 'aol.com',
    'proton.me', 'protonmail.com', 'gmx.com', 'mail.com', 'zoho.com',
}


def _public_email(email):
    """The school's configured contact email — whatever the school sets is
    their official address (many schools legitimately use Gmail)."""
    if not email or '@' not in email:
        return ''
    return email


def _admin_line(school):
    bits = []
    if school.address:
        bits.append(school.address.splitlines()[0])
    locale = ' / '.join(b for b in (school.sub_county, school.county) if b)
    if locale:
        bits.append(locale)
    if school.phone:
        bits.append(f'Tel: {school.phone}')
    email = _public_email(school.contact_email)
    if email:
        bits.append(email)
    if school.website:
        bits.append(school.website.replace('https://', '').replace('http://', '').rstrip('/'))
    reg = school.registration_code or school.code
    if reg:
        bits.append(f'Reg: {reg}')
    return '  |  '.join(bits) or '—'


def valid_progress_subject_ids(student):
    """Subject IDs that count as registered learning areas for this learner.

    Subject Setup is the source of truth: `_grade_subject_map` resolves the
    active subjects valid for the learner's grade/category. Marks are often
    stored against legacy duplicate rows or rows later unlinked in Subject
    Setup, so the returned set also includes same-named subject rows — those
    are the same learning area historically, while differently named unregistered
    subjects stay out of progress reports.
    """
    if not student.grade_id:
        return set()
    from .views import _grade_subject_map
    valid_ids = _grade_subject_map(student.school).get(student.grade_id) or []
    if not valid_ids:
        return set()
    names = list(Subject.objects.filter(
        school_id=student.school_id, id__in=valid_ids, is_active=True,
    ).values_list('name', flat=True))
    if not names:
        return set()
    ids = set(Subject.objects.filter(
        school_id=student.school_id, name__in=names,
    ).values_list('id', flat=True))
    return ids


def _student_marks(student, year=None):
    qs = Mark.objects.filter(student=student).select_related(
        'assessment', 'subject', 'assessment__academic_term')
    valid_ids = valid_progress_subject_ids(student)
    if valid_ids:
        qs = qs.filter(subject_id__in=valid_ids)
    if year:
        qs = qs.filter(assessment__academic_year=year)
    return qs.order_by('assessment__academic_year', 'assessment__term', 'id')


def _assessments_of(marks):
    """Distinct assessments in chronological order."""
    seen = {}
    for m in marks:
        if m.assessment_id and m.assessment:
            seen[m.assessment_id] = m.assessment
    def ck(a):
        return (a.academic_year or 0, a.term or '', a.id or 0)
    return sorted(seen.values(), key=ck)


def _pct(m):
    if m.score is None or m.score < 0 or not m.max_score:
        return None
    return round(float(m.score) / float(m.max_score) * 100, 1)


def _rank_in(peers, own_mean, year=None):
    """(peers_better, peers_scored) of own_mean against each peer's mean."""
    better = total = 0
    for peer in peers:
        pmarks = [_pct(m) for m in _student_marks(peer, year)]
        pmarks = [p for p in pmarks if p is not None]
        if not pmarks:
            continue
        total += 1
        if sum(pmarks) / len(pmarks) > own_mean:
            better += 1
    return better, total


def _student_positions(student, own_mean, year=None):
    """Blueprint §1.1: class AND stream position.
    Returns (stream_pos, stream_total, grade_pos, grade_total)."""
    base = Student.objects.filter(
        school_id=student.school_id, is_alumni=False, is_removed=False).exclude(pk=student.pk)
    s_pos = s_total = g_pos = g_total = None
    if student.stream_id:
        b, t = _rank_in(list(base.filter(stream_id=student.stream_id)),
                        own_mean, year)
        s_pos, s_total = b + 1, t + 1
    if student.grade_id:
        b, t = _rank_in(list(base.filter(grade_id=student.grade_id)),
                        own_mean, year)
        g_pos, g_total = b + 1, t + 1
    return s_pos, s_total, g_pos, g_total


_REMARK = {
    'EE': 'Excellent — keep it up.',
    'ME': 'Good progress — maintain effort.',
    'AE': 'Fair — needs more practice.',
    'BE': 'Needs close support.',
}


def _draw_fitted(c, field, cx, y, max_w, max_h):
    """Draw an image field centred on cx, bottom edge at y, scaled to fit
    max_w x max_h. Silently skips missing/unreadable images."""
    img = _img(field)
    if not img:
        return
    try:
        iw, ih = img.getSize()
        if not iw or not ih:
            return
        s = min(max_w / iw, max_h / ih)
        w, h = iw * s, ih * s
        c.drawImage(img, cx - w / 2, y, w, h, mask='auto')
    except Exception:
        pass


def _class_teacher(school, student=None, grade=None):
    """The TeacherProfile of the class teacher for a student (stream-level
    assignment first, then grade-level) or for a bare grade."""
    qs = TeacherProfile.objects.filter(school=school, is_class_teacher=True)
    tp = None
    if student is not None and student.stream_id:
        stream = student.stream
        if getattr(stream, 'is_grade_level', False):
            tp = qs.filter(assigned_grade_id=stream.grade_id,
                           assigned_stream__isnull=True).first()
        else:
            tp = qs.filter(assigned_stream_id=student.stream_id).first()
    if tp is None:
        grade_id = getattr(student, 'grade_id', None) or getattr(grade, 'id', None)
        if grade_id:
            tp = qs.filter(assigned_grade_id=grade_id,
                           assigned_stream__isnull=True).first()
    return tp


def _sig_columns(school, branding, student=None, grade=None,
                 teacher_label="CLASS TEACHER'S SIGNATURE"):
    """Footer slots: (label, name, signature image, stamp image)."""
    tp = _class_teacher(school, student, grade)
    ct_name = f"{tp.first_name or ''} {tp.last_name or ''}".strip() if tp else ''
    head_title = (branding.get_head_designation_display()
                  if branding else 'Head of Institution')
    head_name = (branding.head_name or '') if branding else ''
    head_sig = branding.head_signature if branding else None
    stamp = branding.school_stamp if branding else None
    return [
        (teacher_label, ct_name, tp.signature if tp else None, None),
        (f"{head_title.upper()}'S SIGNATURE", head_name, head_sig, None),
        ('OFFICIAL STAMP', '', None, stamp),
    ]


_BLANK_COLS = [("CLASS TEACHER'S SIGNATURE", '', None, None),
               ("HEAD OF INSTITUTION'S SIGNATURE", '', None, None),
               ('OFFICIAL STAMP', '', None, None)]


def _frame_fn(school, branding, title, meta_line, columns=None, verify_url=None):
    """onPage callback: branded header + signature footer on every page."""
    w, h = A4
    cols = (columns or _BLANK_COLS)[:3]
    geo = [(15 * mm, 38 * mm), (80 * mm, 38 * mm), (150 * mm, 45 * mm)]

    def draw(c, doc):
        c.saveState()
        from .pdf_brand import draw_school_logo_watermark
        draw_school_logo_watermark(c, branding=branding)
        # ---- header ----
        top = h - 14 * mm
        logo = _img(getattr(branding, 'logo', None))
        if logo:
            c.drawImage(logo, 15 * mm, top - 14 * mm, 16 * mm, 16 * mm,
                        mask='auto', preserveAspectRatio=True)
        tx = 34 * mm if logo else 15 * mm
        c.setFillColor(INK)
        c.setFont('Helvetica-Bold', 14)
        name = (getattr(branding, 'report_card_name', None) or school.name or '').upper()
        c.drawString(tx, top - 2 * mm, name[:70])
        c.setFont('Helvetica-Oblique', 8)
        c.setFillColor(MUTED)
        if school.motto:
            c.drawString(tx, top - 7 * mm, f'"{school.motto}"')
        c.setFont('Helvetica', 7.5)
        c.drawString(tx, top - 11.5 * mm, _admin_line(school)[:130])

        c.setFillColor(ACCENT)
        c.setFont('Helvetica-Bold', 11)
        c.drawString(15 * mm, top - 20 * mm, title.upper())
        c.setFillColor(MUTED)
        c.setFont('Helvetica', 8)
        c.drawRightString(w - 15 * mm, top - 20 * mm, meta_line)
        c.setStrokeColor(ACCENT)
        c.setLineWidth(1.2)
        c.line(15 * mm, top - 23 * mm, w - 15 * mm, top - 23 * mm)

        # ---- footer ----
        fy = 22 * mm
        c.setStrokeColor(LINE)
        c.setLineWidth(0.6)
        for (label, name, sig, stamp), (x0, w_slot) in zip(cols, geo):
            cx = x0 + w_slot / 2
            if sig:
                _draw_fitted(c, sig, cx, fy + 0.8 * mm, w_slot - 4 * mm, 7 * mm)
            if stamp:
                _draw_fitted(c, stamp, cx, fy + 0.8 * mm, w_slot - 4 * mm, 10 * mm)
            c.line(x0, fy, x0 + w_slot, fy)
            if name:
                c.setFillColor(INK)
                c.setFont('Helvetica-Bold', 7)
                c.drawCentredString(cx, fy - 3 * mm, name[:44])
            c.setFillColor(FAINT)
            c.setFont('Helvetica-Bold', 5.5)
            c.drawString(x0, fy - (6.2 if name else 3) * mm, label)
        if verify_url:
            from .verifyqr import draw_verify_qr
            draw_verify_qr(c, verify_url, 15 * mm, 8 * mm, 11 * mm)
        c.setFillColor(FAINT)
        c.setFont('Helvetica', 7)
        gen_x = (15 + 13) * mm if verify_url else 15 * mm
        c.drawString(gen_x, 10 * mm, f'Generated {timezone.localdate():%d %b %Y}')
        c.drawRightString(w - 15 * mm, 10 * mm, f'Page {doc.page}')
        c.restoreState()

    return draw


def _doc(buf, school, branding, title, meta_line, columns=None, verify_url=None):
    doc = SimpleDocTemplate(buf, pagesize=A4,
                            leftMargin=15 * mm, rightMargin=15 * mm,
                            topMargin=42 * mm, bottomMargin=30 * mm,
                            title=title)
    return doc, _frame_fn(school, branding, title, meta_line, columns, verify_url)


def _verify_url(school, ref, label, base_url):
    """Mint a VerifyToken for the document and return its absolute URL."""
    if not base_url:
        return None
    from .views_loginupdate import mint_verify_token
    tok = mint_verify_token(school, 'progress', ref, label)
    return f"{base_url.rstrip('/')}{tok.verify_path()}"


def _meta(year=None):
    return f'{year or "All years"} · Printed {timezone.localdate():%d %b %Y}'


def _one_page(story):
    """Wrap a report body in a shrink-to-fit frame so it always lands on a
    single page — content that fits renders 1:1, oversized content is scaled
    down instead of spilling onto page 2."""
    return [KeepInFrame(180 * mm, 223 * mm, story, mode='shrink', vAlign='TOP')]


def _subject_rows(student, marks):
    """Rows: subject -> {assessment_id: pct}, preserving chronological order."""
    per_subject = defaultdict(dict)
    order = []
    for m in marks:
        if not m.subject_id:
            continue
        key = m.subject_id
        if key not in per_subject:
            per_subject[key] = {'subject': m.subject, 'scores': {}}
            order.append(key)
        p = _pct(m)
        if p is not None:
            per_subject[key]['scores'][m.assessment_id] = p
    return [per_subject[k] for k in sorted(order, key=lambda k: per_subject[k]['subject'].name)]


# ----------------------------------------------------------------------
# Styles
# ----------------------------------------------------------------------
def _styles():
    return {
        'h2': ParagraphStyle('h2', fontName='Helvetica-Bold', fontSize=11,
                             textColor=INK, spaceBefore=8, spaceAfter=4),
        'body': ParagraphStyle('body', fontName='Helvetica', fontSize=9,
                               textColor=INK, leading=12),
        'small': ParagraphStyle('small', fontName='Helvetica', fontSize=7.5,
                                textColor=MUTED, leading=10),
        'cell': ParagraphStyle('cell', fontName='Helvetica', fontSize=8,
                               textColor=INK, alignment=1),
        'cellL': ParagraphStyle('cellL', fontName='Helvetica', fontSize=8,
                                textColor=INK),
        'head': ParagraphStyle('head', fontName='Helvetica-Bold', fontSize=8,
                               textColor=colors.white, alignment=1),
        'photo': ParagraphStyle('photo', fontName='Helvetica-Bold', fontSize=7,
                                textColor=FAINT, alignment=1),
    }


def _grade_table(header, rows, widths=None, right_cols=()):
    """Header row + zebra rows."""
    data = [header] + rows
    t = Table(data, colWidths=widths, repeatRows=1, hAlign='LEFT')
    style = [
        ('BACKGROUND', (0, 0), (-1, 0), ACCENT),
        ('GRID', (0, 0), (-1, -1), 0.4, LINE),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f8fafc')]),
    ]
    t.setStyle(TableStyle(style))
    return t


class TrendChart(Flowable):
    """Small print-safe sparkline — one point per assessment mean, oldest →
    newest, with value labels. Works in colour and black & white."""

    def __init__(self, points, width=180 * mm, height=30 * mm):
        """points: list of (label, pct) in chronological order."""
        super().__init__()
        self.points = points
        self.width = width
        self.height = height

    def draw(self):
        c = self.canv
        pts = [p for _, p in self.points]
        if not pts:
            return
        lo, hi = min(pts), max(pts)
        span = max(hi - lo, 10)
        lo -= span * 0.15
        hi += span * 0.15

        pad_l, pad_r, pad_t, pad_b = 6 * mm, 6 * mm, 6 * mm, 7 * mm
        gw = self.width - pad_l - pad_r
        gh = self.height - pad_t - pad_b
        n = len(pts)

        def xy(i, v):
            x = pad_l + (gw * i / (n - 1) if n > 1 else gw / 2)
            y = pad_b + gh * (v - lo) / (hi - lo)
            return x, y

        c.saveState()
        # baseline + light grid ticks
        c.setStrokeColor(LINE)
        c.setLineWidth(0.5)
        c.line(pad_l, pad_b, pad_l + gw, pad_b)
        c.line(pad_l, pad_b, pad_l, pad_b + gh)

        # performance bands as thin background guide at 40/60/80 when in range
        for mark in (40, 60, 80):
            if lo < mark < hi:
                y = pad_b + gh * (mark - lo) / (hi - lo)
                c.setStrokeColor(FAINT)
                c.setDash(1, 2)
                c.setLineWidth(0.3)
                c.line(pad_l, y, pad_l + gw, y)
                c.setDash()
                c.setFillColor(MUTED)
                c.setFont('Helvetica', 4.5)
                c.drawRightString(pad_l - 1 * mm, y - 1, str(mark))
        c.setStrokeColor(ACCENT)
        c.setFillColor(ACCENT)
        c.setLineWidth(1.2)
        path = c.beginPath()
        for i, v in enumerate(pts):
            x, y = xy(i, v)
            path.moveTo(x, y) if i == 0 else path.lineTo(x, y)
        c.drawPath(path)
        for i, v in enumerate(pts):
            x, y = xy(i, v)
            c.setFillColor(colors.white)
            c.setStrokeColor(ACCENT)
            c.setLineWidth(0.9)
            c.circle(x, y, 1.6 * mm, fill=1, stroke=1)
            c.setFillColor(INK)
            c.setFont('Helvetica-Bold', 6)
            c.drawCentredString(x, y + 2.6 * mm, f'{v:.0f}')
            label = self.points[i][0]
            c.setFillColor(MUTED)
            c.setFont('Helvetica', 5)
            c.drawCentredString(x, pad_b - 3.2 * mm, label[:12])
        c.restoreState()


# ----------------------------------------------------------------------
# Student report (also used per-page inside bulk class downloads)
# ----------------------------------------------------------------------
def student_story(school, branding, student, year=None):
    """Flowables for one learner's progress page."""
    st = _styles()
    story = []

    # identity row: photo + name/adm/class + overall stats
    marks = list(_student_marks(student, year))
    pcts = [p for p in (_pct(m) for m in marks) if p is not None]
    mean = round(sum(pcts) / len(pcts), 1) if pcts else None
    s_pos = s_total = g_pos = g_total = None
    if mean is not None:
        s_pos, s_total, g_pos, g_total = _student_positions(student, mean, year)
    band = _band(mean)[0] if mean is not None else '—'
    band_label = _band(mean)[1] if mean is not None else ''
    klass = f'{student.grade.name if student.grade else "—"}' + \
            (f' {student.stream.name}' if student.stream else '')

    photo = _img(student.photo)
    idcells = []
    if photo:
        idcells.append(Image(_img(student.photo), width=22 * mm, height=22 * mm))
    else:
        idcells.append(Paragraph(
            '<font size="7" color="#94a3b8">PHOTO</font>', st['photo']))
    info = Paragraph(
        f'<b><font size="13">{student.first_name} {student.last_name}</font></b><br/>'
        f'<font size="9" color="#64748b">Adm No: {student.admission_number} · '
        f'Class: {klass} · Year: {year or "All"}</font>', st['body'])
    stat = Paragraph(
        f'<font size="8" color="#64748b">OVERALL MEAN</font><br/>'
        f'<b><font size="16" color="#1e3a8a">{mean if mean is not None else "—"}%</font></b><br/>'
        f'<font size="8"><b>{band}</b> {band_label}</font><br/>'
        f'<font size="7" color="#64748b">'
        f'Stream pos: {f"{s_pos} of {s_total}" if s_pos else "—"} · '
        f'Class pos: {f"{g_pos} of {g_total}" if g_pos else "—"}</font>',
        st['cellL'])
    row = Table([[idcells[0], info, stat]],
                colWidths=[26 * mm, None, 42 * mm])
    row.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('ALIGN', (0, 0), (0, 0), 'CENTER'),
        ('BOX', (0, 0), (-1, -1), 0.5, LINE),
        ('LINEAFTER', (0, 0), (0, 0), 0.5, LINE),
        ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#f8fafc')),
        ('TOPPADDING', (0, 0), (-1, -1), 6), ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
        ('LEFTPADDING', (0, 0), (-1, -1), 6), ('RIGHTPADDING', (0, 0), (-1, -1), 6),
    ]))
    story.append(row)
    story.append(Spacer(1, 5 * mm))

    assessments = _assessments_of(marks)
    if not assessments:
        story.append(Paragraph('No assessment marks recorded for this period.', st['body']))
        return story

    # per-subject × per-assessment matrix (cap: last 6 assessments)
    recent = assessments[-6:]
    sub_rows = _subject_rows(student, marks)
    # Same convention as the report card / transcript: a Code column appears
    # only when at least one subject has a code set.
    show_codes = any((r['subject'].code or '') for r in sub_rows)
    header = []
    if show_codes:
        header.append(Paragraph('Code', st['head']))
    header.append(Paragraph('Subject', st['head']))
    for a in recent:
        header.append(Paragraph(f'{a.name[:14]}', st['head']))
    header += [Paragraph('Mean', st['head']), Paragraph('Level', st['head']),
               Paragraph('Remark', st['head'])]

    rows = []
    for sub in sub_rows:
        cells = []
        if show_codes:
            cells.append(Paragraph(sub['subject'].code or '—', st['cell']))
        cells.append(Paragraph(sub['subject'].name, st['cellL']))
        vals = []
        for a in recent:
            p = sub['scores'].get(a.pk)
            vals.append(p)
            cells.append(Paragraph(f'{p:.0f}' if p is not None else '—', st['cell']))
        smean = [v for v in (sub['scores'].get(a.pk) for a in assessments) if v is not None]
        smean = round(sum(smean) / len(smean), 1) if smean else None
        code, _ = _band(smean) if smean is not None else ('—', '')
        cells.append(Paragraph(f'<b>{smean:.0f}</b>' if smean is not None else '—', st['cell']))
        cells.append(Paragraph(f'<b><font color="{_band_colour(code).hexval() if code != "—" else "#64748b"}">{code}</font></b>', st['cell']))
        remark = _REMARK.get(code[:2], '') if code != '—' else '—'
        cells.append(Paragraph(remark, st['cellL']))
        rows.append(cells)

    avail = 180 * mm
    code_w = 14 * mm if show_codes else 0
    subj_w = (38 if not show_codes else 24) * mm
    mean_w, level_w, rem_w = 13 * mm, 13 * mm, 30 * mm
    col_w = (avail - subj_w - code_w - mean_w - level_w - rem_w) / max(len(recent), 1)
    story.append(_grade_table(
        header, rows,
        widths=([code_w] if show_codes else []) + [subj_w] +
        [col_w] * len(recent) + [mean_w, level_w, rem_w]))

    # trend chart — mean score per assessment, oldest → newest
    per_a_means = []
    for a in assessments:
        vals = [p for m in marks if m.assessment_id == a.pk
                for p in (_pct(m),) if p is not None]
        if vals:
            per_a_means.append((a.name, round(sum(vals) / len(vals), 1)))
    if len(per_a_means) >= 2:
        first, last = per_a_means[0][1], per_a_means[-1][1]
        delta = round(last - first, 1)
        arrow = '↑' if delta > 0 else ('↓' if delta < 0 else '→')
        story.append(Spacer(1, 3 * mm))
        story.append(Paragraph(
            f'<b>Trend:</b> {first:.0f}% → {last:.0f}%  ({arrow} {abs(delta)} pts)',
            st['body']))
        story.append(Spacer(1, 1.5 * mm))
        story.append(TrendChart(per_a_means))

    # Grade 10 pathway recommendation — mirrors the web report card
    # (JSS learners only; needs marks to score against).
    rec = None
    if (student.grade_id and
            student.grade.learning_stage == LearningStage.JUNIOR_SCHOOL):
        from .pathway_recommender import recommend_pathway
        rec = recommend_pathway(school, marks)
    if rec:
        story.append(Spacer(1, 4 * mm))
        story.append(Paragraph('Grade 10 Pathway Recommendation', st['h2']))
        headline = [f'<b><font color="#6d28d9">{escape(rec["pathway_name"])}</font></b>']
        if rec.get('track'):
            headline.append(f'Track: <b>{escape(str(rec["track"]))}</b>')
        headline.append(f'<i>{escape(str(rec["confidence"]))} confidence</i>')
        story.append(Paragraph('  ·  '.join(headline), st['body']))

        combo = rec.get('combination') or {}
        subs = combo.get('subjects') or []
        if subs:
            lbl = 'Suggested subject combination'
            if combo.get('code'):
                lbl += f' · {escape(str(combo["code"]))}'
            story.append(Spacer(1, 1.5 * mm))
            story.append(Paragraph(
                f'<font color="#64748b" size="7">{lbl.upper()}</font><br/>'
                + ' &nbsp;·&nbsp; '.join(
                    f'<b>{escape(str(s))}</b>' for s in subs), st['body']))

        scores = rec.get('pathway_scores') or []
        if scores:
            story.append(Spacer(1, 1.5 * mm))
            story.append(Paragraph(
                '<font color="#64748b" size="7">PATHWAY FIT</font><br/>'
                + ' &nbsp;·&nbsp; '.join(
                    (f'<b>{escape(str(p["name"]))} {p["score"]:.0f}%</b>'
                     if p['code'] == rec['pathway_code'] else
                     f'{escape(str(p["name"]))} {p["score"]:.0f}%')
                    for p in scores), st['body']))

        strengths = rec.get('strengths') or []
        if strengths:
            story.append(Spacer(1, 1.5 * mm))
            story.append(Paragraph(
                '<font color="#64748b" size="7">DRIVING SUBJECTS</font><br/>'
                + ' &nbsp;·&nbsp; '.join(
                    f'<b>{escape(str(s["subject"]))}</b> {s["avg"]:.0f}%'
                    for s in strengths), st['body']))

        reasons = rec.get('reasons') or []
        if reasons:
            story.append(Spacer(1, 1.5 * mm))
            story.append(Paragraph(
                '<font color="#64748b" size="7">WHY THIS PATHWAY</font>', st['body']))
            for reason in reasons:
                story.append(Paragraph(f'• {escape(str(reason))}', st['small']))

    story.append(Spacer(1, 4 * mm))
    story.append(Paragraph(
        "<b>Class teacher's remarks:</b> ________________________________________________________________",
        st['body']))
    return story


def build_student_progress_pdf(school, branding, student, year=None, base_url=''):
    buf = io.BytesIO()
    klass = f'{student.grade.name if student.grade else ""}{" " + student.stream.name if student.stream else ""}'.strip() or '—'
    verify_url = _verify_url(school, f'{student.pk}',
                           f'{student.first_name} {student.last_name} — Progress Report',
                           base_url)
    doc, frame = _doc(buf, school, branding, 'Student Progress Report',
                      f'{student.first_name} {student.last_name} · {klass} · {_meta(year)}',
                      _sig_columns(school, branding, student=student),
                      verify_url=verify_url)
    doc.build(_one_page(student_story(school, branding, student, year)),
              onFirstPage=frame, onLaterPages=frame)
    return buf.getvalue()


# ----------------------------------------------------------------------
# Class report
# ----------------------------------------------------------------------
def build_class_summary_pdf(school, branding, students, klass_name, year=None, base_url=''):
    """One-page class summary: mean trend, subject means, top + support lists."""
    buf = io.BytesIO()
    verify_url = _verify_url(school, f'class-{klass_name}',
                             f'{klass_name} — Class Progress Report', base_url)
    doc, frame = _doc(buf, school, branding, 'Class Progress Report',
                      f'{klass_name} · {_meta(year)}',
                      _sig_columns(school, branding, student=students[0] if students else None),
                      verify_url=verify_url)
    st = _styles()
    story = []

    all_marks = []
    per_student = {}
    for s in students:
        ms = list(_student_marks(s, year))
        per_student[s.pk] = [p for p in (_pct(m) for m in ms) if p is not None]
        all_marks.extend(ms)

    if not all_marks:
        story.append(Paragraph('No assessment marks recorded for this class.', st['body']))
        doc.build(_one_page(story), onFirstPage=frame, onLaterPages=frame)
        return buf.getvalue()

    # per-assessment class mean trend
    assessments = _assessments_of(all_marks)
    rows = []
    for a in assessments:
        pts = [p for m in all_marks if m.assessment_id == a.pk for p in [_pct(m)] if p is not None]
        if not pts:
            continue
        avg = round(sum(pts) / len(pts), 1)
        code, label = _band(avg)
        rows.append([Paragraph(a.name, st['cellL']),
                     Paragraph(f'{avg}%', st['cell']),
                     Paragraph(f'{code} — {label}', st['cell']),
                     Paragraph(str(len(pts)), st['cell'])])
    story.append(Paragraph('Class mean across assessments', st['h2']))
    story.append(_grade_table(
        [Paragraph('Assessment', st['head']), Paragraph('Class mean', st['head']),
         Paragraph('Level', st['head']), Paragraph('Marks', st['head'])],
        rows, widths=[70 * mm, 30 * mm, 55 * mm, 25 * mm]))
    if len(rows) >= 2:
        means = []
        for a in assessments:
            pts = [p for m in all_marks if m.assessment_id == a.pk
                   for p in [_pct(m)] if p is not None]
            if pts:
                means.append((a.name, round(sum(pts) / len(pts), 1)))
        if len(means) >= 2:
            story.append(Spacer(1, 2 * mm))
            story.append(TrendChart(means))

    # subject means — Code column mirrors the report card convention:
    # shown only when at least one subject has a code set.
    subj_acc = defaultdict(list)
    subj_obj = {}
    for m in all_marks:
        if m.subject_id:
            p = _pct(m)
            if p is not None:
                subj_acc[m.subject_id].append(p)
                subj_obj[m.subject_id] = m.subject
    show_codes = any((s.code or '') for s in subj_obj.values())
    rows = []
    for sid in sorted(subj_acc, key=lambda k: subj_obj[k].name):
        vals = subj_acc[sid]
        avg = round(sum(vals) / len(vals), 1)
        code, _ = _band(avg)
        cells = []
        if show_codes:
            cells.append(Paragraph(subj_obj[sid].code or '—', st['cell']))
        cells += [Paragraph(subj_obj[sid].name, st['cellL']),
                  Paragraph(f'{avg}%', st['cell']),
                  Paragraph(code, st['cell'])]
        rows.append(cells)
    story.append(Spacer(1, 3 * mm))
    story.append(Paragraph('Subject means', st['h2']))
    story.append(_grade_table(
        ([Paragraph('Code', st['head'])] if show_codes else []) +
        [Paragraph('Subject', st['head']), Paragraph('Mean', st['head']),
         Paragraph('Level', st['head'])],
        rows, widths=([14 * mm] if show_codes else []) +
        [(96 if show_codes else 110) * mm, 35 * mm, 35 * mm]))

    # top performers / need support
    ranked = sorted(
        ((s, sum(v) / len(v)) for s, v in per_student.items() if v),
        key=lambda t: t[1], reverse=True)
    top = ranked[:5]
    low = list(reversed(ranked[-5:])) if len(ranked) > 5 else []
    by_pk = {s.pk: s for s in students}

    def _names(pairs):
        return [Paragraph(
            f'{i}. {by_pk[sid].first_name} {by_pk[sid].last_name} — {avg:.0f}%',
            st['cellL']) for i, (sid, avg) in enumerate(pairs, 1)]

    story.append(Spacer(1, 3 * mm))
    story.append(Paragraph('Top performers', st['h2']))
    for p in _names(top) or [Paragraph('—', st['body'])]:
        story.append(p)
    if low:
        story.append(Paragraph('Learners needing support', st['h2']))
        for p in _names(low):
            story.append(p)

    doc.build(_one_page(story), onFirstPage=frame, onLaterPages=frame)
    return buf.getvalue()


def build_bulk_students_pdf(school, branding, students, year=None):
    """One learner per page — merged PDF for bulk printing."""
    from reportlab.platypus import PageBreak
    buf = io.BytesIO()
    doc, frame = _doc(buf, school, branding, 'Class Progress Reports',
                      _meta(year),
                      _sig_columns(school, branding, student=students[0] if students else None))
    story = []
    for i, s in enumerate(students):
        if i:
            story.append(PageBreak())
        story.extend(_one_page(student_story(school, branding, s, year)))
    doc.build(story, onFirstPage=frame, onLaterPages=frame)
    return buf.getvalue()


def build_students_zip(school, branding, students, year=None, base_url=''):
    """ZIP of one PDF per learner."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        for s in students:
            pdf = build_student_progress_pdf(school, branding, s, year, base_url=base_url)
            z.writestr(f'{s.admission_number}_{s.last_name}_progress.pdf', pdf)
    return buf.getvalue()


# ----------------------------------------------------------------------
# Subject report
# ----------------------------------------------------------------------
def build_subject_progress_pdf(school, branding, subject, grade=None, year=None, base_url=''):
    buf = io.BytesIO()
    subj_label = (f'{subject.code} — {subject.name}' if subject.code
                  else subject.name)
    scope = f'{subj_label} · {grade.name if grade else "All grades"}'
    verify_url = _verify_url(school, f'subject-{subject.pk}-{grade.pk if grade else "all"}',
                             f'{scope} — Subject Progress Report', base_url)
    doc, frame = _doc(buf, school, branding, 'Subject Progress Report',
                      f'{scope} · {_meta(year)}',
                      _sig_columns(school, branding, grade=grade,
                                   teacher_label="SUBJECT TEACHER'S SIGNATURE"),
                      verify_url=verify_url)
    st = _styles()
    story = []

    marks = Mark.objects.filter(school=school, subject=subject).select_related(
        'assessment', 'student__grade', 'student__stream')
    if grade:
        marks = marks.filter(student__grade=grade)
    if year:
        marks = marks.filter(assessment__academic_year=year)
    marks = list(marks)
    if not marks:
        story.append(Paragraph('No marks recorded for this subject.', st['body']))
        doc.build(_one_page(story), onFirstPage=frame, onLaterPages=frame)
        return buf.getvalue()

    # mean per assessment (trend)
    per_a = defaultdict(list)
    per_student = defaultdict(list)
    bands = defaultdict(int)
    names = {}
    for m in marks:
        p = _pct(m)
        if p is None:
            continue
        per_a[m.assessment].append(p)
        per_student[m.student_id].append(p)
        bands[_band(p)[0][:2]] += 1
        names[m.student_id] = m.student
    assessments = _assessments_of(marks)

    rows = []
    for a in assessments:
        vals = per_a.get(a)
        if not vals:
            continue
        avg = round(sum(vals) / len(vals), 1)
        code, label = _band(avg)
        rows.append([Paragraph(a.name, st['cellL']),
                     Paragraph(f'{avg}%', st['cell']),
                     Paragraph(f'{code} — {label}', st['cell']),
                     Paragraph(str(len(vals)), st['cell'])])
    story.append(Paragraph('Mean over time', st['h2']))
    story.append(_grade_table(
        [Paragraph('Assessment', st['head']), Paragraph('Mean', st['head']),
         Paragraph('Level', st['head']), Paragraph('Marks', st['head'])],
        rows, widths=[70 * mm, 30 * mm, 55 * mm, 25 * mm]))
    means = []
    for a in assessments:
        vals = per_a.get(a)
        if vals:
            means.append((a.name, round(sum(vals) / len(vals), 1)))
    if len(means) >= 2:
        story.append(Spacer(1, 2 * mm))
        story.append(TrendChart(means))

    # band distribution
    story.append(Spacer(1, 3 * mm))
    story.append(Paragraph('Grade distribution (all marks)', st['h2']))
    dist = [[Paragraph(b, st['cellL']), Paragraph(str(bands.get(b, 0)), st['cell'])]
            for b in ('EE', 'ME', 'AE', 'BE')]
    story.append(_grade_table(
        [Paragraph('Level', st['head']), Paragraph('Count', st['head'])],
        dist, widths=[60 * mm, 30 * mm]))

    # top / lowest learners
    ranked = sorted(per_student.items(),
                    key=lambda t: sum(t[1]) / len(t[1]), reverse=True)
    def _tbl(pairs, title):
        if not pairs:
            return
        story.append(Spacer(1, 3 * mm))
        story.append(Paragraph(title, st['h2']))
        rows = []
        for i, (sid, vals) in enumerate(pairs, 1):
            s = names[sid]
            avg = round(sum(vals) / len(vals), 1)
            klass = f'{s.grade.name if s.grade else ""}{" " + s.stream.name if s.stream else ""}'.strip()
            rows.append([Paragraph(str(i), st['cell']),
                         Paragraph(f'{s.first_name} {s.last_name}', st['cellL']),
                         Paragraph(klass or '—', st['cellL']),
                         Paragraph(f'{avg}%', st['cell'])])
        story.append(_grade_table(
            [Paragraph('#', st['head']), Paragraph('Learner', st['head']),
             Paragraph('Class', st['head']), Paragraph('Mean', st['head'])],
            rows, widths=[12 * mm, 85 * mm, 48 * mm, 35 * mm]))

    _tbl(ranked[:5], 'Top learners')
    _tbl(list(reversed(ranked[-5:])) if len(ranked) > 5 else [], 'Lowest learners')

    story.append(Spacer(1, 4 * mm))
    story.append(Paragraph(
        "<b>Subject teacher's remarks:</b> ________________________________________________________________",
        st['body']))
    doc.build(_one_page(story), onFirstPage=frame, onLaterPages=frame)
    return buf.getvalue()
