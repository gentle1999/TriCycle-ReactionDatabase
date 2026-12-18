import asyncio
import ssl
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlparse
from uuid import UUID

import pytest
from httpx import ASGITransport, AsyncClient
from starlette.requests import Request

from tests.config_helpers import application_settings, copied_application_settings
from tricycle_reaction_db.api import authentication as api_authentication
from tricycle_reaction_db.api.app import create_app
from tricycle_reaction_db.api.routes import auth as auth_routes
from tricycle_reaction_db.api.routes import uploads as upload_routes
from tricycle_reaction_db.application.dtos import (
    ArtifactPreview,
    ArtifactValidationResult,
    UploadBatchItemView,
    UploadBatchView,
)
from tricycle_reaction_db.application.services import (
    ArtifactContentService,
    ArtifactForbiddenError,
    AuthenticatedPrincipal,
    AuthenticationError,
    AuthenticationService,
)
from tricycle_reaction_db.application.services import authentication as authentication_module
from tricycle_reaction_db.application.services.artifact_uploads import (
    ArtifactUploadError,
    ArtifactUploadPayload,
    ArtifactUploadService,
)
from tricycle_reaction_db.application.services.upload_batches import (
    StagedUploadSubmission,
    UploadBatchLimitError,
    UploadBatchService,
)
from tricycle_reaction_db.domain.enums import (
    ArtifactIngestionStatus,
    ArtifactKind,
    ImportMaterializationStatus,
    ImportParseStatus,
    UploadBatchItemStatus,
    UploadBatchStatus,
)
from tricycle_reaction_db.domain.identity import DEVELOPMENT_USER_ID

PUBLIC_ARTIFACT_ID = UUID("00000000-0000-7000-8000-000000000601")
PROJECT_ARTIFACT_ID = UUID("00000000-0000-7000-8000-000000000602")
PUBLIC_PROJECT_ID = UUID("00000000-0000-7000-8000-000000000603")


def _staged_submission(
    files: list[ArtifactUploadPayload],
    *,
    project_id: UUID,
    artifact_kind: ArtifactKind,
    artifact_ids: list[UUID] | None = None,
) -> StagedUploadSubmission:
    now = datetime.now(UTC)
    batch_id = UUID("00000000-0000-7000-8000-000000000650")
    is_calculation = artifact_kind is ArtifactKind.CALCULATION_OUTPUT
    items = [
        UploadBatchItemView(
            id=UUID(int=0x650 + position),
            batch_id=batch_id,
            created_at=now,
            updated_at=now,
            client_file_id=UUID(int=0x750 + position),
            position=position,
            original_filename=file.filename,
            relative_path=file.relative_path or file.filename,
            size_bytes=(
                len(file.payload)
                if file.payload is not None
                else file.spool_path.stat().st_size
                if file.spool_path is not None
                else 0
            ),
            media_type=file.media_type,
            status=(
                UploadBatchItemStatus.STAGED if is_calculation else UploadBatchItemStatus.SUCCEEDED
            ),
            attempt_count=1,
            processing_attempt_count=0,
            content_sha256=None,
            expected_file_sha256=None,
            is_gaussian_log=False,
            parse_status=(
                ImportParseStatus.PENDING if is_calculation else ImportParseStatus.SUCCEEDED
            ),
            materialization_status=ImportMaterializationStatus.SUCCEEDED,
            artifact_file_id=(
                artifact_ids[position] if artifact_ids is not None else UUID(int=0x850 + position)
            ),
            ingestion_id=UUID(int=0x950 + position) if is_calculation else None,
            ingestion_status=ArtifactIngestionStatus.PENDING if is_calculation else None,
            error_code=None,
            error_message=None,
            metadata={},
        )
        for position, file in enumerate(files)
    ]
    batch = UploadBatchView(
        id=batch_id,
        created_at=now,
        updated_at=now,
        project_id=project_id,
        created_by_user_id=DEVELOPMENT_USER_ID,
        artifact_kind=artifact_kind,
        status=UploadBatchStatus.ACTIVE if is_calculation else UploadBatchStatus.COMPLETED,
        shared_metadata={},
        total_count=len(items),
        total_bytes=sum(item.size_bytes for item in items),
        succeeded_count=0 if is_calculation else len(items),
        failed_count=0,
        cancelled_count=0,
        uploading_count=0,
        staged_count=len(items) if is_calculation else 0,
        processing_count=0,
    )
    return StagedUploadSubmission(batch=batch, items=tuple(items))


async def _reject_authentication(_: str | None) -> None:
    raise AuthenticationError("Bearer access token required")


async def _optional_anonymous(authorization: str | None) -> None:
    if authorization is not None:
        raise AuthenticationError("invalid OIDC access token")


