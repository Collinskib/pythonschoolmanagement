"""
Student ID card PDF generator (upgrade blueprint §2).

Prints true CR80 cards (85.6 x 54 mm) on A4 portrait sheets:
  - 2 columns x 5 rows = 10 cards/sheet (side margin 16.4 mm, gutter 6 mm,
    row gap 3.25 mm) or the safer 2 x 4 = 8 cards option (15 mm row gaps).
  - Front sheet then matching back sheet; back columns are mirrored so the
    fronts and backs line up on duplex printing (flip on long edge).
  - Card front: school ribbon + logo, photo, name, student ID, program,
    gender, valid-until, Code 128 barcode.
  - Card back: school name + motto, "school property" notice, contact,
    principal's signature, QR code to the public verify page.

Bulk printing produces one continuous PDF: pairs of front/back pages
(default) or all fronts first then all backs.
"""
import io

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas
from .pdf_brand import draw_school_logo_watermark

PAGE_W, PAGE_H = A4                       # 210 x 297 mm
CARD_W, CARD_H = 85.6 * mm, 54 * mm       # CR80
CARD_R = 3 * mm                           # corner radius

GRIDS = {
    # per_sheet -> (cols, rows, col_gap, row_gap)
    10: (2, 5, 6 * mm, 3.25 * mm),
    8: (2, 4, 6 * mm, 15 * mm),
}


def _hex(value, fallback):
    try:
        return colors.HexColor(value)
    except Exception:
        return colors.HexColor(fallback)


def _id_card_email(school):
    from .progress_pdf import _public_email
    email = _public_email(getattr(school, 'contact_email', ''))
    return f' | {email}' if email else ''


def _safe_img(filefield):
    """ImageReader for a FileField, or None."""
    try:
        if filefield and filefield.storage.exists(filefield.name):
            with filefield.open('rb') as f:
                return ImageReader(io.BytesIO(f.read()))
    except Exception:
        pass
    return None


def _program(student):
    bits = []
    if student.grade:
        g = student.grade.name
        if g.lower().startswith('grade '):
            g = g[6:]
        bits.append(g)
    if student.stream:
        bits.append(f'({student.stream.name})')
    return ' '.join(bits) or '—'


def _draw_photo_badge(c, cx, cy, r, person, primary, show_ribbon=True):
    """Square-cropped photo (or initials placeholder) in a ringed circle, with
    the admin-role diagonal ribbon band when the person holds a post."""
    img = _safe_img(person.photo)
    if img:
        c.saveState()
        cp = c.beginPath()
        cp.circle(cx, cy, r)
        c.clipPath(cp, stroke=0, fill=0)
        c.drawImage(img, cx - r, cy - r, r * 2, r * 2, mask='auto')
        c.restoreState()
    else:
        c.setFillColor(colors.HexColor('#e2e8f0'))
        c.circle(cx, cy, r, stroke=0, fill=1)
        c.setFillColor(colors.HexColor('#64748b'))
        c.setFont('Helvetica-Bold', 10)
        ini = f'{person.first_name[:1]}{person.last_name[:1]}'.upper()
        c.drawCentredString(cx, cy - 3.5, ini)
    c.setStrokeColor(primary)
    c.setLineWidth(1.4)
    c.circle(cx, cy, r, stroke=1, fill=0)

    ribbon = getattr(person, 'ribbon', None)
    if ribbon and show_ribbon:
        band_h = 4.6
        c.saveState()
        cp = c.beginPath()
        cp.circle(cx, cy, r)
        c.clipPath(cp, stroke=0, fill=0)
        c.translate(cx, cy)
        c.rotate(-45)
        c.setFillColor(_hex(ribbon['colour'], '#7c3aed'))
        c.rect(-r * 1.6, r * 0.42, r * 3.2, band_h, stroke=0, fill=1)
        c.setFillColor(colors.white)
        c.setFont('Helvetica-Bold', 4.4)
        c.drawCentredString(0, r * 0.42 + band_h / 2 - 1.6, ribbon['label'][:22])
        c.restoreState()


