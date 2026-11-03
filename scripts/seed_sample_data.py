"""Seed the local dev database with a working school dataset.

Idempotent — safe to re-run. Creates/updates: school profile + branding,
grade categories/grades/streams, subjects (tagged to levels), teachers
(incl. admin-post holders with ribbons), subject-teacher assignments,
academic terms + assessments, students, and marks.

Run:  venv/bin/python scripts/seed_sample_data.py
"""
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'schoolmanagement.settings')
import django
django.setup()

from django.contrib.auth import get_user_model
from django.utils import timezone
from portal.models import (
    AcademicTerm, AdminRole, Assessment, GradeCategory, GradeDefinition,
    LearningStage, Mark, School, SchoolBranding, StreamDefinition, Student,
    Subject, SubjectAssignment, TeacherProfile,
)

User = get_user_model()
random.seed(20261016)

SCHOOL_NAME = "St Mary's Academy"
SCHOOL_CODE = "SMA"

FIRST = ["Achieng", "Baraka", "Chelangat", "Diana", "Elijah", "Faith", "Grace",
         "Hassan", "Irene", "Joy", "Kevin", "Lydia", "Moses", "Naomi", "Oliver",
         "Purity", "Quincy", "Ruth", "Samuel", "Tabitha", "Victor", "Winnie",
         "Yvonne", "Zachary", "Brian", "Carol", "Dennis", "Esther", "Felix",
         "Gloria", "Henry", "Ivy", "John", "Kelvin", "Lucy", "Mark", "Nancy",
         "Oscar", "Priscilla"]
LAST = ["Kiprop", "Mwangi", "Ochieng", "Wanjiru", "Kamau", "Otieno", "Cherono",
        "Mutua", "Achieng", "Njoroge", "Barasa", "Wafula", "Kipkoech", "Maina",
        "Ouma", "Karimi", "Nduta", "Sang", "Wekesa", "Atieno"]

# grade name -> (sequence, stage, category code, streams)
GRADE_PLAN = [
    ("Grade 4", 4, LearningStage.PRIMARY, "UPPER_PRIMARY", ["East", "West"]),
    ("Grade 5", 5, LearningStage.PRIMARY, "UPPER_PRIMARY", ["East", "West"]),
    ("Grade 7", 7, LearningStage.JUNIOR_SCHOOL, "JSS", ["North", "South"]),
    ("Grade 8", 8, LearningStage.JUNIOR_SCHOOL, "JSS", ["North", "South"]),
]

SUBJECTS = {
    "UPPER_PRIMARY": [
        "Mathematics", "English", "Kiswahili", "Agriculture",
        "Science & Technology", "Religious Education", "Social Studies",
        "Creative Arts & Sports",
    ],
    "JSS": [
        "English", "Kiswahili", "Integrated Science", "Agriculture & Nutrition",
        "Social Studies", "Creative Arts & Sports", "Religious Education",
        "Pre-Technical Studies", "Mathematics",
    ],
}

TEACHERS = [
    # (first, last, admin_role, is_class_teacher for stream (grade name, stream name), phone)
    ("Joseph", "Kimani", AdminRole.HEAD, None, "0712000001"),
    ("Margaret", "Wambui", AdminRole.DEPUTY_HEAD, None, "0712000002"),
    ("David", "Omondi", AdminRole.DIRECTOR_STUDIES, None, "0712000003"),
    ("Sarah", "Njoki", AdminRole.DEAN_STUDIES, ("Grade 7", "North"), "0712000004"),
    ("Peter", "Karanja", None, ("Grade 4", "East"), "0712000005"),
    ("Anne", "Chebet", None, ("Grade 5", "West"), "0712000006"),
    ("James", "Mwangi", None, ("Grade 8", "South"), "0712000007"),
    ("Beatrice", "Aoko", None, None, "0712000008"),
    ("Francis", "Ndegwa", None, None, "0712000009"),
    ("Caroline", "Juma", None, None, "0712000010"),
]

