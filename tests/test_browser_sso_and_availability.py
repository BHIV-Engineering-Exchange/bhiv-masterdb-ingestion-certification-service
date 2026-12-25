"""
Unit & mocked integration tests for browser SSO sessions, CSRF protection,
dataset availability classification, audit fixes, and upgraded HTML portals.

NOTE: These tests verify local/mocked behavior ONLY. They do NOT substitute
for live authenticated Pravesh/Sarathi staging E2E testing.
"""
from __future__ import annotations

import json
import time
from typing import Any, Dict

import httpx
import pytest
from fastapi.testclient import TestClient

import main
from auth.browser_session import (
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    SESSION_COOKIE_NAME,
    BrowserSessionStore,
    get_cookie_settings,
    resolve_sso_roles,
    sanitize_next_path,
)
from services.dataset_availability import (
    AVAILABILITY_ACCESS_RESTRICTED,
    AVAILABILITY_DATA_AVAILABLE,
    AVAILABILITY_METADATA_ONLY,
    AVAILABILITY_RETRIEVAL_UNAVAILABLE,
    classify_live_dataset,
    classify_package_availability,
)
from services.vajra.adapters import HttpPraveshSSOAdapter, PraveshSSOAdapter
from services.vajra.service import VajraAuthenticationError
from tests.identity_fixtures import get_test_auth_headers


class _MockPraveshAdapter(PraveshSSOAdapter):
    def __init__(self, claims: Dict[str, Any] = None, error: Exception = None) -> None:
        self.claims = claims
        self.error = error
        self.seen_tokens = []

    def verify_sso_assertion(self, assertion_token: str) -> Dict[str, Any]:
        self.seen_tokens.append(assertion_token)
        if self.error:
            raise self.error
        return dict(self.claims or {})


@pytest.fixture
def clean_sso(monkeypatch):
    main.browser_session_store.clear()
    for var in (
        "PRAVESH_AUTH_API_URL",
        "AUTH_API_URL",
        "AUTH_SSO_LOGIN_URL",
        "PRAVESH_LOGIN_URL",
        "AUTH_SSO_LOGOUT_URL",
        "PRAVESH_LOGOUT_URL",
        "AUTH_SSO_REQUIRED_APP",
        "AUTH_SSO_ALLOW_IDP_ADMIN",
        "AUTH_SSO_ROLES_ENG_COMPANY_COM",
        "AUTH_COOKIE_SECURE",
        "AUTH_COOKIE_SAMESITE",
        "ENVIRONMENT",
        "APP_ENV",
        "MASTERDB_ENV",
    ):
        monkeypatch.delenv(var, raising=False)
    old_adapter = getattr(main.app.state, "masterdb_sso_adapter", None)
    main.app.state.masterdb_sso_adapter = None
    yield
    main.app.state.masterdb_sso_adapter = old_adapter
    main.browser_session_store.clear()


# ---------------------------------------------------------------------------
# 1. Fail-closed unconfigured SSO & URL safety
# ---------------------------------------------------------------------------


def test_sso_unconfigured_fails_closed(clean_sso):
    client = TestClient(main.app)
    status_res = client.get("/auth/sso/status")
    assert status_res.status_code == 200
    body = status_res.json()
    assert body["configured"] is False
    assert body["login_endpoint"] is None
    assert body["manual_token_entry_required"] is False

    login_res = client.get("/auth/sso/login", follow_redirects=False)
    assert login_res.status_code == 503

    cb_res = client.post("/auth/sso/callback", cookies={"blackhole_token": "abc"})
    assert cb_res.status_code == 503


@pytest.mark.parametrize(
    "raw_next,expected",
    [
        ("/live-datasets/registry", "/live-datasets/registry"),
        ("/earthquakes/map?mag=5", "/earthquakes/map?mag=5"),
        ("https://evil.example/steal", "/live-datasets/registry"),
        ("//evil.example/steal", "/live-datasets/registry"),
        ("/auth/sso/login", "/live-datasets/registry"),
        ("/auth/sso/callback?next=/", "/live-datasets/registry"),
        ("/auth/logout", "/live-datasets/registry"),
        ("/bad\r\nHeader: x", "/live-datasets/registry"),
        ("\\evil.example", "/live-datasets/registry"),
        ("", "/live-datasets/registry"),
    ],
)
def test_sanitize_next_path_prevents_open_redirects_and_loops(raw_next, expected):
    assert sanitize_next_path(raw_next) == expected