# ----------------------------------------------------------------------
# Card faces
# ----------------------------------------------------------------------
def draw_card_front(c, x, y, school, student, branding, valid_until,
                    primary, secondary):
    """Draw one card front at (x, y) = bottom-left corner."""
    p = _hex(primary, '#2563eb')
    s = _hex(secondary, '#14b8a6')

    c.saveState()
    # clip to the rounded card
    path = c.beginPath()
    path.roundRect(x, y, CARD_W, CARD_H, CARD_R)
    c.clipPath(path, stroke=0, fill=0)

    # white base + accent waves at the bottom
    c.setFillColor(colors.white)
    c.rect(x, y, CARD_W, CARD_H, stroke=0, fill=1)

    wave = c.beginPath()
    wave.moveTo(x, y + 14 * mm)
    wave.curveTo(x + 24 * mm, y + 6 * mm, x + 46 * mm, y + 15 * mm,
                 x + CARD_W, y + 8 * mm)
    wave.lineTo(x + CARD_W, y)
    wave.lineTo(x, y)
    wave.close()
    c.setFillColor(s)
    c.setFillAlpha(0.85)
    c.drawPath(wave, stroke=0, fill=1)
    c.setFillAlpha(1)

    wave2 = c.beginPath()
    wave2.moveTo(x, y + 8 * mm)
    wave2.curveTo(x + 26 * mm, y + 2 * mm, x + 50 * mm, y + 9 * mm,
                  x + CARD_W, y + 4 * mm)
    wave2.lineTo(x + CARD_W, y)
    wave2.lineTo(x, y)
    wave2.close()
    c.setFillColor(p)
    c.setFillAlpha(0.9)
    c.drawPath(wave2, stroke=0, fill=1)
    c.setFillAlpha(1)

    # school ribbon (top-right banner with logo)
    rib_w, rib_h = 19 * mm, 25 * mm
    rib_x, rib_y = x + CARD_W - rib_w, y + CARD_H - rib_h
    c.setFillColor(p)
    rib = c.beginPath()
    rib.moveTo(rib_x, rib_y + rib_h)
    rib.lineTo(rib_x + rib_w, rib_y + rib_h)
    rib.lineTo(rib_x + rib_w, rib_y)
    rib.lineTo(rib_x + rib_w / 2, rib_y + 4 * mm)
    rib.lineTo(rib_x, rib_y)
    rib.close()
    c.drawPath(rib, stroke=0, fill=1)
    logo = _safe_img(getattr(branding, 'logo', None))
    c.setFillColor(colors.white)
    c.circle(rib_x + rib_w / 2, rib_y + rib_h - 7.5 * mm, 5.2 * mm, stroke=0, fill=1)
    if logo:
        c.drawImage(logo, rib_x + rib_w / 2 - 4.6 * mm, rib_y + rib_h - 12.1 * mm,
                    9.2 * mm, 9.2 * mm, mask='auto')
    c.setFillColor(colors.white)
    c.setFont('Helvetica-Bold', 3.6)
    words = (school.name or '').upper().split()
    line, lines = '', []
    for w in words:
        if len(line) + len(w) + 1 <= 14:
            line = f'{line} {w}'.strip()
        else:
            lines.append(line)
            line = w
    if line:
        lines.append(line)
    ty = rib_y + rib_h - 16 * mm
    for ln in lines[:3]:
        c.drawCentredString(rib_x + rib_w / 2, ty, ln)
        ty -= 3.4

    # left column: title + photo + valid-until
    lx = x + 5 * mm
    c.setFillColor(p)
    c.setFont('Helvetica-Bold', 12.5)
    c.drawString(lx, y + CARD_H - 9 * mm, 'STUDENT ID')
    c.drawString(lx, y + CARD_H - 14 * mm, 'CARD')

    _draw_photo_badge(c, lx + 12 * mm, y + CARD_H - 29 * mm, 10 * mm,
                      student, p)

    c.setFillColor(colors.white)
    c.setFont('Helvetica-Bold', 4.4)
    c.drawString(lx, y + 8.5 * mm, 'VALID UNTIL:')
    c.setFont('Helvetica-Bold', 6.4)
    c.drawString(lx, y + 5 * mm, valid_until.upper())

    # right column: fields — label / value / underline with clear air
    fx = x + 36 * mm
    fy = y + CARD_H - 13.5 * mm
    fields = [
        ('NAME:', f'{student.first_name} {student.last_name}'.upper()),
        ('ADMISSION NO:', student.admission_number or '—'),
        ('GRADE:', _program(student).upper()),
        ('GENDER:', (student.get_gender_display() or '—').upper()),
    ]
    for label, value in fields:
        # underline stops before the ribbon while the field sits beside it
        right_bound = (rib_x - 2 * mm) if fy > rib_y else (x + CARD_W - 4 * mm)
        max_w = right_bound - fx
        c.setFillColor(p)
        c.setFont('Helvetica-Bold', 4.2)
        c.drawString(fx, fy, label)
        val = str(value)
        fs = 7.4
        while c.stringWidth(val, 'Helvetica-Bold', fs) > max_w and fs > 4.6:
            fs -= 0.3
        c.setFillColor(colors.HexColor('#0f172a'))
        c.setFont('Helvetica-Bold', fs)
        c.drawString(fx, fy - 10, val)
        c.setStrokeColor(colors.HexColor('#b6b9bd'))
        c.setDash(0.8, 1.6)
        c.setLineWidth(0.6)
        c.line(fx, fy - 13.4, right_bound, fy - 13.4)
        c.setDash()
        fy -= 6.4 * mm

    # Code 128 barcode of the student ID on a white pill, above the waves
    try:
        from reportlab.graphics.barcode.code128 import Code128
        bc = Code128(str(student.admission_number or ''), barHeight=4.6 * mm,
                     barWidth=0.75, humanReadable=False)
        bw = bc.width
        # Pill sits on the wave strip, bottom-center-right (clear of fields).
        bx = min(x + 38 * mm, x + CARD_W - bw - 4 * mm)
        by = y + 5 * mm
        c.setFillColor(colors.white)
        c.setFillAlpha(0.92)
        # pill covers the barcode AND its caption so nothing sits on the wave
        c.roundRect(bx - 1.5 * mm, by - 4.4 * mm, bw + 3 * mm, 10 * mm,
                    1 * mm, stroke=0, fill=1)
        c.setFillAlpha(1)
        c.setFillColor(colors.black)
        bc.drawOn(c, bx, by)
        c.setFillColor(colors.HexColor('#475569'))
        c.setFont('Helvetica', 4.4)
        c.drawCentredString(bx + bw / 2, by - 2.4 * mm,
                            str(student.admission_number or ''))
    except Exception:
        pass

    c.restoreState()

    # thin card outline (cut guide)
    c.setStrokeColor(colors.HexColor('#cbd5e1'))
    c.setLineWidth(0.4)
    c.roundRect(x, y, CARD_W, CARD_H, CARD_R, stroke=1, fill=0)


