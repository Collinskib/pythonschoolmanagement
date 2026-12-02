"""
Branded paper & marking-scheme generator (blueprint phase 3 / §9 / §12).

Produces the locked Mwalimu Ease Assessment header on every paper and scheme,
paper codes, a QR footer that verifies the paper on the portal, a licence
watermark on schemes, and a grayscale print variant.
"""
import io
from datetime import date

import qrcode
from django.conf import settings
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas as rl_canvas
from reportlab.platypus import (
    HRFlowable, Image, KeepTogether, Paragraph, SimpleDocTemplate, Spacer,
    Table, TableStyle,
)

from .models import Question
from portal.richtext import html_to_docx, html_to_rl, html_to_text

LOGO_PATH = settings.BASE_DIR / 'static' / 'icons' / 'icon-512.png'

BLUE = colors.HexColor('#0066CB')
GREEN = colors.HexColor('#5CB335')
NAVY = colors.HexColor('#0B2E63')
SKY = colors.HexColor('#EAF2FD')
SLATE = colors.HexColor('#1F2937')
ROSE = colors.HexColor('#BE123C')
LIGHT = colors.HexColor('#CBD5E1')
PALE = colors.HexColor('#F8FAFC')
WHITE = colors.white


def _pal(grayscale):
    """Colour palette — the grayscale variant keeps layout identical."""
    if not grayscale:
        return {'blue': BLUE, 'green': GREEN, 'navy': NAVY, 'sky': SKY,
                'slate': SLATE, 'rose': ROSE, 'light': LIGHT, 'pale': PALE}
    g = lambda v: colors.Color(v, v, v)
    return {'blue': g(0.30), 'green': g(0.50), 'navy': g(0.15), 'sky': g(0.93),
            'slate': g(0.20), 'rose': g(0.30), 'light': g(0.75), 'pale': g(0.96)}


def _hex(c):
    return c.hexval().replace('0x', '#') if hasattr(c, 'hexval') else str(c)


def _s(name, **kw):
    from reportlab.lib.styles import ParagraphStyle
    return ParagraphStyle(name, **kw)


def qr_reader(url):
    buf = io.BytesIO()
    qrcode.make(url, box_size=8, border=1).save(buf, format='PNG')
    buf.seek(0)
    return ImageReader(buf)


def verify_path(school, paper):
    return f'/assessments/verify/{school.code}/{paper.paper_code}/'


# ----------------------------------------------------------------------
# Shared content helpers
# ----------------------------------------------------------------------
def _numbered_groups(paper):
    """Items grouped by section, globally numbered; unsectioned last."""
    number = 0
    groups = []
    for s in paper.sections.prefetch_related('items__question'):
        rows = []
        for it in s.items.all():
            number += 1
            rows.append((number, it))
        groups.append((s, rows))
    unsectioned = paper.items.filter(section__isnull=True).select_related('question')
    if unsectioned:
        rows = []
        for it in unsectioned:
            number += 1
            rows.append((number, it))
        groups.append((None, rows))
    return groups


