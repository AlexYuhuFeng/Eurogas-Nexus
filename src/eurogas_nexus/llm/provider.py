"""Which language model the installation talks to, and how.

Every supported provider is reached through the OpenAI-compatible chat-completions API:
DeepSeek, OpenAI and Azure OpenAI, Mistral, Alibaba Qwen, and self-hosted servers such as
vLLM or Ollama. There is no default provider (security review M10): an installation names its
endpoint in ``EUROGAS_NEXUS_LLM_BASE_URL``, and until it does no prompt leaves the server.
The endpoint is installation configuration, so the
China installation can use an in-country model and a European one an EU-hosted or
on-premises model, without code changes (docs/architecture/GLOBAL_DEPLOYMENT.md).

The base URL must be HTTPS. Plain HTTP is accepted only for a model served on the same
host or private network (``localhost``, loopback or RFC 1918 addresses), which is how an
on-premises model is usually deployed. A model on the firm's own network may run without a
key (vLLM and Ollama need none by default): :func:`key_required` says whether one is needed.

Every call has a hard time limit (:func:`call_timeout_seconds`): interactive uses wait at most
``EUROGAS_NEXUS_AI_TIMEOUT_SECONDS`` (default 3 s, small-desk plan section 5), drafts that a
person reads later (the market report editor, the alert enrichment worker) at most
``EUROGAS_NEXUS_AI_DRAFT_TIMEOUT_SECONDS`` (default 240 s), and dictation (a spoken question
turned into text while the person waits) at most ``EUROGAS_NEXUS_AI_SPEECH_TIMEOUT_SECONDS``
(default 20 s: a 30-second clip is uploaded and transcribed in that time). After it the caller
carries on without the model's text.
"""

from __future__ import annotations

import os
from collections.abc import Mapping

from eurogas_nexus.core.llm_endpoint import (  # noqa: F401 - re-exported
    DEFAULT_MODEL,
    DEFAULT_PROVIDER_NAME,
    ENDPOINT_ENV_VARS,
    ENDPOINT_SPECS,
    FALLBACK,
    PRIMARY,
    SPEECH,
    SPEECH_API_ENV_VARS,
    SPEECH_DIALECTS,
    SPEECH_ENDPOINT_SPEC,
    SPEECH_ENV_VARS,
    TRANSCRIPTION_API_ENVS,
    TRANSCRIPTION_MODEL_ENVS,
    EndpointSpec,
    LlmEndpoint,
    LlmEndpointError,
    SpeechDialect,
    configured_endpoint,
    deepseek_asr_url,
    dialect_accepts,
    endpoint_api_key,
    key_required,
    private_endpoint,
    transcription_dialect,
    transcription_endpoint,
    transcription_slots,
    validate_base_url,
)

#: Kept for the setup guidance that names DeepSeek as one choice; never used implicitly.
DEEPSEEK_BASE_URL = "https://api.deepseek.com"

#: Interactive calls: the reader is waiting on a page (small-desk plan section 5: 3 s).
DEFAULT_INTERACTIVE_TIMEOUT_SECONDS = 3.0
#: Drafts a person reads later (a market report, a background alert note).
DEFAULT_DRAFT_TIMEOUT_SECONDS = 240.0
INTERACTIVE_TIMEOUT_ENV = "EUROGAS_NEXUS_AI_TIMEOUT_SECONDS"
DRAFT_TIMEOUT_ENV = "EUROGAS_NEXUS_AI_DRAFT_TIMEOUT_SECONDS"
#: Dictation: the person waits for the text of what they said.
DEFAULT_SPEECH_TIMEOUT_SECONDS = 20.0
SPEECH_TIMEOUT_ENV = "EUROGAS_NEXUS_AI_SPEECH_TIMEOUT_SECONDS"
#: The bounds a configured value must sit in; outside them the default applies.
_TIMEOUT_BOUNDS = {"interactive": (0.5, 60.0), "draft": (1.0, 900.0), "speech": (2.0, 60.0)}


def call_timeout_seconds(timing: str = "interactive",
                         environ: Mapping[str, str] | None = None) -> float:
    """The hard time limit of one model call of this timing (``interactive``, ``draft`` or
    ``speech``)."""

    env = os.environ if environ is None else environ
    if timing == "speech":
        raw = env.get("EUROGAS_NEXUS_AI_SPEECH_TIMEOUT_SECONDS")
        default = DEFAULT_SPEECH_TIMEOUT_SECONDS
    elif timing == "draft":
        raw, default = env.get("EUROGAS_NEXUS_AI_DRAFT_TIMEOUT_SECONDS"), (
            DEFAULT_DRAFT_TIMEOUT_SECONDS
        )
    else:
        timing = "interactive"
        raw = env.get("EUROGAS_NEXUS_AI_TIMEOUT_SECONDS")
        default = DEFAULT_INTERACTIVE_TIMEOUT_SECONDS
    low, high = _TIMEOUT_BOUNDS[timing]
    try:
        value = float(str(raw or "").strip())
    except ValueError:
        return default
    return value if low <= value <= high else default

