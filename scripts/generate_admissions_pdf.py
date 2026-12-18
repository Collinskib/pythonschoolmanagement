from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak, KeepTogether
)
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

pdfmetrics.registerFont(TTFont('DejaVuSans', '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'))

from pathlib import Path

out = str(Path(__file__).resolve().parents[1] / 'static/resources/school-admissions-learner-records-checklist.pdf')

doc = SimpleDocTemplate(
    out, pagesize=A4,
    rightMargin=15*mm, leftMargin=15*mm,
    topMargin=14*mm, bottomMargin=14*mm,
    title='School Admissions and Learner Records Checklist',
    author='Mwalimu Ease',
)

ink = colors.HexColor('#1c1813')
soft = colors.HexColor('#5a5347')
rule = colors.HexColor('#ddd5c4')
teal = colors.HexColor('#103741')

styles = getSampleStyleSheet()
styles.add(ParagraphStyle(
    name='CoverTitle', fontName='Times-Bold', fontSize=23, leading=26,
    textColor=ink, alignment=TA_CENTER, spaceAfter=5,
))
styles.add(ParagraphStyle(
    name='CoverSub', fontName='Times-Roman', fontSize=11.5, leading=15,
    textColor=soft, alignment=TA_CENTER, spaceAfter=8,
))
styles.add(ParagraphStyle(
    name='H2x', fontName='Times-Bold', fontSize=13.5, leading=16,
    textColor=ink, spaceBefore=7, spaceAfter=4,
))
styles.add(ParagraphStyle(
    name='Bodyx', fontName='Times-Roman', fontSize=9.7, leading=13.2,
    textColor=soft, spaceAfter=4,
))
styles.add(ParagraphStyle(
    name='Smallx', fontName='Helvetica', fontSize=7.2, leading=9.5,
    textColor=soft,
))
styles.add(ParagraphStyle(
    name='CheckText', fontName='Times-Roman', fontSize=9.5, leading=12.2,
    textColor=ink,
))
styles.add(ParagraphStyle(
    name='CheckLine', fontName='Times-Roman', fontSize=9.3, leading=12.1,
    leftIndent=12, firstLineIndent=-12, textColor=ink, spaceAfter=1.5,
))


def checklist_table(items):
    return [Paragraph('<font name="DejaVuSans">☐</font>&nbsp;&nbsp;' + item, styles['CheckLine']) for item in items]

story = []
story.append(Paragraph('School Admissions and Learner Records Checklist', styles['CoverTitle']))
story.append(Paragraph('A printable intake checklist for Kenyan schools', styles['CoverSub']))
story.append(Paragraph(
    'Use this checklist at the admission desk, attach it to the learner file, then transfer the final details once into the official school register. It is a working document, not a government form. Adapt it to your school policy and collect only information the school genuinely needs.',
    styles['Bodyx']
))
story.append(Spacer(1, 2*mm))

meta = Table([
    ['Learner name:', '', 'Admission No:', ''],
    ['Grade/Form:', '', 'Stream/Class:', ''],
    ['Admission date:', '', 'Reporting date:', ''],
], colWidths=[28*mm, 55*mm, 31*mm, 54*mm], rowHeights=[8*mm, 8*mm, 8*mm])
meta.setStyle(TableStyle([
    ('FONT', (0,0), (-1,-1), 'Helvetica', 7.8),
    ('TEXTCOLOR', (0,0), (-1,-1), ink),
    ('LINEBELOW', (1,0), (1,-1), 0.55, rule),
    ('LINEBELOW', (3,0), (3,-1), 0.55, rule),
    ('VALIGN', (0,0), (-1,-1), 'BOTTOM'),
    ('LEFTPADDING', (0,0), (-1,-1), 3),
]))
story.append(meta)

