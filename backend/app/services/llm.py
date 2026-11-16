"""Client LLM multi-fournisseur : Anthropic ou OpenRouter (compatible OpenAI).

La clé ne quitte jamais le serveur. Sans clé configurée, le service passe en
mode `mock` : les générateurs construisent une réponse de démonstration à
partir des extraits récupérés, sans appel réseau.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Any

from ..errors import LLMError


@dataclass
class LLMResponse:
    text: str
    model: str
    mode: str  # "live" | "mock"
    usage: dict[str, Any] = field(default_factory=dict)


class LLMService:
    """Encapsule l'appel au fournisseur d'IA (Anthropic ou OpenRouter).

    `provider` : "auto" (Anthropic si clé ANTHROPIC_API_KEY, sinon OpenRouter
    si clé OPENROUTER_API_KEY), "anthropic" ou "openrouter".
    """

    def __init__(
        self,
        *,
        api_key: str = "",
        model: str,
        mode: str = "auto",
        max_tokens: int = 4096,
        provider: str = "auto",
        openrouter_api_key: str = "",
        openrouter_base_url: str = "https://openrouter.ai/api/v1",
        fallback_models: list[str] | None = None,
    ) -> None:
        provider = (provider or "auto").lower()
        if provider not in ("auto", "anthropic", "openrouter"):
            provider = "auto"

        # Clés : Anthropic = api_key ; OpenRouter = openrouter_api_key.
        # En "auto", le premier fournisseur avec une clé gagne (Anthropic d'abord).
        if provider == "auto":
            self.provider = "anthropic" if api_key else (
                "openrouter" if openrouter_api_key else "anthropic"
            )
        else:
            self.provider = provider
            if provider == "openrouter" and not openrouter_api_key and api_key:
                # clés données à l'envers : tolérance
                openrouter_api_key, api_key = api_key, ""

        self.api_key = api_key
        self.openrouter_api_key = openrouter_api_key
        self.openrouter_base_url = openrouter_base_url.rstrip("/")
        self.model = model
        # Modèles de repli si le principal est saturé (429) ou injoignable.
        self.fallback_models = [m for m in (fallback_models or []) if m and m != model]
        self.requested_mode = (mode or "auto").lower()
        self.max_tokens = max_tokens
        self._client = None

    # --- Mode ---------------------------------------------------------------

    def _has_key(self) -> bool:
        return bool(self._provider_key())

    def _provider_key(self) -> str:
        return self.openrouter_api_key if self.provider == "openrouter" else self.api_key

    @property
    def mode(self) -> str:
        if self.requested_mode == "mock":
            return "mock"
        if self.requested_mode == "live":
            return "live"
        return "live" if self._has_key() else "mock"

    @property
    def is_live(self) -> bool:
        return self.mode == "live"

    # --- Fournisseurs -------------------------------------------------------

    def _anthropic_client(self):
        if self._client is not None:
            return self._client
        if not self.api_key:
            raise LLMError(
                "Aucune clé API Anthropic n'est configurée.",
                details={"hint": "Renseignez ANTHROPIC_API_KEY dans .env."},
            )
        try:
            import anthropic
        except ImportError as exc:  # pragma: no cover - dépendance installée
            raise LLMError("Le paquet `anthropic` n'est pas installé.") from exc

        self._client = anthropic.Anthropic(api_key=self.api_key)
        return self._client

    def _complete_openrouter(
        self, prompt: str, *, system: str | None, max_tokens: int
    ) -> LLMResponse:
        """Appel REST OpenRouter (endpoint /chat/completions, compatible OpenAI).

        Les modèles gratuits partagent un pool limité : en cas de 429 ou de
        panne réseau, on bascule sur le modèle de repli suivant.
        """
        if not self.openrouter_api_key:
            raise LLMError(
                "Aucune clé API OpenRouter n'est configurée.",
                details={"hint": "Renseignez OPENROUTER_API_KEY dans .env."},
            )
        try:
            import httpx
        except ImportError as exc:  # pragma: no cover
            raise LLMError("Le paquet `httpx` n'est pas installé.") from exc

        messages: list[dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        models = [self.model, *self.fallback_models]
        last_error: LLMError | None = None

        with httpx.Client(timeout=120.0) as client:
            for model in models:
                # `reasoning.enabled=false` évite que le modèle déverse son
                # raisonnement dans la réponse. Certains modèles l'interdisent
                # (400) : on réessaie alors sans ce paramètre.
                reasoning_disabled = True
                for attempt in range(1, 3):
                    payload_body: dict[str, Any] = {
                        "model": model,
                        "max_tokens": max_tokens,
                        "messages": messages,
                    }
                    if reasoning_disabled:
                        payload_body["reasoning"] = {"enabled": False}
                    try:
                        response = client.post(
                            f"{self.openrouter_base_url}/chat/completions",
                            headers={
                                "Authorization": f"Bearer {self.openrouter_api_key}",
                                "Content-Type": "application/json",
                            },
                            json=payload_body,
                        )
                    except Exception as exc:  # réseau, timeout…
                        last_error = LLMError(
                            "L'appel au service d'IA a échoué.",
                            details={
                                "type": type(exc).__name__,
                                "message": str(exc),
                                "model": model,
                            },
                        )
                        break  # modèle suivant

                    if (
                        response.status_code == 400
                        and reasoning_disabled
                        and "reasoning" in response.text.lower()
                    ):
                        reasoning_disabled = False
                        continue  # même modèle, sans le paramètre

                    if response.status_code == 429 and attempt < 2:
                        time.sleep(8)
                        continue
                    if response.status_code == 429:
                        last_error = LLMError(
                            "OpenRouter limite le débit des modèles gratuits.",
                            details={
                                "status": 429,
                                "model": model,
                                "message": "Pool partagé saturé, réessayez dans "
                                "quelques minutes.",
                            },
                        )
                        break  # modèle suivant
                    if response.status_code >= 400:
                        detail = ""
                        try:
                            detail = response.json().get("error", {}).get("message", "")
                        except Exception:  # noqa: BLE001
                            detail = response.text[:300]
                        last_error = LLMError(
                            "OpenRouter a renvoyé une erreur.",
                            details={
                                "status": response.status_code,
                                "message": detail,
                                "model": model,
                            },
                        )
                        break  # modèle suivant
                    try:
                        payload = response.json()
                        choice = payload["choices"][0]["message"]
                        text = (choice.get("content") or "").strip()
                        if not text and isinstance(choice.get("reasoning"), str):
                            text = choice["reasoning"].strip()
                    except Exception as exc:  # noqa: BLE001
                        last_error = LLMError(
                            "Réponse OpenRouter inattendue.",
                            details={"model": model, "payload": str(response.text)[:300]},
                        )
                        break
                    usage_raw = payload.get("usage") or {}
                    return LLMResponse(
                        text=text,
                        model=payload.get("model", model),
                        mode="live",
                        usage={
                            "input_tokens": usage_raw.get("prompt_tokens", 0),
                            "output_tokens": usage_raw.get("completion_tokens", 0),
                        },
                    )

        raise last_error or LLMError(
            "Aucun modèle OpenRouter n'a répondu.",
            details={"models": models},
        )

    def complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        if not self.is_live:
            raise LLMError(
                "Le client LLM est en mode démonstration.",
                details={"mode": "mock"},
            )

        limit = max_tokens or self.max_tokens

        if self.provider == "openrouter":
            return self._complete_openrouter(prompt, system=system, max_tokens=limit)

        client = self._anthropic_client()
        try:
            message = client.messages.create(
                model=self.model,
                max_tokens=limit,
                system=system or "",
                messages=[{"role": "user", "content": prompt}],
            )
        except Exception as exc:  # l'SDK lève plusieurs types d'erreurs
            raise LLMError(
                "L'appel au service d'IA a échoué.",
                details={"type": type(exc).__name__, "message": str(exc)},
            ) from exc

        text = "".join(
            block.text for block in message.content if getattr(block, "type", "") == "text"
        )
        usage = {}
        if getattr(message, "usage", None):
            usage = {
                "input_tokens": message.usage.input_tokens,
                "output_tokens": message.usage.output_tokens,
            }

        return LLMResponse(
            text=text.strip(),
            model=self.model,
            mode="live",
            usage=usage,
        )
