"""One call path for AI (owner, 2026-12-15; AGENTS rule 2: a rule is a test).

Every model call goes through ``application/ai_call.ask_model``, so the gate, the budget, the
deadline, retry, fallback, the text checks and the records cannot be skipped or written again
per feature. This test fails when a module outside ``application/ai_call.py`` and ``llm/``:

* imports a provider adapter or anything from ``eurogas_nexus.llm`` other than the endpoint
  configuration (``llm/provider.py``) and the result type, or
* names a model host or a model API path.
"""

from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src" / "eurogas_nexus"

ENTRY_POINT = "application/ai_call.py"
#: Endpoint configuration only (no request leaves from it): allowed everywhere.
CONFIG_MODULE = "eurogas_nexus.llm.provider"
#: Names that are data, not a call, and may be imported from the adapters.
RESULT_TYPES = frozenset({"DeepSeekCallResult", "ModelCallResult"})
#: Documented exceptions: (module, imported name) -> why.
EXCEPTIONS = {
    ("api/routes/public/credentials.py", "test_deepseek_connection"): (
        "the administrator's key check lists the endpoint's models; it sends no prompt"
    ),
}
MODEL_HOST_MARKERS = (
    "api.deepseek.com",
    "api.openai.com",
    "api.mistral.ai",
    "dashscope.aliyuncs.com",
    "generativelanguage.googleapis.com",
    "/chat/completions",
    # Speech to text (dictation) goes through ai_call.transcribe_speech and llm/transcription.
    "/audio/transcriptions",
    "/tools/asr",
)
#: Declarations, not calls: config modules that name default endpoints/paths and send nothing.
HOST_DECLARATIONS = frozenset({"core/config_contract.py", "core/llm_endpoint.py"})


def _outside(path: Path) -> str | None:
    rel = path.relative_to(SRC).as_posix()
    if rel == ENTRY_POINT or rel.startswith("llm/"):
        return None
    return rel


def _violations() -> list[str]:
    found: list[str] = []
    for path in sorted(SRC.rglob("*.py")):
        rel = _outside(path)
        if rel is None:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith("eurogas_nexus.llm") and alias.name != CONFIG_MODULE:
                        found.append(f"{rel}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.module:
                module = node.module
                if not module.startswith("eurogas_nexus.llm") or module == CONFIG_MODULE:
                    continue
                for alias in node.names:
                    if alias.name in RESULT_TYPES or (rel, alias.name) in EXCEPTIONS:
                        continue
                    found.append(f"{rel}: from {module} import {alias.name}")
            elif (isinstance(node, ast.Constant) and isinstance(node.value, str)
                  and rel not in HOST_DECLARATIONS):
                for marker in MODEL_HOST_MARKERS:
                    if marker in node.value:
                        found.append(f"{rel}: names a model host or API path {marker!r}")
    return found


def test_only_the_entry_point_reaches_a_model() -> None:
    found = _violations()
    assert not found, (
        "Every model call goes through application/ai_call.ask_model (owner, 2026-12-15); "
        "these modules reach a provider another way:\n" + "\n".join(found)
    )


def test_the_endpoint_configuration_module_sends_nothing() -> None:
    """``llm/provider.py`` and ``core/llm_endpoint.py`` open no outbound connections."""

    for rel in ("llm/provider.py", "core/llm_endpoint.py"):
        tree = ast.parse((SRC / rel).read_text(encoding="utf-8"))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported |= {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                imported.add((node.module or "").split(".")[0])
        assert not imported & {"httpx", "requests", "urllib3", "socket", "http"}, rel


def test_the_entry_point_is_what_features_call() -> None:
    callers = {
        path.relative_to(SRC).as_posix()
        for path in SRC.rglob("*.py")
        if "ask_model(" in path.read_text(encoding="utf-8")
    }
    # The three features that call it directly, and the governed model every other uses.
    assert {
        "api/routes/public/analysis.py",
        "api/routes/public/monitoring.py",
        "application/monitoring_service.py",
        "application/ai_controls.py",
    } <= callers


def test_the_rule_catches_a_direct_adapter_import(tmp_path, monkeypatch) -> None:
    """The scanner itself: a planted direct call is found."""

    import sys

    rule = sys.modules[__name__]

    fake = tmp_path / "eurogas_nexus"
    (fake / "application").mkdir(parents=True)
    (fake / "application" / "rogue.py").write_text(
        "from eurogas_nexus.llm import invoke_deepseek\nURL = 'https://api.openai.com/v1/chat/completions'\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(rule, "SRC", fake)
    found = rule._violations()
    assert any("import invoke_deepseek" in item for item in found)
    assert any("api.openai.com" in item for item in found)


def test_audio_reaches_a_provider_only_through_the_entry_point(tmp_path, monkeypatch) -> None:
    """Dictation is held to the same rule: a direct import of the speech adapter, or the
    transcription API path, outside ``llm/`` and the entry point is found."""

    import sys

    rule = sys.modules[__name__]
    assert "transcribe_speech" in (SRC / ENTRY_POINT).read_text(encoding="utf-8")
    fake = tmp_path / "eurogas_nexus"
    (fake / "api").mkdir(parents=True)
    (fake / "api" / "rogue_audio.py").write_text(
        "from eurogas_nexus.llm.transcription import invoke_transcription\n"
        "PATH = '/v1/audio/transcriptions'\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(rule, "SRC", fake)
    found = rule._violations()
    assert any("import invoke_transcription" in item for item in found)
    assert any("/audio/transcriptions" in item for item in found)