def draw_card_back(c, x, y, school, student, branding, verify_url,
                   primary, secondary):
    """Draw one card back at (x, y) = bottom-left corner."""
    p = _hex(primary, '#2563eb')
    s = _hex(secondary, '#14b8a6')

    c.saveState()
    path = c.beginPath()
    path.roundRect(x, y, CARD_W, CARD_H, CARD_R)
    c.clipPath(path, stroke=0, fill=0)
    c.setFillColor(colors.white)
    c.rect(x, y, CARD_W, CARD_H, stroke=0, fill=1)

    # header band: logo + school name + motto
    pad = 5 * mm
    logo = _safe_img(getattr(branding, 'logo', None))
    if logo:
        c.drawImage(logo, x + pad, y + CARD_H - pad - 9 * mm, 9 * mm, 9 * mm,
                    mask='auto')
    tx = x + pad + (11 * mm if logo else 0)
    c.setFillColor(colors.HexColor('#0f172a'))
    c.setFont('Helvetica-Bold', 6.8)
    name = (school.name or '').upper()
    fs = 6.8
    while c.stringWidth(name, 'Helvetica-Bold', fs) > (CARD_W - 28 * mm) and fs > 4.4:
        fs -= 0.3
    c.setFont('Helvetica-Bold', fs)
    c.drawString(tx, y + CARD_H - pad - 4 * mm, name)
    if school.motto:
        c.setFillColor(colors.HexColor('#94a3b8'))
        c.setFont('Helvetica-Oblique', 5.4)
        c.drawString(tx, y + CARD_H - pad - 8 * mm, school.motto[:60])
    c.setStrokeColor(s)
    c.setLineWidth(1)
    c.line(x + pad, y + CARD_H - pad - 10.5 * mm, x + CARD_W - pad,
           y + CARD_H - pad - 10.5 * mm)

    # property notice
    c.setFillColor(p)
    c.setFont('Helvetica-Bold', 5.6)
    c.drawString(x + pad, y + CARD_H - 19 * mm, 'THIS CARD IS SCHOOL PROPERTY')
    c.setFillColor(colors.HexColor('#475569'))
    c.setFont('Helvetica', 4.8)
    note_lines = [
        'If found, please return to the school office.',
        f'Tel: {school.phone or "—"} | {school.address.splitlines()[0] if school.address else ""}{_id_card_email(school)}'.rstrip(' |'),
        'Report loss to the administration immediately.',
    ]
    ny = y + CARD_H - 23 * mm
    for ln in note_lines:
        c.drawString(x + pad, ny, ln)
        ny -= 3.1 * mm

    # principal signature line
    sig = _safe_img(getattr(branding, 'head_signature', None))
    sig_x, sig_y = x + pad, y + 9 * mm
    if sig:
        c.drawImage(sig, sig_x, sig_y + 1 * mm, 18 * mm, 7 * mm, mask='auto')
    c.setStrokeColor(colors.HexColor('#cbd5e1'))
    c.setLineWidth(0.7)
    c.line(sig_x, sig_y, sig_x + 24 * mm, sig_y)
    c.setFillColor(colors.HexColor('#94a3b8'))
    c.setFont('Helvetica-Bold', 4.2)
    c.drawString(sig_x, sig_y - 2.6 * mm, 'PRINCIPAL\'S SIGNATURE')
    c.setFillColor(colors.HexColor('#64748b'))
    c.setFont('Helvetica-Bold', 5.4)
    c.drawString(sig_x, y + 4 * mm, (school.name or '').upper())

    # QR to public verify page (bottom-right)
    if verify_url:
        try:
            from reportlab.graphics.barcode.qr import QrCodeWidget
            from reportlab.graphics.shapes import Drawing
            from reportlab.graphics import renderPDF
            qr = QrCodeWidget(verify_url, barLevel='M')
            bounds = qr.getBounds()
            qw = bounds[2] - bounds[0]
            qs = 15 * mm
            d = Drawing(qs, qs, transform=[qs / qw, 0, 0, qs / qw, 0, 0])
            d.add(qr)
            c.setFillColor(colors.white)
            c.roundRect(x + CARD_W - pad - qs - 1.5 * mm, y + 5.5 * mm,
                        qs + 3 * mm, qs + 3 * mm, 1 * mm, stroke=0, fill=1)
            renderPDF.draw(d, c, x + CARD_W - pad - qs, y + 7 * mm)
            c.setFillColor(colors.HexColor('#94a3b8'))
            c.setFont('Helvetica-Bold', 3.8)
            c.drawCentredString(x + CARD_W - pad - qs / 2, y + 4.6 * mm,
                                'SCAN TO VERIFY')
        except Exception:
            pass

    c.restoreState()

    c.setStrokeColor(colors.HexColor('#cbd5e1'))
    c.setLineWidth(0.4)
    c.roundRect(x, y, CARD_W, CARD_H, CARD_R, stroke=1, fill=0)