def test_production_oidc_discovery_is_validated_before_endpoints_are_used() -> None:
    settings = copied_application_settings(
        application_settings(
            _env_file=None,
            identity={
                "auth_mode": "oidc",
                "oidc_issuer": "https://identity.example.test",
                "oidc_audience": "reaction-database",
                "oidc_jwks_url": "https://identity.example.test/jwks.json",
            },
        ),
        runtime={"environment": "production"},
    )
    payload = {
        "issuer": "https://identity.example.test",
        "authorization_endpoint": "https://identity.example.test/authorize",
        "token_endpoint": "https://identity.example.test/token",
        "end_session_endpoint": "https://identity.example.test/logout",
        "code_challenge_methods_supported": ["S256"],
    }

    metadata = authentication_module._validated_oidc_metadata(payload, settings)

    assert metadata["token_endpoint"] == "https://identity.example.test/token"


@pytest.mark.parametrize(
    ("updates", "message"),
    [
        ({"issuer": "https://other.example.test"}, "issuer does not match"),
        ({"token_endpoint": "http://identity.example.test/token"}, "must use HTTPS"),
        ({"code_challenge_methods_supported": []}, "PKCE S256"),
    ],
)
def test_production_oidc_discovery_rejects_unsafe_metadata(
    updates: dict[str, object],
    message: str,
) -> None:
    settings = copied_application_settings(
        application_settings(
            _env_file=None,
            identity={
                "auth_mode": "oidc",
                "oidc_issuer": "https://identity.example.test",
                "oidc_audience": "reaction-database",
                "oidc_jwks_url": "https://identity.example.test/jwks.json",
            },
        ),
        runtime={"environment": "production"},
    )
    payload: dict[str, object] = {
        "issuer": "https://identity.example.test",
        "authorization_endpoint": "https://identity.example.test/authorize",
        "token_endpoint": "https://identity.example.test/token",
        "code_challenge_methods_supported": ["S256"],
        **updates,
    }

    with pytest.raises(AuthenticationError, match=message):
        authentication_module._validated_oidc_metadata(payload, settings)


@pytest.mark.parametrize(
    ("method", "path", "expected"),
    [
        ("GET", "/api/depictions/geometry/example.sdf", False),
        ("GET", "/api/depictions/geometry/example.mol", True),
        ("GET", "/api/depictions/topology/example.mol", True),
        ("GET", "/api/depictions/calculation-frame/example/transition-state.svg", True),
        ("POST", "/api/depictions/geometry/example.sdf", False),
        ("GET", "/api/logical-reactions", True),
        ("GET", "/api/workspace/reaction-profile-levels", True),
        ("POST", "/api/workspace/geometries", True),
        ("POST", "/api/workspace/topologies", True),
        ("POST", "/api/geometry_query_service/get_geometry", True),
        ("POST", "/api/reaction_command_service/create_logical_reaction", False),
    ],
)
def test_anonymous_principal_route_intent(
    method: str,
    path: str,
    expected: bool,
) -> None:
    request = Request({"type": "http", "method": method, "path": path, "headers": []})
    assert api_authentication._allows_anonymous_principal(request) is expected


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        ([("host", "remote.example.test:5173")], "http://remote.example.test:5173/reactions"),
        (
            [
                ("host", "127.0.0.1:8000"),
                ("x-forwarded-host", "remote.example.test"),
                ("x-forwarded-proto", "https"),
            ],
            "https://remote.example.test/reactions",
        ),
    ],
)
def test_development_frontend_redirect_uses_request_origin(
    monkeypatch: pytest.MonkeyPatch,
    headers: list[tuple[str, str]],
    expected: str,
) -> None:
    monkeypatch.setattr(auth_routes, "get_settings", lambda: application_settings(_env_file=None))
    request = Request(
        {
            "type": "http",
            "scheme": "http",
            "path": "/api/auth/login",
            "headers": [(name.encode(), value.encode()) for name, value in headers],
        }
    )

    assert auth_routes._frontend_url("/reactions", request) == expected


