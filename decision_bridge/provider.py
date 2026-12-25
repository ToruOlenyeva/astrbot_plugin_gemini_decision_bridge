"""AstrBot Provider adapter routing binary/choice decision prompts to Gemini Decisions API."""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Mapping
from typing import Any

from astrbot.api import logger
from astrbot.api.provider import LLMResponse, Provider

try:
    from astrbot.core.provider.entities import (
        DecisionAnswer,
        DecisionBooleanAnswer,
        DecisionBooleanQuestion,
        DecisionChoiceAnswer,
        DecisionChoiceQuestion,
        DecisionError,
        DecisionQuestion,
        DecisionScoreAnswer,
        DecisionScoreQuestion,
        DecisionState,
        ProviderType,
    )
    from astrbot.core.provider.provider import DecisionProvider

    HAS_NATIVE_DECISION_API = True
except ImportError:
    DecisionProvider = object  # type: ignore[assignment,misc]
    ProviderType = None  # type: ignore[assignment]
    HAS_NATIVE_DECISION_API = False

from .client import BridgeUpstreamError, DEFAULT_MODEL
from .runtime import get_runtime_client

PROVIDER_TYPE = "gemini_decision_bridge"
NATIVE_DECISION_PROVIDER_TYPE = "gemini_decision_native"
PLUGIN_OWNER_TAG = "astrbot_plugin_gemini_decision_bridge"
DEFAULT_CONFIG = {
    "id": PROVIDER_TYPE,
    "type": PROVIDER_TYPE,
    "provider": PROVIDER_TYPE,
    "provider_type": "chat_completion",
    "enable": False,
    "key": [""],
    "model": DEFAULT_MODEL,
    "modalities": ["text"],
}
NATIVE_DECISION_DEFAULT_CONFIG = {
    "id": NATIVE_DECISION_PROVIDER_TYPE,
    "type": NATIVE_DECISION_PROVIDER_TYPE,
    "provider": NATIVE_DECISION_PROVIDER_TYPE,
    "provider_type": "decision",
    "enable": False,
    "key": [""],
    "model": DEFAULT_MODEL,
}

_FREQ_CRITERIA = {
    "过于频繁": "机器人在群里发言或插嘴过于频繁，应当降低回复频率",
    "正常": "机器人发言频率适中自然，无需调整",
    "过少": "机器人太久没说话或参与度偏低，应当适当提高回复频率",
}

_DECISION_YES_NO_INSTRUCTIONS = (
    "You are acting as a binary decision classifier for a chat bot. "
    "Read the rules, persona, chat history, and latest message in the input carefully. "
    "Return true (yes) ONLY if the bot should reply to the latest message right now; "
    "return false (no) if the bot should stay silent (e.g. user is talking to someone else, "
    "already answered, noise, or not appropriate to interrupt)."
)

_FREQUENCY_INSTRUCTIONS = (
    "Evaluate the bot's recent reply frequency in the group chat context and choose "
    "whether it is 过于频繁 (too frequent), 正常 (appropriate), or 过少 (too rare)."
)


def _flatten_contexts(contexts: Any) -> str:
    if not isinstance(contexts, list) or not contexts:
        return ""
    lines: list[str] = []
    for item in contexts:
        if isinstance(item, dict):
            role = str(item.get("role") or "user")
            content = item.get("content", "")
            if isinstance(content, list):
                text_parts = [
                    str(p.get("text") or "")
                    for p in content
                    if isinstance(p, dict) and p.get("type") == "text"
                ]
                text = "\n".join(t for t in text_parts if t)
            else:
                text = str(content or "")
            if text.strip():
                lines.append(f"[{role}] {text.strip()}")
        else:
            role = str(getattr(item, "role", "user") or "user")
            content = getattr(item, "content", "")
            if str(content or "").strip():
                lines.append(f"[{role}] {str(content).strip()}")
    return "\n".join(lines)