# ----------------------------------------------------------------------
# Sheet layout
# ----------------------------------------------------------------------
def _grid_origins(per_sheet):
    """Bottom-left origin per slot, in row-major (top row first) order."""
    cols, rows, col_gap, row_gap = GRIDS[per_sheet]
    grid_w = cols * CARD_W + (cols - 1) * col_gap
    grid_h = rows * CARD_H + (rows - 1) * row_gap
    left = (PAGE_W - grid_w) / 2
    top = (PAGE_H - grid_h) / 2 + grid_h
    origins = []
    for r in range(rows):
        for col in range(cols):
            ox = left + col * (CARD_W + col_gap)
            oy = top - CARD_H - r * (CARD_H + row_gap)
            origins.append((ox, oy))
    return origins


def _crop_marks(c, per_sheet):
    """Light crop marks in the gutters."""
    c.saveState()
    c.setStrokeColor(colors.HexColor('#94a3b8'))
    c.setLineWidth(0.3)
    L = 2.5 * mm
    for (ox, oy) in _grid_origins(per_sheet):
        for cx, cy in [(ox, oy), (ox + CARD_W, oy),
                       (ox, oy + CARD_H), (ox + CARD_W, oy + CARD_H)]:
            c.line(cx - L, cy, cx + L, cy)
            c.line(cx, cy - L, cx, cy + L)
    c.restoreState()


