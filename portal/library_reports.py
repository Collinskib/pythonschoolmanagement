"""Library overview report data and branded PDF rendering."""
from collections import Counter
from decimal import Decimal
from html import escape

from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, Spacer, Table, TableStyle

from .models import Book, Borrowing, Fine, Hold
from .pdf_official import begin_official_pdf, safe_paragraph


SECTION_GUIDE = [
    ('Library Catalogue', 'The complete book inventory: titles, authors, ISBNs, categories, shelf locations and copy availability.'),
    ('Circulation', 'Every issue, return, due date and overdue loan, showing exactly who has each book.'),
    ('Holds', 'Reservation requests waiting for unavailable books or pickup by learners and teachers.'),
    ('Borrowing Limits', 'The rules controlling how many books each borrower type may take, loan days, renewals and fine rates.'),
    ('Fines', 'Overdue charges pending confirmation, posted to the fee ledger, or waived.'),
    ('Letters', 'Printable overdue-book and outstanding-book letters for learners, teachers or other borrowers.'),
]


def borrower_label(borrowing):
    borrower = borrowing.borrower
    if borrower is None:
        return 'Unknown borrower'
    name = f'{borrower.first_name} {borrower.last_name}'.strip() or str(borrower)
    if borrowing.student_id:
        return f'{name} ({borrower.admission_number})'
    return f'{name} (Teacher)'


def collect_library_report(school):
    """Assemble the complete school-scoped library overview."""
    books = list(
        Book.objects.filter(school=school)
        .select_related('category')
        .order_by('title', 'author')
    )
    borrowings = list(
        Borrowing.objects.filter(school=school)
        .select_related('book', 'student', 'teacher')
        .order_by('-issue_date', '-id')
    )
    fines = list(
        Fine.objects.filter(school=school)
        .select_related('borrowing__book', 'borrowing__student', 'borrowing__teacher')
        .order_by('-created_at')
    )
    holds = list(
        Hold.objects.filter(school=school)
        .select_related('book', 'student', 'teacher')
        .order_by('status', 'placed_on')
    )

    active_statuses = (Borrowing.Status.ISSUED, Borrowing.Status.OVERDUE)
    active_by_book = Counter(b.book_id for b in borrowings if b.status in active_statuses)
    overdue_by_book = Counter(b.book_id for b in borrowings if b.status == Borrowing.Status.OVERDUE)
    hold_by_book = Counter(h.book_id for h in holds if h.status in (Hold.Status.PENDING, Hold.Status.READY))
    for book in books:
        book.report_active = active_by_book[book.id]
        book.report_overdue = overdue_by_book[book.id]
        book.report_holds = hold_by_book[book.id]

    active_count = sum(1 for b in borrowings if b.status in active_statuses)
    overdue_count = sum(1 for b in borrowings if b.status == Borrowing.Status.OVERDUE)
    returned_count = sum(1 for b in borrowings if b.status == Borrowing.Status.RETURNED)
    active_holds = sum(1 for h in holds if h.status in (Hold.Status.PENDING, Hold.Status.READY))
    pending_fines = [f for f in fines if f.status == Fine.Status.PENDING]
    posted_fines = [f for f in fines if f.status == Fine.Status.POSTED]
    waived_fines = [f for f in fines if f.status == Fine.Status.WAIVED]
    zero_available = [b for b in books if b.total_copies and b.available_copies == 0]

    pending_amount = sum((f.amount for f in pending_fines), Decimal('0'))
    posted_amount = sum((f.amount for f in posted_fines), Decimal('0'))
    total_copies = sum(b.total_copies for b in books)
    available_copies = sum(b.available_copies for b in books)

    recommendations = []
    if overdue_count:
        recommendations.append(
            f'Follow up the {overdue_count} overdue loan{"s" if overdue_count != 1 else ""} first, starting with the longest-overdue borrowers; use the Letters section to print reminder letters.'
        )
    if zero_available:
        titles = ', '.join(b.title for b in zero_available[:3])
        verb = 'are' if len(zero_available) != 1 else 'is'
        recommendations.append(
            f'Review demand for {len(zero_available)} title{"s" if len(zero_available) != 1 else ""} that {verb} fully out ({titles}); consider additional copies or tighter loan periods.'
        )
    if pending_fines:
        recommendations.append(
            f'Reconcile {len(pending_fines)} pending fine{"s" if len(pending_fines) != 1 else ""} totalling KES {pending_amount:,.2f}: post legitimate charges to the ledger or waive them with a reason.'
        )
    if active_holds:
        recommendations.append(
            f'Process the {active_holds} active hold{"s" if active_holds != 1 else ""} daily so reserved books are collected or released back into circulation.'
        )
    if not books:
        recommendations.append('Begin by cataloguing the library collection, then assign shelf locations and replacement prices before opening circulation.')
    if not recommendations:
        recommendations.append('Library operations are current. Continue weekly stock checks, overdue follow-up and end-term inventory reconciliation.')

    return {
        'books': books,
        'borrowings': borrowings,
        'fines': fines,
        'holds': holds,
        'section_guide': SECTION_GUIDE,
        'recommendations': recommendations,
        'generated_at': timezone.now(),
        'summary': {
            'titles': len(books),
            'total_copies': total_copies,
            'available_copies': available_copies,
            'active_issues': active_count,
            'overdue_issues': overdue_count,
            'returned_issues': returned_count,
            'active_holds': active_holds,
            'fine_count': len(fines),
            'pending_fine_count': len(pending_fines),
            'pending_fine_amount': pending_amount,
            'posted_fine_amount': posted_amount,
            'waived_fine_count': len(waived_fines),
        },
    }


