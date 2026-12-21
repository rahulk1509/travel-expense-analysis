from django.db import migrations


def create_profiles(apps, schema_editor):
    """Give every existing login a workflow role.

    The local demo accounts are ``hr_demo`` (HR) and ``rahul`` (employee).
    Accounts whose name starts with "hr" are treated as HR; everyone else
    starts as an employee. An admin can change the role in Django admin.
    """
    User = apps.get_model("auth", "User")
    Profile = apps.get_model("expense", "Profile")
    for user in User.objects.all():
        role = "hr" if user.username.lower().startswith("hr") else "employee"
        Profile.objects.get_or_create(user=user, defaults={"role": role})


class Migration(migrations.Migration):
    dependencies = [
        ("expense", "0012_employee_user_profile"),
    ]

    operations = [
        migrations.RunPython(create_profiles, migrations.RunPython.noop),
    ]
