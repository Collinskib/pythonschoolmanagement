import re
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone

from portal.models import School, User

# Roles that can appear on a school's payroll
PAYROLL_ROLES = [User.Role.ADMIN, User.Role.TEACHER, User.Role.SUPPORT_STAFF]


class PayrollSchoolModel(models.Model):
    """Local equivalent of SchoolOwnedModel — direct FK avoids lazy cross-app resolution."""
    school = models.ForeignKey(School, on_delete=models.CASCADE)

    class Meta:
        abstract = True

MONTH_RE = re.compile(r'^\d{4}-(0[1-9]|1[0-2])$')


def employee_display_name(user):
    """Best-effort display name for a staff user across profile types."""
    profile = getattr(user, 'teacher_profile', None)
    if profile:
        return f"{profile.first_name} {profile.last_name}".strip()
    profile = getattr(user, 'support_staff_profile', None)
    if profile:
        return profile.full_name.strip()
    return (user.get_full_name() or user.username).strip()


def employee_job_title(user):
    profile = getattr(user, 'support_staff_profile', None)
    if profile and profile.role:
        return profile.role
    return user.get_role_display()


# ----------------------------------------------------------------------
# 1. Departments
# ----------------------------------------------------------------------
class StaffDepartment(PayrollSchoolModel):
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True)

    class Meta:
        unique_together = ('school', 'name')
        ordering = ['name']

    def __str__(self):
        return self.name


# ----------------------------------------------------------------------
# 2. Employment / Compensation record (links a staff user to salary info)
# ----------------------------------------------------------------------
class StaffEmployment(PayrollSchoolModel):
    class EmploymentType(models.TextChoices):
        PERMANENT = 'PERMANENT', 'Permanent'
        CONTRACT = 'CONTRACT', 'Contract'
        PART_TIME = 'PART_TIME', 'Part Time'
        CASUAL = 'CASUAL', 'Casual / Daily'
        INTERN = 'INTERN', 'Intern / Attachment'

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='employment')
    employee_number = models.CharField(max_length=30, blank=True)
    department = models.ForeignKey(StaffDepartment, on_delete=models.SET_NULL, null=True, blank=True, related_name='employees')
    job_title = models.CharField(max_length=150, blank=True)
    employment_type = models.CharField(max_length=15, choices=EmploymentType.choices, default=EmploymentType.PERMANENT)
    basic_salary = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'), validators=[MinValueValidator(Decimal('0'))])
    joining_date = models.DateField(default=timezone.localdate)
    is_active = models.BooleanField(default=True, help_text='Inactive employees are excluded from bulk payroll runs')

    # Payment / statutory details (all optional)
    mpesa_number = models.CharField(max_length=20, blank=True)
    bank_name = models.CharField(max_length=100, blank=True)
    bank_account = models.CharField(max_length=50, blank=True)
    kra_pin = models.CharField(max_length=20, blank=True)
    nssf_number = models.CharField(max_length=30, blank=True)
    shif_number = models.CharField(max_length=30, blank=True)

    # Face recognition enrolment — 128-d descriptor captured client-side via face-api.js
    face_descriptor = models.JSONField(null=True, blank=True)
    face_enrolled_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['employee_number']
        constraints = [
            models.UniqueConstraint(fields=['school', 'employee_number'], name='unique_emp_no_per_school'),
        ]

    def save(self, *args, **kwargs):
        if not self.employee_number:
            self.employee_number = self._next_employee_number()
        if not self.job_title:
            self.job_title = employee_job_title(self.user)
        super().save(*args, **kwargs)

    def _next_employee_number(self):
        prefix = (self.school.code or 'EMP').upper()
        last = (
            StaffEmployment.objects.filter(school=self.school, employee_number__startswith=f'{prefix}-')
            .order_by('-employee_number')
            .values_list('employee_number', flat=True)
            .first()
        )
        seq = 1
        if last:
            try:
                seq = int(last.rsplit('-', 1)[1]) + 1
            except (ValueError, IndexError):
                seq = StaffEmployment.objects.filter(school=self.school).count() + 1
        return f'{prefix}-{seq:04d}'

    @property
    def name(self):
        return employee_display_name(self.user)

    def __str__(self):
        return f"{self.employee_number} — {self.name}"


