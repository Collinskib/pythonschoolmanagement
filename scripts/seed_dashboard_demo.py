"""Seed a rich demo school into the SQLite dev database for dashboard verification.

Usage:
    DJANGO_SETTINGS_MODULE=schoolmanagement.dev_sqlite_settings venv/bin/python scripts/seed_dashboard_demo.py

Idempotent-ish: wipes and recreates the DEMO school on each run.
Login afterwards: username demo_admin / password demo1234
"""
import django, os, random, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'schoolmanagement.dev_sqlite_settings')
django.setup()

from datetime import timedelta, datetime
from decimal import Decimal
from django.utils import timezone

from portal.models import (
    AcademicTerm, ActivityLog, Assessment, Attendance, FeeCategory, FeeStructure,
    GradeDefinition, Mark, Notification, PasswordResetRequest, School, SchoolEvent,
    StreamDefinition, Student, StudentFee, Subject, SubjectAssignment, TeacherProfile,
    Transaction, User,
)

random.seed(42)
today = timezone.localdate()

# ---- wipe previous demo ----
old = School.objects.filter(code='DEMO').first()
if old:
    old.delete()
    print('wiped previous DEMO school')

school = School.objects.create(
    name='Blessings Academy', code='DEMO',
    approval_status='APPROVED', is_paid=True,
    pro_expiry_date=today + timedelta(days=25),
    motto='Knowledge is Light', county='Nairobi',
)

admin = User.objects.create_user(
    username='demo_admin', password='demo1234', first_name='Amina',
    role='ADMIN', school=school, has_completed_setup=True,
)

term = AcademicTerm.objects.create(
    school=school, name='Term 1', year=2026, is_active=True,
    start_date=today - timedelta(days=40), end_date=today + timedelta(days=55),
)

# ---- structure ----
grades = []
for i, gname in enumerate(['Grade 7', 'Grade 8', 'Grade 9']):
    g = GradeDefinition.objects.create(school=school, name=gname, sequence=7 + i)
    grades.append(g)
streams = []
for g in grades:
    for sname in ['East', 'West']:
        streams.append(StreamDefinition.objects.create(school=school, grade=g, name=sname))

subject_names = ['Mathematics', 'English', 'Kiswahili', 'Integrated Science', 'Social Studies']
subjects = []
for s in subject_names:
    subjects.append(Subject.objects.create(school=school, name=s, learning_stage='JSS'))

# ---- teachers ----
teacher_firsts = ['Mary', 'Peter', 'Jane', 'David', 'Grace', 'Samuel']
teacher_lasts = ['Wanjiku', 'Otieno', 'Muthoni', 'Kiprop', 'Achieng', 'Mwangi']
teachers = []
for i in range(6):
    uname = f'teacher{i+1}'
    u = User.objects.create_user(username=uname, password='demo1234', role='TEACHER', school=school)
    tp = TeacherProfile.objects.create(
        school=school, user=u, first_name=teacher_firsts[i], last_name=teacher_lasts[i],
        must_change_password=False,
    )
    teachers.append(tp)

# subject assignments: each grade+subject gets a teacher (round-robin)
ti = 0
for g in grades:
    for sub in subjects:
        SubjectAssignment.objects.create(
            school=school, teacher=teachers[ti % len(teachers)],
            subject=sub, grade=g, lessons_per_week=5,
        )
        ti += 1

# ---- students ----
boys = ['Kevin', 'Brian', 'Dennis', 'Collins', 'Victor', 'Ian', 'Felix', 'George', 'Elvis', 'Moses',
        'Duncan', 'Erick', 'Frank', 'Henry', 'Isaac', 'James', 'Kennedy', 'Leonard', 'Martin', 'Newton']
girls = ['Faith', 'Joyce', 'Cynthia', 'Diana', 'Esther', 'Winnie', 'Brenda', 'Sharon', 'Lilian', 'Mercy',
         'Naomi', 'Pauline', 'Racheal', 'Sylvia', 'Teresa', 'Valerie', 'Yvonne', 'Zawadi', 'Anne', 'Beatrice']
