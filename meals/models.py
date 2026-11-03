"""School meals management (mirrors cbcsms /dashboard/meals)."""
from django.db import models
from django.contrib.auth import get_user_model
from django.utils import timezone

from portal.models import School

User = get_user_model()


class SchoolOwnedModel(models.Model):
    school = models.ForeignKey(School, on_delete=models.CASCADE)

    class Meta:
        abstract = True


class MealType(models.TextChoices):
    BREAKFAST = 'BREAKFAST', 'Breakfast'
    LUNCH = 'LUNCH', 'Lunch'
    DINNER = 'DINNER', 'Dinner'
    TEA = 'TEA', 'Tea'


class MealPlan(SchoolOwnedModel):
    """A meal plan a learner can be assigned to (with pricing)."""
    class PlanType(models.TextChoices):
        BREAKFAST_ONLY = 'BREAKFAST_ONLY', 'Breakfast Only'
        LUNCH_ONLY = 'LUNCH_ONLY', 'Lunch Only'
        DINNER_ONLY = 'DINNER_ONLY', 'Dinner Only'
        BREAKFAST_AND_LUNCH = 'BREAKFAST_AND_LUNCH', 'Breakfast + Lunch'
        LUNCH_AND_DINNER = 'LUNCH_AND_DINNER', 'Lunch + Dinner'
        FULL_BOARD = 'FULL_BOARD', 'Full Board'
        CUSTOM = 'CUSTOM', 'Custom'

    PLAN_MEALS = {
        'BREAKFAST_ONLY': ['BREAKFAST'],
        'LUNCH_ONLY': ['LUNCH'],
        'DINNER_ONLY': ['DINNER'],
        'BREAKFAST_AND_LUNCH': ['BREAKFAST', 'LUNCH'],
        'LUNCH_AND_DINNER': ['LUNCH', 'DINNER'],
        'FULL_BOARD': ['BREAKFAST', 'LUNCH', 'DINNER', 'TEA'],
        'CUSTOM': [],
    }

    name = models.CharField(max_length=120)
    code = models.CharField(max_length=20, blank=True)
    plan_type = models.CharField(max_length=25, choices=PlanType.choices,
                                 default=PlanType.LUNCH_ONLY)
    custom_meals = models.CharField(
        max_length=60, blank=True,
        help_text='For CUSTOM plans: comma-separated meal types, e.g. BREAKFAST,TEA')
    term_fee = models.DecimalField(max_digits=10, decimal_places=2, default=0,
                                   help_text='Fee charged per term')
    daily_rate = models.DecimalField(max_digits=10, decimal_places=2, default=0,
                                     help_text='Pay-per-meal daily rate')
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']

    @property
    def meal_types(self):
        if self.plan_type == self.PlanType.CUSTOM:
            return [m for m in self.custom_meals.split(',') if m]
        return list(self.PLAN_MEALS.get(self.plan_type, []))

    def meal_types_display(self):
        names = dict(MealType.choices)
        return ', '.join(names.get(m, m) for m in self.meal_types) or '—'

    def __str__(self):
        return self.name


class MealAssignment(SchoolOwnedModel):
    """Enrolls a learner on a meal plan for a term."""
    student = models.ForeignKey('portal.Student', on_delete=models.CASCADE,
                                related_name='meal_assignments')
    plan = models.ForeignKey(MealPlan, on_delete=models.PROTECT, related_name='assignments')
    term = models.ForeignKey('portal.AcademicTerm', on_delete=models.SET_NULL,
                             null=True, blank=True, related_name='meal_assignments')
    has_allergy = models.BooleanField(default=False)
    allergy_details = models.CharField(max_length=300, blank=True)
    is_active = models.BooleanField(default=True)
    assigned_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['student__first_name', 'student__last_name']
        indexes = [models.Index(fields=['school', 'term', 'is_active'])]

    def __str__(self):
        return f'{self.student} → {self.plan.name}'


class MealAttendance(SchoolOwnedModel):
    """One learner served one meal on one day (the daily register)."""
    student = models.ForeignKey('portal.Student', on_delete=models.CASCADE,
                                related_name='meal_attendance')
    plan = models.ForeignKey(MealPlan, on_delete=models.SET_NULL, null=True, blank=True)
    date = models.DateField(default=timezone.now)
    meal_type = models.CharField(max_length=10, choices=MealType.choices)
    served_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    notes = models.CharField(max_length=200, blank=True)

    class Meta:
        unique_together = ('school', 'student', 'date', 'meal_type')
        ordering = ['-date', 'student__first_name']
        indexes = [models.Index(fields=['school', 'date', 'meal_type'])]

    def __str__(self):
        return f'{self.student} · {self.meal_type} {self.date}'
