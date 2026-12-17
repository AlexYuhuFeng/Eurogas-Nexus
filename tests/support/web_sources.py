"""Reading the web client's source as text, for contract tests that check what it does.

The api store is ``stores/api.ts`` (creation and initial state) with its runtime helpers, state
type, store handle and action slices beside it (Wave 19B); a reading test checks the store as a
whole, whichever of those files a piece of it lives in.
"""

from __future__ import annotations

from pathlib import Path

WEB_SRC = Path(__file__).resolve().parents[2] / "clients" / "web" / "src"
_STORE_FILES = ("api.ts", "apiRuntime.ts", "apiState.ts", "apiStoreHandle.ts")


def read_store_source() -> str:
    """The api store's source: ``stores/api.ts`` and the modules split out of it."""

    stores = WEB_SRC / "stores"
    paths = [stores / name for name in _STORE_FILES]
    paths += sorted((stores / "slices").glob("*.ts"))
    return "\n".join(path.read_text(encoding="utf-8") for path in paths)


def read_client_source() -> str:
    """The api client's source: ``api/client.ts`` and the route-group modules its ``api`` object
    is built from (``deskApi.ts``, ``marketApi.ts``, ``requestParams.ts``, ...)."""

    api = WEB_SRC / "api"
    siblings = sorted(path for path in api.glob("*.ts") if path.name != "client.ts")
    return "\n".join(path.read_text(encoding="utf-8") for path in [api / "client.ts", *siblings])