def test_sso_login_redirects_only_to_configured_url_with_safe_next(clean_sso, monkeypatch):
    monkeypatch.setenv("PRAVESH_AUTH_API_URL", "https://pravesh.company.example")
    monkeypatch.setenv("AUTH_SSO_LOGIN_URL", "https://pravesh.company.example/login")
    client = TestClient(main.app)

    status_res = client.get("/auth/sso/status")
    assert status_res.status_code == 200
    assert status_res.json()["configured"] is True

    res = client.get(
        "/auth/sso/login?next=https://evil.example/phish",
        follow_redirects=False,
    )
    assert res.status_code == 302
    loc = res.headers["location"]
    assert loc.startswith("https://pravesh.company.example/login?")
    assert "evil.example" not in loc
    assert "next=%2Flive-datasets%2Fregistry" in loc


# ---------------------------------------------------------------------------
# 2. Mocked Pravesh SSO callback, role escalation prevention, session & logout
# ---------------------------------------------------------------------------


def test_pravesh_adapter_honors_custom_required_app():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/me"
        assert request.headers.get("Cookie") == "blackhole_token=mock-assertion"
        return httpx.Response(
            200,
            json={
                "user": {
                    "user_id": "u-1",
                    "email": "eng@company.example",
                    "roles": ["engineer"],
                    "allowedApps": ["masterdb"],
                    "isGuest": False,
                }
            },
        )

    transport = httpx.MockTransport(handler)
    masterdb_adapter = HttpPraveshSSOAdapter(
        auth_api_url="https://pravesh.company.example",
        transport=transport,
        required_app="masterdb",
    )
    claims = masterdb_adapter.verify_sso_assertion("mock-assertion")
    assert claims["email"] == "eng@company.example"

    vajra_adapter = HttpPraveshSSOAdapter(
        auth_api_url="https://pravesh.company.example",
        transport=transport,
        required_app="vajra",
    )
    with pytest.raises(VajraAuthenticationError, match="vajra"):
        vajra_adapter.verify_sso_assertion("mock-assertion")


def test_sso_callback_sets_httponly_session_and_strips_untrusted_admin_roles(clean_sso):
    main.app.state.masterdb_sso_adapter = _MockPraveshAdapter(
        claims={
            "user_id": "u-42",
            "email": "eng@company.com",
            "roles": ["bhiv-admin", "admin", "operator", "reader"],
            "allowedApps": ["masterdb"],
        }
    )
    client = TestClient(main.app)
    res = client.post("/auth/sso/callback", cookies={"blackhole_token": "sso-assertion-1"})
    assert res.status_code == 200
    data = res.json()
    assert data["authenticated"] is True
    assert data["actor"] == "eng@company.com"
    assert "bhiv-admin" not in data["roles"]
    assert "admin" not in data["roles"]
    assert "operator" not in data["roles"]
    assert "reader" in data["roles"]
    assert "ecosystem-reader" in data["roles"]
    assert data["csrf_token"]

    set_cookies = res.headers.get_list("set-cookie")
    session_cookie_hdr = next(c for c in set_cookies if c.startswith(f"{SESSION_COOKIE_NAME}="))
    assert "httponly" in session_cookie_hdr.lower()
    assert "samesite=lax" in session_cookie_hdr.lower()

    session_id = res.cookies.get(SESSION_COOKIE_NAME)
    csrf_token = res.cookies.get(CSRF_COOKIE_NAME)
    assert session_id and csrf_token
    assert session_id.count(".") == 0  # Opaque random ID, not a JWT

    # Session lookup works
    sess_res = client.get("/auth/session")
    assert sess_res.status_code == 200
    assert sess_res.json()["actor"] == "eng@company.com"

    # Cookie-authenticated GET works on /live-datasets and returns availability flags
    live_res = client.get("/live-datasets")
    assert live_res.status_code == 200
    payload = live_res.json()
    assert payload["count"] > 0
    for item in payload["datasets"]:
        assert item["availability_status"] in {
            AVAILABILITY_DATA_AVAILABLE,
            AVAILABILITY_METADATA_ONLY,
            AVAILABILITY_ACCESS_RESTRICTED,
            AVAILABILITY_RETRIEVAL_UNAVAILABLE,
        }
        assert item["availability_label"]

    # CSRF enforced on unsafe cookie-authenticated methods
    no_csrf = client.post("/auth/logout")
    assert no_csrf.status_code == 403
    assert "DENY:CSRF_INVALID" in no_csrf.text

    bad_csrf = client.post("/auth/logout", headers={CSRF_HEADER_NAME: "wrong-token"})
    assert bad_csrf.status_code == 403

    # Valid CSRF allows request to pass CSRF gate; RBAC still blocks viewer from admin route (403)
    admin_attempt = client.post(
        "/packages/register",
        headers={CSRF_HEADER_NAME: csrf_token},
        json={
            "dataset_id": "ds-sec-sso",
            "dataset_version": "1.0.0",
            "schema_version": "1",
            "board": "test",
            "medium": "test",
            "language": "en",
            "owner": "test",
        },
    )
    assert admin_attempt.status_code == 403
    assert "DENY:INSUFFICIENT_ROLE" in admin_attempt.text

    # Logout revokes session server-side
    logout_res = client.post("/auth/logout", headers={CSRF_HEADER_NAME: csrf_token})
    assert logout_res.status_code == 200
    assert logout_res.json()["logged_out"] is True
    assert logout_res.json()["session_revoked"] is True

    after_logout = client.get("/auth/session", cookies={SESSION_COOKIE_NAME: session_id})
    assert after_logout.status_code == 401


