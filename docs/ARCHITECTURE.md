[English](ARCHITECTURE.en.md) | [简体中文](ARCHITECTURE.md)

# 技术架构设计 (Architecture)

## 1. 核心架构与运行模型

`astrbot_plugin_gemini_decision_bridge` 面向 <b>AstrBot (`>=4.11.0`)</b> 插件生态设计，采用<b>零额外第三方依赖</b>（仅复用 AstrBot 内置 `aiohttp` 与 Python 标准库），在不修改任意第三方插件源代码的前提下，将 Google Gemini Decisions API（`gemini-decision-1` / `gemini-decision-2`）同时以三种接入形态暴露给不同类别的调用方：

```mermaid
flowchart TD
    M["meme_manager 等 System One 插件"] -->|"HTTP /v1/systemone (127.0.0.1:6209)"| S["Bridge A: Local SystemOne Server"]
    G["Group Chat Plus 等读空气插件"] -->|"provider.text_chat(...)"| P["Bridge B: gemini_decision_bridge (Chat Provider)"]
    N["AstrBot 原生判断调用方"] -->|"context.decision (yes_no / choose / score)"| D["Bridge C: gemini_decision_native (DecisionProvider)"]
    S --> C["GeminiDecisionClient (多密钥轮询 + 冷却熔断)"]
    P --> C
    D --> C
    C -->|"POST /v1beta/decisions"| API["Google 或 New API POST /v1beta/decisions (gemini-decision-1/2)"]
```

- <b>Bridge A（`decision_bridge/server.py`）</b>：仅监听回环地址（默认 `127.0.0.1:6209`）的轻量 `aiohttp` HTTP 服务，实现 `/v1/models` 与 `/v1/systemone` 端点。
- <b>Bridge B（`decision_bridge/provider.py`）</b>：通过 `@register_provider_adapter("gemini_decision_bridge", ...)` 向 AstrBot 注册兼容对话接口的决策提供商，将纯文本提示词自动转译为结构化 `Decisions API` 请求；支持透传卡片填写的 `model` 与可选卡片级密钥覆盖，并在 WebUI「测试可用」/ `get_models()` 链路中完整生效。
- <b>Bridge C（`decision_bridge/provider.py` + `main.py`）</b>：由 `enable_native_decision_provider` 开关控制，启动时通过 AstrBot `provider_manager` 自动注册并热加载 `gemini_decision_native`（原生 `DecisionProvider` 分类），补全 `get_models()` 与 `test()`；插件卸载时依据 `_OWNED_BY` 归属标记干净注销己方适配器，不误伤外部适配器。
- <b>热重载弹性（`decision_bridge/runtime.py` + `main.py`）</b>：运行态客户端同步锚定到进程级槽位（`sys`），旧实例 `terminate()` 仅清理自身引用（`clear_runtime_client`），避免覆盖新实例；`initialize()` 启动时自动扫描并原地重建类对象过时或未加载的 `gemini_decision_bridge` 与 `gemini_decision_native` 实例，确保插件免重启热更新即时恢复。

---

## 2. 协议翻译与概率校准机制

Google `POST /v1beta/decisions` 原生面向四类决策任务（`state`、`noul`、`choice`、`score`），并采用校准概率分布输出（`total_output_tokens = 0`）：

1. <b>ASCII 问题键无损映射</b>：发送请求前将任意问题键（如中文键名）统一重映射为 `q0, q1, ...`，收到响应后再按映射表无损还原原始键名，彻底规避上游正则校验 `HTTP 400`。
2. <b>空输入兜底与安全拦截双识别</b>：`None` 或全空白 `state` 自动兜底为 `"{}"`；同时捕获 HTTP 400 安全错误码与 HTTP 200 `prompt_feedback.block_reason` 并转为 `safety_blocked` 明确异常，不误罚当前密钥。
3. <b>`noul` 任务（读空气 / 布尔判定）</b>：
   - 兼容 `true`/`false` 与 `true_description`/`false_description`，自动剔除空描述并将有效提示折叠注入 `instructions`；
   - 将返回的 `yes` 概率与可配置的 `yes_threshold`（默认 `0.55`）比较，输出精确 `yes` 或 `no`。