# ----------------------------------------------------------------------
# 3. Staff Attendance
# ----------------------------------------------------------------------
class StaffAttendance(PayrollSchoolModel):
    class Status(models.TextChoices):
        PRESENT = 'PRESENT', 'Present'
        ABSENT = 'ABSENT', 'Absent'
        HALF_DAY = 'HALF_DAY', 'Half Day'
        ON_LEAVE = 'ON_LEAVE', 'On Leave'
        HOLIDAY = 'HOLIDAY', 'Holiday / Off'

    class ClockMethod(models.TextChoices):
        MANUAL = 'MANUAL', 'Button'
        FACE = 'FACE', 'Face ID'

    employee = models.ForeignKey(User, on_delete=models.CASCADE, related_name='staff_attendance')
    date = models.DateField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PRESENT)
    working_hours = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True, validators=[MinValueValidator(Decimal('0'))])
    remarks = models.CharField(max_length=255, blank=True)
    marked_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='marked_attendance')
    clock_in = models.DateTimeField(null=True, blank=True)
    clock_out = models.DateTimeField(null=True, blank=True)
    clock_in_method = models.CharField(max_length=6, choices=ClockMethod.choices, blank=True)
    clock_out_method = models.CharField(max_length=6, choices=ClockMethod.choices, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('employee', 'date')
        ordering = ['-date']
        indexes = [models.Index(fields=['school', 'date'])]

    @property
    def worked_hours(self):
        """Hours between clock-in and clock-out (or now, while still on the clock)."""
        if not self.clock_in:
            return None
        end = self.clock_out or timezone.now()
        return round((end - self.clock_in).total_seconds() / 3600, 1)

    def __str__(self):
        return f"{employee_display_name(self.employee)} — {self.date} ({self.get_status_display()})"


# ----------------------------------------------------------------------
# 4. Leave Requests
# ----------------------------------------------------------------------
class LeaveRequest(PayrollSchoolModel):
    class LeaveType(models.TextChoices):
        ANNUAL = 'ANNUAL', 'Annual Leave'
        SICK = 'SICK', 'Sick Leave'
        MATERNITY = 'MATERNITY', 'Maternity Leave'
        PATERNITY = 'PATERNITY', 'Paternity Leave'
        COMPASSIONATE = 'COMPASSIONATE', 'Compassionate Leave'
        UNPAID = 'UNPAID', 'Unpaid Leave'
        OTHER = 'OTHER', 'Other'

    class Status(models.TextChoices):
        PENDING = 'PENDING', 'Pending'
        APPROVED = 'APPROVED', 'Approved'
        REJECTED = 'REJECTED', 'Rejected'
        CANCELLED = 'CANCELLED', 'Cancelled'

    employee = models.ForeignKey(User, on_delete=models.CASCADE, related_name='leave_requests')
    leave_type = models.CharField(max_length=15, choices=LeaveType.choices, default=LeaveType.ANNUAL)
    start_date = models.DateField()
    end_date = models.DateField()
    reason = models.TextField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True)
    decided_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='decided_leaves')
    decided_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def clean(self):
        super().clean()
        if self.end_date and self.start_date and self.end_date < self.start_date:
            raise ValidationError({'end_date': 'End date cannot be before the start date.'})

    @property
    def days(self):
        if not (self.start_date and self.end_date):
            return 0
        return (self.end_date - self.start_date).days + 1

    @property
    def employee_name(self):
        return employee_display_name(self.employee)

    def __str__(self):
        return f"{self.employee_name} — {self.get_leave_type_display()} ({self.get_status_display()})"


