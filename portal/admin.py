from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import (
    User, School, GradeDefinition, StreamDefinition, 
    TeacherProfile, Student, GradeCategory, Assessment,
    Mark, Subject, SchoolBranding, SubjectAssignment,
    Attendance, Book, BookCategory, Borrowing,
    FeeCategory, FeeStructure, StudentFee, Transaction,
    BlogCategory, BlogPost, AcademicTerm, UpgradeRequest,
    Pathway, Track, SchoolEnabledPathway
)

@admin.register(AcademicTerm)
class AcademicTermAdmin(admin.ModelAdmin):
    list_display = ('name', 'year', 'is_active', 'school')
    list_filter = ('school', 'year', 'is_active')

@admin.register(UpgradeRequest)
class UpgradeRequestAdmin(admin.ModelAdmin):
    list_display = ('full_name', 'personal_email', 'school', 'created_at')
    list_filter = ('school', 'created_at')
    search_fields = ('full_name', 'personal_email', 'school__name', 'school__code')

@admin.register(BlogCategory)
class BlogCategoryAdmin(admin.ModelAdmin):
    list_display = ('name', 'slug')
    prepopulated_fields = {'slug': ('name',)}

@admin.register(BlogPost)
class BlogPostAdmin(admin.ModelAdmin):
    list_display = ('title', 'category', 'status', 'is_breaking', 'created_at')
    list_editable = ['status', 'is_breaking']
    list_filter = ('status', 'is_breaking', 'category', 'created_at')
    fields = ('title', 'slug', 'category', 'content', 'summary', 'featured_image', 'status', 'is_breaking')
    search_fields = ('title', 'content', 'summary')
    prepopulated_fields = {'slug': ('title',)}
    date_hierarchy = 'created_at'

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('category')

    class Media:
        css = {
            'all': (
                'https://cdnjs.cloudflare.com/ajax/libs/codemirror/5.65.13/codemirror.min.css',
                'https://cdnjs.cloudflare.com/ajax/libs/codemirror/5.65.13/theme/dracula.min.css',
            )
        }
        js = (
            'https://cdnjs.cloudflare.com/ajax/libs/codemirror/5.65.13/codemirror.min.js',
            'https://cdnjs.cloudflare.com/ajax/libs/codemirror/5.65.13/mode/xml/xml.min.js',
            'https://cdnjs.cloudflare.com/ajax/libs/codemirror/5.65.13/mode/javascript/javascript.min.js',
            'https://cdnjs.cloudflare.com/ajax/libs/codemirror/5.65.13/mode/css/css.min.js',
            'https://cdnjs.cloudflare.com/ajax/libs/codemirror/5.65.13/mode/htmlmixed/htmlmixed.min.js',
            'js/admin_blog_editor.js',
        )

@admin.register(GradeCategory)
class GradeCategoryAdmin(admin.ModelAdmin):
    list_display = ('name', 'code')


# Pathway and Track Admin
class TrackInline(admin.TabularInline):
    model = Track
    extra = 1
    fields = ('name', 'code', 'description')


@admin.register(Pathway)
class PathwayAdmin(admin.ModelAdmin):
    list_display = ('name', 'code')
    inlines = [TrackInline]


@admin.register(Track)
class TrackAdmin(admin.ModelAdmin):
    list_display = ('pathway', 'name', 'code')
    list_filter = ('pathway',)


@admin.register(SchoolEnabledPathway)
class SchoolEnabledPathwayAdmin(admin.ModelAdmin):
    list_display = ('school', 'pathway', 'enabled')
    list_filter = ('school', 'pathway', 'enabled')
    list_editable = ('enabled',)


# 1. User Admin
@admin.register(User)
class CustomUserAdmin(UserAdmin):
    list_display = ('username', 'school', 'role', 'is_staff')
    fieldsets = UserAdmin.fieldsets + (
        ('School Context', {'fields': ('school', 'role')}),
    )

# 2. School Admin
@admin.register(School)
class SchoolAdmin(admin.ModelAdmin):
    list_display = ('name', 'code', 'is_paid')
    search_fields = ('name', 'code')

# 3. Grade Admin
class StreamInline(admin.TabularInline):
    model = StreamDefinition
    extra = 1

