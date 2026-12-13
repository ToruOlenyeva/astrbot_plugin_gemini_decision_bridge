"""Async Google Gemini Decisions API client with multi-key failover."""

from __future__ import annotations

import asyncio
import json
import math
import time
from dataclasses import dataclass, field
from typing import Any

import aiohttp

DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com"
DEFAULT_MODEL = "gemini-decision-1"
MAX_TEXT_INPUT_CHARS = 180000


class BridgeUpstreamError(Exception):
    """Typed upstream error safe for logs and HTTP translation (never leaks keys)."""

    def __init__(self, status: int, code: str, message: str):
        self.status = int(status)
        self.code = str(code)
        self.message = str(message)
        super().__init__(f"{self.code} ({self.status}): {self.message}")


@dataclass
class KeySlot:
    """Single API key entry with local cooldown state."""

    index: int
    key: str
    masked: str
    cooldown_until: float = 0.0
    total_calls: int = 0
    total_errors: int = 0
    last_status: int = 0


def _mask_key(key: str) -> str:
    if len(key) <= 8:
        return "****"
    return f"{key[:4]}...{key[-4:]}"


@dataclass
class BridgeSettings:
    """Validated runtime settings for GeminiDecisionClient."""

    api_keys: list[str] = field(default_factory=list)
    api_base_url: str = DEFAULT_BASE_URL
    default_model: str = DEFAULT_MODEL
    enable_systemone_bridge: bool = True
    enable_native_decision_provider: bool = True
    bridge_host: str = "127.0.0.1"
    bridge_port: int = 6209
    bridge_token: str = ""
    yes_threshold: float = 0.55
    timeout_sec: float = 15.0
    cooldown_sec: float = 60.0
    debug_mode: bool = False

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> "BridgeSettings":
        cfg = raw if isinstance(raw, dict) else {}
        keys: list[str] = []
        raw_keys = cfg.get("api_keys")
        if isinstance(raw_keys, list):
            for item in raw_keys:
                s = str(item or "").strip()
                if s and s not in keys:
                    keys.append(s)
        base_url = str(cfg.get("api_base_url") or DEFAULT_BASE_URL).strip().rstrip("/")
        if not base_url.startswith(("http://", "https://")):
            base_url = DEFAULT_BASE_URL
        default_model = str(cfg.get("default_model") or DEFAULT_MODEL).strip() or DEFAULT_MODEL
        host = str(cfg.get("bridge_host") or "127.0.0.1").strip() or "127.0.0.1"
        try:
            port = int(cfg.get("bridge_port", 6209))
        except (TypeError, ValueError):
            port = 6209
        if not 1024 <= port <= 65535:
            port = 6209
        try:
            threshold = float(cfg.get("yes_threshold", 0.55))
        except (TypeError, ValueError):
            threshold = 0.55
        if not math.isfinite(threshold) or not 0.05 <= threshold <= 0.95:
            threshold = 0.55
        try:
            timeout_sec = float(cfg.get("timeout_sec", 15))
        except (TypeError, ValueError):
            timeout_sec = 15.0
        if not math.isfinite(timeout_sec) or not 3.0 <= timeout_sec <= 120.0:
            timeout_sec = 15.0
        try:
            cooldown_sec = float(cfg.get("cooldown_sec", 60))
        except (TypeError, ValueError):
            cooldown_sec = 60.0
        if not math.isfinite(cooldown_sec) or not 5.0 <= cooldown_sec <= 3600.0:
            cooldown_sec = 60.0
        return cls(
            api_keys=keys,
            api_base_url=base_url,
            default_model=default_model,
            enable_systemone_bridge=bool(cfg.get("enable_systemone_bridge", True)),
            enable_native_decision_provider=bool(cfg.get("enable_native_decision_provider", True)),
            bridge_host=host,
            bridge_port=port,
            bridge_token=str(cfg.get("bridge_token") or "").strip(),
            yes_threshold=threshold,
            timeout_sec=timeout_sec,
            cooldown_sec=cooldown_sec,
            debug_mode=bool(cfg.get("debug_mode", False)),
        )


def _encode_state(state: Any) -> str:
    if isinstance(state, str):
        text = state
    else:
        text = json.dumps(state, ensure_ascii=False, separators=(",", ":"))
    if len(text) > MAX_TEXT_INPUT_CHARS:
        return text[-MAX_TEXT_INPUT_CHARS:]
    return text


