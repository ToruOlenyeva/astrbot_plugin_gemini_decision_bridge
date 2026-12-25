[English](README.en.md) | [简体中文](README.md)

<div align="center">
  <img src="assets/logo.svg" width="72" height="72" alt="Gemini Decision Bridge Logo" />
  <h1>AstrBot Gemini Decision Bridge</h1>
  <p><b>零额外依赖的三栖决策桥接插件</b><br>将 Google Gemini Decisions API (<code>gemini-decision-1</code> / <code>gemini-decision-2</code>) 同时桥接至 System One、读空气对话适配器与 AstrBot 原生判断分类（兼容 New API Bearer 鉴权）</p>

  <a href="https://astrbot.app/"><img src="https://img.shields.io/badge/AstrBot-%3E%3D4.11.0-1D4ED8?style=flat-square&logo=dependabot&logoColor=white" alt="AstrBot >=4.11.0" /></a>
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.10+" /></a>
  <a href="docs/ARCHITECTURE.md"><img src="https://img.shields.io/badge/Dependencies-Zero-059669?style=flat-square" alt="Zero Dependencies" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-0EA5E9?style=flat-square" alt="MIT License" /></a>
  <a href="https://github.com/ToruOlenyeva/astrbot_plugin_gemini_decision_bridge/stargazers"><img src="https://img.shields.io/github/stars/ToruOlenyeva/astrbot_plugin_gemini_decision_bridge?style=flat-square&logo=github" alt="GitHub Stars" /></a>
</div>

---

> 专为 <b>AstrBot (`>=4.11.0`)</b> 设计：无需修改任何第三方群聊或表情包插件源码，即可把零输出 Token、亚秒级校准概率的 Google `gemini-decision-1` / `gemini-decision-2` 模型同时接入 AstrBot 生态的三大决策入口，并原生兼容直连 Google AI Studio 与经由 New API（`byaiden_gemini` 插件）统一收口。

## ✨ 核心特性

- <b>三栖桥接 · 零侵入第三方插件</b>：
  - <b>桥 A（System One 本地服务）</b>：在 `http://127.0.0.1:6209/v1` 提供兼容 `/v1/models` 与 `/v1/systemone` 的本地回环接口，可直接接入 `meme_manager` 等 System One 生态插件。
  - <b>桥 B（对话型决策适配器）</b>：注册 `gemini_decision_bridge` 提供商，自动识别 `Group Chat Plus` 等插件发来的 `yes/no` 读空气请求与频率调节三选一请求，支持在 WebUI 卡片填入模型名后直接点击「获取模型列表」与「测试可用」。
  - <b>桥 C（AstrBot 原生「判断」提供商）</b>：通过配置开关 `enable_native_decision_provider`（默认开启），启动时自动在「模型提供商 -> 判断」下热加载 `gemini_decision_native`，支持原生 `yes_no` / `choose` / `score` 及测试校验。
- <b>多密钥轮询与自动容灾</b>：支持配置 1 把或多把 Google AI Studio API Key 或 New API（`byaiden_gemini`）的 `sk-` 令牌（卡片单独填写时优先使用，留空自动回落全局密钥池）；遇 `HTTP 429` 自动解析 `Retry-After` / `retryDelay` 动态冷却，`5xx` 或超时按配置冷却并自动切换下一把密钥重试。
- <b>零输出 Token 极速响应</b>：基于 Google 原生概率分类接口（`total_output_tokens = 0`），自动将中文/特殊问题键映射为 `q0, q1...` 并在返回时无损还原，空 `state` 自动兜底 `"{}"`，同时识别 HTTP 400 与 HTTP 200 `prompt_feedback` 安全拦截并脱敏日志。
- <b>单选项短路与指令增强</b>：自动将 System One `noul` 请求中的非空 `criteria` 折叠注入 `instructions`，并对仅 `1` 个候选选项的 `choice` 请求做本地短路返回。
- <b>零额外依赖 · 代理与安全隔离</b>：仅使用 AstrBot 内置 `aiohttp`；支持可选 `proxy` 配置与 URL 路径智能去重；本地服务默认绑定 `127.0.0.1` 并支持可选 Bearer Token 鉴权，报错与状态面板自动隐藏原始密钥和代理凭据。

---

## 🔄 核心工作流原理

```mermaid
flowchart TD
    A["表情包插件 (System One HTTP)"] -->|"/v1/systemone"| S["Bridge A: 回环服务端"]
    B["读空气插件 (text_chat)"] -->|"yes/no / 三选一"| P["Bridge B: 对话决策适配器"]
    C["原生判断插件 (DecisionProvider)"] -->|"yes_no / choose / score"| D["Bridge C: gemini_decision_native"]
    S --> K["GeminiDecisionClient (多密钥轮询 + 冷却切换)"]
    P --> K
    D --> K
    K -->|"x-goog-api-key / Bearer"| G["Google 或 New API POST /v1beta/decisions (gemini-decision-1/2)"]
```