sections = [
    ('1. Learner identity', [
        'Full legal name as it should appear in school records',
        'Preferred or commonly used name, if different',
        'Date of birth and sex',
        'Birth certificate or other identification reference, where required by school policy',
        'Nationality and home county',
    ]),
    ('2. Guardian and contacts', [
        'Parent or guardian full name and relationship',
        'Primary phone number and alternative phone number',
        'Person authorized to use each contact for school communication',
        'Emergency contact and relationship',
        'Physical or postal address needed for school records',
    ]),
    ('3. Previous school and learning history', [
        'Previous school name, county and dates attended',
        'Last class or grade completed',
        'Transfer or clearance documents received',
        'Recent assessment or report documents received',
        'Details the receiving teacher should verify before use',
    ]),
    ('4. Placement', [
        'Admission number assigned',
        'Grade or form allocated',
        'Stream or class allocated',
        'Admission date and reporting date',
        'Name and signature of the person approving admission',
    ]),
    ('5. Health and support information', [
        'Medical or allergy information the school needs for safety',
        'Learning or accessibility support already known to the guardian',
        'Who may access this information inside the school',
        'Guardian consent where the school requires it',
    ]),
    ('6. Fees and office setup', [
        'Fee structure or payment instructions issued',
        'Initial payment recorded and receipt number entered',
        'Required uniform, meals or transport choices recorded',
        'Learner file opened and storage location noted',
        'Details transferred to the official register by a named staff member',
    ]),
]

for title, items in sections:
    story.append(KeepTogether([Paragraph(title, styles['H2x']), *checklist_table(items)]))

story.append(PageBreak())
story.append(Paragraph('Admission register quick sheet', styles['CoverTitle']))
story.append(Paragraph('Suggested minimum columns for the official register', styles['CoverSub']))

headers = ['Adm. No.', 'Learner name', 'Grade/Stream', 'Admission date', 'Guardian contact', 'File status']
rows = [headers] + [['' for _ in headers] for _ in range(17)]
table = Table(rows, colWidths=[20*mm, 48*mm, 28*mm, 27*mm, 32*mm, 25*mm], rowHeights=[8*mm] + [9.3*mm]*17)
table.setStyle(TableStyle([
    ('BACKGROUND', (0,0), (-1,0), teal),
    ('TEXTCOLOR', (0,0), (-1,0), colors.white),
    ('FONT', (0,0), (-1,0), 'Helvetica-Bold', 7),
    ('FONT', (0,1), (-1,-1), 'Helvetica', 8),
    ('GRID', (0,0), (-1,-1), 0.45, rule),
    ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
    ('LEFTPADDING', (0,0), (-1,-1), 3),
    ('RIGHTPADDING', (0,0), (-1,-1), 3),
]))
story.append(table)
story.append(Spacer(1, 5*mm))

notes = [
    ('Before filing', [
        'Missing items are marked clearly instead of guessed.',
        'Contact authority is recorded for each phone number used for school communication.',
        'The class allocation has a named approver.',
        'Health or family information is restricted to staff who need it.',
    ]),
    ('After admission week', [
        'Details have been transferred once into the official register.',
        'The learner appears in the correct class list, fee records and assessment records.',
        'Missing documents have a follow-up owner and date.',
    ]),
]
for title, items in notes:
    story.append(KeepTogether([Paragraph(title, styles['H2x']), *checklist_table(items)]))

story.append(Spacer(1, 3*mm))
story.append(Paragraph('Mwalimu Ease — free practical resources for Kenyan school administrators. mwalimuease.com/school-administrators/', styles['Smallx']))

def page_frame(canvas, doc):
    canvas.saveState()
    canvas.setStrokeColor(ink)
    canvas.setLineWidth(1.3)
    canvas.line(doc.leftMargin, A4[1]-9*mm, A4[0]-doc.rightMargin, A4[1]-9*mm)
    canvas.setLineWidth(0.45)
    canvas.line(doc.leftMargin, A4[1]-10.5*mm, A4[0]-doc.rightMargin, A4[1]-10.5*mm)
    canvas.setFont('Helvetica', 6.8)
    canvas.setFillColor(soft)
    canvas.drawString(doc.leftMargin, 7*mm, 'School Admissions and Learner Records Checklist')
    canvas.drawRightString(A4[0]-doc.rightMargin, 7*mm, f'Page {doc.page}')
    canvas.restoreState()

doc.build(story, onFirstPage=page_frame, onLaterPages=page_frame)
print(out)
