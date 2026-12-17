"""Shared test fixtures.

- The public API token env var is configured for the whole session so release
  profile tests exercise the authenticated path; individual tests may override
  it locally.
- ``tmp_path`` is replaced with a sandbox-safe implementation: this environment
  denies enumeration of directories created with mode 0o700 (the mode pytest's
  own temp machinery uses), so fixtures are created with default permissions
  under a pre-existing enumerable workspace directory.
"""

from __future__ import annotations

import functools
import os
import shutil
import socket
import uuid
from pathlib import Path

# Reproducible floating point for the numerical golden tests, set before NumPy loads:
# OpenBLAS picks CPU-specific kernels (SkylakeX on AVX-512, Haswell on AVX2) whose
# least-squares results differ in the last bits, which changes full-precision evidence
# hashes. The golden values are Haswell's; an explicit environment value still wins.
os.environ.setdefault("OPENBLAS_CORETYPE", "Haswell")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
# Warm views keep a read's result in the process between requests (application/warm_views.py):
# a suite that changes rows directly between two reads would be answered from before. Off for
# the suite; its own tests switch it on.
os.environ.setdefault("EUROGAS_NEXUS_WARM_VIEWS", "off")
# No test asks a public time server for the time; the clock check's own tests use a local one.
os.environ.setdefault("EUROGAS_NEXUS_NTP_SERVER", "off")
# The scheduler's publication watch reads public web pages; tests never touch the network.
os.environ.setdefault("EUROGAS_NEXUS_PUBLICATION_WATCH", "off")
# The scheduler's news poll reads public feeds; its own tests pass a fetcher.
os.environ.setdefault("EUROGAS_NEXUS_NEWS_POLL", "off")

# Git exports repository-local variables (GIT_DIR, GIT_INDEX_FILE, ...) to the hooks it runs, and
# the pre-push hook runs this suite. A test that starts git in a scratch directory would then act
# on the pushing repository: from a linked worktree, `git init` in tmp_path rewrote its shared
# config as bare. No test needs them; tests/unit/test_git_env_isolation.py holds this.
GIT_LOCAL_ENV_VARS = (
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_CONFIG",
    "GIT_CONFIG_PARAMETERS",
    "GIT_CONFIG_COUNT",
    "GIT_OBJECT_DIRECTORY",
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_IMPLICIT_WORK_TREE",
    "GIT_GRAFT_FILE",
    "GIT_INDEX_FILE",
    "GIT_NO_REPLACE_OBJECTS",
    "GIT_REPLACE_REF_BASE",
    "GIT_PREFIX",
    "GIT_INTERNAL_SUPER_PREFIX",
    "GIT_SHALLOW_FILE",
    "GIT_COMMON_DIR",
)
for _name in GIT_LOCAL_ENV_VARS:
    os.environ.pop(_name, None)

import pytest  # noqa: E402

_TMP_ROOT = Path(os.environ.get("EUROGAS_NEXUS_TEST_TMP_ROOT", ".tmp_work")).resolve()


@pytest.fixture(scope="session", autouse=True)
def _public_api_token_env() -> None:
    """Pin the deployment token the suite presents, whatever the machine happens to configure.

    ``setdefault`` was enough while no profile installed the token gate in development; now that
    every profile identifies its callers (owner decision D1) the suites that present a token *are*
    testing the gate, and an ambient token from a developer's shell or a CI job would make their
    hardcoded value invalid - a wall of 403s that says nothing about the change under test. This is
    the same protection ``_no_ambient_runtime_store`` gives the database URL, for the same reason.

    A test that needs a different value (or none) still wins: ``monkeypatch`` runs after this
    fixture.
    """

    os.environ["EUROGAS_NEXUS_PUBLIC_API_TOKEN"] = "test-public-api-token"