---

## 🚀 快速安装

### 方式一：AstrBot 插件市场（推荐）

在 AstrBot WebUI 中打开 <b>扩展 -> 插件市场</b>，搜索 `Gemini Decision Bridge`（或 `astrbot_plugin_gemini_decision_bridge`）并点击安装，随后重启或重载插件即可。

### 方式二：手动克隆到插件目录

在 AstrBot 宿主机插件目录（`data/plugins/`）下执行对应系统命令后重启 AstrBot：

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

## 📖 使用方法指南

### 1. 基础配置

打开 AstrBot WebUI 中的 <b>Gemini Decision Bridge</b> 插件设置页面：

- `api_keys`：填入 1 个或多个 Google AI Studio API Key，或填入 New API（`byaiden_gemini` 插件）的 `sk-` 令牌。
- `api_base_url`：默认 `https://generativelanguage.googleapis.com`（使用 `x-goog-api-key`）；指向 New API 等自定义网关或使用 `sk-` 令牌时自动切换为 `Authorization: Bearer`，并自动去重拼接 `/v1beta/decisions`。
- `proxy`：可选 HTTP/HTTPS 代理地址（如 `http://127.0.0.1:7890`）；留空沿用宿主机环境。
- `default_model`：支持 `gemini-decision-1`（默认）或 `gemini-decision-2`。
- `enable_systemone_bridge`：需要接入表情包管理器等 System One 插件时保持开启。
- `enable_native_decision_provider`：开启后自动创建并热加载原生判断提供商 `gemini_decision_native`。
- `bridge_token`：建议填写随机鉴权字符串。
- `yes_threshold`：读空气 `yes` 判定阈值，默认 `0.55`（调低更积极，调高更谨慎）。

### 2. 对接 `meme_manager`（表情包管理器）

在「决策服务接口」中填写以下参数：

- <b>服务提供方</b>：`System One 决策服务`
- <b>决策服务基础地址</b>：`http://127.0.0.1:6209/v1`
- <b>决策服务密钥</b>：与本插件 `bridge_token` 一致（留空时可填任意占位字符串）
- <b>决策模型 ID</b>：`gemini-decision-2`（推荐）或 `gemini-decision-1`（点击「获取列表」与「测试连接」验证通过即可）

### 3. 对接 `Group Chat Plus`（群聊读空气）与自检指令

1. 在 AstrBot「模型提供商 -> 对话」中新增或启用类型为 `gemini_decision_bridge`、模型为 `gemini-decision-2`（推荐）或 `gemini-decision-1` 的实例（<b>切勿设为默认对话主模型</b>），填入模型后可直接点击「测试可用」验证该模型连通性；卡片 `key` 留空时自动复用全局密钥池，单独填写时优先使用卡片密钥。
2. 在 `Group Chat Plus` 设置中将「读空气 AI 提供商（`decision_ai_provider_id`）」指向该实例。
3. 在群聊或私聊发送管理员指令 `/decision_bridge_status` 查看密钥池与代理状态，或发送 `/decision_bridge_test [model]` 一键联测 `noul` / `choice` / `score` 三题型并返回延迟（ms）。

### 4. 对接 AstrBot 原生「判断」分类插件

保持 `enable_native_decision_provider` 为开启状态即可，插件启动后会自动在「模型提供商 -> 判断」分类创建并加载 `gemini_decision_native`，无需手工配置 URL 或密钥；关闭开关并重载插件即可自动卸载。

---

## 📚 官方技术文档中心

| 模块名称 | 说明与技术细节 | 链接 |
| :--- | :--- | :--- |
| <b>系统架构设计（中文）</b> | 三栖拓扑、协议翻译与校准、多密钥熔断与安全边界 | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| <b>Architecture Design (EN)</b> | Three-way topology, calibration, failover pool, API contract | [docs/ARCHITECTURE.en.md](docs/ARCHITECTURE.en.md) |
| <b>配置 Schema 清单</b> | 全部插件配置项类型、默认值与说明 | [_conf_schema.json](_conf_schema.json) |
| <b>插件市场清单</b> | AstrBot 插件元数据与版本声明 | [metadata.yaml](metadata.yaml) |

---

## 🤝 贡献与维护

- <b>维护者</b>：[ToruOlenyeva](https://github.com/ToruOlenyeva)
- 欢迎通过 Issue 与 Pull Request 提交协议兼容增强、阈值调优经验或文档改进。

## 📄 开源协议

本项目基于 [<b>MIT License</b>](LICENSE) 开源。