def _header_flowables(pal, slim=False):
    """The locked brand header: logo + name + motto + green swoosh line."""
    logo_size = 12 * mm if slim else 19 * mm
    logo = Image(str(LOGO_PATH), width=logo_size, height=logo_size)
    name_style = _s('brand-name', fontName='Helvetica-Bold',
                    fontSize=15 if slim else 22, leading=18 if slim else 26,
                    alignment=TA_LEFT)
    motto_style = _s('brand-motto', fontName='Helvetica-BoldOblique',
                     fontSize=8 if slim else 10.5, leading=11,
                     textColor=pal['navy'], alignment=TA_LEFT)
    if pal['blue'] is BLUE or pal['blue'] == BLUE:
        name_html = ('<font color="#0066CB">Mwalimu</font> '
                     '<font color="#5CB335">Ease</font> '
                     '<font color="#0B2E63">Assessment</font>')
    else:
        name_html = f'<font color="#3d3d3d">Mwalimu Ease Assessment</font>'
    inner = Table(
        [[Paragraph(name_html, name_style)],
         [Paragraph('Build for Kenyan Excellence', motto_style)],
         [HRFlowable(width='60%', thickness=2.2, color=pal['green'],
                     spaceBefore=1, spaceAfter=0, hAlign='LEFT')]],
        style=TableStyle([
            ('LEFTPADDING', (0, 0), (-1, -1), 0), ('RIGHTPADDING', (0, 0), (-1, -1), 0),
            ('TOPPADDING', (0, 0), (-1, -1), 0), ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
        ]),
    )
    t = Table([[logo, inner]], colWidths=[logo_size + 6 * mm, None],
              style=TableStyle([
                  ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                  ('LEFTPADDING', (0, 0), (-1, -1), 0),
                  ('RIGHTPADDING', (0, 0), (-1, -1), 0),
              ]))
    t.hAlign = 'CENTER' if not slim else 'LEFT'
    return t


def _band(text, pal, scheme=False):
    band_color = pal['navy'] if scheme else pal['blue']
    t = Table([[Paragraph(f'<font color="white"><b>{text}</b></font>',
                          _s('band', fontName='Helvetica-Bold', fontSize=11.5,
                             alignment=TA_CENTER, leading=15))]],
              colWidths=[174 * mm],
              style=TableStyle([
                  ('BACKGROUND', (0, 0), (-1, -1), band_color),
                  ('TOPPADDING', (0, 0), (-1, -1), 5),
                  ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
              ]))
    t.hAlign = 'CENTER'
    return t


def _letter(i):
    return 'ABCDEFGH'[i] if i < 8 else str(i + 1)


def _q_image(buf, max_w=80 * mm, max_h=60 * mm):
    """Reportlab Image flowable from a BytesIO (data-URI) rich-text image."""
    try:
        buf.seek(0)
        img = Image(buf)
    except Exception:
        return None
    iw, ih = img.imageWidth, img.imageHeight
    if not iw or not ih:
        return None
    w, h = getattr(buf, '_rl_size', (None, None))
    if w and h:
        iw, ih = w * 0.75, h * 0.75  # px → pt
    scale = min(max_w / iw, max_h / ih, 1.0)
    img.drawWidth, img.drawHeight = iw * scale, ih * scale
    return img


def _question_block(num, item, pal, marks_right=''):
    """Flowables for one question on the question paper."""
    q = item.question
    qstyle = _s('q', fontName='Helvetica', fontSize=10, leading=14, textColor=pal['slate'])
    ostyle = _s('opt', fontName='Helvetica', fontSize=9.5, leading=13,
                leftIndent=10 * mm, textColor=pal['slate'])
    markup, images = html_to_rl(q.text)
    parts = [
        Paragraph(f'<b>{num}.</b>  {markup}', qstyle),
    ]
    parts += [img for buf in images if (img := _q_image(buf))]
    if q.qtype == Question.Type.MCQ:
        for i, opt in enumerate(q.options):
            opt_markup, _ = html_to_rl(opt)
            parts.append(Paragraph(f'<b>{_letter(i)})</b>  {opt_markup}', ostyle))
    elif q.qtype == Question.Type.TRUE_FALSE:
        parts.append(Paragraph('True  &#9744;      False  &#9744;', ostyle))
    elif q.qtype == Question.Type.MATCHING:
        parts.append(Spacer(0, 1 * mm))
        parts.append(Table([[Paragraph(f'{i + 1}.&nbsp; {html_to_rl(p["left"])[0]}',
                                      _s('ml', fontName='Helvetica', fontSize=9.5, leading=13)),
                             Paragraph(f'{_letter(i)}.&nbsp; __________',
                                       _s('mr', fontName='Helvetica', fontSize=9.5, leading=13,
                                          textColor=colors.HexColor('#64748b')))]
                            for i, p in enumerate(q.pairs)],
                           colWidths=[85 * mm, 85 * mm],
                           style=TableStyle([
                               ('LEFTPADDING', (0, 0), (-1, -1), 10 * mm),
                               ('TOPPADDING', (0, 0), (-1, -1), 1),
                               ('BOTTOMPADDING', (0, 0), (-1, -1), 1),
                           ])))
    else:
        n_lines = 1 if q.qtype == Question.Type.SHORT_ANSWER else min(int(item.marks), 6) + 1
        for _ in range(n_lines):
            parts.append(HRFlowable(width='94%', thickness=0.5, color=pal['light'],
                                    spaceBefore=14, spaceAfter=0, dash=[1, 3], hAlign='LEFT'))
    return parts


