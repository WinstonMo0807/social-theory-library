import pytest
from django.contrib.auth import authenticate
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.models import User


def _set_cookie_session(client, settings, user, *, expired_access=False):
    refresh = RefreshToken.for_user(user)
    refresh["token_version"] = user.token_version
    access = refresh.access_token
    if expired_access:
        access["exp"] = int(timezone.now().timestamp()) - 1
    client.cookies[settings.JWT_ACCESS_COOKIE_NAME] = str(access)
    client.cookies[settings.JWT_REFRESH_COOKIE_NAME] = str(refresh)
    return refresh


@pytest.mark.django_db
def test_reader_display_preferences_are_synced_through_account(api_client, reader_user):
    api_client.force_authenticate(reader_user)
    updated = api_client.patch(
        "/api/auth/me/",
        {
            "reading_preferences": {
                "text_size": "large",
                "font_family": "serif",
            }
        },
        format="json",
    )
    assert updated.status_code == 200
    assert updated.data["reading_preferences"] == {
        "text_size": "large",
        "font_family": "serif",
    }

    reader_user.reader_profile.refresh_from_db()
    assert reader_user.reader_profile.reading_preferences["text_size"] == "large"
    current = api_client.get("/api/auth/me/")
    assert current.data["reading_preferences"]["font_family"] == "serif"


@pytest.mark.django_db
def test_django_superuser_is_also_library_admin():
    user = User.objects.create_superuser(
        username="root@example.org",
        email="root@example.org",
        password="Root-Secure-Password-2026",
    )
    assert user.role == User.Role.ADMIN


@pytest.mark.django_db
def test_password_is_argon2_hash_and_login_uses_email(api_client, reader_user):
    reader_user.refresh_from_db()
    assert reader_user.password.startswith("argon2$")
    assert "Reader-Secure-Password-2026" not in reader_user.password

    response = api_client.post(
        "/api/auth/login/",
        {
            "email": reader_user.email,
            "password": "Reader-Secure-Password-2026",
        },
        format="json",
    )
    assert response.status_code == 200
    assert response.data["access"]
    assert response.data["user"]["role"] == User.Role.READER


@pytest.mark.django_db
def test_superadmin_can_set_new_password_but_cannot_read_old_password(api_client, superadmin_user, reader_user):
    login = api_client.post(
        "/api/auth/login/",
        {
            "email": reader_user.email,
            "password": "Reader-Secure-Password-2026",
        },
        format="json",
    )
    old_access = login.data["access"]
    old_refresh = login.data["refresh"]

    api_client.force_authenticate(superadmin_user)
    from accounts.user_management import version
    from uuid import uuid4
    data = {"expected_version":version(reader_user), "password":"New-Direct-Reset-Password-2026"}
    preview = api_client.post("/api/auth/users/preview/",{**data,"operation":"password","user_id":reader_user.pk},
                              format="json",HTTP_X_EDITOR_OWNER=str(superadmin_user.pk))
    assert preview.status_code == 200, preview.data
    response = api_client.post(
        f"/api/auth/users/{reader_user.id}/set-password/",
        {"expected_version":data["expected_version"],"new_password":data["password"],"request_id":str(uuid4()),
         "confirmed":True,"preview_hash":preview.data["preview_hash"]},
        format="json", HTTP_X_EDITOR_OWNER=str(superadmin_user.pk),
    )
    assert response.status_code == 200
    reader_user.refresh_from_db()
    assert reader_user.check_password("New-Direct-Reset-Password-2026")
    assert "New-Direct-Reset-Password-2026" not in reader_user.password
    assert reader_user.token_version == 1
    assert response.data["user_id"] == reader_user.pk and "password" not in response.data
    assert "Reader-Secure-Password-2026" not in str(response.data)

    api_client.force_authenticate(user=None)
    api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {old_access}")
    assert api_client.get("/api/auth/me/").status_code == 401
    api_client.credentials()
    assert api_client.post(
        "/api/auth/token/refresh/",
        {"refresh": old_refresh},
        format="json",
    ).status_code == 401

    next_login = api_client.post(
        "/api/auth/login/",
        {
            "email": reader_user.email,
            "password": "New-Direct-Reset-Password-2026",
        },
        format="json",
    )
    assert next_login.status_code == 200


