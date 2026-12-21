from django.contrib import admin

from .models import (
    Bill,
    CityTier,
    Claim,
    ClaimReview,
    Employee,
    Flag,
    PolicyLimit,
    Trip,
    TripReview,
)


class ReadOnlyAdmin(admin.ModelAdmin):
    """Claims, bills and flags are managed through the workflow, not admin.

    HR edits policy limits and city tiers here; uploaded claims and bills stay
    read-only even for a superuser so review evidence cannot be changed here.
    """

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


admin.site.register(Employee)
admin.site.register(Trip, ReadOnlyAdmin)
admin.site.register(Claim, ReadOnlyAdmin)
admin.site.register(TripReview, ReadOnlyAdmin)
admin.site.register(ClaimReview, ReadOnlyAdmin)
admin.site.register(PolicyLimit)
admin.site.register(CityTier)
admin.site.register(Flag, ReadOnlyAdmin)
admin.site.register(Bill, ReadOnlyAdmin)