def _instructions_box(text, pal, title='Instructions to learners'):
    inner = [Paragraph(f'<b>{title}</b>',
                       _s('insh', fontName='Helvetica-Bold', fontSize=9, textColor=pal['slate'], leading=12))]
    for line in (text or '').splitlines():
        if line.strip():
            inner.append(Paragraph(line.strip(), _s('ins', fontName='Helvetica',
                                                  fontSize=8.5, leading=11.5, textColor=pal['slate'])))
    t = Table([[inner]], colWidths=[174 * mm],
              style=TableStyle([
                  ('BACKGROUND', (0, 0), (-1, -1), pal['pale']),
                  ('BOX', (0, 0), (-1, -1), 0.6, pal['light']),
                  ('LEFTPADDING', (0, 0), (-1, -1), 8), ('RIGHTPADDING', (0, 0), (-1, -1), 8),
                  ('TOPPADDING', (0, 0), (-1, -1), 6), ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
              ]))
    t.hAlign = 'CENTER'
    return t


def _section_header(title, pal):
    t = Table([[Paragraph(f'<b>{title}</b>',
                          _s('sec', fontName='Helvetica-Bold', fontSize=10,
                             textColor=pal['navy'], leading=13))]],
              colWidths=[174 * mm],
              style=TableStyle([
                  ('LINEBELOW', (0, 0), (-1, -1), 0.7, pal['light']),
                  ('TOPPADDING', (0, 0), (-1, -1), 8),
                  ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
                  ('LEFTPADDING', (0, 0), (-1, -1), 0),
              ]))
    t.hAlign = 'CENTER'
    return t


# ----------------------------------------------------------------------
# Canvas decorations: header/footer/QR/watermark on every page
# ----------------------------------------------------------------------
def _make_canvas(ctx):
    class NumberedCanvas(rl_canvas.Canvas):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self._saved = []

        def showPage(self):
            self._saved.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            total = len(self._saved)
            for state in self._saved:
                self.__dict__.update(state)
                self._decorate(total)
                rl_canvas.Canvas.showPage(self)
            rl_canvas.Canvas.save(self)

        def _decorate(self, total):
            pal = ctx['pal']
            w, h = A4
            page = self._pageNumber

            # School-logo watermark on every page
            from portal.pdf_brand import draw_school_logo_watermark
            draw_school_logo_watermark(self, school=ctx.get('school'))

            # Scheme licence watermark — semi-transparent overlay
            if ctx.get('watermark'):
                self.saveState()
                self.setFillColor(colors.Color(0.45, 0.45, 0.45, alpha=0.09))
                self.setFont('Helvetica-Bold', 11)
                self.translate(w / 2, h / 2)
                self.rotate(38)
                for y in range(-int(h), int(h), 130):
                    self.drawCentredString(0, y, ctx['watermark'])
                self.restoreState()

            # Slim running header from page 2 (blueprint §9)
            if page > 1:
                self.saveState()
                try:
                    self.drawImage(ImageReader(str(LOGO_PATH)), 18 * mm, h - 14 * mm,
                                   width=8 * mm, height=8 * mm, mask='auto')
                except Exception:
                    pass
                self.setFont('Helvetica-Bold', 8)
                self.setFillColor(pal['navy'])
                self.drawString(28 * mm, h - 11.5 * mm, 'Mwalimu Ease Assessment')
                self.setFont('Helvetica', 7)
                self.drawRightString(w - 18 * mm, h - 11.5 * mm, ctx['code'])
                self.setStrokeColor(pal['light'])
                self.setLineWidth(0.5)
                self.line(18 * mm, h - 15.5 * mm, w - 18 * mm, h - 15.5 * mm)
                self.restoreState()

            # Footer: motto | page x of y | paper code + QR (blueprint §9)
            self.saveState()
            self.setStrokeColor(pal['navy'])
            self.setLineWidth(1.2)
            self.line(18 * mm, 16 * mm, w - 18 * mm, 16 * mm)
            self.setFont('Helvetica-Bold', 6.5)
            self.setFillColor(pal['navy'])
            self.drawString(18 * mm, 12 * mm, 'Mwalimu Ease Assessment | Build for Kenyan Excellence')
            self.drawCentredString(w / 2, 12 * mm, f'Page {page} of {total}')
            self.setFont('Helvetica-Bold', 7)
            self.drawRightString(w - 34 * mm, 12 * mm, f'Paper code: {ctx["code"]}')
            try:
                self.drawImage(ctx['qr'], w - 31 * mm, 8.5 * mm,
                               width=13 * mm, height=13 * mm, mask='auto')
            except Exception:
                pass
            self.restoreState()

    return NumberedCanvas