lasts = ['Kiprop', 'Mwangi', 'Otieno', 'Wanjiru', 'Kamau', 'Achieng', 'Njoroge', 'Chebet', 'Omondi', 'Wambui',
         'Kiplagat', 'Mutua', 'Nyambura', 'Ouma', 'Wafula', 'Kerubo', 'Maina', 'Njeri', 'Rotich', 'Sawe']

students = []
adm = 100
si = 0
for stream in streams:
    for k in range(10):
        gender = 'M' if (si + k) % 2 == 0 else 'F'
        first = random.choice(boys if gender == 'M' else girls)
        last = random.choice(lasts)
        adm += 1
        students.append(Student.objects.create(
            school=school, first_name=first, last_name=last, gender=gender,
            admission_number=f'ADM/{adm}', grade=stream.grade, stream=stream,
        ))
    si += 1
print(f'{len(students)} students')

# ---- attendance: last 14 days ----
att_rows = []
for d in range(14):
    day = today - timedelta(days=13 - d)
    if day.weekday() >= 5:
        continue
    day_rate = 0.90 + 0.08 * (d / 13)  # improving trend
    for s in students:
        r = random.random()
        status = 'P' if r < day_rate - 0.05 else 'L' if r < day_rate else 'A'
        att_rows.append(Attendance(school=school, student=s, stream=s.stream, date=day, status=status))
Attendance.objects.bulk_create(att_rows, ignore_conflicts=True)
print(f'{len(att_rows)} attendance rows')

# ---- fees ----
cat = FeeCategory.objects.create(school=school, name='Tuition', description='Termly tuition')
structures = {}
for g in grades:
    structures[g.id] = FeeStructure.objects.create(
        school=school, category=cat, grade=g, amount=Decimal('20000'),
        term=f'Term 1, 2026', academic_term=term,
    )

fees = []
for s in students:
    fees.append(StudentFee.objects.create(
        school=school, student=s, fee_structure=structures[s.grade_id],
        amount_due=Decimal('20000'), amount_paid=Decimal('0'),
        due_date=today + timedelta(days=20),
    ))

methods = ['MPESA', 'MPESA', 'MPESA', 'CASH', 'BANK']
# transactions spread over the last 6 months: older ones belong to prior terms
# (we still attach them to these invoices — demo data only needs the trend shape)
txn_count = 0
for i, fee in enumerate(fees):
    r = random.random()
    if r < 0.55:
        # fully paid, often in one or two payments
        parts = random.choice([1, 1, 2])
        total = 20000
    elif r < 0.85:
        parts = 1
        total = random.choice([5000, 8000, 10000, 12000])
    else:
        continue  # unpaid
    paid_so_far = 0
    for p in range(parts):
        amount = total - paid_so_far if p == parts - 1 else int(total / parts)
        paid_so_far += amount
        # bias toward the current month so this-month collections are visible
        days_ago = random.choice([random.randint(0, 20), random.randint(0, 20), random.randint(0, 165)])
        txn = Transaction.objects.create(
            school=school, student_fee=fee, amount=Decimal(amount),
            method=random.choice(methods), reference=f'QK{random.randint(100000, 999999)}X',
            verified=random.random() > 0.06,
        )
        # auto_now_add pins date to now — rewrite to spread across 6 months
        Transaction.objects.filter(pk=txn.pk).update(
            date=timezone.now() - timedelta(days=days_ago, hours=random.randint(0, 12)))
        txn_count += 1
# backdate invoice creation across 4 months so the aging buckets fill
for fee in fees:
    age = random.choice([10, 10, 45, 70, 100])
    StudentFee.objects.filter(pk=fee.pk).update(
        created_at=timezone.now() - timedelta(days=age))
print(f'{txn_count} transactions')