def _translate_questions(questions: dict[str, Any]) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """Translate System One question schema into Google Decisions API schema."""
    upstream_questions: dict[str, Any] = {}
    local_shortcuts: dict[str, dict[str, Any]] = {}

    for qname, qdef in questions.items():
        if not isinstance(qdef, dict):
            raise BridgeUpstreamError(400, "invalid_request", f"Question '{qname}' must be an object.")
        qtype = str(qdef.get("type") or "").strip()
        instructions = str(qdef.get("instructions") or "").strip()
        criteria = qdef.get("criteria")

        if qtype == "noul":
            # Google /v1beta/decisions rejects `criteria` on `noul`; fold hints into `instructions`.
            if isinstance(criteria, dict) and criteria:
                t_hint = str(criteria.get("true") or "").strip()
                f_hint = str(criteria.get("false") or "").strip()
                hints = []
                if t_hint:
                    hints.append(f"True means: {t_hint}")
                if f_hint:
                    hints.append(f"False means: {f_hint}")
                if hints:
                    instructions = f"{instructions} ({'; '.join(hints)})".strip()
            upstream_questions[qname] = {
                "type": "noul",
                "instructions": instructions or "Decide whether the condition holds.",
            }
        elif qtype == "choice":
            if not isinstance(criteria, dict) or not criteria:
                raise BridgeUpstreamError(400, "invalid_request", f"Choice question '{qname}' missing criteria.")
            if len(criteria) == 1:
                only_opt = next(iter(criteria))
                local_shortcuts[qname] = {
                    "type": "choice",
                    "choice": only_opt,
                    "confidence": 1.0,
                    "probabilities": {only_opt: 1.0},
                }
                continue
            upstream_questions[qname] = {
                "type": "choice",
                "instructions": instructions or "Select the single best option.",
                "criteria": {str(k): str(v) for k, v in criteria.items()},
            }
        elif qtype == "score":
            if not isinstance(criteria, list) or len(criteria) < 2:
                raise BridgeUpstreamError(400, "invalid_request", f"Score question '{qname}' needs >= 2 criteria.")
            upstream_questions[qname] = {
                "type": "score",
                "instructions": instructions or "Score against the criteria levels.",
                "criteria": [str(item) for item in criteria],
            }
        else:
            raise BridgeUpstreamError(400, "invalid_request", f"Unsupported question type '{qtype}'.")

    return upstream_questions, local_shortcuts


def _normalize_usage(raw_usage: Any) -> dict[str, int] | None:
    if not isinstance(raw_usage, dict):
        return None
    in_tok = raw_usage.get("total_input_tokens", raw_usage.get("input_tokens"))
    out_tok = raw_usage.get("total_output_tokens", raw_usage.get("output_tokens", 0))
    tot_tok = raw_usage.get("total_tokens")
    out: dict[str, int] = {}
    for k, v in (("input_tokens", in_tok), ("output_tokens", out_tok), ("total_tokens", tot_tok)):
        if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v >= 0:
            out[k] = int(v)
    return out or None