def _doc(buffer, ctx):
    return SimpleDocTemplate(
        buffer, pagesize=A4,
        leftMargin=18 * mm, rightMargin=18 * mm,
        topMargin=16 * mm, bottomMargin=24 * mm,
        title=ctx['doc_title'], author='Mwalimu Ease Assessment',
    )


# ----------------------------------------------------------------------
# Question paper PDF
# ----------------------------------------------------------------------
def build_paper_pdf(paper, school, verify_url, grayscale=False):
    pal = _pal(grayscale)
    buf = io.BytesIO()
    ctx = {'pal': pal, 'code': paper.paper_code, 'qr': qr_reader(verify_url),
           'school': school,
           'doc_title': f'{paper.title} — {paper.paper_code}'}
    story = [
        _header_flowables(pal),
        Spacer(0, 4 * mm),
        _band(f'{paper.get_type_display()} Assessment — {paper.academic_year}'
              + (f' · Version {paper.version}' if paper.version != 'A' else ''), pal),
        Spacer(0, 1.5 * mm),
        Paragraph(f'<b>{paper.subject.name} | {paper.grade.name}</b>',
                  _s('sub', fontName='Helvetica-Bold', fontSize=9.5,
                     textColor=pal['navy'], alignment=TA_CENTER, leading=13)),
        Spacer(0, 3 * mm),
        Table([
            [Paragraph('Name: ' + '_' * 58, _s('d', fontName='Helvetica', fontSize=9, textColor=pal['slate'])),
             Paragraph('Adm No: ' + '_' * 22, _s('d2', fontName='Helvetica', fontSize=9, textColor=pal['slate']))],
            [Paragraph('Class: ' + '_' * 24 + '      Date: ' + '_' * 24,
                       _s('d3', fontName='Helvetica', fontSize=9, textColor=pal['slate'])),
             Paragraph(f'Time: <b>{paper.duration_minutes} min</b>      Marks: <b>{paper.total_marks:g}</b>',
                       _s('d4', fontName='Helvetica', fontSize=9, textColor=pal['slate']))],
        ], colWidths=[110 * mm, 64 * mm], hAlign='CENTER',
            style=TableStyle([
                ('LEFTPADDING', (0, 0), (-1, -1), 0), ('TOPPADDING', (0, 0), (-1, -1), 3),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
            ])),
        Spacer(0, 2 * mm),
    ]
    if paper.instructions:
        story += [_instructions_box(paper.instructions, pal), Spacer(0, 2 * mm)]

    for section, rows in _numbered_groups(paper):
        if section:
            story.append(_section_header(section.title, pal))
            if section.instructions:
                story.append(Paragraph(f'<i>{section.instructions}</i>',
                                       _s('seci', fontName='Helvetica-Oblique', fontSize=8.5,
                                          textColor=pal['slate'], leading=11)))
        for num, item in rows:
            mstyle = _s('mk', fontName='Helvetica-Bold', fontSize=7.5,
                        textColor=colors.HexColor('#64748b'), alignment=TA_RIGHT)
            body = _question_block(num, item, pal)
            story.append(KeepTogether([
                Table([[body,
                        Paragraph(f'({item.marks:g} mark{"s" if item.marks != 1 else ""})', mstyle)]],
                      colWidths=[160 * mm, 14 * mm],
                      style=TableStyle([
                          ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                          ('LEFTPADDING', (0, 0), (-1, -1), 0),
                          ('RIGHTPADDING', (0, 0), (-1, -1), 0),
                          ('TOPPADDING', (0, 0), (-1, -1), 4),
                          ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
                      ])),
            ]))

    doc = _doc(buf, ctx)
    doc.build(story, canvasmaker=_make_canvas(ctx))
    return buf.getvalue()


