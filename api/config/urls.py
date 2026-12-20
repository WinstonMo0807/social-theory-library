from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.db import connections
from django.db.migrations.executor import MigrationExecutor
from django.http import JsonResponse
from django.urls import include, path

from .version import APP_VERSION
from .schema import AdminSchemaView
from common.permissions import CanAccessBackOffice


def health(request):
    return JsonResponse(
        {
            "status": "ok",
            "service": "social-theory-library-api",
            "version": APP_VERSION,
        }
    )


def readiness_state():
    """Return a minimal deployment readiness result without leaking schema details."""
    connection = connections["default"]
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        executor = MigrationExecutor(connection)
        pending_count = len(
            executor.migration_plan(executor.loader.graph.leaf_nodes())
        )
    except Exception:
        return {
            "status": "not_ready",
            "service": "social-theory-library-api",
            "version": APP_VERSION,
            "database": False,
            "pending_migrations": None,
        }

    return {
        "status": "ready" if pending_count == 0 else "not_ready",
        "service": "social-theory-library-api",
        "version": APP_VERSION,
        "database": True,
        "pending_migrations": pending_count,
    }


def ready(request):
    state = readiness_state()
    state.update({"scope": "infrastructure_database_and_schema", "application_functional": "not_evaluated", "external_access": "not_evaluated"})
    # Only the standby gateway asks for storage. Normal readiness is an input
    # to the boot checker itself and must not depend on the checker's output.
    if settings.STL_CONTINUITY_BOOT_REPORT and request.headers.get("X-STL-Storage-Probe") == "1":
        from distribution.continuity_sync import boot_report
        report = boot_report(settings.STL_CONTINUITY_BOOT_REPORT)
        if not report or any(report["checks"].get(k) != "ok" for k in ("mounts","nas")):
            state["status"] = "not_ready"
        state["scope"] = "infrastructure_database_schema_and_storage"
        return JsonResponse(state, status=200 if state["status"] == "ready" else 503,
                            headers={"Cache-Control":"no-store", "Vary":"X-STL-Storage-Probe"})
    return JsonResponse(state, status=200 if state["status"] == "ready" else 503)


urlpatterns = [
    path("api/admin/schema/", AdminSchemaView.as_view(urlconf="config.schema_urls", permission_classes=[CanAccessBackOffice]), name="api-schema"),
    path("admin/", admin.site.urls),
    path("api/health/", health),
    path("api/ready/", ready),
    path("api/auth/", include("accounts.urls")),
    path("api/capability-worker/", include("common.remote_worker_urls")),
    path("api/catalog/", include("catalog.urls")),
    path("api/ingestion/", include("ingestion.urls")),
    path("api/reading/", include("reading.urls")),
    path("api/distribution/", include("distribution.urls")),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