class GeminiDecisionClient:
    """Thread-safe async client managing key rotation and Google Decisions API calls."""

    def __init__(self, settings: BridgeSettings, logger: Any = None):
        self.settings = settings
        self.logger = logger
        self._slots: list[KeySlot] = [
            KeySlot(index=i, key=k, masked=_mask_key(k))
            for i, k in enumerate(settings.api_keys)
        ]
        self._rr_cursor = 0
        self._lock = asyncio.Lock()
        self._session: aiohttp.ClientSession | None = None

    def update_settings(self, settings: BridgeSettings) -> None:
        old_cooldowns = {slot.key: slot for slot in self._slots}
        self.settings = settings
        new_slots: list[KeySlot] = []
        for i, key in enumerate(settings.api_keys):
            prev = old_cooldowns.get(key)
            new_slots.append(
                KeySlot(
                    index=i,
                    key=key,
                    masked=_mask_key(key),
                    cooldown_until=prev.cooldown_until if prev else 0.0,
                    total_calls=prev.total_calls if prev else 0,
                    total_errors=prev.total_errors if prev else 0,
                    last_status=prev.last_status if prev else 0,
                )
            )
        self._slots = new_slots
        self._rr_cursor = 0

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
            self._session = None

    def status_summary(self) -> dict[str, Any]:
        now = time.time()
        return {
            "total_keys": len(self._slots),
            "ready_keys": sum(1 for s in self._slots if s.cooldown_until <= now),
            "default_model": self.settings.default_model,
            "yes_threshold": self.settings.yes_threshold,
            "slots": [
                {
                    "index": s.index + 1,
                    "key": s.masked,
                    "cooling_sec": max(0, int(s.cooldown_until - now)),
                    "calls": s.total_calls,
                    "errors": s.total_errors,
                    "last_status": s.last_status,
                }
                for s in self._slots
            ],
        }

    def list_models_catalog(self) -> dict[str, Any]:
        model_id = self.settings.default_model or DEFAULT_MODEL
        return {
            "models": [
                {
                    "name": model_id,
                    "displayName": "Gemini Decision 1 (Google Decisions API)",
                    "capabilities": {"questions": ["noul", "choice", "score"]},
                }
            ]
        }

    async def _pick_ordered_slots(self) -> list[KeySlot]:
        async with self._lock:
            if not self._slots:
                return []
            n = len(self._slots)
            start = self._rr_cursor % n
            self._rr_cursor = (start + 1) % n
            ordered = self._slots[start:] + self._slots[:start]
            now = time.time()
            ready = [s for s in ordered if s.cooldown_until <= now]
            cooling = sorted((s for s in ordered if s.cooldown_until > now), key=lambda s: s.cooldown_until)
            return ready + cooling

    async def _post_upstream(self, body: dict[str, Any]) -> dict[str, Any]:
        ordered_slots = await self._pick_ordered_slots()
        if not ordered_slots:
            raise BridgeUpstreamError(503, "missing_api_keys", "No Google API keys configured in plugin settings.")

        url = f"{self.settings.api_base_url}/v1beta/decisions"
        raw_body = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        session = await self._get_session()
        timeout = aiohttp.ClientTimeout(total=self.settings.timeout_sec)

        last_err: BridgeUpstreamError | None = None
        for slot in ordered_slots:
            slot.total_calls += 1
            headers = {
                "Content-Type": "application/json",
                "x-goog-api-key": slot.key,
            }
            try:
                async with session.post(url, data=raw_body, headers=headers, timeout=timeout) as resp:
                    slot.last_status = resp.status
                    text = await resp.text()
                    if 200 <= resp.status < 300:
                        slot.cooldown_until = 0.0
                        return json.loads(text)
                    slot.total_errors += 1
                    err_code = "upstream_error"
                    err_msg = text[:200]
                    try:
                        parsed_err = json.loads(text)
                        if isinstance(parsed_err, dict) and isinstance(parsed_err.get("error"), dict):
                            err_code = str(parsed_err["error"].get("code") or parsed_err["error"].get("status") or err_code)
                            err_msg = str(parsed_err["error"].get("message") or err_msg)
                    except ValueError:
                        pass
                    last_err = BridgeUpstreamError(resp.status, err_code, err_msg)
                    # Bad request (400) is payload issue, do not blame/cool key or retry another key.
                    if resp.status == 400:
                        raise last_err
                    # Cool down keys on 401/403/429/5xx and fail over to next key.
                    slot.cooldown_until = time.time() + self.settings.cooldown_sec
                    if self.settings.debug_mode and self.logger:
                        self.logger.warning(f"[DecisionBridge] key {slot.masked} HTTP {resp.status}, failing over.")
            except BridgeUpstreamError:
                raise
            except (asyncio.TimeoutError, TimeoutError):
                slot.total_errors += 1
                slot.last_status = 408
                slot.cooldown_until = time.time() + self.settings.cooldown_sec
                last_err = BridgeUpstreamError(408, "timeout", "Upstream Decisions API request timed out.")
            except aiohttp.ClientError as exc:
                slot.total_errors += 1
                slot.last_status = 502
                slot.cooldown_until = time.time() + self.settings.cooldown_sec
                last_err = BridgeUpstreamError(502, "network_error", f"Upstream connection error: {type(exc).__name__}")

        raise last_err or BridgeUpstreamError(502, "all_keys_failed", "All configured API keys failed.")

    async def evaluate_systemone(
        self,
        *,
        state: Any,
        questions: dict[str, Any],
        model: str = "",
    ) -> dict[str, Any]:
        if not isinstance(questions, dict) or not questions:
            raise BridgeUpstreamError(400, "invalid_request", "questions must be a non-empty object.")

        upstream_questions, local_shortcuts = _translate_questions(questions)
        chosen_model = (model or "").strip() or self.settings.default_model or DEFAULT_MODEL

        answers: dict[str, Any] = dict(local_shortcuts)
        usage: dict[str, int] | None = None

        if upstream_questions:
            upstream_body = {
                "model": chosen_model,
                "input": _encode_state(state),
                "questions": upstream_questions,
            }
            resp = await self._post_upstream(upstream_body)
            raw_answers = resp.get("answers")
            if not isinstance(raw_answers, dict):
                raise BridgeUpstreamError(502, "invalid_response", "Upstream response missing 'answers'.")
            answers.update(raw_answers)
            usage = _normalize_usage(resp.get("usage"))

        ordered_answers = {k: answers[k] for k in questions if k in answers}
        result: dict[str, Any] = {
            "model": chosen_model,
            "answers": ordered_answers,
        }
        if usage is not None:
            result["usage"] = usage
        return result

    async def decide_noul(self, input_text: str, instructions: str) -> tuple[float, float]:
        res = await self.evaluate_systemone(
            state=input_text,
            questions={"decision": {"type": "noul", "instructions": instructions}},
        )
        ans = res["answers"]["decision"]
        return float(ans["noul"]), float(ans.get("confidence", ans["noul"]))

    async def decide_choice(self, input_text: str, instructions: str, criteria: dict[str, str]) -> tuple[str, float]:
        res = await self.evaluate_systemone(
            state=input_text,
            questions={"decision": {"type": "choice", "instructions": instructions, "criteria": criteria}},
        )
        ans = res["answers"]["decision"]
        return str(ans["choice"]), float(ans.get("confidence", 1.0))
