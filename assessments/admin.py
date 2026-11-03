from django.contrib import admin

from .models import (
    AssessmentPaper, PaperAssignment, PaperItem, PaperSection, Question,
)


@admin.register(Question)
class QuestionAdmin(admin.ModelAdmin):
    list_display = ('text', 'school', 'subject', 'grade', 'qtype', 'marks', 'difficulty', 'status')
    list_filter = ('qtype', 'difficulty', 'status', 'school')
    search_fields = ('text', 'topic', 'strand')


class PaperItemInline(admin.TabularInline):
    model = PaperItem
    extra = 0


class PaperSectionInline(admin.TabularInline):
    model = PaperSection
    extra = 0


@admin.register(AssessmentPaper)
class AssessmentPaperAdmin(admin.ModelAdmin):
    list_display = ('title', 'school', 'subject', 'grade', 'type', 'status', 'paper_code')
    list_filter = ('status', 'type', 'school')
    search_fields = ('title', 'paper_code')
    inlines = [PaperSectionInline, PaperItemInline]


@admin.register(PaperAssignment)
class PaperAssignmentAdmin(admin.ModelAdmin):
    list_display = ('paper', 'stream', 'open_at', 'close_at', 'max_attempts')
    list_filter = ('school',)