def _pack_input(prompt: str | None, contexts: Any, system_prompt: str | None) -> str:
    sections: list[str] = []
    if system_prompt and str(system_prompt).strip():
        sections.append(f"=== System Instructions & Persona ===\n{str(system_prompt).strip()}")
    ctx_text = _flatten_contexts(contexts)
    if ctx_text:
        sections.append(f"=== Context History ===\n{ctx_text}")
    if prompt and str(prompt).strip():
        sections.append(f"=== Current Task & Message ===\n{str(prompt).strip()}")
    return "\n\n".join(sections).strip()


def _is_frequency_task(text: str) -> bool:
    return "过于频繁" in text and "过少" in text and "正常" in text


def _extract_card_keys(provider_config: Mapping[str, Any]) -> list[str]:
    """Extract non-empty API keys from provider card config (resolving $ENV references)."""
    raw = provider_config.get("key")
    candidates: list[str] = []
    if isinstance(raw, str):
        if raw.strip():
            candidates.append(raw.strip())
    elif isinstance(raw, list):
        for item in raw:
            s = str(item or "").strip()
            if s:
                candidates.append(s)

    resolved: list[str] = []
    for key in candidates:
        actual = key
        if key.startswith("$"):
            env_name = key[1:]
            if env_name.startswith("{") and env_name.endswith("}"):
                env_name = env_name[1:-1]
            actual = os.getenv(env_name, "").strip() if env_name else ""
        if actual and actual not in resolved:
            resolved.append(actual)
    return resolved


class GeminiDecisionBridgeProvider(Provider):
    """Lightweight Provider forwarding decision/judgment prompts to gemini-decision-1."""

    _OWNED_BY = PLUGIN_OWNER_TAG

    def __init__(self, provider_config: dict, provider_settings: dict):
        super().__init__(provider_config, provider_settings)
        self.provider_id = str(provider_config.get("id") or PROVIDER_TYPE)
        self._card_keys = _extract_card_keys(provider_config)
        model = str(
            provider_config.get("model")
            or (provider_config.get("model_config") or {}).get("model")
            or DEFAULT_MODEL
        ).strip()
        self.set_model(model or DEFAULT_MODEL)

    def get_current_key(self) -> str:
        return self._card_keys[0] if self._card_keys else ""

    def get_keys(self) -> list[str]:
        return list(self._card_keys) if self._card_keys else [""]

    def set_key(self, key: str) -> None:
        cleaned = str(key or "").strip()
        self._card_keys = [cleaned] if cleaned else []

    async def initialize(self) -> None:
        pass

    async def get_models(self) -> list[str]:
        client = get_runtime_client()
        model = (
            str(getattr(self, "model_name", "") or "").strip()
            or (client.settings.default_model if client else DEFAULT_MODEL)
        )
        return [model]

    async def test(self, timeout: float = 45.0) -> None:
        await asyncio.wait_for(
            self.text_chat(
                prompt="用户正在直接询问机器人：你好，能帮我查一下今天的天气吗？",
                model=getattr(self, "model_name", None),
            ),
            timeout=timeout,
        )

    async def text_chat(
        self,
        prompt: str | None = None,
        session_id: str | None = None,
        image_urls: list[str] | None = None,
        audio_urls: list[str] | None = None,
        func_tool=None,
        contexts=None,
        system_prompt: str | None = None,
        tool_calls_result=None,
        model: str | None = None,
        extra_user_content_parts=None,
        tool_choice: str = "auto",
        request_max_retries: int | None = None,
        **kwargs,
    ) -> LLMResponse:
        client = get_runtime_client()
        if client is None:
            raise RuntimeError("Gemini Decision Bridge plugin is not initialized.")

        packed = _pack_input(prompt, contexts, system_prompt)
        if not packed:
            return LLMResponse(role="assistant", completion_text="no")

        chosen_model = (
            str(model or "").strip()
            or str(getattr(self, "model_name", "") or "").strip()
        )
        override_keys = self._card_keys or None

        if _is_frequency_task(packed):
            choice, confidence = await client.decide_choice(
                packed,
                _FREQUENCY_INSTRUCTIONS,
                _FREQ_CRITERIA,
                model=chosen_model,
                override_keys=override_keys,
            )
            if client.settings.debug_mode:
                logger.info(
                    f"[DecisionBridgeProvider] frequency choice={choice} (conf={confidence:.3f})"
                )
            return LLMResponse(role="assistant", completion_text=choice)

        noul_prob, confidence = await client.decide_noul(
            packed,
            _DECISION_YES_NO_INSTRUCTIONS,
            model=chosen_model,
            override_keys=override_keys,
        )
        threshold = client.settings.yes_threshold
        verdict = "yes" if noul_prob >= threshold else "no"
        if client.settings.debug_mode:
            logger.info(
                f"[DecisionBridgeProvider] noul={noul_prob:.3f} (conf={confidence:.3f}, threshold={threshold:.2f}) -> {verdict}"
            )
        return LLMResponse(role="assistant", completion_text=verdict)

    async def text_chat_stream(
        self,
        prompt: str | None = None,
        session_id: str | None = None,
        image_urls: list[str] | None = None,
        audio_urls: list[str] | None = None,
        func_tool=None,
        contexts=None,
        system_prompt: str | None = None,
        tool_calls_result=None,
        model: str | None = None,
        extra_user_content_parts=None,
        tool_choice: str = "auto",
        request_max_retries: int | None = None,
        **kwargs,
    ) -> AsyncIterator[LLMResponse]:
        resp = await self.text_chat(
            prompt=prompt,
            session_id=session_id,
            image_urls=image_urls,
            audio_urls=audio_urls,
            func_tool=func_tool,
            contexts=contexts,
            system_prompt=system_prompt,
            tool_calls_result=tool_calls_result,
            model=model,
            extra_user_content_parts=extra_user_content_parts,
            tool_choice=tool_choice,
            request_max_retries=request_max_retries,
            **kwargs,
        )
        text = resp.completion_text or ""
        yield LLMResponse(role="assistant", completion_text=text, is_chunk=True)
        yield LLMResponse(role="assistant", completion_text=text, is_chunk=False)


