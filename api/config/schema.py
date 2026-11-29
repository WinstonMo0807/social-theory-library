"""Schema metadata; API access rules stay on the original views."""
from threading import Lock

from django.conf import settings
from drf_spectacular.extensions import OpenApiAuthenticationExtension
from drf_spectacular.views import SpectacularAPIView
from catalog.editorial_read import AdminPrivateResponseMixin


class AdminSchemaView(AdminPrivateResponseMixin, SpectacularAPIView):
    # drf-spectacular uses process-wide generation state, including its trace
    # stack. Requests in the same threaded worker must not reset one another.
    _generation_lock = Lock()

    def _get_schema_response(self, request):
        with self._generation_lock:
            return super()._get_schema_response(request)


class LibraryJWTAuthenticationSchema(OpenApiAuthenticationExtension):
    target_class = "accounts.authentication.VersionedJWTAuthentication"
    name = "libraryCookie"

    def get_security_definition(self, auto_schema):
        return {"type": "apiKey", "in": "cookie", "name": settings.JWT_ACCESS_COOKIE_NAME}
