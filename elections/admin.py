from django.contrib import admin

from .models import (
    Election, ElectionPosition, ElectionCandidate, VoterCode, Vote, CampaignComment,
)


class ElectionPositionInline(admin.TabularInline):
    model = ElectionPosition
    extra = 0


@admin.register(Election)
class ElectionAdmin(admin.ModelAdmin):
    list_display = ('title', 'school', 'status', 'returning_officer', 'voting_opens', 'voting_closes', 'created_at')
    list_filter = ('school', 'status')
    inlines = [ElectionPositionInline]


@admin.register(ElectionPosition)
class ElectionPositionAdmin(admin.ModelAdmin):
    list_display = ('name', 'election', 'scope')
    list_filter = ('scope',)


@admin.register(ElectionCandidate)
class ElectionCandidateAdmin(admin.ModelAdmin):
    list_display = ('student', 'position', 'election', 'status', 'vetting_at')
    list_filter = ('status', 'election')
    search_fields = ('student__first_name', 'student__last_name', 'student__admission_number')


@admin.register(VoterCode)
class VoterCodeAdmin(admin.ModelAdmin):
    list_display = ('student', 'election', 'code', 'is_used', 'used_at')
    list_filter = ('election', 'is_used')
    search_fields = ('student__first_name', 'student__last_name', 'student__admission_number', 'code')


@admin.register(Vote)
class VoteAdmin(admin.ModelAdmin):
    list_display = ('election', 'position', 'candidate', 'station_stream', 'station_grade', 'created_at')
    list_filter = ('election', 'position')


@admin.register(CampaignComment)
class CampaignCommentAdmin(admin.ModelAdmin):
    list_display = ('author_name', 'election', 'candidate', 'is_hidden', 'created_at')
    list_filter = ('election', 'is_hidden')
