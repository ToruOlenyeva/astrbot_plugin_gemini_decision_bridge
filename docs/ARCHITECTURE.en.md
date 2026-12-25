[English](ARCHITECTURE.en.md) | [简体中文](ARCHITECTURE.md)

# Architecture Design

## 1. Core Architecture & Runtime Model

`astrbot_plugin_gemini_decision_bridge` is built for the <b>AstrBot (`>=4.11.0`)</b> plugin ecosystem with <b>zero extra third-party dependencies</b> (reusing AstrBot's bundled `aiohttp` and Python standard library). Without modifying any third-party plugin source code, it exposes Google's Gemini Decisions API (`gemini-decision-1` / `gemini-decision-2`) through three simultaneous integration bridges:

```mermaid
flowchart TD
    M["meme_manager / System One Clients"] -->|"HTTP /v1/systemone (127.0.0.1:6209)"| S["Bridge A: Local SystemOne Server"]
    G["Group Chat Plus / Chat Decision Callers"] -->|"provider.text_chat(...)"| P["Bridge B: gemini_decision_bridge (Chat Provider)"]
    N["AstrBot Native Decision Callers"] -->|"context.decision (yes_no / choose / score)"| D["Bridge C: gemini_decision_native (DecisionProvider)"]
    S --> C["GeminiDecisionClient (Multi-Key Round-Robin + Cooldown)"]
    P --> C
    D --> C
    C -->|"POST /v1beta/decisions"| API["Google or New API POST /v1beta/decisions (gemini-decision-1/2)"]
```

- <b>Bridge A (`decision_bridge/server.py`)</b>: A lightweight loopback-only `aiohttp` HTTP server (default `127.0.0.1:6209`) exposing `/v1/models` and `/v1/systemone`.
- <b>Bridge B (`decision_bridge/provider.py`)</b>: Registers the `gemini_decision_bridge` adapter via `@register_provider_adapter("gemini_decision_bridge", ...)` so plugins calling standard chat completions are routed to `Decisions API`, forwarding configured card `model` and optional per-card keys cleanly through `get_models()` and `test()`.
- <b>Bridge C (`decision_bridge/provider.py` + `main.py`)</b>: Managed by `enable_native_decision_provider`, registering and hot-loading `gemini_decision_native` under AstrBot's native `DecisionProvider` category with `get_models()` and `test()`; on terminate, unregisters only adapters carrying `_OWNED_BY = "astrbot_plugin_gemini_decision_bridge"`.
- <b>Hot-Reload Resilience (`decision_bridge/runtime.py` + `main.py`)</b>: The active runtime client is anchored in a process-level `sys` slot, and `terminate()` only clears its own reference via `clear_runtime_client`, preventing old instances from wiping newer ones. On `initialize()`, stale or unloaded `gemini_decision_bridge` and `gemini_decision_native` instances are automatically refreshed in place so hot updates take effect without restarting AstrBot.

---

## 2. Protocol Translation & Calibration

Google's `POST /v1beta/decisions` natively targets four structured decision modes (`state`, `noul`, `choice`, `score`) and returns calibrated probability distributions (`total_output_tokens = 0`):

1. <b>Lossless ASCII Key Mapping</b>: Outbound question keys (including Chinese or special characters) are mapped deterministically to `q0, q1, ...` and restored to their original keys on response, preventing HTTP 400 pattern errors.
2. <b>Empty State Guard & Safety Block Detection</b>: `None` or blank `state` inputs fall back to `"{}"`; both HTTP 400 safety codes and HTTP 200 `prompt_feedback.block_reason` are raised as `safety_blocked` without penalizing healthy API keys.
3. <b>`noul` Mode (Binary Room-Reading)</b>:
   - Accepts `true`/`false` and `true_description`/`false_description`, skipping empty strings and folding non-empty hints into `instructions`;
   - Compares the calibrated `yes` probability against the configurable `yes_threshold` (default `0.55`) to emit deterministic `yes` or `no`.
4. <b>`choice` Mode (Multi-Option Classification)</b>:
   - Google's upstream endpoint requires at least `2` candidate options; whenever a `choice` request has only `1` option, all three bridges short-circuit locally and return that option immediately.
5. <b>`score` Mode (Continuous Scoring)</b>:
   - Preserves `2..255` scoring levels and prompt bounds, returning the calibrated scalar score directly.

---

## 3. Multi-Key Pool, Concurrency & Failover

`GeminiDecisionClient` (`decision_bridge/client.py`) tracks the health state of every configured API key:

- <b>Round-Robin Dispatch, Card Overrides & Auto Auth</b>: Advances an atomic index cursor across healthy global keys; per-card keys (including `$ENV` references) override when explicitly configured on a provider card. Direct calls to `generativelanguage.googleapis.com` with non-`sk-` keys send `x-goog-api-key`, while New API (`byaiden_gemini`), custom gateways, or `sk-` tokens automatically switch to `Authorization: Bearer`.
- <b>Dynamic 429 Cooldown & Failover</b>: On `HTTP 429`, parses `Retry-After` (seconds or HTTP-date) or `google.rpc.RetryInfo.retryDelay` clamped to `[5, 3600]s`; `401/403/5xx` and timeouts cool down by `cooldown_sec` and fail over to the next key.
- <b>Proxy & URL Normalization</b>: Supports explicit `proxy` routing (disabling `trust_env` when set) and normalizes `/v1beta` / `/v1beta/decisions` suffixes via `_resolve_decisions_url()`.
- <b>All-Cooled Fallback & Diagnostics</b>: Picks earliest-expiring candidates when all keys are cooling and exposes `/decision_bridge_status` + `/decision_bridge_test` admin commands.
- <b>Credential Redaction</b>: Error payloads, logs, and status outputs are scrubbed via `_scrub_secrets()` and `_mask_proxy()` so API keys, Bearer tokens, and proxy credentials are never exposed.

---

## 4. Interface Contract & Security Boundaries

| Component | Protocol / Endpoint | Auth & Network Boundary | Key Settings |
| :--- | :--- | :--- | :--- |
| <b>System One Server</b> | `GET /v1/models`, `POST /v1/systemone` | Bound to `bridge_host` (default `127.0.0.1`), optional `Authorization: Bearer &lt;bridge_token&gt;` | `enable_systemone_bridge`, `bridge_host`, `bridge_port`, `bridge_token` |
| <b>Chat Provider Bridge</b> | AstrBot `Provider.text_chat(...)` | In-process only, shares multi-key pool | `yes_threshold`, `default_model` |
| <b>Native Decision Provider</b> | AstrBot `DecisionProvider` (`yes_no` / `choose` / `score`) | In-process direct call managed by `enable_native_decision_provider` | `enable_native_decision_provider` |
| <b>Upstream Endpoint</b> | `POST &lt;api_base_url&gt;/v1beta/decisions` | Normalized path and auto auth (`x-goog-api-key` for Google, `Authorization: Bearer` for New API / `sk-`), optional `proxy` | `api_keys`, `api_base_url`, `proxy`, `timeout_sec`, `cooldown_sec` |

> <b>Security Rule</b>: Never bind `bridge_host` to `0.0.0.0` or expose the local System One port to the public internet without an authenticated reverse proxy.