def test_sso_get_callback_handles_cancellation_and_failure_without_loops(clean_sso):
    main.app.state.masterdb_sso_adapter = _MockPraveshAdapter(
        error=VajraAuthenticationError("invalid assertion")
    )
    client = TestClient(main.app)

    cancel_res = client.get(
        "/auth/sso/callback?error=access_denied&next=/earthquakes/map",
        follow_redirects=False,
    )
    assert cancel_res.status_code == 302
    assert cancel_res.headers["location"] == "/earthquakes/map?auth_error=cancelled_or_denied"

    fail_res = client.get(
        "/auth/sso/callback?next=/auth/sso/login",
        cookies={"blackhole_token": "bad"},
        follow_redirects=False,
    )
    assert fail_res.status_code == 302
    assert fail_res.headers["location"] == "/live-datasets/registry?auth_error=auth_failed"


def test_expired_browser_session_rejected():
    store = BrowserSessionStore(ttl_seconds=60)
    sess = store.create_session(actor="eng", roles=["viewer"], ttl_seconds=1, now=1000.0)
    assert store.get_session(sess.session_id, now=1000.5) is not None
    assert store.get_session(sess.session_id, now=1002.0) is None


def test_resolve_sso_roles_blocks_idp_privilege_escalation(clean_sso, monkeypatch):
    assert resolve_sso_roles("eng@company.com", ["bhiv-admin", "FOREST_OFFICER"]) == [
        "viewer",
        "ecosystem-reader",
    ]
    monkeypatch.setenv("AUTH_SSO_ROLES_ENG_COMPANY_COM", "operator,bcaes-editor")
    assert resolve_sso_roles("eng@company.com", ["viewer"]) == ["operator", "bcaes-editor"]


