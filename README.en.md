[English](README.en.md) | [简体中文](README.md)

<div align="center">
  <img src="assets/logo.svg" width="72" height="72" alt="Gemini Decision Bridge Logo" />
  <h1>AstrBot Gemini Decision Bridge</h1>
  <p><b>Zero-Dependency Three-Way Bridge for AstrBot</b><br>Connect Google Gemini Decisions API (<code>gemini-decision-1</code>) to System One, chat-based room-reading plugins, and native Decision Providers simultaneously</p>

  <a href="https://astrbot.app/"><img src="https://img.shields.io/badge/AstrBot-%3E%3D4.11.0-1D4ED8?style=flat-square&logo=dependabot&logoColor=white" alt="AstrBot >=4.11.0" /></a>
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.10+" /></a>
  <a href="docs/ARCHITECTURE.en.md"><img src="https://img.shields.io/badge/Dependencies-Zero-059669?style=flat-square" alt="Zero Dependencies" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-0EA5E9?style=flat-square" alt="MIT License" /></a>
  <a href="https://github.com/ToruOlenyeva/astrbot_plugin_gemini_decision_bridge/stargazers"><img src="https://img.shields.io/github/stars/ToruOlenyeva/astrbot_plugin_gemini_decision_bridge?style=flat-square&logo=github" alt="GitHub Stars" /></a>
</div>

---

> Built for <b>AstrBot (`>=4.11.0`)</b>: expose Google's zero-output-token, calibrated-probability `gemini-decision-1` endpoint across all three AstrBot decision pathways without patching any third-party plugin code.

## ✨ Key Features

- <b>Three-Way Architecture Without Modifying Third-Party Plugins</b>:
  - <b>Bridge A (Local System One Server)</b>: Serves `/v1/models` and `/v1/systemone` on `http://127.0.0.1:6209/v1` for System One clients such as `meme_manager`.
  - <b>Bridge B (Chat Decision Provider)</b>: Registers `gemini_decision_bridge` to transparently translate binary room-reading (`yes`/`no`) and frequency-selection prompts into structured `Decisions API` calls for `Group Chat Plus`.
  - <b>Bridge C (Native `DecisionProvider`)</b>: Controlled by `enable_native_decision_provider` (enabled by default), automatically registers and hot-loads `gemini_decision_native` under AstrBot's native Decision provider category (`yes_no` / `choose` / `score`).
- <b>Multi-Key Round-Robin & Automatic Failover</b>: Accepts one or more Google AI Studio API keys, balances requests across keys, and puts keys returning `HTTP 429`, `5xx`, or timeouts into automatic cooldown while retrying with the next healthy key.
- <b>Zero Output Tokens & Deterministic Speed</b>: Calls `POST /v1beta/decisions` (`total_output_tokens = 0`), eliminating chatty responses, truncated reasoning, or JSON parsing errors.
- <b>Single-Option Short-Circuit & Prompt Folding</b>: Folds System One `noul` `criteria` fields into `instructions` automatically and resolves 1-option `choice` requests locally to bypass upstream 2-option minimums.
- <b>Zero Extra Dependencies & Secure Defaults</b>: Uses only AstrBot's bundled `aiohttp`; binds `127.0.0.1` by default with optional Bearer token verification and full key redaction in logs.

---

## 🔄 Core Workflow

```mermaid
flowchart TD
    A["Meme Plugin (System One HTTP)"] -->|"/v1/systemone"| S["Bridge A: Loopback HTTP Server"]
    B["Room-Reading Plugin (text_chat)"] -->|"yes/no or 3-way choice"| P["Bridge B: Chat Decision Adapter"]
    C["Native Decision Plugin (DecisionProvider)"] -->|"yes_no / choose / score"| D["Bridge C: gemini_decision_native"]
    S --> K["GeminiDecisionClient (Round-Robin + Cooldown)"]
    P --> K
    D --> K
    K -->|"Rotating x-goog-api-key"| G["Google POST /v1beta/decisions (gemini-decision-1)"]
```

