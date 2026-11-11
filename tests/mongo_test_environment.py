"""Safety guard for MongoDB integration tests.

Integration tests must opt into this helper before connecting so they cannot
accidentally use the development MongoDB configuration.
"""

from pymongo.uri_parser import parse_uri

from app.core.config import Settings, get_settings


TEST_MONGODB_URI = "mongodb://127.0.0.1:27018/?directConnection=true"
TEST_MONGODB_DATABASE = "cms_blogdev_metrics_test"


def configure_isolated_mongo_test_environment(monkeypatch) -> Settings:
    """Set process-only MongoDB test settings and reject every other target."""

    monkeypatch.setenv("MONGODB_URI", TEST_MONGODB_URI)
    monkeypatch.setenv("MONGODB_DATABASE", TEST_MONGODB_DATABASE)
    monkeypatch.setenv("GOOGLE_SYNC_ENABLED", "false")
    get_settings.cache_clear()
    settings = Settings(_env_file=None)
    assert_isolated_mongo_test_target(settings)
    return settings


def assert_isolated_mongo_test_target(settings: Settings) -> None:
    """Fail closed unless the explicitly authorized temporary MongoDB target is used."""

    parsed = parse_uri(settings.mongodb_uri)
    if parsed["nodelist"] != [("127.0.0.1", 27018)]:
        raise RuntimeError("Las pruebas MongoDB requieren 127.0.0.1:27018 exclusivamente.")
    if settings.mongodb_database != TEST_MONGODB_DATABASE:
        raise RuntimeError("Las pruebas MongoDB requieren cms_blogdev_metrics_test exclusivamente.")
