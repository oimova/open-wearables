"""Tests for ZeppOAuth: authorize URL, token exchange, Bearer-refresh on a separate URL, user id."""

from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

import pytest

from app.config import settings
from app.schemas.model_crud.credentials import OAuthTokenResponse
from app.services.providers.zepp.oauth import ZeppOAuth

TOKEN_JSON = {"access_token": "acc", "refresh_token": "ref", "token_type": "Bearer", "expires_in": 43200}


@pytest.fixture
def oauth() -> ZeppOAuth:
    return ZeppOAuth(
        user_repo=MagicMock(),
        connection_repo=MagicMock(),
        provider_name="zepp",
        api_base_url="https://api-open.huami.com",
    )


def _ok(payload: dict) -> MagicMock:
    response = MagicMock()
    response.json.return_value = payload
    return response


def test_authorize_url_requests_access_and_refresh_tokens(oauth: ZeppOAuth) -> None:
    url, pkce = oauth._build_auth_url("state123")

    parts = urlsplit(url)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == "https://user.huami.com/oauth/index.html"
    query = parse_qs(parts.fragment.removeprefix("/?"))
    assert query["token"] == ["access", "refresh"]
    assert query["response_type"] == ["code"]
    assert query["state"] == ["state123"]
    assert query["scope"] == ["profile sport sportDetail activity sleep heartrate"]
    assert pkce is None


def test_token_exchange_posts_credentials_in_body(oauth: ZeppOAuth) -> None:
    with patch("httpx.post", return_value=_ok(TOKEN_JSON)) as post:
        token = oauth._exchange_token("the-code", None)

    assert token.refresh_token == "ref"
    assert post.call_args.args[0] == "https://auth.huami.com/oauth2/access_token"
    data = post.call_args.kwargs["data"]
    assert data["code"] == "the-code"
    assert data["grant_type"] == "authorization_code"
    assert "client_id" in data
    assert "client_secret" in data


def test_refresh_uses_bearer_refresh_token_on_refresh_url(oauth: ZeppOAuth) -> None:
    data, headers = oauth._prepare_refresh_request("old-refresh")

    assert oauth.refresh_url == "https://auth.huami.com/oauth2/refresh_token"
    assert headers["Authorization"] == "Bearer old-refresh"
    assert data["grant_type"] == "refresh_token"
    assert "refresh_token" not in data
    assert data["client_id"] == (settings.zepp_client_id or "")


def test_refresh_access_token_posts_to_refresh_url(oauth: ZeppOAuth) -> None:
    with patch("httpx.post", return_value=_ok(TOKEN_JSON)) as post:
        token = oauth.refresh_access_token(MagicMock(), MagicMock(), "old-refresh")

    assert token.access_token == "acc"
    assert post.call_args.args[0] == "https://auth.huami.com/oauth2/refresh_token"
    assert post.call_args.kwargs["headers"]["Authorization"] == "Bearer old-refresh"


def test_provider_user_id_comes_from_profile(oauth: ZeppOAuth) -> None:
    token = OAuthTokenResponse.model_validate(TOKEN_JSON)
    with patch("httpx.get", return_value=_ok({"userId": 1000000482, "nickName": "x"})) as get:
        info = oauth._get_provider_user_info(token, "internal-user")

    assert info == {"user_id": "1000000482", "username": None}
    assert get.call_args.args[0] == "https://api-open.huami.com/users/-/profile"
    assert get.call_args.kwargs["headers"] == {"Authorization": "Bearer acc"}