def _cell(text, styles):
    return Paragraph(escape(str(text or '—')), styles['OfficialBody'])


def _date(value):
    return value.strftime('%d %b %Y') if value else '—'


def _table(data, widths, styles, right_align_from=None):
    table = Table(data, colWidths=widths, repeatRows=1)
    commands = [
        ('GRID', (0, 0), (-1, -1), 0.35, colors.HexColor('#cbd5e1')),
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#e2e8f0')),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 8),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
    ]
    if right_align_from is not None:
        commands.append(('ALIGN', (right_align_from, 1), (-1, -1), 'RIGHT'))
    table.setStyle(TableStyle(commands))
    return table


def build_library_report_pdf(school, user):
    """Render the complete branded library overview PDF."""
    report = collect_library_report(school)
    summary = report['summary']
    filename = f'Library_Report_{school.code or "school"}.pdf'.replace(' ', '_')
    response, doc, elements, styles, _branding = begin_official_pdf(
        filename, 'LIBRARY OVERVIEW REPORT', school, user)

    title_word = 'title' if summary['titles'] == 1 else 'titles'
    copy_word = 'copy' if summary['total_copies'] == 1 else 'copies'
    available_word = 'copy' if summary['available_copies'] == 1 else 'copies'
    active_word = 'issue' if summary['active_issues'] == 1 else 'issues'
    overdue_word = 'issue' if summary['overdue_issues'] == 1 else 'issues'
    intro = (
        f'This official report gives a complete overview of the {escape(school.name)} library as at '
        f'{timezone.now():%d %B %Y}. It covers the catalogue, circulation, reservations, borrowing rules '
        f'and fines. The library currently holds {summary["titles"]} {title_word} '
        f'({summary["total_copies"]} {copy_word}), with {summary["available_copies"]} {available_word} available, '
        f'{summary["active_issues"]} active {active_word} and {summary["overdue_issues"]} overdue {overdue_word}.'
    )
    elements.append(Paragraph(intro, styles['OfficialBody']))
    elements.append(Spacer(1, 4*mm))

    elements.append(Paragraph('Library at a glance', styles['OfficialSection']))
    glance = [
        ['Metric', 'Value', 'Metric', 'Value'],
        ['Catalogue titles', f'{summary["titles"]:,}', 'Total copies', f'{summary["total_copies"]:,}'],
        ['Available copies', f'{summary["available_copies"]:,}', 'Active issues', f'{summary["active_issues"]:,}'],
        ['Overdue issues', f'{summary["overdue_issues"]:,}', 'Returned issues', f'{summary["returned_issues"]:,}'],
        ['Active holds', f'{summary["active_holds"]:,}', 'Fine records', f'{summary["fine_count"]:,}'],
        ['Pending fines', f'KES {summary["pending_fine_amount"]:,.2f}', 'Posted fines', f'KES {summary["posted_fine_amount"]:,.2f}'],
    ]
    elements.append(_table(glance, [42*mm, 30*mm, 42*mm, doc.width - 114*mm], styles, right_align_from=1))
    elements.append(Spacer(1, 4*mm))

    elements.append(Paragraph('How the library sections fit together', styles['OfficialSection']))
    guide_data = [['Section', 'Purpose']]
    for name, purpose in report['section_guide']:
        guide_data.append([_cell(name, styles), _cell(purpose, styles)])
    elements.append(_table(guide_data, [38*mm, doc.width - 38*mm], styles))
    elements.append(Spacer(1, 4*mm))

    elements.append(Paragraph('Complete book inventory', styles['OfficialSection']))
    if report['books']:
        data = [['Title', 'Author', 'Category', 'Shelf', 'Copies', 'Avail.', 'Out', 'Overdue']]
        for book in report['books']:
            data.append([
                _cell(book.title, styles), _cell(book.author, styles),
                _cell(book.category.name if book.category else 'Uncategorized', styles),
                _cell(book.location, styles), str(book.total_copies), str(book.available_copies),
                str(book.report_active), str(book.report_overdue),
            ])
        widths = [46*mm, 34*mm, 28*mm, 20*mm, 14*mm, 14*mm, 12*mm, doc.width - 168*mm]
        elements.append(_table(data, widths, styles, right_align_from=4))
    else:
        elements.append(safe_paragraph('No books have been catalogued yet.', styles['OfficialBody']))
    elements.append(Spacer(1, 4*mm))

    elements.append(Paragraph('Complete circulation record', styles['OfficialSection']))
    if report['borrowings']:
        data = [['Book', 'Borrower', 'Issued', 'Due', 'Returned', 'Status']]
        for borrowing in report['borrowings']:
            data.append([
                _cell(borrowing.book.title, styles), _cell(borrower_label(borrowing), styles),
                _date(borrowing.issue_date), _date(borrowing.due_date),
                _date(borrowing.return_date), borrowing.get_status_display(),
            ])
        widths = [44*mm, 49*mm, 21*mm, 21*mm, 21*mm, doc.width - 156*mm]
        elements.append(_table(data, widths, styles))
    else:
        elements.append(safe_paragraph('No circulation activity has been recorded yet.', styles['OfficialBody']))
    elements.append(Spacer(1, 4*mm))

    elements.append(Paragraph('Fines imposed', styles['OfficialSection']))
    if report['fines']:
        data = [['Book / borrower', 'Amount', 'Status', 'Reason', 'Recorded']]
        for fine in report['fines']:
            borrowing = fine.borrowing
            label = f'{borrowing.book.title} — {borrower_label(borrowing)}'
            data.append([
                _cell(label, styles), f'KES {fine.amount:,.2f}',
                fine.get_status_display(), _cell(fine.reason, styles),
                fine.created_at.strftime('%d %b %Y'),
            ])
        widths = [72*mm, 25*mm, 23*mm, 42*mm, doc.width - 162*mm]
        elements.append(_table(data, widths, styles, right_align_from=1))
    else:
        elements.append(safe_paragraph('No fines have been imposed.', styles['OfficialBody']))
    elements.append(Spacer(1, 4*mm))

    elements.append(Paragraph('Librarian recommendations', styles['OfficialSection']))
    for recommendation in report['recommendations']:
        elements.append(Paragraph(f'• {escape(recommendation)}', styles['OfficialBody']))
        elements.append(Spacer(1, 1.5*mm))

    doc.build(elements)
    return response
