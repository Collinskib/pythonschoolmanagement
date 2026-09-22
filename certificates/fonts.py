"""Certificate font definitions and mappings."""
import os

FONT_DIR = os.path.join(os.path.dirname(__file__), 'static', 'certificates', 'fonts')

FONT_CHOICES = [
    # Core PDF-safe fonts
    ('Helvetica', 'Helvetica'),
    ('Helvetica-Bold', 'Helvetica Bold'),
    ('Helvetica-Oblique', 'Helvetica Oblique'),
    ('Helvetica-BoldOblique', 'Helvetica Bold Oblique'),
    ('Times-Roman', 'Times Roman'),
    ('Times-Bold', 'Times Bold'),
    ('Times-Italic', 'Times Italic'),
    ('Times-BoldItalic', 'Times Bold Italic'),
    ('Courier', 'Courier'),
    ('Courier-Bold', 'Courier Bold'),
    ('Courier-Oblique', 'Courier Oblique'),
    ('Courier-BoldOblique', 'Courier Bold Oblique'),
    # Curly / script fonts
    ('Great Vibes', 'Great Vibes (Curly Script)'),
    ('Lobster', 'Lobster (Curly)'),
    ('Pacifico', 'Pacifico (Handwritten)'),
    ('Dancing Script', 'Dancing Script (Curly)'),
    # Decorative / Algerian-style fonts
    ('Rye', 'Rye (Algerian style)'),
    ('Cinzel Decorative', 'Cinzel Decorative (Algerian style)'),
    ('Pirata One', 'Pirata One (Algerian style)'),
    ('Fascinate', 'Fascinate (Algerian style)'),
    ('Ewert', 'Ewert (Algerian style)'),
    ('Sancreek', 'Sancreek (Algerian style)'),
]

FONT_CSS = {
    'Helvetica': ("'Helvetica Neue', Arial, sans-serif", 'normal', '400'),
    'Helvetica-Bold': ("'Helvetica Neue', Arial, sans-serif", 'normal', '700'),
    'Helvetica-Oblique': ("'Helvetica Neue', Arial, sans-serif", 'italic', '400'),
    'Helvetica-BoldOblique': ("'Helvetica Neue', Arial, sans-serif", 'italic', '700'),
    'Times-Roman': ("'Times New Roman', Times, serif", 'normal', '400'),
    'Times-Bold': ("'Times New Roman', Times, serif", 'normal', '700'),
    'Times-Italic': ("'Times New Roman', Times, serif", 'italic', '400'),
    'Times-BoldItalic': ("'Times New Roman', Times, serif", 'italic', '700'),
    'Courier': ("'Courier New', Courier, monospace", 'normal', '400'),
    'Courier-Bold': ("'Courier New', Courier, monospace", 'normal', '700'),
    'Courier-Oblique': ("'Courier New', Courier, monospace", 'italic', '400'),
    'Courier-BoldOblique': ("'Courier New', Courier, monospace", 'italic', '700'),
    # Curly / script fonts
    'Great Vibes': ("'Great Vibes', cursive", 'normal', '400'),
    'Lobster': ("'Lobster', cursive", 'normal', '400'),
    'Pacifico': ("'Pacifico', cursive", 'normal', '400'),
    'Dancing Script': ("'Dancing Script', cursive", 'normal', '400'),
    # Decorative / Algerian-style fonts
    'Rye': ("'Rye', cursive", 'normal', '400'),
    'Cinzel Decorative': ("'Cinzel Decorative', cursive", 'normal', '400'),
    'Pirata One': ("'Pirata One', cursive", 'normal', '400'),
    'Fascinate': ("'Fascinate', cursive", 'normal', '400'),
    'Ewert': ("'Ewert', cursive", 'normal', '400'),
    'Sancreek': ("'Sancreek', cursive", 'normal', '400'),
}

FONT_FILES = {
    'Great Vibes': 'GreatVibes-Regular.ttf',
    'Lobster': 'Lobster-Regular.ttf',
    'Pacifico': 'Pacifico-Regular.ttf',
    'Dancing Script': 'DancingScript-Regular.ttf',
    'Dancing Script Bold': 'DancingScript-Bold.ttf',
    'Rye': 'Rye-Regular.ttf',
    'Cinzel Decorative': 'CinzelDecorative-Regular.ttf',
    'Cinzel Decorative Bold': 'CinzelDecorative-Bold.ttf',
    'Pirata One': 'PirataOne-Regular.ttf',
    'Fascinate': 'Fascinate-Regular.ttf',
    'Ewert': 'Ewert-Regular.ttf',
    'Sancreek': 'Sancreek-Regular.ttf',
}

BOLD_FONT_MAP = {
    'Helvetica': 'Helvetica-Bold',
    'Helvetica-Bold': 'Helvetica-Bold',
    'Helvetica-Oblique': 'Helvetica-BoldOblique',
    'Helvetica-BoldOblique': 'Helvetica-BoldOblique',
    'Times-Roman': 'Times-Bold',
    'Times-Bold': 'Times-Bold',
    'Times-Italic': 'Times-BoldItalic',
    'Times-BoldItalic': 'Times-BoldItalic',
    'Courier': 'Courier-Bold',
    'Courier-Bold': 'Courier-Bold',
    'Courier-Oblique': 'Courier-BoldOblique',
    'Courier-BoldOblique': 'Courier-BoldOblique',
    # Curly / script fonts
    'Great Vibes': 'Great Vibes',
    'Lobster': 'Lobster',
    'Pacifico': 'Pacifico',
    'Dancing Script': 'Dancing Script Bold',
    'Dancing Script Bold': 'Dancing Script Bold',
    # Decorative / Algerian-style fonts
    'Rye': 'Rye',
    'Cinzel Decorative': 'Cinzel Decorative Bold',
    'Cinzel Decorative Bold': 'Cinzel Decorative Bold',
    'Pirata One': 'Pirata One',
    'Fascinate': 'Fascinate',
    'Ewert': 'Ewert',
    'Sancreek': 'Sancreek',
}