def build_id_cards_pdf(school, students, branding, *, valid_until,
                       verify_url_for, per_sheet=10, order='pairs',
                       primary='#2563eb', secondary='#14b8a6'):
    """Return PDF bytes. `verify_url_for(student)` builds the back-QR target.

    order='pairs'    -> Front 1, Back 1, Front 2, Back 2, ... (duplex-ready)
    order='separate' -> all fronts, then all backs.
    """
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle(f'{school.name} Student ID Cards')

    if len(students) == 1:
        # Single card download: one page, front on the left, back on the right.
        student = students[0]
        gap = 10 * mm
        x0 = (A4[0] - (CARD_W * 2 + gap)) / 2
        y0 = (A4[1] - CARD_H) / 2
        draw_card_front(c, x0, y0, school, student, branding,
                        valid_until, primary, secondary)
        draw_card_back(c, x0 + CARD_W + gap, y0, school, student, branding,
                       verify_url_for(student), primary, secondary)
        draw_school_logo_watermark(c, branding=branding)
        c.showPage()
        c.save()
        return buf.getvalue()

    origins = _grid_origins(per_sheet)
    members_ps = per_sheet if order == 'separate' else per_sheet // 2
    chunks = [students[i:i + members_ps] for i in range(0, len(students), members_ps)]

    def front_page(chunk):
        for slot, student in zip(origins, chunk):
            draw_card_front(c, slot[0], slot[1], school, student, branding,
                            valid_until, primary, secondary)
        _crop_marks(c, per_sheet)
        draw_school_logo_watermark(c, branding=branding)
        c.showPage()

    def back_page(chunk):
        # Mirror each row's columns so fronts/backs align on duplex
        # (flip on long edge): slot col 0 gets the student from col 1.
        cols = GRIDS[per_sheet][0]
        mirrored = []
        for r in range(0, len(chunk), cols):
            row = chunk[r:r + cols]
            mirrored.extend(reversed(row))
        for slot, student in zip(origins, mirrored):
            draw_card_back(c, slot[0], slot[1], school, student, branding,
                           verify_url_for(student), primary, secondary)
        _crop_marks(c, per_sheet)
        draw_school_logo_watermark(c, branding=branding)
        c.showPage()

    if order == 'separate':
        for chunk in chunks:
            front_page(chunk)
        for chunk in chunks:
            back_page(chunk)
    else:
        # side-by-side: each member's front (left) + back (right) in a row pair
        for chunk in chunks:
            for i, student in enumerate(chunk):
                draw_card_front(c, origins[2 * i][0], origins[2 * i][1],
                                school, student, branding, valid_until,
                                primary, secondary)
                draw_card_back(c, origins[2 * i + 1][0], origins[2 * i + 1][1],
                               school, student, branding,
                               verify_url_for(student), primary, secondary)
            _crop_marks(c, per_sheet)
            draw_school_logo_watermark(c, branding=branding)
            c.showPage()

    c.save()
    return buf.getvalue()


