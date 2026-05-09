from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import (
    User, School, GradeDefinition, StreamDefinition, 
    TeacherProfile, Student, GradeCategory,
    TimetablePeriod, TimetableEntry
)

@admin.register(TimetablePeriod)
class TimetablePeriodAdmin(admin.ModelAdmin):
    list_display = ('name', 'start_time', 'end_time', 'is_break', 'school')
    list_filter = ('school', 'is_break')

@admin.register(TimetableEntry)
class TimetableEntryAdmin(admin.ModelAdmin):
    list_display = ('day', 'period', 'stream', 'school')
    list_filter = ('day', 'school')

@admin.register(GradeCategory)
class GradeCategoryAdmin(admin.ModelAdmin):
    list_display = ('name', 'code')


# 1. User Admin
@admin.register(User)
class CustomUserAdmin(UserAdmin):
    list_display = ('username', 'school', 'role', 'is_staff')
    fieldsets = UserAdmin.fieldsets + (
        ('School Context', {'fields': ('school', 'role')}),
    )

# 2. School Admin (FIXED E108: Removed 'motto' if it doesn't exist in model)
@admin.register(School)
class SchoolAdmin(admin.ModelAdmin):
    list_display = ('name', 'code') # Removed 'motto' to stop the error
    search_fields = ('name', 'code')

# 3. Grade Admin (FIXED E040: Added search_fields for autocomplete)
class StreamInline(admin.TabularInline):
    model = StreamDefinition
    extra = 1

@admin.register(GradeDefinition)
class GradeDefinitionAdmin(admin.ModelAdmin):
    list_display = ('name', 'school')
    search_fields = ('name',) # REQUIRED for StudentAdmin.autocomplete_fields
    inlines = [StreamInline]

# 4. Stream Admin (FIXED E040: Added search_fields for autocomplete)
@admin.register(StreamDefinition)
class StreamDefinitionAdmin(admin.ModelAdmin):
    list_display = ('name', 'grade', 'school')
    search_fields = ('name',) # REQUIRED for StudentAdmin.autocomplete_fields
    list_filter = ('grade', 'school')

# 5. Teacher Admin
@admin.register(TeacherProfile)
class TeacherProfileAdmin(admin.ModelAdmin):
    list_display = ('first_name', 'last_name', 'school')
    search_fields = ('first_name', 'last_name')

# 6. Student Admin
@admin.register(Student)
class StudentAdmin(admin.ModelAdmin):
    list_display = ('admission_number', 'first_name', 'last_name', 'grade', 'stream')
    search_fields = ('first_name', 'last_name', 'admission_number')
    
    # These two lines require search_fields in GradeDefinitionAdmin and StreamDefinitionAdmin
    autocomplete_fields = ['grade', 'stream']