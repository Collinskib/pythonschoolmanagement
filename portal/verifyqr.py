"""QR + link stamps for publicly-verifiable documents (login-update blueprint)."""
from io import BytesIO


def qr_image_reader(url, box_px=200):
    """A reportlab ImageReader for the QR encoding ``url``."""
    import qrcode
    from reportlab.lib.utils import ImageReader
    img = qrcode.make(url, box_size=8, border=1)
    buf = BytesIO()
    img.save(buf, format='PNG')
    buf.seek(0)
    return ImageReader(buf)


def qr_data_uri(url, box_px=8):
    """data:image/png;base64 QR for HTML templates."""
    import base64
    import qrcode
    img = qrcode.make(url, box_size=box_px, border=1)
    buf = BytesIO()
    img.save(buf, format='PNG')
    return 'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode()


def draw_verify_qr(c, url, x, y, size):
    """Stamp a QR square + caption at (x, y) on a reportlab canvas."""
    from reportlab.lib import colors
    from reportlab.lib.units import inch
    c.drawImage(qr_image_reader(url), x, y, width=size, height=size, mask='auto')
    c.setFont('Helvetica', 6.5)
    c.setFillColor(colors.HexColor('#64748b'))
    c.drawString(x + size + 4, y + size * 0.55, 'Scan or visit to verify:')
    c.drawString(x + size + 4, y + size * 0.35, url)


def verify_url_for(request, token):
    """Absolute public URL for a VerifyToken (QR hits carry ?m=qr)."""
    return request.build_absolute_uri(token.verify_path())
