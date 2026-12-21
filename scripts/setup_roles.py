"""Create the local HR demo account if needed and give it the HR role.

Run after ``migrate`` on an existing database:

    .\\venv\\Scripts\\python manage.py shell -c "exec(open('scripts/setup_roles.py', encoding='utf-8').read())"

HR keeps staff/superuser access for /admin (policy limits and city tiers).
The new account has an unusable password; set it with ``changepassword``.
"""

from django.contrib.auth.models import User

from expense.models import Profile

ROLES = {"hr_demo": "hr"}

for username, role in ROLES.items():
    user = User.objects.filter(username=username).first()
    created = user is None
    if user is None:
        user = User(username=username)
        user.set_unusable_password()
    user.is_staff = role == "hr"
    user.is_superuser = role == "hr"
    user.save()
    Profile.objects.update_or_create(user=user, defaults={"role": role})
    if created:
        password_note = " - set a password with manage.py changepassword"
    else:
        password_note = ""
    print(f"{username}: {role} (staff={user.is_staff}){password_note}")
