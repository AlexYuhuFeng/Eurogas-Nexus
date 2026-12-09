"""Release-readiness contract tests."""

from eurogas_nexus.api.app import create_app
from eurogas_nexus.core.config import Settings


def test_release_profile_disables_docs_and_openapi() -> None:
    app = create_app(Settings(api_profile="release"))

    assert app.docs_url is None
    assert app.redoc_url is None
    assert app.openapi_url is None
