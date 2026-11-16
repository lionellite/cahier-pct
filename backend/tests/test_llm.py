from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.llm import LLMService  # noqa: E402


def test_auto_selects_openrouter_when_only_openrouter_key():
    service = LLMService(
        api_key="",
        model="google/gemma-4-31b-it:free",
        provider="auto",
        openrouter_api_key="sk-or-v1-test",
    )
    assert service.provider == "openrouter"
    assert service.is_live


def test_auto_selects_anthropic_when_both_keys():
    service = LLMService(
        api_key="sk-ant-test",
        model="claude-sonnet-4-6",
        provider="auto",
        openrouter_api_key="sk-or-v1-test",
    )
    assert service.provider == "anthropic"
    assert service.is_live


def test_no_key_means_mock():
    service = LLMService(
        api_key="",
        model="google/gemma-4-31b-it:free",
        provider="auto",
        openrouter_api_key="",
    )
    assert service.mode == "mock"
    assert not service.is_live


def test_forced_mock_stays_mock():
    service = LLMService(
        api_key="sk-ant-test",
        model="claude-sonnet-4-6",
        mode="mock",
    )
    assert service.mode == "mock"


def test_swapped_keys_are_tolerated():
    # clé passée dans le mauvais paramètre : le service s'auto-corrige
    service = LLMService(
        api_key="sk-or-v1-test",
        model="google/gemma-4-31b-it:free",
        provider="openrouter",
    )
    assert service.provider == "openrouter"
    assert service.openrouter_api_key == "sk-or-v1-test"
    assert service.is_live
