"""Shared configuration helpers."""

from __future__ import annotations

import logging
import os
from typing import Any

import boto3
from botocore.config import Config
from dotenv import load_dotenv
from strands.models.bedrock import BedrockModel

load_dotenv()
LOGGER = logging.getLogger(__name__)


def _resolve_anthropic_model_id(api_key: str, requested_model_id: str) -> str:
    """Resolve to an available Anthropic model, preferring the requested id."""
    from anthropic import Anthropic

    allow_fallback = os.getenv("ANTHROPIC_ALLOW_MODEL_FALLBACK", "true").lower() == "true"
    if not allow_fallback:
        return requested_model_id

    try:
        client = Anthropic(api_key=api_key)
        available = {m.id for m in client.models.list(limit=100).data}
    except Exception as exc:
        LOGGER.warning("Could not list Anthropic models; using requested model '%s' (%s)", requested_model_id, exc)
        return requested_model_id

    if requested_model_id in available:
        return requested_model_id

    preferred_fallbacks = [
        os.getenv("ANTHROPIC_FALLBACK_MODEL_ID", "").strip(),
        "claude-sonnet-4-6",
        "claude-sonnet-4-5-20250929",
        "claude-opus-4-7",
    ]
    for model_id in preferred_fallbacks:
        if model_id and model_id in available:
            LOGGER.warning(
                "Requested model '%s' is unavailable. Falling back to '%s'.",
                requested_model_id,
                model_id,
            )
            return model_id

    sonnet_models = [mid for mid in sorted(available) if "sonnet" in mid]
    if sonnet_models:
        chosen = sonnet_models[-1]
        LOGGER.warning(
            "Requested model '%s' is unavailable. Falling back to available sonnet model '%s'.",
            requested_model_id,
            chosen,
        )
        return chosen

    LOGGER.warning("Requested model '%s' is unavailable and no fallback matched; using requested id.", requested_model_id)
    return requested_model_id


def build_llm_model() -> Any:
    """Create a model instance for Strands agents (Bedrock or Anthropic)."""
    provider = os.getenv("LLM_PROVIDER", "bedrock").strip().lower()

    if provider == "bedrock":
        region = (
            os.getenv("BEDROCK_REGION")
            or os.getenv("AWS_REGION")
            or os.getenv("AWS_DEFAULT_REGION")
            or "us-east-1"
        )
        model_id = os.getenv("BEDROCK_MODEL_ID", "amazon.nova-pro-v1:0")
        max_tokens = int(os.getenv("BEDROCK_MAX_TOKENS", "8192"))
        context_window_limit = int(os.getenv("BEDROCK_CONTEXT_WINDOW_LIMIT", "160000"))
        read_timeout = int(os.getenv("BEDROCK_READ_TIMEOUT_SECONDS", "300"))
        connect_timeout = int(os.getenv("BEDROCK_CONNECT_TIMEOUT_SECONDS", "30"))
        session = boto3.Session(region_name=region)
        return BedrockModel(
            model_id=model_id,
            boto_session=session,
            boto_client_config=Config(read_timeout=read_timeout, connect_timeout=connect_timeout),
            temperature=0.1,
            max_tokens=max_tokens,
            context_window_limit=context_window_limit,
        )

    if provider != "anthropic":
        raise ValueError(f"Unsupported LLM_PROVIDER '{provider}'. Expected 'bedrock' or 'anthropic'.")

    from strands.models.anthropic import AnthropicModel

    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        raise ValueError("Missing ANTHROPIC_API_KEY in environment.")

    model_id = os.getenv("ANTHROPIC_MODEL_ID", "claude-3-5-sonnet-20241022")
    if model_id == "claude-3-5-sonnet-latest":
        # Some Anthropic endpoints used by the SDK do not resolve `latest`.
        model_id = "claude-3-5-sonnet-20241022"
    model_id = _resolve_anthropic_model_id(api_key=api_key, requested_model_id=model_id)
    return AnthropicModel(
        client_args={"api_key": api_key},
        model_id=model_id,
        max_tokens=2048,
        params={"temperature": 0.1},
    )