# ----------------------------------------------------------------------
# Staff ID cards (upgrade blueprint §5 — role ribbon on printed cards)
# ----------------------------------------------------------------------
def draw_staff_card_front(c, x, y, school, teacher, branding, valid_until,
                          primary, secondary):
    """One staff card front: photo + role ribbon band, name, post, duties."""
    p = _hex(primary, '#2563eb')
    s = _hex(secondary, '#14b8a6')

    c.saveState()
    path = c.beginPath()
    path.roundRect(x, y, CARD_W, CARD_H, CARD_R)
    c.clipPath(path, stroke=0, fill=0)
    c.setFillColor(colors.white)
    c.rect(x, y, CARD_W, CARD_H, stroke=0, fill=1)

    wave = c.beginPath()
    wave.moveTo(x, y + 13 * mm)
    wave.curveTo(x + 24 * mm, y + 6 * mm, x + 46 * mm, y + 14 * mm,
                 x + CARD_W, y + 8 * mm)
    wave.lineTo(x + CARD_W, y)
    wave.lineTo(x, y)
    wave.close()
    c.setFillColor(s)
    c.setFillAlpha(0.85)
    c.drawPath(wave, stroke=0, fill=1)
    c.setFillAlpha(1)

    wave2 = c.beginPath()
    wave2.moveTo(x, y + 7 * mm)
    wave2.curveTo(x + 26 * mm, y + 2 * mm, x + 50 * mm, y + 9 * mm,
                  x + CARD_W, y + 4 * mm)
    wave2.lineTo(x + CARD_W, y)
    wave2.lineTo(x, y)
    wave2.close()
    c.setFillColor(p)
    c.setFillAlpha(0.9)
    c.drawPath(wave2, stroke=0, fill=1)
    c.setFillAlpha(1)

    # school ribbon banner (top-right, same as student front)
    rib_w, rib_h = 19 * mm, 25 * mm
    rib_x, rib_y = x + CARD_W - rib_w, y + CARD_H - rib_h
    c.setFillColor(p)
    rib = c.beginPath()
    rib.moveTo(rib_x, rib_y + rib_h)
    rib.lineTo(rib_x + rib_w, rib_y + rib_h)
    rib.lineTo(rib_x + rib_w, rib_y)
    rib.lineTo(rib_x + rib_w / 2, rib_y + 4 * mm)
    rib.lineTo(rib_x, rib_y)
    rib.close()
    c.drawPath(rib, stroke=0, fill=1)
    logo = _safe_img(getattr(branding, 'logo', None))
    c.setFillColor(colors.white)
    c.circle(rib_x + rib_w / 2, rib_y + rib_h - 7.5 * mm, 5.2 * mm, stroke=0, fill=1)
    if logo:
        c.drawImage(logo, rib_x + rib_w / 2 - 4.6 * mm, rib_y + rib_h - 12.1 * mm,
                    9.2 * mm, 9.2 * mm, mask='auto')
    c.setFillColor(colors.white)
    c.setFont('Helvetica-Bold', 3.6)
    words = (school.name or '').upper().split()
    line, lines = '', []
    for w in words:
        if len(line) + len(w) + 1 <= 14:
            line = f'{line} {w}'.strip()
        else:
            lines.append(line)
            line = w
    if line:
        lines.append(line)
    ty = rib_y + rib_h - 16 * mm
    for ln in lines[:3]:
        c.drawCentredString(rib_x + rib_w / 2, ty, ln)
        ty -= 3.4

    lx = x + 5 * mm
    c.setFillColor(p)
    c.setFont('Helvetica-Bold', 12.5)
    c.drawString(lx, y + CARD_H - 9 * mm, 'STAFF ID')
    c.drawString(lx, y + CARD_H - 14 * mm, 'CARD')

    _draw_photo_badge(c, lx + 12 * mm, y + CARD_H - 29 * mm, 10 * mm,
                      teacher, p, show_ribbon=False)

    c.setFillColor(colors.white)
    c.setFont('Helvetica-Bold', 4.4)
    c.drawString(lx, y + 8.5 * mm, 'VALID UNTIL:')
    c.setFont('Helvetica-Bold', 6.4)
    c.drawString(lx, y + 5 * mm, valid_until.upper())

    # right column: name / role / duties / phone — same field rhythm as students
    fx = x + 36 * mm
    fy = y + CARD_H - 13.5 * mm
    duties = getattr(teacher, 'extra_duty_titles', None) or []
    fields = [
        ('NAME:', f'{teacher.first_name} {teacher.last_name}'.upper()),
        ('ROLE:', (teacher.role_title or 'Staff').upper()),
        ('ALSO:', ' + '.join(duties).upper() if duties else '—'),
        ('PHONE:', teacher.phone or '—'),
    ]
    for label, value in fields:
        right_bound = (rib_x - 2 * mm) if fy > rib_y else (x + CARD_W - 4 * mm)
        max_w = right_bound - fx
        c.setFillColor(p)
        c.setFont('Helvetica-Bold', 4.2)
        c.drawString(fx, fy, label)
        val = str(value)
        fs = 7.4
        while c.stringWidth(val, 'Helvetica-Bold', fs) > max_w and fs > 4.6:
            fs -= 0.3
        c.setFillColor(colors.HexColor('#0f172a'))
        c.setFont('Helvetica-Bold', fs)
        c.drawString(fx, fy - 10, val)
        c.setStrokeColor(colors.HexColor('#b6b9bd'))
        c.setDash(0.8, 1.6)
        c.setLineWidth(0.6)
        c.line(fx, fy - 13.4, right_bound, fy - 13.4)
        c.setDash()
        fy -= 6.4 * mm

    # role ribbon chip on the wave strip (echoes the badge band)
    ribbon = getattr(teacher, 'ribbon', None)
    if ribbon:
        chip_w = 26 * mm
        c.setFillColor(_hex(ribbon['colour'], '#7c3aed'))
        c.roundRect(fx, y + 4.5 * mm, chip_w, 5 * mm, 2.5 * mm, stroke=0, fill=1)
        c.setFillColor(colors.white)
        c.setFont('Helvetica-Bold', 5)
        c.drawCentredString(fx + chip_w / 2, y + 4.5 * mm + 1.6 * mm,
                            ribbon['label'][:20])

    c.restoreState()

    c.setStrokeColor(colors.HexColor('#cbd5e1'))
    c.setLineWidth(0.4)
    c.roundRect(x, y, CARD_W, CARD_H, CARD_R, stroke=1, fill=0)