# ----------------------------------------------------------------------
# Marking scheme PDF
# ----------------------------------------------------------------------
def build_scheme_pdf(paper, school, verify_url, teacher_name, watermark_id,
                     grayscale=False):
    pal = _pal(grayscale)
    buf = io.BytesIO()
    today = date.today().strftime('%d %b %Y')
    ctx = {
        'pal': pal, 'code': paper.scheme_code, 'qr': qr_reader(verify_url),
        'school': school,
        'doc_title': f'{paper.title} Marking Scheme — {paper.scheme_code}',
        'watermark': f'Licensed to {teacher_name} — {school.name} | {watermark_id} | {today}',
    }
    qstyle = _s('sq', fontName='Helvetica', fontSize=9, leading=12, textColor=pal['slate'])
    astyle = _s('sa', fontName='Helvetica', fontSize=8.5, leading=11.5, textColor=pal['slate'])
    mstyle = _s('sm', fontName='Helvetica-Bold', fontSize=9, alignment=TA_CENTER, textColor=pal['slate'])

    table_rows = [[Paragraph('<font color="white"><b>Q</b></font>', _s('th1', fontSize=8, alignment=TA_CENTER)),
                   Paragraph('<font color="white"><b>Expected answer / working</b></font>', _s('th2', fontSize=8)),
                   Paragraph('<font color="white"><b>Marks</b></font>', _s('th3', fontSize=8, alignment=TA_CENTER))]]
    spans = []
    for section, rows in _numbered_groups(paper):
        if section:
            spans.append(len(table_rows))
            table_rows.append([Paragraph(f'<b>{section.title}</b>', _s('srow', fontName='Helvetica-Bold',
                                                                      fontSize=8.5, textColor=pal['navy'])), '', ''])
        for num, item in rows:
            q = item.question
            expected = []
            if q.is_objective and q.correct_answer_text:
                expected.append(Paragraph(html_to_rl(q.correct_answer_text)[0], astyle))
            if q.expected_answer:
                expected.append(Paragraph(html_to_rl(q.expected_answer)[0],
                                          _s('sax', fontName='Helvetica', fontSize=8, leading=11,
                                             textColor=colors.HexColor('#475569'))))
            if not expected:
                expected = [Paragraph('—', astyle)]
            table_rows.append([Paragraph(f'<b>{num}</b>', qstyle), expected,
                               Paragraph(f'{item.marks:g}', mstyle)])

    table_rows.append(['', Paragraph('<b>Total</b>', _s('tot', fontName='Helvetica-Bold',
                                                       fontSize=9, alignment=TA_RIGHT, textColor=pal['slate'])),
                       Paragraph(f'<b>{paper.total_marks:g}</b>', mstyle)])

    ts = [
        ('BACKGROUND', (0, 0), (-1, 0), pal['navy']),
        ('GRID', (0, 0), (-1, -1), 0.5, pal['light']),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('TOPPADDING', (0, 0), (-1, -1), 4), ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ('LEFTPADDING', (0, 0), (-1, -1), 6), ('RIGHTPADDING', (0, 0), (-1, -1), 6),
        ('BACKGROUND', (0, -1), (-1, -1), pal['sky']),
    ]
    for r in spans:
        ts += [('SPAN', (0, r), (-1, r)), ('BACKGROUND', (0, r), (-1, r), pal['sky'])]

    story = [
        _header_flowables(pal),
        Spacer(0, 4 * mm),
        _band('MARKING SCHEME', pal, scheme=True),
        Paragraph('<font color="#be123c"><b>CONFIDENTIAL — TEACHERS ONLY</b></font>' if pal['rose'] is ROSE
                  else f'<font color="#4d4d4d"><b>CONFIDENTIAL — TEACHERS ONLY</b></font>',
                  _s('conf', fontSize=7.5, alignment=TA_CENTER, leading=11)),
        Spacer(0, 1 * mm),
        Paragraph(f'<b>{paper.subject.name} | {paper.grade.name} | {paper.get_term_display()} {paper.academic_year}</b>'
                  + (f' · Version {paper.version}' if paper.version != 'A' else ''),
                  _s('sub', fontName='Helvetica-Bold', fontSize=9.5,
                     textColor=pal['navy'], alignment=TA_CENTER, leading=13)),
        Spacer(0, 4 * mm),
        Table(table_rows, colWidths=[12 * mm, 144 * mm, 18 * mm], hAlign='CENTER',
              repeatRows=1, style=TableStyle(ts)),
        Spacer(0, 4 * mm),
        _instructions_box(
            'M = method mark    A = accuracy mark    B = independent mark.\n'
            'Accept any correct alternative method.\n'
            'Award follow-through marks where an earlier error is carried.',
            pal, title='Marking notes'),
        Spacer(0, 3 * mm),
        Paragraph(f'<i>Licensed to {school.name} · {teacher_name} · {watermark_id} · {today} — '
                  'downloaded schemes are traceable to this account.</i>',
                  _s('lic', fontName='Helvetica-Oblique', fontSize=7,
                     textColor=colors.HexColor('#94a3b8'), alignment=TA_CENTER)),
    ]

    doc = _doc(buf, ctx)
    doc.build(story, canvasmaker=_make_canvas(ctx))
    return buf.getvalue()


