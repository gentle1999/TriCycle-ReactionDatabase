"""HTTP authentication middleware and FastAPI principal dependency."""

from __future__ import annotations

import hmac
import re
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import HTTPException, Request, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse, Response

from tricycle_reaction_db.application.services.authentication import (
    AuthenticatedPrincipal,
    AuthenticationError,
    AuthenticationService,
    reset_current_principal,
    reset_request_context_active,
    set_current_principal,
    set_request_context_active,
)
from tricycle_reaction_db.core.config import get_settings

_PUBLIC_PATHS = {
    "/docs",
    "/docs/oauth2-redirect",
    "/openapi.json",
    "/redoc",
    "/internal/metrics",
    "/api/auth/config",
    "/api/auth/login",
    "/api/auth/callback",
}
# Only browser catalogue operations may run without credentials. In particular,
# a GET may stream a download, and several read-only filters use a POST body.
_CATALOG_GET_PATH = re.compile(
    r"/api/(?:"
    r"workspace/(?:projects|totals|reaction-profile-levels|(?:catalog|sources)/(?:artifacts|frames|geometries|topologies|reactions|mapped-reactions)(?:/[^/]+)?)"
    r"|artifacts(?:/[^/]+(?:/preview)?)?"
    r"|(?:logical-reactions|calculation-frames)(?:/[^/]+)?"
    r"|mapped-reactions(?:/thermodynamics/statistics|/[^/]+(?:/(?:thermodynamics|energy-profile))?)?"
    r"|topologies|scientific-arrays/[^/]+/preview"
    r"|depictions/(?:reaction\.svg|topology/[^/]+\.(?:svg|mol)|geometry/[^/]+\.(?:svg|mol)"
    r"|calculation-frame/[^/]+/transition-state(?:\.svg|/(?:negative|center|positive)\.mol))"
    r")"
)
_CATALOG_POST_PATHS = {
    "/api/workspace/reactions",
    "/api/workspace/geometries",
    "/api/workspace/topologies",
    "/api/workspace/artifacts",
    "/api/workspace/statistics",
    "/api/mapped-reactions/thermodynamics/statistics",
    "/api/formulas/search",
    "/api/topologies/search",
    "/api/chemistry/representations",
    "/api/chemistry/reactions",
    "/api/chemistry/reactions/validate",
    "/api/logical_reaction_query_service/list_logical_reactions",
    "/api/geometry_query_service/list_geometries",
    "/api/geometry_query_service/get_geometry",
    "/api/molecular_topology_detail_query_service/get_topology",
    "/api/transition_state_inference_query_service/list_transition_state_inferences",
    "/api/parse_revision_query_service/list_parse_revisions",
}
_CSRF_FORM_PATHS = {"/api/artifacts/batch-download/form", "/api/workspace/calculations.jsonl"}
_bearer_scheme = HTTPBearer(auto_error=False)
BearerCredential = Annotated[
    HTTPAuthorizationCredentials | None,
    Security(_bearer_scheme),
]


def _is_public_request(request: Request) -> bool:
    return (
        request.method == "OPTIONS"
        or request.url.path in _PUBLIC_PATHS
        or (request.method == "GET" and request.url.path == "/api/auth/logout")
        or request.url.path.startswith("/health/")
    )


def _allows_anonymous_principal(request: Request) -> bool:
    if request.method == "POST":
        return request.url.path in _CATALOG_POST_PATHS
    return request.method == "GET" and _CATALOG_GET_PATH.fullmatch(request.url.path) is not None


def _is_mcp_request(request: Request) -> bool:
    return request.url.path == "/mcp" or request.url.path.startswith("/mcp/")


