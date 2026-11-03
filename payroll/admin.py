from django.contrib import admin

from .models import (
    LeaveRequest,
    PayrollItem,
    PayrollNotification,
    PayrollRecord,
    StaffAttendance,
    StaffDepartment,
    StaffEmployment,
)


@admin.register(StaffDepartment)
class StaffDepartmentAdmin(admin.ModelAdmin):
    list_display = ('name', 'school', 'description')
    list_filter = ('school',)
    search_fields = ('name',)


@admin.register(StaffEmployment)
class StaffEmploymentAdmin(admin.ModelAdmin):
    list_display = ('employee_number', 'user', 'school', 'job_title', 'department', 'employment_type', 'basic_salary', 'is_active')
    list_filter = ('school', 'employment_type', 'is_active', 'department')
    search_fields = ('employee_number', 'user__first_name', 'user__last_name', 'user__username')


@admin.register(StaffAttendance)
class StaffAttendanceAdmin(admin.ModelAdmin):
    list_display = ('employee', 'date', 'status', 'working_hours', 'school')
    list_filter = ('school', 'status', 'date')
    search_fields = ('employee__first_name', 'employee__last_name', 'employee__username')
    date_hierarchy = 'date'


@admin.register(LeaveRequest)
class LeaveRequestAdmin(admin.ModelAdmin):
    list_display = ('employee', 'leave_type', 'start_date', 'end_date', 'status', 'decided_by', 'school')
    list_filter = ('school', 'status', 'leave_type')
    search_fields = ('employee__first_name', 'employee__last_name', 'employee__username')


class PayrollItemInline(admin.TabularInline):
    model = PayrollItem
    fk_name = 'record'
    extra = 0


@admin.register(PayrollRecord)
class PayrollRecordAdmin(admin.ModelAdmin):
    list_display = ('employee', 'month', 'gross_pay', 'total_deductions', 'net_pay', 'status', 'school')
    list_filter = ('school', 'status', 'month')
    search_fields = ('employee__first_name', 'employee__last_name', 'employee__username')
    inlines = [PayrollItemInline]


@admin.register(PayrollNotification)
class PayrollNotificationAdmin(admin.ModelAdmin):
    list_display = ('user', 'title', 'is_read', 'created_at', 'school')
    list_filter = ('school', 'is_read')