# ----------------------------------------------------------------------
# Word (.docx) variants — same structure; watermark carried as licence lines
# ----------------------------------------------------------------------
def _docx_common(paper, verify_url, scheme=False, teacher_name='', school_name='',
                 watermark_id=''):
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Mm, Pt, RGBColor

    doc = Document()
    for sec in doc.sections:
        sec.top_margin = Mm(16)
        sec.bottom_margin = Mm(18)
        sec.left_margin = Mm(18)
        sec.right_margin = Mm(18)

    def shade(cell, hexfill):
        tcPr = cell._tc.get_or_add_tcPr()
        shd = OxmlElement('w:shd')
        shd.set(qn('w:val'), 'clear')
        shd.set(qn('w:fill'), hexfill)
        tcPr.append(shd)

    def center(p):
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        return p

    # ---- locked header ----
    ht = doc.add_table(rows=1, cols=2)
    ht.columns[0].width = Mm(24)
    cell = ht.rows[0].cells[0]
    cell.paragraphs[0].add_run().add_picture(str(LOGO_PATH), width=Mm(19))
    name_p = ht.rows[0].cells[1].paragraphs[0]
    for txt, col in (('Mwalimu ', '0066CB'), ('Ease ', '5CB335'), ('Assessment', '0B2E63')):
        r = name_p.add_run(txt)
        r.bold = True
        r.font.size = Pt(20)
        r.font.color.rgb = RGBColor.from_string(col)
    motto_p = ht.rows[0].cells[1].add_paragraph()
    mr = motto_p.add_run('Build for Kenyan Excellence')
    mr.italic = mr.bold = True
    mr.font.size = Pt(10)
    mr.font.color.rgb = RGBColor.from_string('0B2E63')
    mr.font.underline = True
    doc.add_paragraph()

    # ---- title band ----
    band = doc.add_table(rows=1, cols=1)
    c = band.rows[0].cells[0]
    shade(c, '0B2E63' if scheme else '0066CB')
    bp = center(c.paragraphs[0])
    title = ('MARKING SCHEME' if scheme
             else f'{paper.get_type_display().upper()} ASSESSMENT — {paper.academic_year}')
    if not scheme and paper.version != 'A':
        title += f' · VERSION {paper.version}'
    br = bp.add_run(title)
    br.bold = True
    br.font.size = Pt(12)
    br.font.color.rgb = RGBColor.from_string('FFFFFF')
    if scheme:
        conf = center(doc.add_paragraph())
        cr = conf.add_run('CONFIDENTIAL — TEACHERS ONLY')
        cr.bold = True
        cr.font.size = Pt(8)
        cr.font.color.rgb = RGBColor.from_string('BE123C')
    sub = center(doc.add_paragraph())
    sr = sub.add_run(f'{paper.subject.name.upper()} | {paper.grade.name.upper()}'
                     + (f' | {paper.get_term_display().upper()} {paper.academic_year}' if scheme else ''))
    sr.bold = True
    sr.font.size = Pt(9.5)
    sr.font.color.rgb = RGBColor.from_string('0B2E63')

    # ---- footer with code + QR ----
    footer = doc.sections[0].footer
    fp = footer.paragraphs[0]
    fr = fp.add_run(f'Mwalimu Ease Assessment | Build for Kenyan Excellence    '
                    f'Paper code: {paper.scheme_code if scheme else paper.paper_code}    ')
    fr.font.size = Pt(7)
    qr_io = io.BytesIO()
    qrcode.make(verify_url, box_size=8, border=1).save(qr_io, format='PNG')
    qr_io.seek(0)
    fp.add_run().add_picture(qr_io, width=Mm(12))
    return doc, shade, center