@pytest.mark.django_db
def test_logout_blacklists_refresh_token(api_client, reader_user):
    login = api_client.post(
        "/api/auth/login/",
        {
            "email": reader_user.email,
            "password": "Reader-Secure-Password-2026",
        },
        format="json",
    )
    access = login.data["access"]
    refresh = login.data["refresh"]

    api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
    logout = api_client.post(
        "/api/auth/logout/",
        {"refresh": refresh},
        format="json",
    )
    assert logout.status_code == 204

    api_client.credentials()
    refreshed = api_client.post(
        "/api/auth/token/refresh/",
        {"refresh": refresh},
        format="json",
    )
    assert refreshed.status_code == 401


@pytest.mark.django_db
def test_refresh_token_for_deleted_user_returns_unauthorized(api_client, reader_user):
    login = api_client.post(
        "/api/auth/login/",
        {
            "email": reader_user.email,
            "password": "Reader-Secure-Password-2026",
        },
        format="json",
    )
    refresh = login.data["refresh"]
    reader_user.delete()

    response = api_client.post(
        "/api/auth/token/refresh/",
        {"refresh": refresh},
        format="json",
    )

    assert response.status_code == 401
    assert "账户已不存在" in response.data["error"]["detail"]["detail"]


@pytest.mark.django_db
def test_browser_session_uses_httponly_cookies_and_csrf(settings, reader_user):
    settings.JWT_COOKIE_AUTH_ENABLED = True
    settings.JWT_RETURN_TOKENS_IN_BODY = False
    settings.SESSION_COOKIE_SECURE = True
    client = APIClient(enforce_csrf_checks=True)

    entry = client.get("/api/auth/login/")
    assert entry.status_code == 200
    csrf = entry.cookies[settings.CSRF_COOKIE_NAME].value
    login = client.post(
        "/api/auth/login/",
        {
            "email": reader_user.email,
            "password": "Reader-Secure-Password-2026",
        },
        format="json", HTTP_X_CSRFTOKEN=csrf,
    )
    assert login.status_code == 200
    assert "access" not in login.data
    assert "refresh" not in login.data
    assert login.data["session"] == "cookie"
    assert login.cookies[settings.JWT_ACCESS_COOKIE_NAME]["httponly"]
    assert login.cookies[settings.JWT_ACCESS_COOKIE_NAME]["secure"]
    assert login.cookies[settings.JWT_ACCESS_COOKIE_NAME]["samesite"] == "Lax"
    assert login.cookies[settings.JWT_ACCESS_COOKIE_NAME]["path"] == "/"
    assert not login.cookies[settings.JWT_ACCESS_COOKIE_NAME]["domain"]
    assert login.cookies[settings.JWT_REFRESH_COOKIE_NAME]["httponly"]
    assert login.cookies[settings.JWT_REFRESH_COOKIE_NAME]["samesite"] == "Strict"
    assert login.cookies[settings.JWT_REFRESH_COOKIE_NAME]["path"] == "/api/auth/"
    assert not login.cookies[settings.JWT_REFRESH_COOKIE_NAME]["domain"]
    assert client.get("/api/auth/me/").status_code == 200

    rejected = client.patch("/api/auth/me/", {"display_name": "被拒绝"}, format="json")
    assert rejected.status_code == 403

    csrf = client.cookies[settings.CSRF_COOKIE_NAME].value
    accepted = client.patch(
        "/api/auth/me/",
        {"display_name": "Cookie 读者"},
        format="json",
        HTTP_X_CSRFTOKEN=csrf,
    )
    assert accepted.status_code == 200

    refreshed = client.post(
        "/api/auth/token/refresh/",
        {},
        format="json",
        HTTP_X_CSRFTOKEN=csrf,
    )
    assert refreshed.status_code == 200
    assert "access" not in refreshed.data

    logout = client.post(
        "/api/auth/logout/",
        {},
        format="json",
        HTTP_X_CSRFTOKEN=csrf,
    )
    assert logout.status_code == 204
    assert logout.cookies[settings.JWT_ACCESS_COOKIE_NAME]["max-age"] == 0
    assert logout.cookies[settings.JWT_REFRESH_COOKIE_NAME]["max-age"] == 0


