from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from .models import (
    Attendance, Grade, GradeDefinition, School, Stream,
    Student, TeacherProfile, User
)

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
    list_display = ('admission_number', 'get_user_name', 'school', 'get_class_name')
    list_filter = ('school',)
    search_fields = ('admission_number', 'user__username', 'user__first_name', 'user__last_name')

    def get_user_name(self, obj):
        return obj.user.get_full_name() or obj.user.username
    get_user_name.short_description = 'Student Name'

    def get_class_name(self, obj):
        return obj.class_name if obj.class_name else '—'
    get_class_name.short_description = 'Class'

@admin.register(Grade)
class GradeAdmin(admin.ModelAdmin):
    list_display = ('student', 'subject', 'marks', 'term', 'updated_at')
    list_filter = ('school', 'subject', 'term')

@admin.register(Attendance)
class AttendanceAdmin(admin.ModelAdmin):
    list_display = ('student', 'date', 'status', 'school')
    list_filter = ('school', 'status', 'date')

@admin.register(GradeDefinition)
class GradeDefinitionAdmin(admin.ModelAdmin):
    list_display = ('name', 'school', 'curriculum', 'created_at')
    list_filter = ('school', 'curriculum')
    search_fields = ('name', 'school__name')

@admin.register(Stream)
class StreamAdmin(admin.ModelAdmin):
    list_display = ('name', 'school', 'grade', 'created_at')
    list_filter = ('school', 'grade')
    search_fields = ('name', 'school__name', 'grade__name')