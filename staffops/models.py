"""Support-staff operations: gate register, leave-out sheets, inventory, kitchen."""
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from portal.models import GradeDefinition, School, StreamDefinition, Student

User = get_user_model()


class SchoolOwnedModel(models.Model):
    school = models.ForeignKey(School, on_delete=models.CASCADE)

    class Meta:
        abstract = True


# ----------------------------------------------------------------------
# Secretary — Leave-Out Sheets
# ----------------------------------------------------------------------
class LeaveOutSheet(SchoolOwnedModel):
    """Authorised student departure record (gate pass).

    Lifecycle: PENDING -> APPROVED -> RELEASED -> RETURNED (or CANCELLED).
    The watchman releases the student once the sheet is APPROVED."""

    class Status(models.TextChoices):
        PENDING = 'PENDING', 'Pending Approval'
        APPROVED = 'APPROVED', 'Approved'
        RELEASED = 'RELEASED', 'Released (Left School)'
        RETURNED = 'RETURNED', 'Returned'
        CANCELLED = 'CANCELLED', 'Cancelled'

    reference = models.CharField(max_length=20, unique=True, editable=False)
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='leave_out_sheets')
    reason = models.CharField(max_length=255)
    departure_at = models.DateTimeField()
    expected_return_at = models.DateTimeField(null=True, blank=True)
    collected_by = models.CharField(
        max_length=255, help_text="Parent/guardian or authorised person collecting the student")
    collector_phone = models.CharField(max_length=20, blank=True)
    authorized_by = models.CharField(
        max_length=255, help_text="Person authorising the departure (name/title)")
    remarks = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='+')
    approved_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    approved_at = models.DateTimeField(null=True, blank=True)
    released_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    released_at = models.DateTimeField(null=True, blank=True)
    returned_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['school', 'status']),
                   models.Index(fields=['school', 'departure_at'])]

    _seq_lock = 'leave-out-reference'

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = self._next_reference()
        super().save(*args, **kwargs)

    def _next_reference(self):
        year = timezone.now().year
        last = (LeaveOutSheet.objects
                .filter(reference__startswith=f'LOS-{year}-')
                .order_by('-reference').values_list('reference', flat=True).first())
        seq = int(last.rsplit('-', 1)[1]) + 1 if last else 1
        return f'LOS-{year}-{seq:05d}'

    @classmethod
    def active_for_student(cls, student):
        """Approved sheet covering right now — gate authorization."""
        now = timezone.now()
        return cls.objects.filter(
            student=student, status=cls.Status.APPROVED,
            departure_at__lte=now,
        ).filter(
            models.Q(expected_return_at__isnull=True)
            | models.Q(expected_return_at__gte=now)
        ).first()

    def __str__(self):
        return f"{self.reference} — {self.student}"


# ----------------------------------------------------------------------
# Watchman — Visitor Register & Student Movement
# ----------------------------------------------------------------------
class Visitor(SchoolOwnedModel):
    full_name = models.CharField(max_length=255)
    phone = models.CharField(max_length=20, blank=True)
    id_number = models.CharField(max_length=50, blank=True, verbose_name='National ID / ID details')
    person_visiting = models.CharField(max_length=255, help_text='Person or office being visited')
    purpose = models.CharField(max_length=255)
    vehicle_reg = models.CharField(max_length=20, blank=True, verbose_name='Vehicle registration')
    time_in = models.DateTimeField(default=timezone.now)
    time_out = models.DateTimeField(null=True, blank=True)
    remarks = models.TextField(blank=True)
    recorded_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='+')
    checked_out_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-time_in']
        indexes = [models.Index(fields=['school', 'time_out']),
                   models.Index(fields=['school', 'time_in'])]

    @property
    def is_inside(self):
        return self.time_out is None

    def __str__(self):
        return f"{self.full_name} ({'in' if self.is_inside else 'out'})"


class StudentMovement(SchoolOwnedModel):
    """Gate log of students entering or leaving the school compound."""

    class Direction(models.TextChoices):
        IN = 'IN', 'Entering'
        OUT = 'OUT', 'Leaving'

    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='movements')
    direction = models.CharField(max_length=3, choices=Direction.choices)
    timestamp = models.DateTimeField(default=timezone.now)
    original_timestamp = models.DateTimeField(
        null=True, blank=True,
        help_text='First recorded value, kept when a timestamp is corrected.')
    timestamp_adjusted = models.BooleanField(default=False)
    leave_out = models.ForeignKey(
        LeaveOutSheet, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='movements',
        help_text='Authorising leave-out sheet for an OUT movement, when applicable.')
    no_authorization_override = models.BooleanField(
        default=False,
        help_text='Watchman consciously released a student without an approved leave-out sheet.')
    recorded_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='+')
    remarks = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-timestamp']
        indexes = [models.Index(fields=['school', 'student', 'timestamp']),
                   models.Index(fields=['school', 'direction', 'timestamp'])]

    def __str__(self):
        return f"{self.student} {self.direction} @ {self.timestamp:%Y-%m-%d %H:%M}"


class MovementCorrection(SchoolOwnedModel):
    """Controlled correction of a movement record — never an in-place edit."""
    movement = models.ForeignKey(StudentMovement, on_delete=models.CASCADE, related_name='corrections')
    field = models.CharField(max_length=30)
    old_value = models.CharField(max_length=255, blank=True)
    new_value = models.CharField(max_length=255, blank=True)
    reason = models.CharField(max_length=255)
    corrected_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']


