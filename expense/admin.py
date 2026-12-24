from django import forms
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError

from .models import (
    Bill,
    CityTier,
    Claim,
    ClaimReview,
    Employee,
    Flag,
    PolicyLimit,
    Profile,
    Trip,
)


class EmployeeAdminForm(forms.ModelForm):
    class Meta:
        model = Employee
        fields = "__all__"

    def clean_user(self):
        user = self.cleaned_data.get("user")
        if user and (
            user.is_staff
            or user.is_superuser
            or Profile.objects.filter(
                user=user,
                role=Profile.Role.HR,
            ).exists()
        ):
            raise ValidationError("HR accounts cannot be linked to employees.")
        return user


class EmployeeAdmin(admin.ModelAdmin):
    form = EmployeeAdminForm
    list_display = (
        "employee_code",
        "name",
        "department",
        "user",
        "account_status",
    )
    list_filter = ("department", "user__is_active")
    search_fields = ("employee_code", "name", "department", "email", "user__username")
    actions = ("approve_employee_accounts",)

    @admin.display(description="Account status")
    def account_status(self, obj):
        if not obj.user_id:
            return "No account"
        return "Active" if obj.user.is_active else "Pending approval"

    @admin.action(description="Approve selected employee accounts")
    def approve_employee_accounts(self, request, queryset):
        user_ids = queryset.filter(
            user__is_active=False
        ).values_list("user_id", flat=True)
        approved = get_user_model().objects.filter(pk__in=user_ids).update(
            is_active=True
        )
        self.message_user(request, f"Approved {approved} employee account(s).")

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if obj.user_id:
            Profile.objects.update_or_create(
                user=obj.user,
                defaults={"role": Profile.Role.EMPLOYEE},
            )


class ReadOnlyAdmin(admin.ModelAdmin):
    """Workflow records are read-only in admin, even for superusers."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


admin.site.register(Employee, EmployeeAdmin)
admin.site.register(Trip, ReadOnlyAdmin)
admin.site.register(Claim, ReadOnlyAdmin)
admin.site.register(ClaimReview, ReadOnlyAdmin)
admin.site.register(PolicyLimit)
admin.site.register(CityTier)
admin.site.register(Flag, ReadOnlyAdmin)
admin.site.register(Bill, ReadOnlyAdmin)
