from portal.models import GradeDefinition, Subject, SubjectAssignment, StreamDefinition

GRADE_NAME = "Grade 7"      # <-- change to your affected grade
STREAM_NAME = "East"        # <-- change to your affected stream
SCHOOL_ID = 1                # <-- change to your school's id

g = GradeDefinition.objects.get(name=GRADE_NAME, school_id=SCHOOL_ID)
print("Grade:", g.name, "| category:", g.category)

if g.category:
    linked = Subject.objects.filter(grade_categories=g.category).values_list("name", flat=True)
    print("Subjects linked to this category:", list(linked))
else:
    print("PROBLEM: this grade has no category set.")

all_subs = Subject.objects.filter(school_id=SCHOOL_ID).values_list("name", "grade_categories__code")
print("All subjects in school (name, category_code):", list(all_subs))

s = StreamDefinition.objects.get(name=STREAM_NAME, grade=g)
assigned = SubjectAssignment.objects.filter(stream=s).values_list("subject__name", flat=True)
print("Subjects with a teacher assignment for this stream:", list(assigned))