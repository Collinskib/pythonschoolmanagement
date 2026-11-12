from django.contrib import admin

from .models import (
    InventoryDepartment, InventoryItem, InventoryTransaction, LeaveOutSheet,
    MovementCorrection, ShortageRequest, StudentMovement, Visitor,
)

admin.site.register([
    LeaveOutSheet, Visitor, StudentMovement, MovementCorrection,
    InventoryDepartment, InventoryItem, InventoryTransaction, ShortageRequest,
])