# ----------------------------------------------------------------------
# 5. Payroll Records (monthly payslips)
# ----------------------------------------------------------------------
class PayrollRecord(PayrollSchoolModel):
    class Status(models.TextChoices):
        DRAFT = 'DRAFT', 'Draft'
        PENDING = 'PENDING', 'Pending Approval'
        APPROVED = 'APPROVED', 'Approved'
        RELEASED = 'RELEASED', 'Released'
        PAID = 'PAID', 'Paid'

    class PaymentMethod(models.TextChoices):
        CASH = 'CASH', 'Cash'
        MPESA = 'MPESA', 'M-Pesa'
        BANK = 'BANK', 'Bank Transfer'
        CHEQUE = 'CHEQUE', 'Cheque'

    WORKFLOW = [Status.DRAFT, Status.PENDING, Status.APPROVED, Status.RELEASED, Status.PAID]

    employee = models.ForeignKey(User, on_delete=models.CASCADE, related_name='payroll_records')
    month = models.CharField(max_length=7, help_text='Payroll month in YYYY-MM format')
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT, db_index=True)

    # Cached totals — recomputed whenever items change via recalc_totals()
    gross_pay = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    total_deductions = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    net_pay = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))

    notes = models.CharField(max_length=255, blank=True)

    generated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='generated_payroll')
    generated_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    approved_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='approved_payroll')
    approved_at = models.DateTimeField(null=True, blank=True)
    released_at = models.DateTimeField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    payment_method = models.CharField(max_length=10, choices=PaymentMethod.choices, blank=True)
    payment_reference = models.CharField(max_length=100, blank=True)

    class Meta:
        unique_together = ('school', 'employee', 'month')
        ordering = ['-month', 'employee__first_name']
        indexes = [models.Index(fields=['school', 'month', 'status'])]

    def clean(self):
        super().clean()
        if self.month and not MONTH_RE.match(self.month):
            raise ValidationError({'month': 'Month must be in YYYY-MM format.'})

    @property
    def employee_name(self):
        return employee_display_name(self.employee)

    @property
    def month_label(self):
        try:
            year, month = self.month.split('-')
            return timezone.datetime(int(year), int(month), 1).strftime('%B %Y')
        except (ValueError, AttributeError):
            return self.month

    @property
    def earnings(self):
        return self.items.filter(kind=PayrollItem.Kind.EARNING)

    @property
    def deductions(self):
        return self.items.filter(kind=PayrollItem.Kind.DEDUCTION)

    @property
    def workflow_index(self):
        try:
            return self.WORKFLOW.index(self.status)
        except ValueError:
            return 0

    def recalc_totals(self, save=True):
        gross = sum((i.amount for i in self.earnings), Decimal('0'))
        deductions = sum((i.amount for i in self.deductions), Decimal('0'))
        self.gross_pay = gross
        self.total_deductions = deductions
        self.net_pay = gross - deductions
        if save:
            self.save(update_fields=['gross_pay', 'total_deductions', 'net_pay', 'updated_at'])

    # ---- Workflow transitions (mirroring the reference Draft → Pending → Approved → Released flow, + Paid) ----
    def submit(self):
        if self.status != self.Status.DRAFT:
            raise ValidationError('Only draft payslips can be submitted for approval.')
        self.status = self.Status.PENDING
        self.save(update_fields=['status', 'updated_at'])

    def approve(self, user):
        if self.status != self.Status.PENDING:
            raise ValidationError('Only payslips pending approval can be approved.')
        self.status = self.Status.APPROVED
        self.approved_by = user
        self.approved_at = timezone.now()
        self.save(update_fields=['status', 'approved_by', 'approved_at', 'updated_at'])

    def release(self):
        if self.status != self.Status.APPROVED:
            raise ValidationError('Only approved payslips can be released.')
        self.status = self.Status.RELEASED
        self.released_at = timezone.now()
        self.save(update_fields=['status', 'released_at', 'updated_at'])

    def mark_paid(self, method='', reference=''):
        if self.status not in (self.Status.APPROVED, self.Status.RELEASED):
            raise ValidationError('Only approved or released payslips can be marked as paid.')
        self.status = self.Status.PAID
        self.paid_at = timezone.now()
        if method:
            self.payment_method = method
        if reference:
            self.payment_reference = reference
        self.save(update_fields=['status', 'paid_at', 'payment_method', 'payment_reference', 'updated_at'])

    def __str__(self):
        return f"{self.employee_name} — {self.month_label} ({self.get_status_display()})"


class PayrollItem(PayrollSchoolModel):
    """A single earning or deduction line on a payslip."""

    class Kind(models.TextChoices):
        EARNING = 'EARNING', 'Earning'
        DEDUCTION = 'DEDUCTION', 'Deduction'

    record = models.ForeignKey(PayrollRecord, on_delete=models.CASCADE, related_name='items')
    kind = models.CharField(max_length=10, choices=Kind.choices)
    name = models.CharField(max_length=100)
    amount = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal('0'))])

    class Meta:
        ordering = ['kind', 'id']

    def __str__(self):
        return f"{self.name}: {self.amount}"


# ----------------------------------------------------------------------
# 5b. Designated approvers — FB-2026-00064/65: a named staff member who
# can approve/reject leave requests and/or payroll, without being admin.
# ----------------------------------------------------------------------
class PayrollApprover(PayrollSchoolModel):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='payroll_approvals')
    approve_leaves = models.BooleanField(default=True)
    approve_payroll = models.BooleanField(default=False)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = (('school', 'user'),)
        ordering = ['user__first_name', 'user__username']

    def __str__(self):
        return f"{employee_display_name(self.user)} ({self.school.code})"


def is_leave_approver(user):
    if getattr(user, 'role', None) == User.Role.ADMIN:
        return True
    return PayrollApprover.objects.filter(
        school_id=user.school_id, user=user, approve_leaves=True).exists()


def is_payroll_approver(user):
    if getattr(user, 'role', None) == User.Role.ADMIN:
        return True
    return PayrollApprover.objects.filter(
        school_id=user.school_id, user=user, approve_payroll=True).exists()


# ----------------------------------------------------------------------
# 6. Notifications
# ----------------------------------------------------------------------
class PayrollNotification(PayrollSchoolModel):
    """Lightweight in-app notifications for payroll & leave events."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='payroll_notifications')
    title = models.CharField(max_length=150)
    message = models.CharField(max_length=500)
    link = models.CharField(max_length=200, blank=True)
    is_read = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.user.username}: {self.title}"


def notify(school, user, title, message, link=''):
    """Create an in-app notification; never raises."""
    try:
        PayrollNotification.objects.create(school=school, user=user, title=title, message=message, link=link)
    except Exception:
        pass
