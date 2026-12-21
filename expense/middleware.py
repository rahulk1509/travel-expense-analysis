from urllib.parse import urlsplit

from django.conf import settings
from django.middleware.csrf import CsrfViewMiddleware


class LocalNullOriginCsrfViewMiddleware(CsrfViewMiddleware):
    """Allow opaque local origins in development while retaining token checks."""

    def _origin_verified(self, request):
        if request.META.get("HTTP_ORIGIN") != "null":
            return super()._origin_verified(request)
        if not settings.DEBUG:
            return False

        try:
            host_url = urlsplit(
                f"{request.scheme}://{request.get_host()}"
            )
            hostname = host_url.hostname
            host_port = host_url.port
        except ValueError:
            return False

        if hostname not in {"localhost", "127.0.0.1", "::1"}:
            return False
        referer = request.META.get("HTTP_REFERER")
        if not referer:
            return True

        try:
            referer_url = urlsplit(referer)
            referer_port = referer_url.port
        except ValueError:
            return False
        return (
            referer_url.scheme == host_url.scheme
            and referer_url.hostname == hostname
            and referer_port == host_port
            and referer_url.username is None
            and referer_url.password is None
        )