---

## 🚀 Quick Installation

### Option 1: AstrBot Plugin Marketplace (Recommended)

Open <b>Extensions -> Plugin Marketplace</b> in the AstrBot WebUI, search for `Gemini Decision Bridge` (or `astrbot_plugin_gemini_decision_bridge`), install it, and restart AstrBot.

### Option 2: Manual Git Clone

Clone the repository into your AstrBot `data/plugins/` directory and restart AstrBot:

<b>macOS / Linux (Bash)</b>
```bash
cd /path/to/AstrBot/data/plugins
git clone https://github.com/ToruOlenyeva/astrbot_plugin_gemini_decision_bridge.git
```

<b>Windows (PowerShell)</b>
```powershell
Set-Location "C:\path\to\AstrBot\data\plugins"
git clone https://github.com/ToruOlenyeva/astrbot_plugin_gemini_decision_bridge.git
```

<b>Windows (CMD)</b>
```cmd
cd /d C:\path\to\AstrBot\data\plugins
git clone https://github.com/ToruOlenyeva/astrbot_plugin_gemini_decision_bridge.git
```

---

## 📖 Usage Guide

### 1. Basic Configuration

Open the <b>Gemini Decision Bridge</b> plugin settings in AstrBot WebUI:

- `api_keys`: Add one or more Google AI Studio API keys (each free account maintains its own independent quota pool).
- `default_model`: Keep `gemini-decision-1`.
- `enable_systemone_bridge`: Keep enabled for local System One clients like `meme_manager`.
- `enable_native_decision_provider`: Automatically registers and hot-loads `gemini_decision_native` under AstrBot's native Decision providers.
- `bridge_token`: Optional random Bearer token for local `/v1/systemone` calls.
- `yes_threshold`: `noul` probability cutoff for returning `yes` (default `0.55`; lower is more active, higher is more conservative).

### 2. Connecting `meme_manager`

Configure its decision service section as follows:

- <b>Provider</b>: `System One`
- <b>Base URL</b>: `http://127.0.0.1:6209/v1`
- <b>API Token</b>: Matches `bridge_token` (or any non-empty placeholder if `bridge_token` is empty)
- <b>Model ID</b>: `gemini-decision-1`

### 3. Connecting `Group Chat Plus`

1. In AstrBot <b>Providers -> Chat</b>, add or enable a provider of type `gemini_decision_bridge` with model `gemini-decision-1` (do <b>not</b> set it as your default chat model).
2. Point `decision_ai_provider_id` in `Group Chat Plus` to that provider instance.
3. Run the admin command `/decision_bridge_status` in chat to inspect key pool health, cooldowns, and request counters.

### 4. Connecting Native `DecisionProvider` Plugins

Keep `enable_native_decision_provider` enabled. The plugin manages the full lifecycle of `gemini_decision_native` in-process without needing an HTTP base URL or duplicate key entries, and automatically unloads it when disabled.

---

## 📚 Documentation Matrix

| Document | Details | Link |
| :--- | :--- | :--- |
| <b>System Architecture (ZH)</b> | Three-way topology, calibration, failover pool, security boundary | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| <b>Architecture Design (EN)</b> | Three-way topology, calibration, failover pool, API contract | [docs/ARCHITECTURE.en.md](docs/ARCHITECTURE.en.md) |
| <b>Config Schema</b> | Full plugin configuration schema, defaults, and hints | [_conf_schema.json](_conf_schema.json) |
| <b>Plugin Metadata</b> | AstrBot Marketplace manifest and version constraints | [metadata.yaml](metadata.yaml) |

---

## 🤝 Contributing

- <b>Maintainer</b>: [ToruOlenyeva](https://github.com/ToruOlenyeva)
- Issues and Pull Requests for protocol adapters, threshold tuning, and documentation improvements are welcome.

## 📄 License

Released under the [<b>MIT License</b>](LICENSE).
