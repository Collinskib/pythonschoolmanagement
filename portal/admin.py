from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from .models import Attendance, Grade, School, Student, TeacherProfile, User


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    list_display = ('username', 'email', 'first_name', 'last_name', 'role', 'school', 'is_staff')
    list_filter = ('role', 'school', 'is_staff', 'is_superuser', 'date_joined')
    search_fields = ('username', 'email', 'first_name', 'last_name')
    ordering = ('-date_joined',)
    fieldsets = BaseUserAdmin.fieldsets + (
        ('Role & Profile', {'fields': ('role', 'profile_picture', 'school')}),
    )


@admin.register(School)
class SchoolAdmin(admin.ModelAdmin):
    list_display = ('name', 'admin_user', 'address', 'created_at')
    search_fields = ('name', 'admin_user__username', 'address')


@admin.register(TeacherProfile)
class TeacherProfileAdmin(admin.ModelAdmin):
    list_display = ('user', 'school', 'subject', 'tsc_number')
    list_filter = ('school',)
    search_fields = ('user__username', 'subject')


@admin.register(Student)
class StudentAdmin(admin.ModelAdmin):
    list_display = ('admission_number', 'user', 'school', 'class_name')
    list_filter = ('school',)
    search_fields = ('admission_number', 'user__username', 'user__first_name', 'user__last_name')


@admin.register(Grade)
class GradeAdmin(admin.ModelAdmin):
    list_display = ('student', 'subject', 'marks', 'term', 'updated_at')
    list_filter = ('school', 'subject', 'term')


@admin.register(Attendance)
class AttendanceAdmin(admin.ModelAdmin):
    list_display = ('student', 'date', 'status', 'school')
    list_filter = ('school', 'status', 'date')
