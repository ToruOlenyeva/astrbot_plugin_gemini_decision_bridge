[English](ARCHITECTURE.en.md) | [简体中文](ARCHITECTURE.md)

# 技术架构设计 (Architecture)

## 1. 核心架构与运行模型

`astrbot_plugin_gemini_decision_bridge` 面向 <b>AstrBot (`>=4.11.0`)</b> 插件生态设计，采用<b>零额外第三方依赖</b>（仅复用 AstrBot 内置 `aiohttp` 与 Python 标准库），在不修改任意第三方插件源代码的前提下，将 Google Gemini Decisions API（`gemini-decision-1`）同时以三种接入形态暴露给不同类别的调用方：

```mermaid
flowchart TD
    M["meme_manager 等 System One 插件"] -->|"HTTP /v1/systemone (127.0.0.1:6209)"| S["Bridge A: Local SystemOne Server"]
    G["Group Chat Plus 等读空气插件"] -->|"provider.text_chat(...)"| P["Bridge B: gemini_decision_bridge (Chat Provider)"]
    N["AstrBot 原生判断调用方"] -->|"context.decision (yes_no / choose / score)"| D["Bridge C: gemini_decision_native (DecisionProvider)"]
    S --> C["GeminiDecisionClient (多密钥轮询 + 冷却熔断)"]
    P --> C
    D --> C
    C -->|"POST /v1beta/decisions"| API["Google Gemini Decisions API (gemini-decision-1)"]
```

- <b>Bridge A（`decision_bridge/server.py`）</b>：仅监听回环地址（默认 `127.0.0.1:6209`）的轻量 `aiohttp` HTTP 服务，实现 `/v1/models` 与 `/v1/systemone` 端点。
- <b>Bridge B（`decision_bridge/provider.py`）</b>：通过 `@register_provider_adapter("gemini_decision_bridge", ...)` 向 AstrBot 注册兼容对话接口的决策提供商，将纯文本提示词（如读空气二元判断与频率调节三选一）自动转译为结构化 `Decisions API` 请求。
- <b>Bridge C（`decision_bridge/provider.py` + `main.py`）</b>：由 `enable_native_decision_provider` 开关控制，启动时通过 AstrBot `provider_manager` 自动注册并热加载 `gemini_decision_native`（原生 `DecisionProvider` 分类），关闭时自动停用并卸载。

---

## 2. 协议翻译与概率校准机制

Google `POST /v1beta/decisions` 原生面向四类决策任务（`state`、`noul`、`choice`、`score`），并采用校准概率分布输出（`total_output_tokens = 0`）：

1. <b>`state` 任务</b>：直接映射为 `noul` / `state` 指令，返回状态摘要或概率最高判定。
2. <b>`noul` 任务（读空气 / 布尔判定）</b>：
   - Google 原生 `noul` 载荷不支持独立的 `criteria` 字段，插件自动将其折叠注入 `instructions` 中，保证判断标准不丢失；
   - 将返回的 `yes` 概率与可配置的 `yes_threshold`（默认 `0.55`）比较，输出精确 `yes` 或 `no`。
3. <b>`choice` 任务（多选项分类）</b>：
   - Google 上游要求候选选项至少 `2` 个；当收到仅包含 `1` 个选项的 `choice` 请求时，Bridge A/B/C 均在本地直接短路返回唯一选项，避免上游校验失败。
4. <b>`score` 任务（连续区间打分）</b>：
   - 保持 `min_score`、`max_score` 与 `prompt` 约束，直接透传并返回校准后的数值分数。

---

## 3. 多密钥池、并发控制与熔断策略

核心客户端 `GeminiDecisionClient`（`decision_bridge/client.py`）维护所有配置密钥的运行状态：

- <b>轮询分发</b>：每次请求按原子游标依次选取处于健康状态的 API Key，将并发压力均摊到多个 Google AI Studio 免费密钥。
- <b>故障隔离与冷却</b>：当某一密钥返回 `HTTP 429`（速率/日限额触发）、`HTTP 5xx` 或发生网络超时时，立即将该密钥标记冷却 `cooldown_sec`（默认 `60` 秒），并在同一次请求内自动切换下一把可用密钥重试。
- <b>全冷却兜底</b>：若密钥池全部处于冷却期，按最早到期时间尝试兜底或快速返回明确错误原因，防止长时间挂起阻塞消息流水线。
- <b>隐私脱敏</b>：所有日志与 `/decision_bridge_status` 状态输出仅展示脱敏前缀/尾号，绝不输出完整 API Key 或 Bearer Token。

---

## 4. 接口契约与安全边界

| 组件 | 协议 / 端点 | 鉴权与网络边界 | 核心配置项 |
| :--- | :--- | :--- | :--- |
| <b>System One 服务</b> | `GET /v1/models`、`POST /v1/systemone` | 仅监听 `bridge_host`（默认 `127.0.0.1`），支持可选 `Authorization: Bearer &lt;bridge_token&gt;` | `enable_systemone_bridge`、`bridge_host`、`bridge_port`、`bridge_token` |
| <b>对话型决策适配器</b> | AstrBot `Provider.text_chat(...)` | 进程内调用，仅复用全局密钥池 | `yes_threshold`、`default_model` |
| <b>原生判断适配器</b> | AstrBot `DecisionProvider` (`yes_no` / `choose` / `score`) | 进程内直连，受 `enable_native_decision_provider` 生命周期托管 | `enable_native_decision_provider` |
| <b>上游决策接口</b> | `POST &lt;api_base_url&gt;/v1beta/decisions` | 按 `x-goog-api-key` 注入当前轮询密钥 | `api_keys`、`api_base_url`、`timeout_sec`、`cooldown_sec` |

> <b>安全红线</b>：切勿在无前置反向代理与身份认证的情况下将 `bridge_host` 设为 `0.0.0.0` 并暴露公网端口。
