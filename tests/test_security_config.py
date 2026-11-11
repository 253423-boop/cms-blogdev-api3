import pytest
from pydantic import ValidationError

from app.core.config import GoogleSiteProperties, Settings


VALID_SERVICE_TOKEN = "a" * 43


def test_api3_service_token_cannot_be_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("API3_SERVICE_TOKEN", raising=False)

    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None)

    assert "Field required" in str(error.value)


@pytest.mark.parametrize("token", [None, "", "invalid", "a" * 42, "a" * 42 + "="])
def test_api3_service_token_is_required_and_validated_without_leaking_values(token: str | None) -> None:
    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None, api3_service_token=token)

    message = str(error.value)
    assert "API3_SERVICE_TOKEN debe ser un token opaco Base64URL" in message
    assert "input_value" not in message
    assert not token or token not in message


def test_api3_service_token_accepts_a_valid_isolated_value() -> None:
    settings = Settings(_env_file=None, api3_service_token=VALID_SERVICE_TOKEN)

    assert settings.api3_service_token.get_secret_value() == VALID_SERVICE_TOKEN


def test_debug_is_available_in_development_but_rejected_in_production() -> None:
    assert Settings(_env_file=None, app_env="development", debug=True).debug is True
    with pytest.raises(ValidationError, match="DEBUG debe ser false"):
        Settings(_env_file=None, app_env="production", debug=True)


@pytest.mark.parametrize("url", [
    "https://api1.example.test",
    "http://127.0.0.1:8000",
    "http://localhost:8000",
    "http://[::1]:8000",
])
def test_api1_base_url_allows_https_and_local_loopback(url: str) -> None:
    assert Settings(_env_file=None, api1_base_url=url).api1_base_url == url.rstrip("/")


@pytest.mark.parametrize("url", [
    "http://api1.example.test",
    "http://10.0.0.10:8000",
    "ftp://api1.example.test",
    "https://api1.example.test/path",
])
def test_api1_base_url_rejects_remote_http_and_invalid_origins(url: str) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, api1_base_url=url)


# ---------------------------------------------------------------------------
# GoogleSiteProperties: search_console_site_url validator
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("url, expected", [
    # Root HTTPS origins (original accepted cases — must still work)
    ("https://example.com", "https://example.com/"),
    ("https://example.com/", "https://example.com/"),
    # Subfolder URL-prefix properties as registered in Google Search Console
    # (e.g. GitHub Pages sites published under a user subdirectory)
    ("https://user.github.io/my-site/", "https://user.github.io/my-site/"),
    ("https://user.github.io/my-site", "https://user.github.io/my-site/"),
    # Uppercase host must be normalized to lowercase
    ("https://USER.GITHUB.IO/My-Site/", "https://user.github.io/My-Site/"),
    # sc-domain properties
    ("sc-domain:example.com", "sc-domain:example.com"),
    ("sc-domain:EXAMPLE.COM", "sc-domain:example.com"),
])
def test_gsc_site_url_accepts_valid_https_prefix_and_sc_domain_properties(
    url: str, expected: str
) -> None:
    props = GoogleSiteProperties(ga4_property_id="123456789", search_console_site_url=url)
    assert props.search_console_site_url == expected


@pytest.mark.parametrize("url", [
    # Non-HTTPS schemes
    "http://example.com/",
    "http://example.com/my-site/",
    # sc-domain without a domain
    "sc-domain:",
    # Other invalid formats
    "ftp://example.com/",
    "not-a-url",
    # Query strings and fragments are always rejected (at any path depth)
    "https://example.com/?q=1",
    "https://example.com/my-site/?q=1",
    "https://example.com/#section",
    "https://example.com/my-site/#section",
])
def test_gsc_site_url_rejects_invalid_schemes_fragments_and_query_strings(url: str) -> None:
    with pytest.raises(ValidationError):
        GoogleSiteProperties(ga4_property_id="123456789", search_console_site_url=url)