# ----------------------------------------------------------------------
# Storekeeper — Inventory
# ----------------------------------------------------------------------
class InventoryDepartment(SchoolOwnedModel):
    """A destination unit stock can be issued to (Kitchen, Administration...)."""
    name = models.CharField(max_length=100)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['name']
        constraints = [models.UniqueConstraint(
            fields=['school', 'name'], name='uniq_inventory_department_name')]

    def __str__(self):
        return self.name

    DEFAULTS = ('Kitchen', 'Administration', 'Boarding', 'Cleaning', 'Science Lab')

    @classmethod
    def seed_defaults(cls, school):
        for name in cls.DEFAULTS:
            cls.objects.get_or_create(school=school, name=name)


class InventoryItem(SchoolOwnedModel):
    class Unit(models.TextChoices):
        PCS = 'PCS', 'Pieces'
        KG = 'KG', 'Kilograms'
        G = 'G', 'Grams'
        L = 'L', 'Litres'
        ML = 'ML', 'Millilitres'
        BAGS = 'BAGS', 'Bags'
        BOXES = 'BOXES', 'Boxes'
        PACKETS = 'PACKETS', 'Packets'
        TINS = 'TINS', 'Tins'
        BUNDLES = 'BUNDLES', 'Bundles'
        REAMS = 'REAMS', 'Reams'
        OTHER = 'OTHER', 'Other'

    name = models.CharField(max_length=200)
    code = models.CharField(max_length=50, blank=True, help_text='SKU / item code')
    category = models.CharField(max_length=100, blank=True)
    unit = models.CharField(max_length=10, choices=Unit.choices, default=Unit.PCS)
    quantity = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0'))
    min_level = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0'))
    max_level = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    location = models.CharField(max_length=100, blank=True, help_text='Storage location')
    supplier = models.CharField(max_length=200, blank=True)
    unit_cost = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    expiry_date = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']
        indexes = [models.Index(fields=['school', 'category']),
                   models.Index(fields=['school', 'is_active'])]

    @property
    def is_low(self):
        return self.min_level > 0 and self.quantity <= self.min_level

    @property
    def stock_value(self):
        if self.unit_cost is None:
            return None
        return self.quantity * self.unit_cost

    def __str__(self):
        return f"{self.name} ({self.quantity} {self.get_unit_display()})"


class InventoryTransaction(SchoolOwnedModel):
    """Immutable stock ledger: RECEIVE adds, ISSUE removes, ADJUST reconciles."""

    class Kind(models.TextChoices):
        RECEIVE = 'RECEIVE', 'Stock Received'
        ISSUE = 'ISSUE', 'Stock Issued'
        ADJUST = 'ADJUST', 'Adjustment'

    item = models.ForeignKey(InventoryItem, on_delete=models.CASCADE, related_name='transactions')
    kind = models.CharField(max_length=10, choices=Kind.choices)
    quantity = models.DecimalField(
        max_digits=12, decimal_places=2,
        help_text='Positive for RECEIVE, positive amount issued for ISSUE; signed for ADJUST.')
    balance_before = models.DecimalField(max_digits=12, decimal_places=2)
    balance_after = models.DecimalField(max_digits=12, decimal_places=2)
    department = models.ForeignKey(
        InventoryDepartment, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='issues')
    requested_by = models.CharField(max_length=255, blank=True)
    shortage_request = models.ForeignKey(
        'ShortageRequest', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='transactions')
    reason = models.CharField(max_length=255, blank=True, help_text='Required for adjustments')
    remarks = models.CharField(max_length=255, blank=True)
    recorded_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['school', 'item', 'created_at']),
                   models.Index(fields=['school', 'kind', 'created_at'])]

    def __str__(self):
        return f"{self.kind} {self.quantity} {self.item.name}"


# ----------------------------------------------------------------------
# Cook — Kitchen Shortage Requests
# ----------------------------------------------------------------------
class ShortageRequest(SchoolOwnedModel):
    class Urgency(models.TextChoices):
        LOW = 'LOW', 'Low'
        NORMAL = 'NORMAL', 'Normal'
        HIGH = 'HIGH', 'High'
        CRITICAL = 'CRITICAL', 'Critical'

    class Status(models.TextChoices):
        PENDING = 'PENDING', 'Pending'
        REVIEWED = 'REVIEWED', 'Reviewed'
        APPROVED = 'APPROVED', 'Approved'
        PARTIAL = 'PARTIAL', 'Partially Fulfilled'
        FULFILLED = 'FULFILLED', 'Fulfilled'
        REJECTED = 'REJECTED', 'Rejected'

    item = models.ForeignKey(InventoryItem, on_delete=models.CASCADE, related_name='shortage_requests')
    kitchen_quantity = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
        help_text='Quantity currently available in the kitchen, if known')
    quantity_requested = models.DecimalField(max_digits=12, decimal_places=2)
    reason = models.CharField(max_length=255)
    urgency = models.CharField(max_length=10, choices=Urgency.choices, default=Urgency.NORMAL)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    approved_quantity = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
        help_text='Quantity the storekeeper approved (may differ from requested)')
    issued_quantity = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal('0'),
        help_text='Quantity actually issued from stores')
    reported_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='+')
    reviewed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    reviewed_at = models.DateTimeField(null=True, blank=True)
    remarks = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['school', 'status'])]

    OPEN_STATUSES = (Status.PENDING, Status.REVIEWED, Status.APPROVED, Status.PARTIAL)

    @property
    def is_open(self):
        return self.status in self.OPEN_STATUSES

    def __str__(self):
        return f"{self.item.name} ×{self.quantity_requested} ({self.get_status_display()})"