@pytest.fixture(autouse=True)
def _development_clients_present_the_deployment_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Make the suite act as a caller, because every profile now identifies its callers.

    Owner decision **D1** installs authentication in every route profile: a request that presents
    nothing is refused with 401 instead of silently resolving to the compatibility principal. Every
    test that exercises *business* behaviour would therefore answer 401 for a reason it is not
    testing, which is what made the first attempt at this change look far larger than it is.

    Those tests were already acting as the compatibility principal - the development profile used to
    attach it to any request - so the faithful harness is the documented SDK/CLI caller: the
    deployment token, presented as a header. Nothing about the principal, its data scopes or the
    row filtering they produce changes; only the credential the request carries does.

    Scope, deliberately narrow:

    * **development and internal profiles only.** Release clients in the suite are built to test the
      gate itself, and they present their own credentials (or assert the refusal of none), so
      injecting here would rewrite the tests that define the posture.
    * **never over an explicit credential.** A client built with an identity header, an OIDC token,
      a session cookie, its own API key or the internal token is left exactly as it is.
    * **opt out per test** with ``monkeypatch.setenv("EUROGAS_NEXUS_TEST_ANONYMOUS", "1")`` before
      building the client, for the tests that assert what an anonymous caller gets.
    """

    from starlette.testclient import TestClient

    original_init = TestClient.__init__

    def patched_init(self, app, *args, **kwargs):  # type: ignore[no-untyped-def]
        headers = dict(kwargs.get("headers") or {})
        profile = getattr(getattr(app, "state", None), "route_profile", None)
        anonymous_requested = os.environ.get("EUROGAS_NEXUS_TEST_ANONYMOUS", "") == "1"
        credential_present = any(
            key.lower()
            in {
                "authorization",
                "x-eurogas-api-key",
                "x-eurogas-identity",
                "x-eurogas-oidc-access-token",
                "x-eurogas-internal-token",
            }
            for key in headers
        )
        if (
            getattr(profile, "name", "") in {"development", "internal"}
            and not anonymous_requested
            and not credential_present
            and os.environ.get("EUROGAS_NEXUS_PUBLIC_API_TOKEN")
        ):
            headers.setdefault("X-Eurogas-Api-Key", os.environ["EUROGAS_NEXUS_PUBLIC_API_TOKEN"])
            kwargs["headers"] = headers
        original_init(self, app, *args, **kwargs)

    monkeypatch.setattr(TestClient, "__init__", patched_init)


def pytest_configure(config) -> None:  # type: ignore[no-untyped-def]
    config.addinivalue_line(
        "markers",
        "deferred_capabilities: serve the deferred capabilities' routes (design basis 2, I.3) "
        "for this test; they are off by default (EUROGAS_NEXUS_DEFERRED_CAPABILITIES).",
    )
    config.addinivalue_line(
        "markers",
        "allow_network: this test may open connections beyond the loopback interface. No test in "
        "CI should need it; a provider call is faked or served on 127.0.0.1.",
    )


class NetworkBlockedError(ConnectionRefusedError):
    """A test tried to reach a host beyond the loopback interface."""


class NameResolutionBlockedError(socket.gaierror):
    """A test tried to resolve a host name other than localhost (what an offline machine shows)."""


def _loopback(address: object) -> bool:
    if not isinstance(address, tuple) or not address:
        return True  # AF_UNIX paths and other non-IP families stay on the machine
    host = address[0]
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    if not isinstance(host, str):
        return False
    if host.lower() in {"localhost", "localhost.localdomain", ""}:
        return True
    import ipaddress

    try:
        ip = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return False  # a host name other than localhost needs DNS and the network
    return ip.is_loopback or ip.is_unspecified


@pytest.fixture(autouse=True)
def _no_network_beyond_loopback(request, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Refuse every connection beyond 127.0.0.1/::1, and every name lookup beyond localhost,
    unless the test is marked allow_network.

    A test that reaches a public host depends on that host and on the network being there, and
    can spend a key or leak data; it is refused with NetworkBlockedError, an OSError, so the
    code under test sees what an offline machine would show.
    """

    if request.node.get_closest_marker("allow_network"):
        return
    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex

    def _refuse(address: object) -> None:
        raise NetworkBlockedError(
            f"tests may not connect beyond the loopback interface (tried {address!r}); fake the "
            "provider or serve it on 127.0.0.1, or mark the test allow_network"
        )

    def guarded_connect(self, address):  # type: ignore[no-untyped-def]
        if self.family in (socket.AF_INET, socket.AF_INET6) and not _loopback(address):
            _refuse(address)
        return original_connect(self, address)

    def guarded_connect_ex(self, address):  # type: ignore[no-untyped-def]
        if self.family in (socket.AF_INET, socket.AF_INET6) and not _loopback(address):
            _refuse(address)
        return original_connect_ex(self, address)

    original_getaddrinfo = socket.getaddrinfo
    original_gethostbyname = socket.gethostbyname

    def _local_name(host: object) -> bool:
        if host is None:
            return True  # getaddrinfo(None, port): the wildcard address, for a server to bind
        if isinstance(host, bytes):
            host = host.decode("ascii", "replace")
        if isinstance(host, str):
            import ipaddress

            try:
                ipaddress.ip_address(host.split("%", 1)[0])
            except ValueError:
                pass
            else:
                return True  # a literal address needs no DNS; connect() decides whether it is local
        return _loopback((host,))

    def _refuse_name(host: object) -> None:
        raise NameResolutionBlockedError(
            socket.EAI_NONAME,
            f"tests may not resolve host names beyond localhost (tried {host!r}); fake the "
            "provider or serve it on 127.0.0.1, or mark the test allow_network",
        )

    def guarded_getaddrinfo(host, *args, **kwargs):  # type: ignore[no-untyped-def]
        if not _local_name(host):
            _refuse_name(host)
        return original_getaddrinfo(host, *args, **kwargs)

    def guarded_gethostbyname(host):  # type: ignore[no-untyped-def]
        if not _local_name(host):
            _refuse_name(host)
        return original_gethostbyname(host)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", guarded_connect_ex)
    monkeypatch.setattr(socket, "getaddrinfo", guarded_getaddrinfo)
    monkeypatch.setattr(socket, "gethostbyname", guarded_gethostbyname)