if HAS_NATIVE_DECISION_API:

    class GeminiNativeDecisionProvider(DecisionProvider):
        """Native AstrBot DecisionProvider routing ask() directly to GeminiDecisionClient."""

        _OWNED_BY = PLUGIN_OWNER_TAG

        def __init__(self, provider_config: dict, provider_settings: dict) -> None:
            super().__init__(provider_config, provider_settings)
            self.provider_id = str(provider_config.get("id") or NATIVE_DECISION_PROVIDER_TYPE)
            self._card_keys = _extract_card_keys(provider_config)
            model = str(provider_config.get("model") or DEFAULT_MODEL).strip() or DEFAULT_MODEL
            self.set_model(model)

        async def initialize(self) -> None:
            pass

        async def terminate(self) -> None:
            pass

        async def get_models(self) -> list[str]:
            model = str(getattr(self, "model_name", "") or "").strip() or DEFAULT_MODEL
            return [model]

        async def test(self) -> None:
            await self.ask(
                {
                    "test": DecisionBooleanQuestion(
                        "Is this provider available?",
                        criteria={"true": "", "false": ""},
                    )
                },
                {},
                request_max_retries=0,
            )

        async def ask(
            self,
            questions: Mapping[str, DecisionQuestion],
            state: DecisionState | None = None,
            *,
            request_max_retries: int = 0,
        ) -> Mapping[str, DecisionAnswer]:
            if not questions:
                raise ValueError("questions must not be empty")

            client = get_runtime_client()
            if client is None:
                raise DecisionError("Gemini Decision Bridge plugin is not initialized.")

            payload_questions: dict[str, dict[str, Any]] = {}
            for head, question in questions.items():
                instructions = str(getattr(question, "instructions", "") or "").strip()
                if not instructions:
                    raise ValueError(f"question {head} must not be empty")

                if isinstance(question, DecisionChoiceQuestion):
                    if len(question.criteria) < 2:
                        raise ValueError(f"question {head} requires at least two criteria entries")
                    payload_questions[head] = {
                        "type": "choice",
                        "instructions": instructions,
                        "criteria": {str(k): str(v) for k, v in question.criteria.items()},
                    }
                elif isinstance(question, DecisionScoreQuestion):
                    if (
                        not isinstance(question.criteria, list)
                        or not 2 <= len(question.criteria) <= 255
                        or not all(isinstance(lv, str) and lv.strip() for lv in question.criteria)
                    ):
                        raise ValueError(f"question {head} requires 2 to 255 non-empty criteria entries")
                    payload_questions[head] = {
                        "type": "score",
                        "instructions": instructions,
                        "criteria": list(question.criteria),
                    }
                else:
                    q_payload: dict[str, Any] = {
                        "type": "noul",
                        "instructions": instructions,
                    }
                    criteria = getattr(question, "criteria", None)
                    if criteria is not None:
                        allowed_noul_keys = {"true", "false", "true_description", "false_description"}
                        if not isinstance(criteria, Mapping) or any(
                            k not in allowed_noul_keys or not isinstance(v, str)
                            for k, v in criteria.items()
                        ):
                            raise ValueError(
                                f"question {head} criteria must map true/false "
                                "(or true_description/false_description) to strings"
                            )
                        q_payload["criteria"] = dict(criteria)
                    payload_questions[head] = q_payload

            effective_state = {} if state is None else state
            chosen_model = (getattr(self, "model_name", None) or "").strip() or client.settings.default_model
            try:
                res = await client.evaluate_systemone(
                    state=effective_state,
                    questions=payload_questions,
                    model=chosen_model,
                    override_keys=self._card_keys or None,
                )
            except BridgeUpstreamError as exc:
                raise DecisionError(str(exc)) from exc
            except Exception as exc:
                raise DecisionError(f"Gemini Decision upstream call failed: {exc}") from exc

            raw_answers = res.get("answers")
            if not isinstance(raw_answers, Mapping):
                raise DecisionError("Gemini Decision response missing 'answers'")

            answers: dict[str, DecisionAnswer] = {}
            for head, question in questions.items():
                raw = raw_answers.get(head)
                if not isinstance(raw, Mapping):
                    raise DecisionError(f"Gemini Decision response missing answer for '{head}'")

                if isinstance(question, DecisionScoreQuestion):
                    probs_raw = raw.get("probabilities") or {}
                    legend_raw = raw.get("legend")
                    expected_legend = {str(i): desc for i, desc in enumerate(question.criteria)}
                    legend = (
                        {str(k): str(v) for k, v in legend_raw.items()}
                        if isinstance(legend_raw, Mapping) and legend_raw
                        else expected_legend
                    )
                    answers[head] = DecisionScoreAnswer(
                        score=float(raw["score"]),
                        legend=legend,
                        probabilities={str(k): float(v) for k, v in probs_raw.items()},
                        confidence=float(raw.get("confidence", 1.0)),
                    )
                elif isinstance(question, DecisionChoiceQuestion):
                    choice = str(raw["choice"])
                    probs_raw = raw.get("probabilities") or {}
                    probs = {str(k): float(v) for k, v in probs_raw.items()}
                    answers[head] = DecisionChoiceAnswer(
                        choice=choice,
                        probability=float(probs.get(choice, raw.get("confidence", 1.0))),
                        probabilities=probs,
                        confidence=float(raw.get("confidence", 1.0)),
                    )
                else:
                    answers[head] = DecisionBooleanAnswer(probability=float(raw["noul"]))

            if client.settings.debug_mode:
                logger.info(f"[GeminiNativeDecisionProvider] answered heads={list(answers.keys())}")
            return answers