def build_paper_docx(paper, school, verify_url, grayscale=False):
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Mm, Pt, RGBColor

    doc, shade, center = _docx_common(paper, verify_url)

    p = doc.add_paragraph()
    p.add_run('Name: ' + '_' * 60 + '   Adm No: ' + '_' * 20).font.size = Pt(9)
    p = doc.add_paragraph()
    r = p.add_run('Class: ' + '_' * 24 + '   Date: ' + '_' * 24 +
                  f'   Time: {paper.duration_minutes} min   Marks: {paper.total_marks:g}')
    r.font.size = Pt(9)

    if paper.instructions:
        it = doc.add_table(rows=1, cols=1)
        c = it.rows[0].cells[0]
        shade(c, 'F8FAFC')
        c.paragraphs[0].add_run('Instructions to learners').bold = True
        for line in paper.instructions.splitlines():
            if line.strip():
                lp = c.add_paragraph(line.strip())
                lp.runs[0].font.size = Pt(9)

    for section, rows in _numbered_groups(paper):
        if section:
            hp = doc.add_paragraph()
            hr = hp.add_run(section.title.upper())
            hr.bold = True
            hr.font.color.rgb = RGBColor.from_string('0B2E63')
            if section.instructions:
                ip = doc.add_paragraph(section.instructions)
                ip.runs[0].italic = True
                ip.runs[0].font.size = Pt(8.5)
        for num, item in rows:
            q = item.question
            qp = doc.add_paragraph()
            qp.add_run(f'{num}. ').bold = True
            html_to_docx(qp, q.text)
            qp.add_run('  ')
            mr = qp.add_run(f'({item.marks:g} mark{"s" if item.marks != 1 else ""})')
            mr.bold = True
            mr.font.size = Pt(8)
            if q.qtype == Question.Type.MCQ:
                for i, opt in enumerate(q.options):
                    op = doc.add_paragraph()
                    op.add_run(f'{_letter(i)})  ')
                    html_to_docx(op, opt)
                    op.paragraph_format.left_indent = Mm(8)
            elif q.qtype == Question.Type.TRUE_FALSE:
                op = doc.add_paragraph('True  ☐      False  ☐')
                op.paragraph_format.left_indent = Mm(8)
            elif q.qtype == Question.Type.MATCHING:
                for i, pr in enumerate(q.pairs):
                    mp = doc.add_paragraph()
                    mp.add_run(f'{i + 1}. ')
                    html_to_docx(mp, pr["left"])
                    mp.add_run(f'    →    {_letter(i)}. __________')
                    mp.paragraph_format.left_indent = Mm(8)
            else:
                n = 1 if q.qtype == Question.Type.SHORT_ANSWER else min(int(item.marks), 6) + 1
                for _ in range(n):
                    doc.add_paragraph('_' * 100)

    return _docx_bytes(doc)