@pytest.fixture(autouse=True)
def _fresh_ai_call_state() -> None:  # type: ignore[no-untyped-def]
    """The one AI call path keeps per-process state (served model texts, provider circuit
    breakers, application/ai_call.py); each test starts with neither."""

    from eurogas_nexus.application import ai_cache
    from eurogas_nexus.application.ai_call import CIRCUIT

    ai_cache.clear()
    CIRCUIT.reset()
    yield
    ai_cache.clear()
    CIRCUIT.reset()


@pytest.fixture(autouse=True)
def _deferred_capabilities_when_marked(request, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Tests of the dormant backends (dataset builder, agents) build an app that
    serves them; every other test sees the default surface."""

    if request.node.get_closest_marker("deferred_capabilities"):
        monkeypatch.setenv("EUROGAS_NEXUS_DEFERRED_CAPABILITIES", "on")
    else:
        monkeypatch.delenv("EUROGAS_NEXUS_DEFERRED_CAPABILITIES", raising=False)


@pytest.fixture(scope="session", autouse=True)
def _pythonpath_for_subprocesses() -> None:
    """Make ``src`` importable by scripts spawned as subprocesses."""

    root = Path(__file__).resolve().parent.parent
    src = str(root / "src")
    parts = [part for part in os.environ.get("PYTHONPATH", "").split(os.pathsep) if part]
    if src not in parts:
        parts.insert(0, src)
    os.environ["PYTHONPATH"] = os.pathsep.join(parts)


@pytest.fixture(autouse=True)
def _no_ambient_runtime_store(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep the non-integration suites independent of the machine's deployment config.

    Most suites assert what the platform does *with the store they configure themselves* -
    a SQLite fixture, or no store at all - and a developer who runs them on a workstation
    that happens to have `RUNTIME_STORE_DATABASE_URL` set (a live deployment, a container)
    would otherwise see roughly twenty failures that say nothing about the change under
    test: a route that should answer `runtime_db_not_configured` answers from the live
    store instead, and a degradation test asserts a warning the live run does not produce.

    `tests/integration` is the one place a live store is meant to be exercised, so this
    fixture leaves it alone - and it removes the variables through `monkeypatch`, so the
    ambient value is restored for the tests that do want it. A test that configures its own
    store is unaffected: its `monkeypatch.setenv` runs after this fixture.
    """

    if "integration" in Path(str(request.path)).parts:
        return
    for name in (
        "RUNTIME_STORE_DATABASE_URL",
        "DATABASE_URL",
        "EUROGAS_NEXUS_DB_DSN",
    ):
        monkeypatch.delenv(name, raising=False)


@functools.lru_cache(maxsize=1)
def _provider_credential_env_vars() -> tuple[str, ...]:
    """Every environment variable a connector reads a credential from (its manifest says)."""

    from eurogas_nexus.domain.connectors.registry import connector_manifests

    names: set[str] = set()
    for manifest in connector_manifests():
        for spec in manifest.credentials:
            names.update(spec.env_vars)
            if spec.file_env:
                names.add(spec.file_env)
    return tuple(sorted(names))


@pytest.fixture(autouse=True)
def _no_ambient_provider_credentials(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep provider keys from the developer's shell out of the non-integration suites.

    The same protection as ``_no_ambient_runtime_store``, for credentials. With
    ``DEEPSEEK_API_KEY`` exported (as it is wherever live work is done), the security test
    that pins the AI authority gate saw the provider called - a real request, answered 401 -
    instead of ``LLM_PROVIDER_CREDENTIAL_MISSING``; a test must never depend on, or spend, a
    key it did not configure. The names come from the connector manifests, so a new
    connector's key is covered when it is declared. A test that wants a key sets it itself.
    """

    if "integration" in Path(str(request.path)).parts:
        return
    for name in _provider_credential_env_vars():
        monkeypatch.delenv(name, raising=False)


@pytest.fixture()
def tmp_path() -> Path:
    """Return a writable per-test directory (sandbox-safe, default mode)."""

    _TMP_ROOT.mkdir(parents=True, exist_ok=True)
    path = _TMP_ROOT / f"t-{uuid.uuid4().hex[:12]}"
    path.mkdir()
    yield path
    shutil.rmtree(path, ignore_errors=True)