def _csrf_failure(
    request: Request,
    raw_session_token: str | None,
    *,
    submitted_token: str | None = None,
) -> str | None:
    if request.method not in {"POST", "PUT", "PATCH", "DELETE"}:
        return None
    if raw_session_token is None or request.headers.get("authorization") is not None:
        return None
    settings = get_settings()
    cookie_token = request.cookies.get(settings.identity.csrf_cookie_name)
    header_token = (
        request.headers.get(settings.identity.csrf_header_name)
        if submitted_token is None
        else submitted_token
    )
    expected = AuthenticationService.csrf_token(raw_session_token)
    if cookie_token is None or header_token is None:
        return "CSRF token is required for session-authenticated state changes"
    if not (
        hmac.compare_digest(cookie_token, header_token)
        and hmac.compare_digest(cookie_token, expected)
    ):
        return "CSRF token is invalid"
    return None


async def _csrf_failure_for_request(
    request: Request,
    raw_session_token: str | None,
) -> str | None:
    """Validate the header token, or the hidden token used by native forms.

    A browser form cannot set a custom HTTP header.  The archive download form
    therefore submits the same double-submit token as a URL-encoded field;
    only the explicitly registered form endpoints are allowed to use this
    fallback.  Multipart uploads continue to use the header path and are not
    parsed in middleware.
    """

    settings = get_settings()
    submitted_token: str | None = None
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if (
        request.url.path in _CSRF_FORM_PATHS
        and content_type == "application/x-www-form-urlencoded"
        and request.headers.get(settings.identity.csrf_header_name) is None
    ):
        # Cache the URL-encoded body for the downstream FastAPI form dependency.
        await request.body()
        form = await request.form()
        value = form.get(settings.identity.csrf_header_name)
        if isinstance(value, str):
            submitted_token = value
    return _csrf_failure(request, raw_session_token, submitted_token=submitted_token)


class AuthenticationMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        if _is_public_request(request):
            return await call_next(request)
        authorization = request.headers.get("authorization")
        session_token = request.cookies.get(get_settings().identity.session_cookie_name)
        csrf_error = await _csrf_failure_for_request(request, session_token)
        if csrf_error is not None:
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={"detail": csrf_error},
            )
        try:
            if (
                authorization is not None
                and authorization.removeprefix("Bearer ").lstrip().startswith("mcp_")
                and not _is_mcp_request(request)
            ):
                raise AuthenticationError("MCP access token may only be used with /mcp/")
            if _allows_anonymous_principal(request):
                principal = (
                    await AuthenticationService.authenticate_optional(authorization)
                    if session_token is None
                    else await AuthenticationService.authenticate_optional(
                        authorization,
                        session_token,
                    )
                )
            else:
                principal = (
                    await AuthenticationService.authenticate(authorization)
                    if session_token is None
                    else await AuthenticationService.authenticate(
                        authorization,
                        session_token=session_token,
                    )
                )
        except AuthenticationError as error:
            response = JSONResponse(
                status_code=status.HTTP_401_UNAUTHORIZED,
                content={"detail": str(error)},
                headers={"WWW-Authenticate": "Bearer"},
            )
            # The browser probes /me before browsing. An expired session must
            # not keep breaking its subsequent anonymous catalogue requests.
            if authorization is None and session_token and request.url.path == "/api/auth/me":
                identity = get_settings().identity
                response.delete_cookie(identity.session_cookie_name, path="/")
                response.delete_cookie(identity.csrf_cookie_name, path="/")
            return response
        request.state.principal = principal
        request_context_token = set_request_context_active()
        context_token = set_current_principal(principal)
        try:
            return await call_next(request)
        finally:
            reset_current_principal(context_token)
            reset_request_context_active(request_context_token)


def get_authenticated_principal(
    request: Request,
    _: BearerCredential,
) -> AuthenticatedPrincipal:
    principal = getattr(request.state, "principal", None)
    if not isinstance(principal, AuthenticatedPrincipal):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return principal


def get_optional_principal(
    request: Request,
    _: BearerCredential,
) -> AuthenticatedPrincipal | None:
    principal = getattr(request.state, "principal", None)
    return principal if isinstance(principal, AuthenticatedPrincipal) else None


__all__ = [
    "AuthenticationMiddleware",
    "get_authenticated_principal",
    "get_optional_principal",
]
