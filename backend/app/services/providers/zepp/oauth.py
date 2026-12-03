from typing import Any
from urllib.parse import urlencode

import httpx

from app.config import settings
from app.schemas.auth import AuthenticationMethod
from app.schemas.enums import ProviderName
from app.schemas.model_crud.credentials import (
    OAuthTokenResponse,
    ProviderCredentials,
    ProviderEndpoints,
)
from app.services.providers.templates.base_oauth import BaseOAuthTemplate


class ZeppOAuth(BaseOAuthTemplate):
    """Zepp (Amazfit) OAuth 2.0 implementation (official Zepp Web API)."""

    use_pkce: bool = False
    auth_method: AuthenticationMethod = AuthenticationMethod.BODY

    @property
    def endpoints(self) -> ProviderEndpoints:
        return ProviderEndpoints(
            authorize_url=settings.zepp_authorize_url,
            token_url=f"{settings.zepp_auth_url}/oauth2/access_token",
        )

    @property
    def credentials(self) -> ProviderCredentials:
        return ProviderCredentials(
            client_id=settings.zepp_client_id or "",
            client_secret=(settings.zepp_client_secret.get_secret_value() if settings.zepp_client_secret else ""),
            redirect_uri=settings.oauth_redirect_uri(ProviderName.ZEPP),
            default_scope=settings.zepp_default_scope,
        )

    def _build_auth_url(self, state: str) -> tuple[str, dict[str, Any] | None]:
        # Zepp only returns a refresh token when both `token=access` and `token=refresh` are requested.
        params = [
            ("client_id", self.credentials.client_id),
            ("redirect_uri", self.credentials.redirect_uri),
            ("response_type", "code"),
            ("token", "access"),
            ("token", "refresh"),
            ("state", state),
            ("scope", self.credentials.default_scope),
        ]
        return f"{self.endpoints.authorize_url}#/?{urlencode(params)}", None

    def _prepare_refresh_request(self, refresh_token: str) -> tuple[dict, dict]:
        # Zepp expects the refresh token as the Bearer credential, not in the body.
        data = {
            "grant_type": "refresh_token",
            "client_id": self.credentials.client_id,
            "client_secret": self.credentials.client_secret,
        }
        headers = {
            "Authorization": f"Bearer {refresh_token}",
            "Content-Type": "application/x-www-form-urlencoded",
        }
        return data, headers

    @property
    def refresh_url(self) -> str:
        return f"{settings.zepp_auth_url}/oauth2/refresh_token"

    def _get_provider_user_info(self, token_response: OAuthTokenResponse, user_id: str) -> dict[str, str | None]:
        """Fetches the Zepp userId from the profile endpoint."""
        try:
            response = httpx.get(
                f"{settings.zepp_api_url}/users/-/profile",
                headers={"Authorization": f"Bearer {token_response.access_token}"},
                timeout=30.0,
            )
            response.raise_for_status()
            provider_user_id = response.json().get("userId")
            return {"user_id": str(provider_user_id) if provider_user_id is not None else None, "username": None}
        except Exception:
            return {"user_id": None, "username": None}
