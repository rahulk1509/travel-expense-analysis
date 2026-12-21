from .models import Profile, role_for


def roles(request):
    """Expose the logged-in user's workflow role to every template."""
    user = getattr(request, "user", None)
    role = role_for(user) if user is not None else None
    return {
        "is_hr": role == Profile.Role.HR,
        "user_role": role,
    }