@pytest.mark.asyncio
async def test_development_login_redirect_is_relative(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(auth_routes, "get_settings", lambda: application_settings(_env_file=None))
    async with AsyncClient(
        transport=ASGITransport(app=create_app()),
        base_url="http://remote.example.test:5173",
        follow_redirects=False,
    ) as client:
        response = await client.get("/api/auth/login?return_to=%2Freactions")

    assert response.status_code == 303
    assert response.headers["location"] == "/login?development=1&redirect=%2Freactions"


@pytest.mark.asyncio
async def test_no_credentials_are_anonymous_in_both_modes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    development = application_settings(_env_file=None)
    monkeypatch.setattr(authentication_module, "get_settings", lambda: development)
    assert await AuthenticationService.authenticate_optional(None) is None
    with pytest.raises(AuthenticationError):
        await AuthenticationService.authenticate(None)
    with pytest.raises(AuthenticationError):
        await AuthenticationService.authenticate("Bearer invalid")
    token = "test-only-development-access-token"
    configured = application_settings(_env_file=None, identity={"development_access_token": token})
    monkeypatch.setattr(authentication_module, "get_settings", lambda: configured)
    principal = await AuthenticationService.authenticate(f"Bearer {token}")
    assert principal.user_id == DEVELOPMENT_USER_ID

    oidc = application_settings(
        _env_file=None,
        identity={
            "auth_mode": "oidc",
            "oidc_issuer": "https://identity.example.test",
            "oidc_audience": "reaction-database",
            "oidc_jwks_url": "https://identity.example.test/jwks.json",
        },
    )
    monkeypatch.setattr(authentication_module, "get_settings", lambda: oidc)
    assert await AuthenticationService.authenticate_optional(None) is None


@pytest.mark.asyncio
async def test_mcp_bearer_is_validated_before_development_shortcut(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    development = application_settings(_env_file=None)
    monkeypatch.setattr(authentication_module, "get_settings", lambda: development)
    expected = AuthenticatedPrincipal(
        user_id=DEVELOPMENT_USER_ID,
        display_name="Development User",
        primary_email="developer@localhost",
        is_service_account=False,
        issuer="urn:tricycle:development",
        subject="development-user",
    )

    async def authenticate_mcp(raw_token: str) -> AuthenticatedPrincipal:
        assert raw_token == "mcp_test-token"
        return expected

    monkeypatch.setattr(
        AuthenticationService,
        "authenticate_mcp_access_token",
        staticmethod(authenticate_mcp),
    )

    principal = await AuthenticationService.authenticate("Bearer mcp_test-token")
    assert principal == expected


@pytest.mark.asyncio
async def test_oidc_logout_url_uses_provider_end_session_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = application_settings(
        _env_file=None,
        identity={
            "auth_mode": "oidc",
            "oidc_issuer": "https://identity.example.test",
            "oidc_audience": "reaction-database",
            "oidc_jwks_url": "https://identity.example.test/jwks.json",
            "oidc_client_id": "reaction-client",
        },
    )
    monkeypatch.setattr(authentication_module, "get_settings", lambda: settings)

    async def metadata() -> dict[str, str]:
        return {"end_session_endpoint": "https://identity.example.test/logout"}

    monkeypatch.setattr(AuthenticationService, "oidc_metadata", staticmethod(metadata))
    result = await AuthenticationService.oidc_logout_url(
        post_logout_redirect_uri="https://app.example.test/account",
        id_token_hint="signed-id-token",
    )

    assert result is not None
    parsed = urlparse(result)
    assert parsed.path == "/logout"
    assert parse_qs(parsed.query) == {
        "client_id": ["reaction-client"],
        "id_token_hint": ["signed-id-token"],
        "post_logout_redirect_uri": ["https://app.example.test/account"],
    }


@pytest.mark.asyncio
async def test_oidc_authorization_url_requires_s256_pkce(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = application_settings(
        _env_file=None,
        identity={
            "auth_mode": "oidc",
            "oidc_issuer": "https://identity.example.test",
            "oidc_audience": "reaction-database",
            "oidc_jwks_url": "https://identity.example.test/jwks.json",
            "oidc_client_id": "reaction-client",
        },
    )
    monkeypatch.setattr(authentication_module, "get_settings", lambda: settings)

    async def metadata() -> dict[str, str]:
        return {"authorization_endpoint": "https://identity.example.test/authorize"}

    monkeypatch.setattr(AuthenticationService, "oidc_metadata", staticmethod(metadata))
    result = await AuthenticationService.oidc_authorization_url(
        state="state-value",
        nonce="nonce-value",
        code_challenge="challenge-value",
        redirect_uri="https://app.example.test/api/auth/callback",
    )

    assert parse_qs(urlparse(result).query) == {
        "client_id": ["reaction-client"],
        "code_challenge": ["challenge-value"],
        "code_challenge_method": ["S256"],
        "nonce": ["nonce-value"],
        "redirect_uri": ["https://app.example.test/api/auth/callback"],
        "response_type": ["code"],
        "scope": ["openid profile email"],
        "state": ["state-value"],
    }


@pytest.mark.asyncio
async def test_oidc_code_exchange_forwards_pkce_verifier(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = application_settings(
        _env_file=None,
        identity={
            "auth_mode": "oidc",
            "oidc_issuer": "https://identity.example.test",
            "oidc_audience": "reaction-database",
            "oidc_jwks_url": "https://identity.example.test/jwks.json",
            "oidc_client_id": "reaction-client",
            "oidc_client_secret": "client-secret",
        },
    )
    monkeypatch.setattr(authentication_module, "get_settings", lambda: settings)

    async def metadata() -> dict[str, str]:
        return {"token_endpoint": "https://identity.example.test/token"}

    monkeypatch.setattr(AuthenticationService, "oidc_metadata", staticmethod(metadata))
    monkeypatch.setattr(
        authentication_module,
        "_decode_oidc_token",
        lambda token, _settings: {"sub": token, "iss": settings.identity.oidc_issuer},
    )
    captured: dict[str, object] = {}

    class Response:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, str]:
            return {"access_token": "signed-access-token"}

    class Client:
        def __init__(self, **kwargs: object) -> None:
            captured["verify"] = kwargs.get("verify")
            return None

        async def __aenter__(self) -> "Client":
            return self

        async def __aexit__(self, *_: object) -> None:
            return None

        async def post(self, url: str, *, data: dict[str, str]) -> Response:
            captured["url"] = url
            captured["data"] = data
            return Response()

    monkeypatch.setattr(authentication_module.httpx, "AsyncClient", Client)
    claims, id_token = await AuthenticationService.exchange_oidc_code(
        code="one-time-code",
        code_verifier="pkce-verifier",
        redirect_uri="https://app.example.test/api/auth/callback",
    )

    assert id_token is None
    assert claims == {"sub": "signed-access-token", "iss": settings.identity.oidc_issuer}
    assert isinstance(captured.pop("verify"), ssl.SSLContext)
    assert captured == {
        "url": "https://identity.example.test/token",
        "data": {
            "grant_type": "authorization_code",
            "code": "one-time-code",
            "client_id": "reaction-client",
            "client_secret": "client-secret",
            "redirect_uri": "https://app.example.test/api/auth/callback",
            "code_verifier": "pkce-verifier",
        },
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "callback_query",
    [
        "error=access_denied",
        "state=state-without-code",
    ],
)
async def test_oidc_callback_failure_clears_one_time_state_cookie(
    monkeypatch: pytest.MonkeyPatch,
    callback_query: str,
) -> None:
    settings = application_settings(
        _env_file=None,
        identity={
            "auth_mode": "oidc",
            "oidc_issuer": "https://identity.example.test",
            "oidc_audience": "reaction-database",
            "oidc_jwks_url": "https://identity.example.test/jwks.json",
            "oidc_frontend_url": "https://app.example.test",
        },
    )
    monkeypatch.setattr(auth_routes, "get_settings", lambda: settings)

    async with AsyncClient(
        transport=ASGITransport(app=create_app()),
        base_url="http://test",
        follow_redirects=False,
        cookies={"tricycle_oidc_state": "one-time-state"},
    ) as client:
        response = await client.get(f"/api/auth/callback?{callback_query}")

    assert response.status_code == 303
    assert response.headers["location"].startswith("https://app.example.test/login?error=")
    state_cookie = next(
        value
        for value in response.headers.get_list("set-cookie")
        if value.startswith("tricycle_oidc_state=")
    )
    assert "Max-Age=0" in state_cookie


@pytest.mark.asyncio
async def test_oidc_logout_redirect_revokes_cookie_and_returns_to_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = application_settings(
        _env_file=None,
        identity={
            "auth_mode": "oidc",
            "oidc_issuer": "https://identity.example.test",
            "oidc_audience": "reaction-database",
            "oidc_jwks_url": "https://identity.example.test/jwks.json",
            "oidc_frontend_url": "https://app.example.test",
        },
    )
    revoked: list[str | None] = []

    async def revoke(raw_token: str | None) -> None:
        revoked.append(raw_token)

    async def logout_url(
        *,
        post_logout_redirect_uri: str,
        id_token_hint: str | None = None,
    ) -> str:
        assert post_logout_redirect_uri == "https://app.example.test/account"
        assert id_token_hint is None
        return "https://identity.example.test/logout?client_id=reaction-client"

    monkeypatch.setattr(auth_routes, "get_settings", lambda: settings)
    monkeypatch.setattr(AuthenticationService, "revoke_session", staticmethod(revoke))
    monkeypatch.setattr(AuthenticationService, "oidc_logout_url", staticmethod(logout_url))
    csrf_token = AuthenticationService.csrf_token("session-token")

    async with AsyncClient(
        transport=ASGITransport(app=create_app()),
        base_url="http://test",
        follow_redirects=False,
        cookies={
            settings.identity.session_cookie_name: "session-token",
            settings.identity.csrf_cookie_name: csrf_token,
        },
    ) as client:
        response = await client.get(
            f"/api/auth/logout?return_to=%2Faccount&csrf_token={csrf_token}"
        )

    assert response.status_code == 303
    assert (
        response.headers["location"]
        == "https://identity.example.test/logout?client_id=reaction-client"
    )
    assert revoked == ["session-token"]
    assert "Max-Age=0" in response.headers["set-cookie"]


def test_session_state_change_requires_bound_double_submit_csrf_token() -> None:
    settings = application_settings(_env_file=None)
    raw_session = "opaque-session"
    token = AuthenticationService.csrf_token(raw_session)

    missing = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/auth/sessions/revoke-all",
            "headers": [],
        }
    )
    valid = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/auth/sessions/revoke-all",
            "headers": [
                (b"cookie", f"{settings.identity.csrf_cookie_name}={token}".encode()),
                (settings.identity.csrf_header_name.encode(), token.encode()),
            ],
        }
    )

    assert "CSRF token is required" in (
        api_authentication._csrf_failure(missing, raw_session) or ""
    )
    assert api_authentication._csrf_failure(valid, raw_session) is None
    assert api_authentication._csrf_failure(valid, None) is None


