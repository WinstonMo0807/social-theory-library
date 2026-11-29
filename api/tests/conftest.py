import pytest
from django.core.cache import caches
from rest_framework.test import APIClient

from accounts.models import User


@pytest.fixture(autouse=True)
def isolated_default_cache(settings):
    # Database rollback does not reset DRF's throttle history or other cached
    # reads. Never clear a configured Redis cache when running local tests.
    settings.CACHES = {
        **settings.CACHES,
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "social-theory-library-pytest",
        },
    }
    test_cache = caches["default"]
    test_cache.clear()
    yield
    test_cache.clear()


@pytest.fixture
def api_client():
    return APIClient()


@pytest.fixture
def reader_client(api_client, reader_user):
    api_client.force_authenticate(reader_user)
    return api_client


@pytest.fixture
def admin_user(db):
    return User.objects.create_user(
        username="admin@example.org",
        email="admin@example.org",
        display_name="管理员",
        role=User.Role.ADMIN,
        password="Correct-Horse-Battery-2026",
    )


@pytest.fixture
def superadmin_user(db, settings):
    settings.LIBRARY_OWNER_EMAIL = "superadmin@example.org"
    settings.LIBRARY_OWNER_DISPLAY_NAME = "Winston"
    return User.objects.create_superuser(
        username="superadmin@example.org",
        email="superadmin@example.org",
        display_name="超级管理员",
        password="Superadmin-Secure-Password-2026",
    )


@pytest.fixture
def reader_user(db):
    return User.objects.create_user(
        username="reader@example.org",
        email="reader@example.org",
        display_name="读者",
        role=User.Role.READER,
        password="Reader-Secure-Password-2026",
    )
