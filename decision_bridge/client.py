"""Async Google Gemini Decisions API client with multi-key failover."""

from __future__ import annotations

import asyncio
import email.utils
import json
import math
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import aiohttp

DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com"
DEFAULT_MODEL = "gemini-decision-1"
MAX_TEXT_INPUT_CHARS = 180000
MIN_COOLDOWN_SEC = 5.0
MAX_COOLDOWN_SEC = 3600.0
_API_VERSION_PATH_RE = re.compile(r"/v\d+(?:alpha|beta)?$")
_SAFETY_ERROR_CODES = frozenset(
    {"safety", "prohibited_content", "blocklist", "image_safety", "content_blocked"}
)


def _resolve_decisions_url(api_base_url: str) -> str:
    """Normalize base URL to a Gemini Decisions API endpoint without duplicating paths."""
    raw = (api_base_url or "").strip() or DEFAULT_BASE_URL
    parts = urlsplit(raw)
    path = parts.path.rstrip("/")
    if path.endswith("/decisions"):
        final_path = path
    elif _API_VERSION_PATH_RE.search(path):
        final_path = f"{path}/decisions"
    else:
        final_path = f"{path}/v1beta/decisions"
    return urlunsplit((parts.scheme, parts.netloc, final_path, parts.query, parts.fragment))


def _uses_bearer_auth(api_base_url: str, key: str) -> bool:
    """Use Bearer auth for New API / custom gateways or sk- tokens; keep x-goog-api-key for direct Google AI Studio."""
    if (key or "").strip().startswith("sk-"):
        return True
    hostname = (urlsplit((api_base_url or "").strip() or DEFAULT_BASE_URL).hostname or "").lower()
    return bool(hostname) and hostname != "generativelanguage.googleapis.com"


def _scrub_secrets(text: str, secrets: Sequence[str]) -> str:
    """Redact any secret substring of length >= 6 from diagnostic text."""
    cleaned = str(text or "")
    for secret in secrets:
        if secret and len(secret) >= 6:
            cleaned = cleaned.replace(secret, "***")
    return cleaned


def _mask_proxy(proxy: str) -> str:
    """Hide embedded credentials when displaying proxy settings in status output."""
    raw = (proxy or "").strip()
    if not raw:
        return ""
    parts = urlsplit(raw)
    host = parts.hostname or ""
    if not host:
        return raw
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    netloc = f"{host}:{parts.port}" if parts.port else host
    return f"{parts.scheme}://{netloc}" if parts.scheme else netloc


def _parse_retry_after_seconds(headers: Any, body_text: str, default_seconds: float) -> float:
    """Parse 429 cooldown delay from Retry-After header or google.rpc.RetryInfo body."""
    parsed_delay: float | None = None

    raw_hdr = ""
    if headers is not None:
        if hasattr(headers, "items"):
            for k, v in headers.items():
                if str(k).lower() == "retry-after":
                    raw_hdr = str(v or "").strip()
                    break
        elif hasattr(headers, "get"):
            raw_hdr = str(headers.get("retry-after") or headers.get("Retry-After") or "").strip()

    if raw_hdr:
        try:
            val = float(raw_hdr)
            if math.isfinite(val) and val > 0:
                parsed_delay = val
        except ValueError:
            try:
                dt = email.utils.parsedate_to_datetime(raw_hdr)
                if dt is not None:
                    delta = dt.timestamp() - time.time()
                    if math.isfinite(delta) and delta > 0:
                        parsed_delay = delta
            except Exception:
                pass

    if parsed_delay is None and body_text:
        try:
            payload = json.loads(body_text)
        except ValueError:
            payload = None
        if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
            details = payload["error"].get("details")
            if isinstance(details, list):
                for item in details:
                    if not isinstance(item, dict):
                        continue
                    dtype = str(item.get("@type") or "")
                    if dtype.endswith("google.rpc.RetryInfo") or "retryDelay" in item:
                        rd = str(item.get("retryDelay") or "").strip()
                        if rd.endswith("s"):
                            rd = rd[:-1].strip()
                        try:
                            val = float(rd)
                            if math.isfinite(val) and val > 0:
                                parsed_delay = val
                                break
                        except ValueError:
                            continue

    if parsed_delay is None or not math.isfinite(parsed_delay) or parsed_delay <= 0:
        return default_seconds
    return max(MIN_COOLDOWN_SEC, min(MAX_COOLDOWN_SEC, float(parsed_delay)))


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
    proxy: str = ""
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
        raw_proxy = str(cfg.get("proxy") or "").strip()
        proxy = raw_proxy if raw_proxy.startswith(("http://", "https://")) else ""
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
            proxy=proxy,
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
    if state is None:
        return "{}"
    if isinstance(state, str):
        text = state if state.strip() else "{}"
    else:
        text = json.dumps(state, ensure_ascii=False, separators=(",", ":"))
    if len(text) > MAX_TEXT_INPUT_CHARS:
        return text[-MAX_TEXT_INPUT_CHARS:]
    return text