def build_scheme_docx(paper, school, verify_url, teacher_name, watermark_id,
                      grayscale=False):
    from docx.shared import Pt, RGBColor
    from datetime import date as _d

    doc, shade, center = _docx_common(
        paper, verify_url, scheme=True, teacher_name=teacher_name,
        school_name=school.name, watermark_id=watermark_id,
    )

    t = doc.add_table(rows=1, cols=3)
    t.style = 'Table Grid'
    hdr = t.rows[0].cells
    for i, h in enumerate(['Q', 'Expected answer / working', 'Marks']):
        shade(hdr[i], '0B2E63')
        r = hdr[i].paragraphs[0].add_run(h)
        r.bold = True
        r.font.size = Pt(8.5)
        r.font.color.rgb = RGBColor.from_string('FFFFFF')

    for section, rows in _numbered_groups(paper):
        if section:
            cells = t.add_row().cells
            shade(cells[0], 'EAF2FD')
            cells[0].merge(cells[1]).merge(cells[2])
            r = cells[0].paragraphs[0].add_run(section.title)
            r.bold = True
            r.font.size = Pt(8.5)
        for num, item in rows:
            q = item.question
            cells = t.add_row().cells
            cells[0].paragraphs[0].add_run(str(num)).bold = True
            ans = []
            if q.is_objective and q.correct_answer_text:
                ans.append(html_to_text(q.correct_answer_text))
            if q.expected_answer:
                ans.append(html_to_text(q.expected_answer))
            cells[1].paragraphs[0].add_run('\n'.join(ans) or '—').font.size = Pt(8.5)
            cells[2].paragraphs[0].add_run(f'{item.marks:g}').font.size = Pt(8.5)

    tot = t.add_row().cells
    shade(tot[0], 'EAF2FD'); shade(tot[1], 'EAF2FD'); shade(tot[2], 'EAF2FD')
    tot[1].paragraphs[0].add_run('Total').bold = True
    tr = tot[2].paragraphs[0].add_run(f'{paper.total_marks:g}')
    tr.bold = True

    doc.add_paragraph()
    it = doc.add_table(rows=1, cols=1)
    c = it.rows[0].cells[0]
    shade(c, 'F8FAFC')
    c.paragraphs[0].add_run('Marking notes').bold = True
    for line in ['M = method mark    A = accuracy mark    B = independent mark.',
                 'Accept any correct alternative method.',
                 'Award follow-through marks where an earlier error is carried.']:
        lp = c.add_paragraph(line)
        lp.runs[0].font.size = Pt(8.5)

    lp = doc.add_paragraph()
    lr = lp.add_run(f'Licensed to {school.name} · {teacher_name} · {watermark_id} · '
                    f'{_d.today():%d %b %Y} — downloaded schemes are traceable to this account.')
    lr.italic = True
    lr.font.size = Pt(7)
    lr.font.color.rgb = RGBColor.from_string('94A3B8')
    return _docx_bytes(doc)


def _docx_bytes(doc):
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