4. <b>`choice` 任务（多选项分类）</b>：
   - Google 上游要求候选选项至少 `2` 个；当收到仅包含 `1` 个选项的 `choice` 请求时，Bridge A/B/C 均在本地直接短路返回唯一选项，避免上游校验失败。
5. <b>`score` 任务（连续区间打分）</b>：
   - 保持 `2..255` 级评分标准与 `instructions` 约束，直接透传并返回校准后的数值分数。

---

## 3. 多密钥池、并发控制与熔断策略

核心客户端 `GeminiDecisionClient`（`decision_bridge/client.py`）维护所有配置密钥的运行状态：

- <b>轮询分发、卡片覆盖与自动鉴权切换</b>：每次请求按原子游标依次选取处于健康状态的 API Key；若提供商卡片独立配置了密钥列表（含 `$ENV` 环境变量引用），则优先使用卡片密钥。直连官方 `generativelanguage.googleapis.com` 且密钥不以 `sk-` 开头时自动发送 `x-goog-api-key`；指向 New API（`byaiden_gemini`）/ 自定义网关或使用 `sk-` 令牌时自动切换为 `Authorization: Bearer`。
- <b>动态 429 冷却与故障隔离</b>：遇 `HTTP 429` 时优先解析响应头 `Retry-After`（秒数或 HTTP-date）与响应体 `google.rpc.RetryInfo.retryDelay`，并夹紧至 `[5, 3600]s` 作为精准冷却时长；`401/403/5xx` 或网络超时则按 `cooldown_sec` 冷却并切下一把密钥重试。
- <b>代理与 URL 去重</b>：支持显式配置 `proxy`（启用时自动关闭 `trust_env` 避免环境变量冲突），`_resolve_decisions_url()` 自动处理 `/v1beta` 与 `/v1beta/decisions` 后缀避免重复拼接。
- <b>全冷却兜底与诊断</b>：若密钥池全部处于冷却期，按最早到期时间尝试兜底；提供 `/decision_bridge_status` 与 `/decision_bridge_test` 两条管理员诊断指令。
- <b>隐私脱敏</b>：所有错误文本、日志与状态输出均经 `_scrub_secrets()` / `_mask_proxy()` 脱敏，绝不泄露原始 API Key、Bearer Token 或代理凭据。

---

## 4. 接口契约与安全边界

| 组件 | 协议 / 端点 | 鉴权与网络边界 | 核心配置项 |
| :--- | :--- | :--- | :--- |
| <b>System One 服务</b> | `GET /v1/models`、`POST /v1/systemone` | 仅监听 `bridge_host`（默认 `127.0.0.1`），支持可选 `Authorization: Bearer &lt;bridge_token&gt;` | `enable_systemone_bridge`、`bridge_host`、`bridge_port`、`bridge_token` |
| <b>对话型决策适配器</b> | AstrBot `Provider.text_chat(...)` | 进程内调用，仅复用全局密钥池 | `yes_threshold`、`default_model` |
| <b>原生判断适配器</b> | AstrBot `DecisionProvider` (`yes_no` / `choose` / `score`) | 进程内直连，受 `enable_native_decision_provider` 生命周期托管 | `enable_native_decision_provider` |
| <b>上游决策接口</b> | `POST &lt;api_base_url&gt;/v1beta/decisions` | 自动路径去重与鉴权切换（官方走 `x-goog-api-key`，New API / `sk-` 走 `Authorization: Bearer`），支持显式 `proxy` | `api_keys`、`api_base_url`、`proxy`、`timeout_sec`、`cooldown_sec` |

> <b>安全红线</b>：切勿在无前置反向代理与身份认证的情况下将 `bridge_host` 设为 `0.0.0.0` 并暴露公网端口。