def run():
    print("→ School …")
    school = School.objects.filter(code=SCHOOL_CODE).first() or School(name=SCHOOL_NAME, code=SCHOOL_CODE)
    school.name = SCHOOL_NAME
    school.approval_status = School.ApprovalStatus.APPROVED
    school.is_paid = True
    school.motto = "Strive to Excel"
    school.address = "P.O. Box 1234, Nakuru"
    school.phone = "+254712000000"
    school.recovery_email = "info@stmarys.sc.ke"
    school.save()
    branding, _ = SchoolBranding.objects.get_or_create(school=school)
    branding.head_name = "Mr. Joseph Kimani"
    branding.save()
    print(f"  {school} ({school.code}) approved ✔")

    print("→ Categories / grades / streams …")
    cats = {}
    for code, name in (("UPPER_PRIMARY", "Upper Primary (CBC)"),
                       ("JSS", "Junior School (CBE)")):
        cats[code], _ = GradeCategory.objects.get_or_create(code=code, defaults={"name": name})

    subjects = {}
    for code, names in SUBJECTS.items():
        for n in names:
            sub, _ = Subject.objects.get_or_create(school=school, name=n,
                                                   defaults={"system": "CBC"})
            sub.grade_categories.add(cats[code])
            subjects.setdefault(code, []).append(sub)

    grades = {}
    streams = {}
    for gname, seq, stage, cat_code, stream_names in GRADE_PLAN:
        g, _ = GradeDefinition.objects.get_or_create(school=school, name=gname)
        g.sequence = seq
        g.learning_stage = stage
        g.category = cats[cat_code]
        g.save()
        g.available_subjects.set(subjects[cat_code])
        grades[gname] = g
        for sname in stream_names:
            st, _ = StreamDefinition.objects.get_or_create(school=school, grade=g, name=sname)
            streams[(gname, sname)] = st

    print("→ Terms & assessments …")
    terms = {}
    for tname in ("Term 1", "Term 2"):
        t, _ = AcademicTerm.objects.get_or_create(
            school=school, name=tname, year=2026)
        terms[tname] = t
    assessments = []
    for tname, tkey in (("Term 1", "TERM_1"), ("Term 2", "TERM_2")):
        for aname in ("Opener", "Mid Term", "End Term"):
            a, created = Assessment.objects.get_or_create(
                school=school, name=f"{tname} {aname}",
                academic_year=2026, term=tkey,
                defaults={"academic_term": terms[tname]})
            assessments.append(a)

    print("→ Teachers & subject assignments …")
    teachers = []
    for i, (fn, ln, role, cls, phone) in enumerate(TEACHERS, 1):
        uname = f"{fn.lower()}.{ln.lower()}@stmarys"
        user, _ = User.objects.get_or_create(
            username=uname,
            defaults={"school": school,
                      "role": User.Role.ADMIN if role else User.Role.TEACHER})
        user.school = school
        if role:
            user.role = User.Role.ADMIN
        user.set_password("teacher123")
        user.save()
        tp, _ = TeacherProfile.objects.get_or_create(
            user=user, school=school, defaults={"first_name": fn, "last_name": ln})
        tp.first_name, tp.last_name, tp.phone = fn, ln, phone
        tp.admin_role = role or ''
        if cls:
            tp.is_class_teacher = True
            tp.assigned_stream = streams[cls]
            tp.assigned_grade = grades[cls[0]]
        tp.save()
        teachers.append(tp)

    # subject teacher assignments — rotate teachers over (subject, stream)
    ti = 0
    n_asg = 0
    for (gname, sname), stream in streams.items():
        cat_code = next(c for gn, _, _, c, _ in GRADE_PLAN if gn == gname)
        for sub in subjects[cat_code]:
            # admin-role teachers still teach; skip no one — just rotate
            t = teachers[3 + ti % (len(teachers) - 3)]  # rotate among non-head staff
            SubjectAssignment.objects.get_or_create(
                school=school, teacher=t, subject=sub,
                grade=grades[gname], stream=stream,
                defaults={"lessons_per_week": 4})
            ti += 1
            n_asg += 1
    print(f"  {n_asg} assignments")

    print("→ Students & marks …")
    adm = 1000
    students = []
    for (gname, sname), stream in streams.items():
        for k in range(8):
            fn, ln = FIRST[(adm + k * 3) % len(FIRST)], LAST[(adm + k) % len(LAST)]
            stu, _ = Student.objects.get_or_create(
                school=school, admission_number=f"SMA{adm}",
                defaults={"first_name": fn, "last_name": ln,
                          "grade": grades[gname], "stream": stream,
                          "exam_pin_hash": ""})
            stu.grade, stu.stream = grades[gname], stream
            stu.save()
            students.append(stu)
            adm += 1

    cat_by_grade = {gn: c for gn, _, _, c, _ in GRADE_PLAN}
    marks = []
    for stu in students:
        subs = subjects[cat_by_grade[stu.grade.name]]
        base = random.randint(45, 80)
        for a in assessments:
            drift = random.randint(-8, 8)
            for sub in subs:
                score = max(15, min(98, base + drift + random.randint(-12, 12)))
                marks.append(Mark(school=school, student=stu, assessment=a,
                                  subject=sub, score=score, max_score=100))
    Mark.objects.filter(school=school).delete()
    Mark.objects.bulk_create(marks)
    print(f"  {len(students)} students, {len(marks)} marks")

    print("\nDone. Admin login: collins (existing) · teachers: <first.last>@stmarys / teacher123")


if __name__ == '__main__':
    run()