@pytest.mark.asyncio
async def test_anonymous_user_can_preview_but_cannot_download_public_artifact(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def preview(artifact_id: UUID, **_: object) -> ArtifactPreview:
        assert artifact_id == PUBLIC_ARTIFACT_ID
        return ArtifactPreview(
            id=artifact_id,
            original_filename="public.log",
            media_type="text/plain",
            size_bytes=16,
            content_sha256="a" * 64,
            preview_text="Gaussian output\n",
            preview_bytes=16,
            truncated=False,
        )

    monkeypatch.setattr(AuthenticationService, "authenticate", _reject_authentication)
    monkeypatch.setattr(AuthenticationService, "authenticate_optional", _optional_anonymous)
    monkeypatch.setattr(ArtifactContentService, "preview", staticmethod(preview))

    async with AsyncClient(
        transport=ASGITransport(app=create_app()),
        base_url="http://test",
    ) as client:
        preview_response = await client.get(
            f"/api/artifacts/{PUBLIC_ARTIFACT_ID}/preview",
            params={"project_id": str(PUBLIC_PROJECT_ID)},
        )
        download_response = await client.get(
            f"/api/artifacts/{PUBLIC_ARTIFACT_ID}/download",
            params={"project_id": str(PUBLIC_PROJECT_ID)},
        )

    assert preview_response.status_code == 200
    assert preview_response.json()["preview_text"] == "Gaussian output\n"
    assert download_response.status_code == 401
    assert "content-disposition" not in download_response.headers


@pytest.mark.asyncio
async def test_anonymous_writes_downloads_and_management_require_credentials() -> None:
    routes = [
        ("POST", "/api/artifacts"),
        ("POST", "/api/artifacts/batch"),
        ("POST", "/api/upload-batches"),
        ("GET", "/api/workspace/uploads"),
        ("GET", "/api/workspace/catalog/uploads"),
        ("GET", "/api/projects"),
        ("PATCH", f"/api/projects/{PUBLIC_PROJECT_ID}"),
        ("DELETE", f"/api/artifacts/{PUBLIC_ARTIFACT_ID}"),
        ("POST", f"/api/artifacts/{PUBLIC_ARTIFACT_ID}/reparse"),
        ("GET", f"/api/artifacts/{PUBLIC_ARTIFACT_ID}/download"),
        ("POST", "/api/artifacts/batch-download"),
        ("POST", "/api/artifacts/batch-download/form"),
        ("GET", f"/api/scientific-arrays/{PUBLIC_ARTIFACT_ID}.npy"),
        ("GET", f"/api/depictions/geometry/{PUBLIC_ARTIFACT_ID}.sdf"),
        ("GET", f"/api/depictions/geometry/{PUBLIC_ARTIFACT_ID}.xyz"),
        ("GET", "/api/units-ts-datasets/download/test"),
        ("GET", "/api/units-ts-datasets/export.jsonl"),
        ("GET", "/api/mapped-reactions/transition-state-geometries/export.jsonl"),
        ("GET", "/api/mapped-reactions/thermodynamics/export.csv"),
        ("POST", "/api/mapped-reactions/thermodynamics/export.csv"),
        ("GET", "/api/workspace/export/units.jsonl"),
        ("POST", "/api/workspace/calculations.jsonl"),
        ("POST", "/api/workspace/export.csv"),
        ("POST", "/graphql"),
    ]
    async with AsyncClient(
        transport=ASGITransport(app=create_app()), base_url="http://test"
    ) as client:
        for method, path in routes:
            response = await client.request(method, path)
            assert response.status_code == 401, path


@pytest.mark.asyncio
async def test_anonymous_project_artifact_uses_not_found_semantics(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def forbidden(*_: object, **__: object) -> ArtifactPreview:
        raise ArtifactForbiddenError("authentication is required for project artifacts")

    monkeypatch.setattr(AuthenticationService, "authenticate", _reject_authentication)
    monkeypatch.setattr(AuthenticationService, "authenticate_optional", _optional_anonymous)
    monkeypatch.setattr(ArtifactContentService, "preview", staticmethod(forbidden))

    async with AsyncClient(
        transport=ASGITransport(app=create_app()),
        base_url="http://test",
    ) as client:
        response = await client.get(
            f"/api/artifacts/{PROJECT_ARTIFACT_ID}/preview",
            params={"project_id": str(PUBLIC_PROJECT_ID)},
        )

    assert response.status_code == 404
    assert response.json() == {"detail": "authentication is required for project artifacts"}


@pytest.mark.asyncio
async def test_protected_routes_and_invalid_tokens_still_require_authentication(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(AuthenticationService, "authenticate", _reject_authentication)
    monkeypatch.setattr(AuthenticationService, "authenticate_optional", _optional_anonymous)

    async with AsyncClient(
        transport=ASGITransport(app=create_app()),
        base_url="http://test",
    ) as client:
        protected = await client.get("/api/projects")
        invalid_public = await client.get(
            f"/api/artifacts/{PUBLIC_ARTIFACT_ID}/preview",
            headers={"Authorization": "Bearer invalid"},
        )

    assert protected.status_code == 401
    assert invalid_public.status_code == 401
    assert protected.headers["www-authenticate"] == "Bearer"


@pytest.mark.asyncio
@pytest.mark.usefixtures("authenticated_http")
async def test_authenticated_artifact_upload_uses_unified_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = UUID("00000000-0000-7000-8000-000000000201")
    artifact_id = UUID("00000000-0000-7000-8000-000000000603")

    async def create_and_stage(**values: object) -> StagedUploadSubmission:
        files = values["files"]
        assert isinstance(files, list)
        assert len(files) == 1
        upload = files[0]
        assert isinstance(upload, ArtifactUploadPayload)
        assert upload.payload == b"supporting data\n"
        assert upload.filename == "notes.txt"
        assert values["project_id"] == project_id
        assert values["user_id"] == DEVELOPMENT_USER_ID
        assert values["artifact_kind"] is ArtifactKind.AUXILIARY
        return _staged_submission(
            files,
            project_id=project_id,
            artifact_kind=ArtifactKind.AUXILIARY,
            artifact_ids=[artifact_id],
        )

    monkeypatch.setattr(UploadBatchService, "create_and_stage", staticmethod(create_and_stage))
    async with AsyncClient(
        transport=ASGITransport(app=create_app()),
        base_url="http://test",
    ) as client:
        response = await client.post(
            "/api/artifacts",
            data={"project_id": str(project_id), "artifact_kind": "auxiliary"},
            files={"file": ("notes.txt", b"supporting data\n", "text/plain")},
        )

    assert response.status_code == 202
    assert response.json()["batch"]["status"] == "completed"
    assert response.json()["item"]["artifact_file_id"] == str(artifact_id)
    assert response.json()["item"]["status"] == "succeeded"


@pytest.mark.asyncio
@pytest.mark.usefixtures("authenticated_http")
async def test_authenticated_artifact_uploads_are_processed_concurrently(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = UUID("00000000-0000-7000-8000-000000000201")
    release = asyncio.Event()
    active = 0
    peak = 0
    started = 0

    async def create_and_stage(**values: object) -> StagedUploadSubmission:
        nonlocal active, peak, started
        active += 1
        started += 1
        peak = max(peak, active)
        if started == 3:
            release.set()
        try:
            await asyncio.wait_for(release.wait(), timeout=1)
            files = values["files"]
            assert isinstance(files, list)
            return _staged_submission(
                files,
                project_id=project_id,
                artifact_kind=ArtifactKind.AUXILIARY,
            )
        finally:
            active -= 1

    monkeypatch.setattr(UploadBatchService, "create_and_stage", staticmethod(create_and_stage))
    async with AsyncClient(
        transport=ASGITransport(app=create_app()),
        base_url="http://test",
    ) as client:
        responses = await asyncio.gather(
            *(
                client.post(
                    "/api/artifacts",
                    data={"project_id": str(project_id), "artifact_kind": "auxiliary"},
                    files={"file": (f"parallel-{index}.txt", b"data", "text/plain")},
                )
                for index in range(3)
            )
        )

    assert [response.status_code for response in responses] == [202, 202, 202]
    assert peak == 3


@pytest.mark.asyncio
@pytest.mark.usefixtures("authenticated_http")
async def test_authenticated_batch_upload_preserves_each_raw_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = UUID("00000000-0000-7000-8000-000000000201")

    async def create_and_stage(**values: object) -> StagedUploadSubmission:
        files = values["files"]
        assert isinstance(files, list)
        assert [item.filename for item in files] == ["first.log", "second.orcaout"]
        assert [item.payload for item in files] == [None, None]
        spool_paths = [item.spool_path for item in files]
        assert all(path is not None for path in spool_paths)
        assert [path.read_bytes() for path in spool_paths if path is not None] == [
            b"gaussian\n",
            b"orca\n",
        ]
        return _staged_submission(
            files,
            project_id=project_id,
            artifact_kind=ArtifactKind.CALCULATION_OUTPUT,
        )

    monkeypatch.setattr(UploadBatchService, "create_and_stage", staticmethod(create_and_stage))
    async with AsyncClient(
        transport=ASGITransport(app=create_app()),
        base_url="http://test",
    ) as client:
        response = await client.post(
            "/api/artifacts/batch",
            data={"project_id": str(project_id)},
            files=[
                ("files", ("first.log", b"gaussian\n", "text/plain")),
                ("files", ("second.orcaout", b"orca\n", "text/plain")),
            ],
        )

    assert response.status_code == 202
    body = response.json()
    assert body["batch"]["total_count"] == 2
    assert body["batch"]["staged_count"] == 2
    assert [item["status"] for item in body["items"]] == ["staged", "staged"]


@pytest.mark.asyncio
@pytest.mark.usefixtures("authenticated_http")
async def test_oversized_file_does_not_reject_valid_batch_siblings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = UUID("00000000-0000-7000-8000-000000000201")
    settings = application_settings(
        _env_file=None,
        ingestion={"max_upload_bytes": 1024, "max_batch_files": 4, "max_batch_bytes": 2048},
    )
    monkeypatch.setattr(upload_routes, "get_settings", lambda: settings)

    async def create_and_stage(**values: object) -> StagedUploadSubmission:
        files = values["files"]
        assert isinstance(files, list)
        assert len(files) == 2
        valid, oversized = files
        assert isinstance(valid, ArtifactUploadPayload)
        assert valid.spool_path is not None
        assert valid.spool_path.read_bytes() == b"valid Gaussian payload\n"
        assert isinstance(oversized, ArtifactUploadPayload)
        assert oversized.payload is None
        assert oversized.spool_path is None
        assert oversized.declared_size_bytes == 1025
        assert oversized.error_code == "upload_file_too_large"
        assert values["project_id"] == project_id
        assert values["user_id"] == DEVELOPMENT_USER_ID

        staged = _staged_submission(
            files,
            project_id=project_id,
            artifact_kind=ArtifactKind.CALCULATION_OUTPUT,
        )
        accepted_item, rejected_item = staged.items
        rejected_item = rejected_item.model_copy(
            update={
                "size_bytes": oversized.declared_size_bytes,
                "status": UploadBatchItemStatus.FAILED,
                "parse_status": ImportParseStatus.FAILED,
                "materialization_status": ImportMaterializationStatus.FAILED,
                "artifact_file_id": None,
                "ingestion_id": None,
                "ingestion_status": None,
                "error_code": oversized.error_code,
                "error_message": oversized.error_message,
            }
        )
        batch = staged.batch.model_copy(
            update={
                "total_bytes": accepted_item.size_bytes + rejected_item.size_bytes,
                "staged_count": 1,
                "failed_count": 1,
            }
        )
        return StagedUploadSubmission(batch=batch, items=(accepted_item, rejected_item))

    monkeypatch.setattr(UploadBatchService, "create_and_stage", staticmethod(create_and_stage))
    async with AsyncClient(
        transport=ASGITransport(app=create_app()),
        base_url="http://test",
    ) as client:
        response = await client.post(
            "/api/artifacts/batch",
            data={"project_id": str(project_id)},
            files=[
                ("files", ("valid.log", b"valid Gaussian payload\n", "text/plain")),
                ("files", ("oversized.log", b"x" * 1025, "text/plain")),
            ],
        )

    assert response.status_code == 202
    body = response.json()
    assert body["batch"]["total_count"] == 2
    assert body["batch"]["staged_count"] == 1
    assert body["batch"]["failed_count"] == 1
    assert [item["status"] for item in body["items"]] == ["staged", "failed"]
    assert body["items"][1]["error_code"] == "upload_file_too_large"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("files", "max_batch_files", "max_batch_bytes", "expected_detail"),
    [
        (
            [
                ("files", ("one.log", b"a", "text/plain")),
                ("files", ("two.log", b"b", "text/plain")),
            ],
            1,
            2048,
            "file limit",
        ),
        (
            [
                ("files", ("one.log", b"a" * 700, "text/plain")),
                ("files", ("two.log", b"b" * 700, "text/plain")),
            ],
            4,
            1024,
            "byte limit",
        ),
        (
            [("files", ("one.log", b"a" * 1025, "text/plain"))],
            4,
            2048,
            "byte limit",
        ),
    ],
)
@pytest.mark.usefixtures("authenticated_http")
async def test_authenticated_batch_upload_rejects_resource_limits(
    monkeypatch: pytest.MonkeyPatch,
    files: list[tuple[str, tuple[str, bytes, str]]],
    max_batch_files: int,
    max_batch_bytes: int,
    expected_detail: str,
) -> None:
    settings = application_settings(
        _env_file=None,
        ingestion={
            "max_upload_bytes": 1024,
            "max_batch_files": max_batch_files,
            "max_batch_bytes": max_batch_bytes,
        },
    )
    monkeypatch.setattr(upload_routes, "get_settings", lambda: settings)

    async def fail_if_called(**_: object) -> StagedUploadSubmission:
        raise AssertionError("resource-rejected batch reached the upload service")

    monkeypatch.setattr(UploadBatchService, "create_and_stage", staticmethod(fail_if_called))
    async with AsyncClient(
        transport=ASGITransport(app=create_app()),
        base_url="http://test",
    ) as client:
        response = await client.post(
            "/api/artifacts/batch",
            data={"project_id": str(UUID("00000000-0000-7000-8000-000000000201"))},
            files=files,
        )

    assert response.status_code == 413
    assert expected_detail in response.json()["detail"]
    assert response.headers["X-Upload-Rejection-Stage"] == "preflight"


@pytest.mark.asyncio
@pytest.mark.usefixtures("authenticated_http")
async def test_batch_route_preserves_service_level_limit_as_http_413(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def reject_after_route_preflight(**_: object) -> StagedUploadSubmission:
        raise UploadBatchLimitError("upload batch exceeds the service byte limit")

    monkeypatch.setattr(UploadBatchService, "create_and_stage", reject_after_route_preflight)
    async with AsyncClient(
        transport=ASGITransport(app=create_app()),
        base_url="http://test",
    ) as client:
        response = await client.post(
            "/api/artifacts/batch",
            data={"project_id": "00000000-0000-7000-8000-000000000201"},
            files=[("files", ("one.log", b"a", "text/plain"))],
        )

    assert response.status_code == 413
    assert response.json() == {"detail": "upload batch exceeds the service byte limit"}


@pytest.mark.asyncio
@pytest.mark.usefixtures("authenticated_http")
async def test_batch_route_returns_processing_error_as_http_422(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def reject_after_route_preflight(**_: object) -> StagedUploadSubmission:
        raise ArtifactUploadError("one calculation file could not be parsed")

    monkeypatch.setattr(UploadBatchService, "create_and_stage", reject_after_route_preflight)
    async with AsyncClient(
        transport=ASGITransport(app=create_app()),
        base_url="http://test",
    ) as client:
        response = await client.post(
            "/api/artifacts/batch",
            data={"project_id": "00000000-0000-7000-8000-000000000201"},
            files=[("files", ("one.log", b"a", "text/plain"))],
        )

    assert response.status_code == 422
    assert response.json() == {"detail": "one calculation file could not be parsed"}


@pytest.mark.asyncio
@pytest.mark.usefixtures("authenticated_http")
async def test_authenticated_validate_does_not_require_an_import(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = UUID("00000000-0000-7000-8000-000000000201")

    async def validate(**values: object) -> ArtifactValidationResult:
        assert values["payload"] == b"orca output\n"
        assert values["filename"] == "calculation.orcaout"
        assert values["project_id"] == project_id
        assert values["user_id"] == DEVELOPMENT_USER_ID
        return ArtifactValidationResult(
            filename="calculation.orcaout",
            source_format="orcaout",
            source_frame_count=1,
            transition_state_frame_count=0,
            successful_inference_count=0,
            failed_inference_count=0,
            inferences=[],
        )

    monkeypatch.setattr(ArtifactUploadService, "validate", staticmethod(validate))
    async with AsyncClient(
        transport=ASGITransport(app=create_app()),
        base_url="http://test",
    ) as client:
        response = await client.post(
            "/api/artifacts/validate",
            data={"project_id": str(project_id)},
            files={"file": ("calculation.orcaout", b"orca output\n", "text/plain")},
        )

    assert response.status_code == 200
    assert response.json()["source_format"] == "orcaout"
    assert response.json()["source_frame_count"] == 1


@pytest.mark.asyncio
@pytest.mark.usefixtures("authenticated_http")
async def test_authenticated_reparse_uses_stored_artifact_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    artifact_id = UUID("00000000-0000-7000-8000-000000000603")

    async def enqueue_reparse(*args: object, **values: object) -> StagedUploadSubmission:
        assert args == (artifact_id,)
        assert values == {"user_id": DEVELOPMENT_USER_ID}
        return _staged_submission(
            [
                ArtifactUploadPayload(
                    filename="calculation.log",
                    media_type="application/octet-stream",
                    payload=b"already stored",
                )
            ],
            project_id=PUBLIC_PROJECT_ID,
            artifact_kind=ArtifactKind.CALCULATION_OUTPUT,
            artifact_ids=[artifact_id],
        )

    monkeypatch.setattr(UploadBatchService, "enqueue_reparse", staticmethod(enqueue_reparse))
    async with AsyncClient(
        transport=ASGITransport(app=create_app()),
        base_url="http://test",
    ) as client:
        response = await client.post(f"/api/artifacts/{artifact_id}/reparse")

    assert response.status_code == 202
    assert response.json()["item"]["artifact_file_id"] == str(artifact_id)
    assert response.json()["item"]["status"] == "staged"