# ---- assessment + marks ----
assessment = Assessment.objects.create(
    school=school, name='Term 1 CAT 1', academic_term=term, academic_year=2026,
    term='TERM_1', type='ALL', deadline=today + timedelta(days=2), is_active=True,
)

mark_rows = []
for g in grades:
    # varying completion per grade: G7 ~85%, G8 ~60%, G9 ~30%
    rate = {'Grade 7': 0.85, 'Grade 8': 0.60, 'Grade 9': 0.30}[g.name]
    for s in [st for st in students if st.grade_id == g.id]:
        for sub in subjects:
            if random.random() < rate:
                maxs = 100
                score = Decimal(str(round(random.gauss(62, 16), 2)))
                score = max(Decimal('5'), min(Decimal('98'), score))
                mark_rows.append(Mark(
                    school=school, student=s, assessment=assessment, subject=sub,
                    max_score=maxs, score=score,
                ))
# bulk_create skips full_clean validation but values are valid by construction
Mark.objects.bulk_create(mark_rows, ignore_conflicts=True)
print(f'{len(mark_rows)} marks')

# ---- events ----
SchoolEvent.objects.create(school=school, title='Inter-class Football Finals', event_type='SPORTS', start_date=today)
SchoolEvent.objects.create(school=school, title='Form 4 Career Talk', event_type='ACADEMIC', start_date=today + timedelta(days=2))
SchoolEvent.objects.create(school=school, title='Parents Consultation Day', event_type='PARENT_DAY', start_date=today + timedelta(days=5))

# ---- admissions ----
try:
    from portal.models_portals import AdmissionEnquiry, AdmissionApplication
    grade7 = grades[0]
    for i in range(3):
        AdmissionEnquiry.objects.create(
            school=school, learner_name=f'{random.choice(girls)} {random.choice(lasts)}',
            guardian_name=f'{random.choice(boys)} {random.choice(lasts)}',
            guardian_phone='0712345678', grade_sought=grade7, status='NEW',
        )
    statuses = ['APPLIED', 'APPLIED', 'APPROVED', 'OFFERED', 'ADMITTED', 'APPLIED']
    for i, st in enumerate(statuses):
        AdmissionApplication.objects.create(
            school=school, first_name=random.choice(boys + girls), last_name=random.choice(lasts),
            guardian_name='Guardian', guardian_phone='0712345678',
            grade_sought=grade7, status=st,
        )
    print('admissions seeded')
except Exception as e:
    print('admissions skipped:', e)

# ---- activity log ----
actions = [
    ('CREATE', 'Amina', 'Recorded a fee payment of KES 12,000'),
    ('UPDATE', 'Mary Wanjiku', 'Entered Mathematics marks for Grade 7 East'),
    ('CREATE', 'Amina', 'Enrolled a new student in Grade 8 West'),
    ('UPDATE', 'Peter Otieno', 'Updated the Term 1 exam schedule'),
    ('CREATE', 'Amina', 'Published the midterm exam timetable'),
    ('UPDATE', 'Jane Muthoni', 'Marked the Grade 9 East attendance register'),
    ('CREATE', 'Amina', 'Issued admission form to a new applicant'),
]
for i, (cat_, actor, action) in enumerate(actions):
    log = ActivityLog.objects.create(
        school=school, user=admin, actor_name=actor, action=action, category=cat_,
    )
    ActivityLog.objects.filter(pk=log.pk).update(
        created_at=timezone.now() - timedelta(minutes=8 + i * 37))

# ---- notifications ----
for title, body in [
    ('Marks deadline approaching', 'Term 1 CAT 1 marks entry closes in 2 days.'),
    ('New admission enquiry', 'A parent enquired about Grade 7 admission.'),
    ('Exam schedule published', 'The midterm exam schedule is now live.'),
]:
    Notification.objects.create(
        school=school, recipient=admin, title=title, body=body, is_read=False,
    )

# ---- pending password resets ----
for tp in teachers[:2]:
    PasswordResetRequest.objects.create(school=school, user=tp.user, status='PENDING')

print('DONE — login: demo_admin / demo1234')
