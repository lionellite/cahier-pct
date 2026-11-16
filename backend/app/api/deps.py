"""Dépendances partagées par les routes."""

from __future__ import annotations

from flask import current_app

from ..services.corpus import CorpusSet, get_corpus
from ..services.llm import LLMService


def corpus() -> CorpusSet:
    return get_corpus(current_app.config["CORPUS_PATH"])


def llm() -> LLMService:
    return LLMService(
        api_key=current_app.config["ANTHROPIC_API_KEY"],
        model=(
            current_app.config["OPENROUTER_MODEL"]
            if _resolved_provider(current_app.config) == "openrouter"
            else current_app.config["ANTHROPIC_MODEL"]
        ),
        mode=current_app.config["LLM_MODE"],
        max_tokens=current_app.config["LLM_MAX_TOKENS"],
        provider=current_app.config["LLM_PROVIDER"],
        openrouter_api_key=current_app.config["OPENROUTER_API_KEY"],
        openrouter_base_url=current_app.config["OPENROUTER_BASE_URL"],
        fallback_models=current_app.config["OPENROUTER_FALLBACK_MODELS"],
    )


def _resolved_provider(config) -> str:
    """Fournisseur effectif, même logique que LLMService en mode auto."""
    provider = config["LLM_PROVIDER"]
    if provider == "auto":
        if config["ANTHROPIC_API_KEY"]:
            return "anthropic"
        if config["OPENROUTER_API_KEY"]:
            return "openrouter"
        return "anthropic"
    return provider