def test_cookie_settings_secure_in_production(clean_sso, monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("AUTH_COOKIE_SECURE", "false")
    cfg = get_cookie_settings()
    assert cfg["secure"] is True

    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("AUTH_COOKIE_SECURE", "false")
    monkeypatch.setenv("AUTH_COOKIE_SAMESITE", "none")
    dev_cfg = get_cookie_settings()
    assert dev_cfg["secure"] is False
    assert dev_cfg["samesite"] == "lax"


def test_bearer_auth_still_works_without_csrf_header(clean_sso):
    client = TestClient(main.app)
    headers = get_test_auth_headers(actor="test-viewer", roles=["viewer", "ecosystem-reader"])
    res = client.get("/auth/session", headers=headers)
    assert res.status_code == 200
    assert res.json()["actor"] == "test-viewer"
    assert res.json()["auth_method"] == "RS256"


# ---------------------------------------------------------------------------
# 3. Dataset availability classification
# ---------------------------------------------------------------------------


def test_classify_live_dataset_states():
    available = classify_live_dataset(
        {
            "status": "LIVE_VERIFIED",
            "record_count": 12,
            "observation_endpoint": "/earthquakes/usgs/observations",
        }
    )
    assert available["availability_status"] == AVAILABILITY_DATA_AVAILABLE
    assert available["can_preview"] is True
    assert available["can_download"] is True

    meta_only = classify_live_dataset(
        {
            "status": "STATIC_VERIFIED",
            "record_count": 0,
            "media_mode": "EXTERNAL_LINK_METADATA_ONLY",
            "manifest_endpoint": "/geospatial/terrain/manifest",
        }
    )
    assert meta_only["availability_status"] == AVAILABILITY_METADATA_ONLY
    assert meta_only["can_preview"] is False
    assert meta_only["can_download"] is False

    unavailable = classify_live_dataset(
        {
            "status": "BLOCKED",
            "record_count": 0,
            "observation_endpoint": "/traffic/tomtom/observations",
        }
    )
    assert unavailable["availability_status"] == AVAILABILITY_RETRIEVAL_UNAVAILABLE
    assert unavailable["can_preview"] is False

    restricted = classify_live_dataset(
        {
            "status": "LIVE_VERIFIED",
            "record_count": 50,
            "observation_endpoint": "/earthquakes/usgs/observations",
        },
        is_restricted=True,
    )
    assert restricted["availability_status"] == AVAILABILITY_ACCESS_RESTRICTED
    assert restricted["can_download"] is False


def test_classify_package_availability_states():
    assert (
        classify_package_availability("RETRIEVAL_READY", "CERTIFIED_RETRIEVABLE", ["query", "export", "stream"])[
            "availability_status"
        ]
        == AVAILABILITY_DATA_AVAILABLE
    )
    assert (
        classify_package_availability("CERTIFIED", None)["availability_status"] == AVAILABILITY_METADATA_ONLY
    )
    assert (
        classify_package_availability("VERIFIED", "NOT_RETRIEVABLE", ["reference"])["availability_status"]
        == AVAILABILITY_METADATA_ONLY
    )
    assert (
        classify_package_availability("DEPRECATED", "NOT_RETRIEVABLE", [])["availability_status"]
        == AVAILABILITY_RETRIEVAL_UNAVAILABLE
    )


# ---------------------------------------------------------------------------
# 4. Audit bug fixes & CORS safety
# ---------------------------------------------------------------------------


def test_opensky_dataset_detail_forwards_identity(clean_sso):
    client = TestClient(main.app)
    headers = get_test_auth_headers(actor="test-viewer", roles=["viewer"])
    res = client.get("/datasets/ds-gev-opensky-flights", headers=headers)
    assert res.status_code == 200
    assert res.json()["dataset_id"] == "ds-gev-opensky-flights"


def test_capability_access_respects_app_env_production(clean_sso, monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    main.app.dependency_overrides[main.get_identity] = lambda: main.AuthIdentity(
        actor="unverified-local",
        roles=["viewer"],
        is_tantra_verified=False,
    )
    try:
        client = TestClient(main.app)
        res = client.post(
            "/access/request",
            json={"application_id": "app-1", "capability_id": "cap-1", "purpose": "test"},
        )
        assert res.status_code == 403
        assert "verified" in res.text.lower()
    finally:
        main.app.dependency_overrides.pop(main.get_identity, None)


def test_wildcard_cors_never_enables_credentials(monkeypatch):
    import importlib

    monkeypatch.setenv("AUTH_COOKIE_CORS_ENABLED", "true")
    monkeypatch.delenv("CORS_ALLOWED_ORIGINS", raising=False)
    try:
        importlib.reload(main)
        assert main._allowed_origins == ["*"]
        assert main._allow_cors_credentials is False
    finally:
        monkeypatch.delenv("AUTH_COOKIE_CORS_ENABLED", raising=False)
        importlib.reload(main)


# ---------------------------------------------------------------------------
# 5. Upgraded in-repo frontend pages
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/live-datasets/registry", "/earthquakes/map"])
def test_frontend_pages_remove_manual_token_input_and_use_company_sso(path):
    client = TestClient(main.app)
    res = client.get(path)
    assert res.status_code == 200
    html = res.text
    assert 'id="token"' not in html
    assert "Bearer token" not in html
    assert "Sign in with company account" in html
    assert "/auth/sso/status" in html
    assert "/auth/session" in html
    assert "/auth/logout" in html
    assert "X-CSRF-Token" in html
    assert "same-origin" in html