@pytest.mark.django_db
def test_trusted_lan_login_keeps_cookie_session_on_http(settings, reader_user):
    settings.JWT_COOKIE_AUTH_ENABLED = True
    settings.JWT_RETURN_TOKENS_IN_BODY = False
    settings.SESSION_COOKIE_SECURE = True
    settings.LAN_HOST = "192.168.5.6"
    settings.LAN_PROXY_TOKEN = "lan-proxy-token-for-tests-2026-000001"
    settings.ALLOWED_HOSTS = [*settings.ALLOWED_HOSTS, settings.LAN_HOST]
    client = APIClient(enforce_csrf_checks=True)

    entry = client.get("/api/auth/login/")
    assert entry.status_code == 200
    csrf = entry.cookies[settings.CSRF_COOKIE_NAME].value
    login = client.post(
        "/api/auth/login/",
        {
            "email": reader_user.email,
            "password": "Reader-Secure-Password-2026",
        },
        format="json", HTTP_X_CSRFTOKEN=csrf,
        HTTP_HOST="192.168.5.6:18080",
        HTTP_X_LIBRARY_LAN="1",
        HTTP_X_LIBRARY_LAN_TOKEN=settings.LAN_PROXY_TOKEN,
    )

    assert login.status_code == 200
    assert not login.cookies[settings.JWT_ACCESS_COOKIE_NAME]["secure"]
    assert not login.cookies[settings.JWT_REFRESH_COOKIE_NAME]["secure"]
    assert client.get(
        "/api/auth/me/",
        HTTP_HOST="192.168.5.6:18080",
        HTTP_X_LIBRARY_LAN="1",
        HTTP_X_LIBRARY_LAN_TOKEN=settings.LAN_PROXY_TOKEN,
    ).status_code == 200


@pytest.mark.django_db
def test_valid_cookie_session_is_the_authentication_source_without_browser_hint(settings, reader_user):
    settings.JWT_COOKIE_AUTH_ENABLED = True
    client = APIClient()
    _set_cookie_session(client, settings, reader_user)

    response = client.get("/api/auth/me/")

    assert response.status_code == 200
    assert response.data["email"] == reader_user.email


@pytest.mark.django_db
def test_expired_access_cookie_can_recover_through_refresh_cookie(settings, reader_user):
    settings.JWT_COOKIE_AUTH_ENABLED = True
    settings.JWT_RETURN_TOKENS_IN_BODY = False
    client = APIClient()
    _set_cookie_session(client, settings, reader_user, expired_access=True)

    assert client.get("/api/auth/me/").status_code == 401
    refresh = client.post("/api/auth/token/refresh/", {}, format="json")
    assert refresh.status_code == 200
    assert client.get("/api/auth/me/").status_code == 200


@pytest.mark.django_db
def test_authenticated_reader_gets_forbidden_without_losing_cookie_session(settings, reader_user, caplog):
    settings.JWT_COOKIE_AUTH_ENABLED = True
    client = APIClient()
    _set_cookie_session(client, settings, reader_user)
    caplog.set_level("INFO", logger="library.api")

    forbidden = client.get("/api/auth/users/")

    assert forbidden.status_code == 403
    assert settings.JWT_ACCESS_COOKIE_NAME in client.cookies
    assert "reason=permission_denied" in caplog.text


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("session_kind", "expected_reason"),
    [
        ("missing", "no_cookie"),
        ("expired", "expired_session"),
        ("invalid", "invalid_session"),
        ("deleted_user", "user_not_found"),
    ],
)
def test_authentication_failure_reason_is_logged_without_credentials(
    settings,
    reader_user,
    caplog,
    session_kind,
    expected_reason,
):
    settings.JWT_COOKIE_AUTH_ENABLED = True
    client = APIClient()
    if session_kind == "expired":
        _set_cookie_session(client, settings, reader_user, expired_access=True)
    elif session_kind == "invalid":
        client.cookies[settings.JWT_ACCESS_COOKIE_NAME] = "invalid-cookie-value"
    elif session_kind == "deleted_user":
        _set_cookie_session(client, settings, reader_user)
        reader_user.delete()
    caplog.set_level("INFO", logger="library.api")

    response = client.get("/api/auth/me/")

    assert response.status_code == 401
    assert f"reason={expected_reason}" in caplog.text
    assert "invalid-cookie-value" not in caplog.text


@pytest.mark.django_db
def test_invalid_refresh_is_logged_as_refresh_failed_without_echoing_token(settings, caplog):
    settings.JWT_COOKIE_AUTH_ENABLED = True
    client = APIClient()
    caplog.set_level("INFO", logger="library.api")

    response = client.post(
        "/api/auth/token/refresh/",
        {"refresh": "invalid-refresh-value"},
        format="json",
    )

    assert response.status_code == 401
    assert "reason=refresh_failed" in caplog.text
    assert "invalid-refresh-value" not in caplog.text