@admin.register(GradeDefinition)
class GradeDefinitionAdmin(admin.ModelAdmin):
    list_display = ('name', 'school', 'sequence')
    search_fields = ('name',)
    list_filter = ('school',)
    inlines = [StreamInline]

# 4. Stream Admin
@admin.register(StreamDefinition)
class StreamDefinitionAdmin(admin.ModelAdmin):
    list_display = ('name', 'grade', 'school')
    search_fields = ('name',)
    list_filter = ('grade', 'school')

# 5. Teacher Admin
@admin.register(TeacherProfile)
class TeacherProfileAdmin(admin.ModelAdmin):
    list_display = ('first_name', 'last_name', 'school', 'is_class_teacher', 'assigned_stream')
    search_fields = ('first_name', 'last_name')
    list_filter = ('school', 'is_class_teacher')

# 6. Student Admin
@admin.register(Student)
class StudentAdmin(admin.ModelAdmin):
    list_display = ('admission_number', 'first_name', 'last_name', 'grade', 'stream', 'is_alumni')
    search_fields = ('first_name', 'last_name', 'admission_number')
    list_filter = ('school', 'grade', 'is_alumni', 'graduation_year')
    autocomplete_fields = ['grade', 'stream']

@admin.register(Assessment)
class AssessmentAdmin(admin.ModelAdmin):
    list_display = ('name', 'academic_year', 'type', 'is_active', 'school')
    list_filter = ('school', 'academic_year', 'type', 'is_active')

@admin.register(Mark)
class MarkAdmin(admin.ModelAdmin):
    list_display = ('student', 'subject', 'assessment', 'score', 'max_score')
    list_filter = ('assessment', 'subject', 'school')
    search_fields = ('student__first_name', 'student__last_name', 'student__admission_number')

@admin.register(Subject)
class SubjectAdmin(admin.ModelAdmin):
    list_display = ('name', 'system', 'school')
    list_filter = ('system', 'school')

@admin.register(SchoolBranding)
class SchoolBrandingAdmin(admin.ModelAdmin):
    list_display = ('school', 'head_name', 'head_designation')

@admin.register(SubjectAssignment)
class SubjectAssignmentAdmin(admin.ModelAdmin):
    list_display = ('teacher', 'subject', 'stream', 'school')
    list_filter = ('school', 'subject')

@admin.register(Attendance)
class AttendanceAdmin(admin.ModelAdmin):
    list_display = ('student', 'date', 'status', 'stream')
    list_filter = ('date', 'status', 'school')

@admin.register(Book)
class BookAdmin(admin.ModelAdmin):
    list_display = ('title', 'author', 'category', 'available_copies', 'school')
    list_filter = ('school', 'category')
    search_fields = ('title', 'author')

@admin.register(BookCategory)
class BookCategoryAdmin(admin.ModelAdmin):
    list_display = ('name', 'school')

@admin.register(Borrowing)
class BorrowingAdmin(admin.ModelAdmin):
    list_display = ('book', 'student', 'teacher', 'issue_date', 'due_date', 'status')
    list_filter = ('status', 'school')

@admin.register(FeeCategory)
class FeeCategoryAdmin(admin.ModelAdmin):
    list_display = ('name', 'school')

@admin.register(FeeStructure)
class FeeStructureAdmin(admin.ModelAdmin):
    list_display = ('category', 'grade', 'amount', 'term', 'school')
    list_filter = ('term', 'school', 'grade')

@admin.register(StudentFee)
class StudentFeeAdmin(admin.ModelAdmin):
    list_display = ('student', 'fee_structure', 'amount_due', 'amount_paid', 'status')
    list_filter = ('status', 'school')
    search_fields = ('student__first_name', 'student__last_name', 'student__admission_number')

@admin.register(Transaction)
class TransactionAdmin(admin.ModelAdmin):
    list_display = ('student_fee', 'amount', 'date', 'method', 'reference')
    list_filter = ('method', 'date', 'student_fee__school')

    def save_model(self, request, obj, form, change):
        from django.db import transaction
        with transaction.atomic():
            super().save_model(request, obj, form, change)