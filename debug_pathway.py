#!/usr/bin/env python
import os
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'schoolmanagement.settings')
django.setup()

from portal.models import School, User, GradeDefinition

schools = School.objects.all()
print('Schools:', [s.code for s in schools])

for s in schools:
    grades = GradeDefinition.objects.filter(school=s, requires_pathway=True)
    print(f'{s.code}: {grades.count()} pathway grades')

users = User.objects.filter(is_staff=True)
print('\nAdmin Users:')
for u in users[:5]:
    school_code = u.school.code if u.school else 'No school'
    print(f'  {u.username} ({u.role}) - {school_code}')