def draw_staff_card_back(c, x, y, school, teacher, branding, primary, secondary):
    """Staff card back: school header, property notice, signature line."""
    p = _hex(primary, '#2563eb')
    s = _hex(secondary, '#14b8a6')

    c.saveState()
    path = c.beginPath()
    path.roundRect(x, y, CARD_W, CARD_H, CARD_R)
    c.clipPath(path, stroke=0, fill=0)
    c.setFillColor(colors.white)
    c.rect(x, y, CARD_W, CARD_H, stroke=0, fill=1)

    pad = 5 * mm
    logo = _safe_img(getattr(branding, 'logo', None))
    if logo:
        c.drawImage(logo, x + pad, y + CARD_H - pad - 9 * mm, 9 * mm, 9 * mm,
                    mask='auto')
    tx = x + pad + (11 * mm if logo else 0)
    c.setFillColor(colors.HexColor('#0f172a'))
    name = (school.name or '').upper()
    fs = 6.8
    while c.stringWidth(name, 'Helvetica-Bold', fs) > (CARD_W - 28 * mm) and fs > 4.4:
        fs -= 0.3
    c.setFont('Helvetica-Bold', fs)
    c.drawString(tx, y + CARD_H - pad - 4 * mm, name)
    if school.motto:
        c.setFillColor(colors.HexColor('#94a3b8'))
        c.setFont('Helvetica-Oblique', 5.4)
        c.drawString(tx, y + CARD_H - pad - 8 * mm, school.motto[:60])
    c.setStrokeColor(s)
    c.setLineWidth(1)
    c.line(x + pad, y + CARD_H - pad - 10.5 * mm, x + CARD_W - pad,
           y + CARD_H - pad - 10.5 * mm)

    c.setFillColor(p)
    c.setFont('Helvetica-Bold', 5.6)
    c.drawString(x + pad, y + CARD_H - 19 * mm, 'THIS CARD IS SCHOOL PROPERTY')
    c.setFillColor(colors.HexColor('#475569'))
    c.setFont('Helvetica', 4.8)
    note_lines = [
        f'{teacher.first_name} {teacher.last_name} is a bonafide staff member.',
        'If found, please return to the school office.',
        f'Tel: {school.phone or "—"} | {school.address.splitlines()[0] if school.address else ""}{_id_card_email(school)}'.rstrip(' |'),
    ]
    ny = y + CARD_H - 23 * mm
    for ln in note_lines:
        c.drawString(x + pad, ny, ln)
        ny -= 3.1 * mm

    sig = _safe_img(getattr(branding, 'head_signature', None))
    sig_x, sig_y = x + pad, y + 9 * mm
    if sig:
        c.drawImage(sig, sig_x, sig_y + 1 * mm, 18 * mm, 7 * mm, mask='auto')
    c.setStrokeColor(colors.HexColor('#cbd5e1'))
    c.setLineWidth(0.7)
    c.line(sig_x, sig_y, sig_x + 24 * mm, sig_y)
    c.setFillColor(colors.HexColor('#94a3b8'))
    c.setFont('Helvetica-Bold', 4.2)
    c.drawString(sig_x, sig_y - 2.6 * mm, 'PRINCIPAL\'S SIGNATURE')
    c.setFillColor(colors.HexColor('#64748b'))
    c.setFont('Helvetica-Bold', 5.4)
    c.drawString(sig_x, y + 4 * mm, (school.name or '').upper())

    c.restoreState()

    c.setStrokeColor(colors.HexColor('#cbd5e1'))
    c.setLineWidth(0.4)
    c.roundRect(x, y, CARD_W, CARD_H, CARD_R, stroke=1, fill=0)


