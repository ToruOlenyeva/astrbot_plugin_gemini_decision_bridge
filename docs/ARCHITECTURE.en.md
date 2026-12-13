[English](ARCHITECTURE.en.md) | [简体中文](ARCHITECTURE.md)

# Architecture Design

## 1. Core Architecture & Runtime Model

`astrbot_plugin_gemini_decision_bridge` is built for the <b>AstrBot (`>=4.11.0`)</b> plugin ecosystem with <b>zero extra third-party dependencies</b> (reusing AstrBot's bundled `aiohttp` and Python standard library). Without modifying any third-party plugin source code, it exposes Google's Gemini Decisions API (`gemini-decision-1`) through three simultaneous integration bridges:

```mermaid
flowchart TD
    M["meme_manager / System One Clients"] -->|"HTTP /v1/systemone (127.0.0.1:6209)"| S["Bridge A: Local SystemOne Server"]
    G["Group Chat Plus / Chat Decision Callers"] -->|"provider.text_chat(...)"| P["Bridge B: gemini_decision_bridge (Chat Provider)"]
    N["AstrBot Native Decision Callers"] -->|"context.decision (yes_no / choose / score)"| D["Bridge C: gemini_decision_native (DecisionProvider)"]
    S --> C["GeminiDecisionClient (Multi-Key Round-Robin + Cooldown)"]
    P --> C
    D --> C
    C -->|"POST /v1beta/decisions"| API["Google Gemini Decisions API (gemini-decision-1)"]
```

- <b>Bridge A (`decision_bridge/server.py`)</b>: A lightweight loopback-only `aiohttp` HTTP server (default `127.0.0.1:6209`) exposing `/v1/models` and `/v1/systemone`.
- <b>Bridge B (`decision_bridge/provider.py`)</b>: Registers the `gemini_decision_bridge` adapter via `@register_provider_adapter("gemini_decision_bridge", ...)` so plugins calling standard chat completions for binary room-reading or frequency selection are transparently routed to `Decisions API`.
- <b>Bridge C (`decision_bridge/provider.py` + `main.py`)</b>: Managed by `enable_native_decision_provider`, automatically registering and hot-loading `gemini_decision_native` under AstrBot's native `DecisionProvider` category on startup, and cleanly unloading it when disabled.

---

## 2. Protocol Translation & Calibration

Google's `POST /v1beta/decisions` natively targets four structured decision modes (`state`, `noul`, `choice`, `score`) and returns calibrated probability distributions (`total_output_tokens = 0`):

1. <b>`state` Mode</b>: Maps state labels directly and returns the top-ranked state summary.
2. <b>`noul` Mode (Binary Room-Reading)</b>:
   - Because Google's upstream `noul` schema does not accept a separate `criteria` field, the plugin folds `criteria` hints directly into `instructions`;
   - Compares the calibrated `yes` probability against the configurable `yes_threshold` (default `0.55`) to emit deterministic `yes` or `no`.
3. <b>`choice` Mode (Multi-Option Classification)</b>:
   - Google's upstream endpoint requires at least `2` candidate options; whenever a `choice` request has only `1` option, all three bridges short-circuit locally and return that option immediately.
4. <b>`score` Mode (Continuous Scoring)</b>:
   - Preserves `min_score`, `max_score`, and evaluation prompt bounds, returning the calibrated scalar score directly.

---

## 3. Multi-Key Pool, Concurrency & Failover

`GeminiDecisionClient` (`decision_bridge/client.py`) tracks the health state of every configured API key:

- <b>Round-Robin Dispatch</b>: Advances an atomic index cursor across healthy keys so concurrent requests spread evenly across multiple Google AI Studio keys.
- <b>Error Isolation & Cooldown</b>: When a key hits `HTTP 429` (rate or daily quota limit), `HTTP 5xx`, or network timeouts, it is placed into cooldown for `cooldown_sec` (default `60` seconds) while the same request transparently fails over to the next healthy key.
- <b>All-Cooled Fallback</b>: If every key is currently cooling down, the client picks the earliest-expiring candidate or fails fast with an actionable diagnostic rather than stalling AstrBot's message pipeline.
- <b>Credential Redaction</b>: Logs and `/decision_bridge_status` only expose redacted key prefixes/suffixes; raw keys and Bearer tokens are never logged.

---

## 4. Interface Contract & Security Boundaries

| Component | Protocol / Endpoint | Auth & Network Boundary | Key Settings |
| :--- | :--- | :--- | :--- |
| <b>System One Server</b> | `GET /v1/models`, `POST /v1/systemone` | Bound to `bridge_host` (default `127.0.0.1`), optional `Authorization: Bearer &lt;bridge_token&gt;` | `enable_systemone_bridge`, `bridge_host`, `bridge_port`, `bridge_token` |
| <b>Chat Provider Bridge</b> | AstrBot `Provider.text_chat(...)` | In-process only, shares multi-key pool | `yes_threshold`, `default_model` |
| <b>Native Decision Provider</b> | AstrBot `DecisionProvider` (`yes_no` / `choose` / `score`) | In-process direct call managed by `enable_native_decision_provider` | `enable_native_decision_provider` |
| <b>Upstream Endpoint</b> | `POST &lt;api_base_url&gt;/v1beta/decisions` | Injects active round-robin `x-goog-api-key` | `api_keys`, `api_base_url`, `timeout_sec`, `cooldown_sec` |

> <b>Security Rule</b>: Never bind `bridge_host` to `0.0.0.0` or expose the local System One port to the public internet without an authenticated reverse proxy.