def _translate_questions(
    questions: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, dict[str, Any]], dict[str, str]]:
    """Translate System One question schema into ASCII-safe Google Decisions API schema."""
    upstream_questions: dict[str, Any] = {}
    local_shortcuts: dict[str, dict[str, Any]] = {}
    api_to_orig: dict[str, str] = {}

    for idx, (qname, qdef) in enumerate(questions.items()):
        if not isinstance(qdef, dict):
            raise BridgeUpstreamError(400, "invalid_request", f"Question '{qname}' must be an object.")
        qtype = str(qdef.get("type") or "").strip()
        instructions = str(qdef.get("instructions") or "").strip()
        criteria = qdef.get("criteria")
        api_key = f"q{idx}"

        if qtype == "noul":
            # Google /v1beta/decisions rejects `criteria` on `noul`; fold non-empty hints into `instructions`.
            if isinstance(criteria, dict) and criteria:
                t_hint = str(criteria.get("true_description") or criteria.get("true") or "").strip()
                f_hint = str(criteria.get("false_description") or criteria.get("false") or "").strip()
                hints = []
                if t_hint:
                    hints.append(f"True means: {t_hint}")
                if f_hint:
                    hints.append(f"False means: {f_hint}")
                if hints:
                    instructions = f"{instructions} ({'; '.join(hints)})".strip()
            upstream_questions[api_key] = {
                "type": "noul",
                "instructions": instructions or "Decide whether the condition holds.",
            }
            api_to_orig[api_key] = qname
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
            upstream_questions[api_key] = {
                "type": "choice",
                "instructions": instructions or "Select the single best option.",
                "criteria": {str(k): str(v) for k, v in criteria.items()},
            }
            api_to_orig[api_key] = qname
        elif qtype == "score":
            if not isinstance(criteria, list) or len(criteria) < 2:
                raise BridgeUpstreamError(400, "invalid_request", f"Score question '{qname}' needs >= 2 criteria.")
            upstream_questions[api_key] = {
                "type": "score",
                "instructions": instructions or "Score against the criteria levels.",
                "criteria": [str(item) for item in criteria],
            }
            api_to_orig[api_key] = qname
        else:
            raise BridgeUpstreamError(400, "invalid_request", f"Unsupported question type '{qtype}'.")

    return upstream_questions, local_shortcuts, api_to_orig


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
        self._session_trust_env: bool | None = None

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
        trust_env = not bool(self.settings.proxy)
        if self._session is not None and not self._session.closed and self._session_trust_env != trust_env:
            await self._session.close()
            self._session = None
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(trust_env=trust_env)
            self._session_trust_env = trust_env
        return self._session

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
            self._session = None
            self._session_trust_env = None

    def status_summary(self) -> dict[str, Any]:
        now = time.time()
        return {
            "total_keys": len(self._slots),
            "ready_keys": sum(1 for s in self._slots if s.cooldown_until <= now),
            "default_model": self.settings.default_model,
            "yes_threshold": self.settings.yes_threshold,
            "proxy": _mask_proxy(self.settings.proxy),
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
        if model_id == "gemini-decision-2":
            display_name = "Gemini Decision 2 (Google Decisions API)"
        elif model_id == "gemini-decision-1":
            display_name = "Gemini Decision 1 (Google Decisions API)"
        else:
            display_name = f"{model_id} (Google Decisions API)"
        return {
            "models": [
                {
                    "name": model_id,
                    "displayName": display_name,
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

    async def _post_upstream(
        self,
        body: dict[str, Any],
        *,
        override_keys: list[str] | None = None,
    ) -> dict[str, Any]:
        if override_keys:
            ordered_slots = [
                KeySlot(index=i, key=k, masked=_mask_key(k))
                for i, k in enumerate(override_keys)
                if k
            ]
        else:
            ordered_slots = await self._pick_ordered_slots()
        if not ordered_slots:
            raise BridgeUpstreamError(503, "missing_api_keys", "No Google API keys configured in plugin settings.")

        url = _resolve_decisions_url(self.settings.api_base_url)
        raw_body = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        session = await self._get_session()
        timeout = aiohttp.ClientTimeout(total=self.settings.timeout_sec)
        proxy = self.settings.proxy or None
        secrets = list({*[s.key for s in ordered_slots if s.key], *self.settings.api_keys})

        last_err: BridgeUpstreamError | None = None
        for slot in ordered_slots:
            slot.total_calls += 1
            headers = {"Content-Type": "application/json"}
            if _uses_bearer_auth(self.settings.api_base_url, slot.key):
                headers["Authorization"] = f"Bearer {slot.key}"
            else:
                headers["x-goog-api-key"] = slot.key
            try:
                async with session.post(url, data=raw_body, headers=headers, timeout=timeout, proxy=proxy) as resp:
                    slot.last_status = resp.status
                    text = await resp.text()
                    if 200 <= resp.status < 300:
                        data = json.loads(text)
                        if isinstance(data, dict):
                            prompt_feedback = data.get("prompt_feedback")
                            if isinstance(prompt_feedback, dict) and prompt_feedback.get("block_reason"):
                                reason = _scrub_secrets(str(prompt_feedback["block_reason"]), secrets)
                                raise BridgeUpstreamError(
                                    400,
                                    "safety_blocked",
                                    f"Input blocked by safety filter: {reason}",
                                )
                        slot.cooldown_until = 0.0
                        return data
                    slot.total_errors += 1
                    err_code = "upstream_error"
                    err_msg = _scrub_secrets(text[:200], secrets)
                    try:
                        parsed_err = json.loads(text)
                        if isinstance(parsed_err, dict) and isinstance(parsed_err.get("error"), dict):
                            err_code = str(parsed_err["error"].get("code") or parsed_err["error"].get("status") or err_code)
                            err_msg = _scrub_secrets(str(parsed_err["error"].get("message") or err_msg), secrets)
                    except ValueError:
                        pass
                    if resp.status == 400:
                        if err_code.lower() in _SAFETY_ERROR_CODES:
                            err_code = "safety_blocked"
                        raise BridgeUpstreamError(400, err_code, err_msg)
                    last_err = BridgeUpstreamError(resp.status, err_code, err_msg)
                    if resp.status == 429:
                        cooldown_sec = _parse_retry_after_seconds(resp.headers, text, self.settings.cooldown_sec)
                    else:
                        cooldown_sec = self.settings.cooldown_sec
                    # Cool down keys on 401/403/429/5xx and fail over to next key.
                    slot.cooldown_until = time.time() + cooldown_sec
                    if self.settings.debug_mode and self.logger:
                        self.logger.warning(
                            f"[DecisionBridge] key {slot.masked} HTTP {resp.status} (cool {cooldown_sec:.0f}s), failing over."
                        )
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
                last_err = BridgeUpstreamError(
                    502,
                    "network_error",
                    _scrub_secrets(f"Upstream connection error: {type(exc).__name__}", secrets),
                )

        raise last_err or BridgeUpstreamError(502, "all_keys_failed", "All configured API keys failed.")

    async def evaluate_systemone(
        self,
        *,
        state: Any,
        questions: dict[str, Any],
        model: str = "",
        override_keys: list[str] | None = None,
    ) -> dict[str, Any]:
        if not isinstance(questions, dict) or not questions:
            raise BridgeUpstreamError(400, "invalid_request", "questions must be a non-empty object.")

        upstream_questions, local_shortcuts, api_to_orig = _translate_questions(questions)
        chosen_model = (model or "").strip() or self.settings.default_model or DEFAULT_MODEL

        answers: dict[str, Any] = dict(local_shortcuts)
        usage: dict[str, int] | None = None

        if upstream_questions:
            upstream_body = {
                "model": chosen_model,
                "input": _encode_state(state),
                "questions": upstream_questions,
            }
            resp = await self._post_upstream(upstream_body, override_keys=override_keys)
            raw_answers = resp.get("answers")
            if not isinstance(raw_answers, dict):
                raise BridgeUpstreamError(502, "invalid_response", "Upstream response missing 'answers'.")
            for api_key, ans in raw_answers.items():
                orig_key = api_to_orig.get(api_key, api_key)
                answers[orig_key] = ans
            usage = _normalize_usage(resp.get("usage"))

        ordered_answers = {k: answers[k] for k in questions if k in answers}
        result: dict[str, Any] = {
            "model": chosen_model,
            "answers": ordered_answers,
        }
        if usage is not None:
            result["usage"] = usage
        return result

    async def decide_noul(
        self,
        input_text: str,
        instructions: str,
        *,
        model: str = "",
        override_keys: list[str] | None = None,
    ) -> tuple[float, float]:
        res = await self.evaluate_systemone(
            state=input_text,
            questions={"decision": {"type": "noul", "instructions": instructions}},
            model=model,
            override_keys=override_keys,
        )
        ans = res["answers"]["decision"]
        return float(ans["noul"]), float(ans.get("confidence", ans["noul"]))

    async def decide_choice(
        self,
        input_text: str,
        instructions: str,
        criteria: dict[str, str],
        *,
        model: str = "",
        override_keys: list[str] | None = None,
    ) -> tuple[str, float]:
        res = await self.evaluate_systemone(
            state=input_text,
            questions={"decision": {"type": "choice", "instructions": instructions, "criteria": criteria}},
            model=model,
            override_keys=override_keys,
        )
        ans = res["answers"]["decision"]
        return str(ans["choice"]), float(ans.get("confidence", 1.0))