def build_staff_id_cards_pdf(school, teachers, branding, *, valid_until,
                             per_sheet=10, order='pairs',
                             primary='#2563eb', secondary='#14b8a6'):
    """Front/back A4 sheets of staff ID cards — same layout math as students."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle(f'{school.name} Staff ID Cards')

    if len(teachers) == 1:
        # Single card download: one page, front on the left, back on the right.
        teacher = teachers[0]
        gap = 10 * mm
        x0 = (A4[0] - (CARD_W * 2 + gap)) / 2
        y0 = (A4[1] - CARD_H) / 2
        draw_staff_card_front(c, x0, y0, school, teacher, branding,
                              valid_until, primary, secondary)
        draw_staff_card_back(c, x0 + CARD_W + gap, y0, school, teacher, branding,
                             primary, secondary)
        draw_school_logo_watermark(c, branding=branding)
        c.showPage()
        c.save()
        return buf.getvalue()

    origins = _grid_origins(per_sheet)
    members_ps = per_sheet if order == 'separate' else per_sheet // 2
    chunks = [teachers[i:i + members_ps] for i in range(0, len(teachers), members_ps)]

    def front_page(chunk):
        for slot, teacher in zip(origins, chunk):
            draw_staff_card_front(c, slot[0], slot[1], school, teacher, branding,
                                  valid_until, primary, secondary)
        _crop_marks(c, per_sheet)
        draw_school_logo_watermark(c, branding=branding)
        c.showPage()

    def back_page(chunk):
        cols = GRIDS[per_sheet][0]
        mirrored = []
        for r in range(0, len(chunk), cols):
            mirrored.extend(reversed(chunk[r:r + cols]))
        for slot, teacher in zip(origins, mirrored):
            draw_staff_card_back(c, slot[0], slot[1], school, teacher, branding,
                                 primary, secondary)
        _crop_marks(c, per_sheet)
        draw_school_logo_watermark(c, branding=branding)
        c.showPage()

    if order == 'separate':
        for chunk in chunks:
            front_page(chunk)
        for chunk in chunks:
            back_page(chunk)
    else:
        for chunk in chunks:
            for i, teacher in enumerate(chunk):
                draw_staff_card_front(c, origins[2 * i][0], origins[2 * i][1],
                                      school, teacher, branding, valid_until,
                                      primary, secondary)
                draw_staff_card_back(c, origins[2 * i + 1][0], origins[2 * i + 1][1],
                                     school, teacher, branding,
                                     primary, secondary)
            _crop_marks(c, per_sheet)
            draw_school_logo_watermark(c, branding=branding)
            c.showPage()

    c.save()
    return buf.getvalue()
