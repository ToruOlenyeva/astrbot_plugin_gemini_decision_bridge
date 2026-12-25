"""AstrBot plugin bridging Google Gemini Decisions API to System One, Chat, and Native Decision callers."""

from __future__ import annotations

import time
from copy import deepcopy
from typing import Any

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star
from astrbot.core.provider.register import (
    provider_cls_map,
    provider_registry,
    register_provider_adapter,
)

from .decision_bridge.client import BridgeSettings, GeminiDecisionClient
from .decision_bridge.provider import (
    DEFAULT_CONFIG,
    HAS_NATIVE_DECISION_API,
    NATIVE_DECISION_DEFAULT_CONFIG,
    NATIVE_DECISION_PROVIDER_TYPE,
    PLUGIN_OWNER_TAG,
    PROVIDER_TYPE,
    GeminiDecisionBridgeProvider,
    ProviderType,
)
if HAS_NATIVE_DECISION_API:
    from .decision_bridge.provider import GeminiNativeDecisionProvider

from .decision_bridge.runtime import clear_runtime_client, set_runtime_client
from .decision_bridge.server import SystemOneBridgeServer


def _register_adapter_idempotent(
    type_name: str,
    desc: str,
    cls: type[Any],
    *,
    provider_type: Any = None,
    default_config_tmpl: dict[str, Any] | None = None,
    provider_display_name: str | None = None,
) -> None:
    """Register or refresh an adapter safely across plugin reloads without clobbering foreign adapters."""
    existing = provider_cls_map.get(type_name)
    if existing is not None and getattr(existing.cls_type, "_OWNED_BY", None) != PLUGIN_OWNER_TAG:
        logger.warning(
            f"[DecisionBridge] Adapter '{type_name}' already owned by another provider; skipping overwrite."
        )
        return
    provider_cls_map.pop(type_name, None)
    provider_registry[:] = [
        pm
        for pm in provider_registry
        if not (pm.type == type_name and getattr(pm.cls_type, "_OWNED_BY", None) == PLUGIN_OWNER_TAG)
    ]
    kwargs: dict[str, Any] = {
        "default_config_tmpl": default_config_tmpl,
        "provider_display_name": provider_display_name,
    }
    if provider_type is not None:
        kwargs["provider_type"] = provider_type
    register_provider_adapter(type_name, desc, **kwargs)(cls)


def _unregister_owned_adapters() -> None:
    """Remove plugin-owned adapters from AstrBot provider registry on plugin unload."""
    for type_name in (PROVIDER_TYPE, NATIVE_DECISION_PROVIDER_TYPE):
        existing = provider_cls_map.get(type_name)
        if existing is not None and getattr(existing.cls_type, "_OWNED_BY", None) == PLUGIN_OWNER_TAG:
            provider_cls_map.pop(type_name, None)
        provider_registry[:] = [
            pm
            for pm in provider_registry
            if not (pm.type == type_name and getattr(pm.cls_type, "_OWNED_BY", None) == PLUGIN_OWNER_TAG)
        ]


class GeminiDecisionBridgePlugin(Star):
    """Registers gemini_decision_bridge/native adapters and runs the System One HTTP bridge."""

    def __init__(self, context: Context, config: AstrBotConfig = None):
        super().__init__(context)
        self.config = config or {}
        self.settings = BridgeSettings.from_dict(dict(self.config))
        self.client = GeminiDecisionClient(self.settings, logger=logger)
        self.server = SystemOneBridgeServer(self.client, logger=logger)
        set_runtime_client(self.client)

        template = deepcopy(DEFAULT_CONFIG)
        template["model"] = self.settings.default_model
        _register_adapter_idempotent(
            PROVIDER_TYPE,
            "Google Gemini Decisions API (gemini-decision-1/2) 对话桥接提供商，适用于读空气插件",
            GeminiDecisionBridgeProvider,
            default_config_tmpl=template,
            provider_display_name="Gemini Decision Bridge",
        )

        if HAS_NATIVE_DECISION_API:
            native_tmpl = deepcopy(NATIVE_DECISION_DEFAULT_CONFIG)
            native_tmpl["model"] = self.settings.default_model
            _register_adapter_idempotent(
                NATIVE_DECISION_PROVIDER_TYPE,
                "Google Gemini Decisions API (gemini-decision-1/2) 原生「判断」分类提供商",
                GeminiNativeDecisionProvider,
                provider_type=ProviderType.DECISION,
                default_config_tmpl=native_tmpl,
                provider_display_name="Gemini Decision Native",
            )

    def _is_native_decision_loaded(self) -> bool:
        pm = getattr(self.context, "provider_manager", None)
        inst_map = getattr(pm, "inst_map", None) if pm else None
        return bool(isinstance(inst_map, dict) and NATIVE_DECISION_PROVIDER_TYPE in inst_map)

    async def _sync_native_decision_provider(self, enable: bool) -> None:
        """Auto-create/enable or disable/unload the native 判断 category provider entry."""
        if not HAS_NATIVE_DECISION_API:
            if enable:
                logger.warning(
                    "[DecisionBridge] Current AstrBot version lacks DecisionProvider; native 判断 provider skipped."
                )
            return

        cfg = self.context.get_config() if hasattr(self.context, "get_config") else None
        providers = cfg.get("provider") if cfg is not None else None
        pm = getattr(self.context, "provider_manager", None)

        entry = None
        if isinstance(providers, list):
            for item in providers:
                if isinstance(item, dict) and item.get("id") == NATIVE_DECISION_PROVIDER_TYPE:
                    entry = item
                    break

        changed = False
        if isinstance(entry, dict) and not isinstance(entry.get("key"), list):
            entry["key"] = [""]
            changed = True

        if enable:
            desired_model = self.settings.default_model
            if entry is None and isinstance(providers, list):
                entry = deepcopy(NATIVE_DECISION_DEFAULT_CONFIG)
                entry["enable"] = True
                entry["model"] = desired_model
                providers.append(entry)
                changed = True
            elif isinstance(entry, dict):
                updates = {
                    "type": NATIVE_DECISION_PROVIDER_TYPE,
                    "provider": NATIVE_DECISION_PROVIDER_TYPE,
                    "provider_type": "decision",
                    "enable": True,
                    "model": desired_model,
                }
                for k, v in updates.items():
                    if entry.get(k) != v:
                        entry[k] = v
                        changed = True

            if changed and cfg is not None and hasattr(cfg, "save_config"):
                cfg.save_config()

            if pm is not None and isinstance(entry, dict):
                pm_providers = getattr(pm, "providers_config", None)
                if isinstance(pm_providers, list) and pm_providers is not providers:
                    pm_entry = next(
                        (
                            item
                            for item in pm_providers
                            if isinstance(item, dict) and item.get("id") == NATIVE_DECISION_PROVIDER_TYPE
                        ),
                        None,
                    )
                    if pm_entry is None:
                        pm_providers.append(deepcopy(entry))
                    else:
                        pm_entry.update(entry)

                existing = getattr(pm, "inst_map", {}).get(NATIVE_DECISION_PROVIDER_TYPE)
                if existing is not None and (
                    not isinstance(existing, GeminiNativeDecisionProvider)
                    or getattr(existing, "model_name", None) != desired_model
                ):
                    await pm.terminate_provider(NATIVE_DECISION_PROVIDER_TYPE)
                    existing = None
                if existing is None:
                    await pm.load_provider(deepcopy(entry))
                    logger.info(
                        f"[DecisionBridge] Native 判断 provider '{NATIVE_DECISION_PROVIDER_TYPE}' enabled and loaded."
                    )
        else:
            if pm is not None and NATIVE_DECISION_PROVIDER_TYPE in getattr(pm, "inst_map", {}):
                await pm.terminate_provider(NATIVE_DECISION_PROVIDER_TYPE)
                logger.info(
                    f"[DecisionBridge] Native 判断 provider '{NATIVE_DECISION_PROVIDER_TYPE}' unloaded."
                )
            if isinstance(entry, dict) and entry.get("enable") is not False:
                entry["enable"] = False
                changed = True
            if changed and cfg is not None and hasattr(cfg, "save_config"):
                cfg.save_config()

    async def _refresh_stale_bridge_providers(self) -> None:
        """Reload stale or unloaded gemini_decision_bridge chat provider instances after hot reload."""
        pm = getattr(self.context, "provider_manager", None)
        inst_map = getattr(pm, "inst_map", None) if pm is not None else None
        if pm is None or not isinstance(inst_map, dict):
            return

        cfg_sources: list[Any] = []
        pm_providers = getattr(pm, "providers_config", None)
        if isinstance(pm_providers, list):
            cfg_sources.append(pm_providers)
        if hasattr(self.context, "get_config"):
            cfg = self.context.get_config()
            if cfg is not None and isinstance(cfg.get("provider"), list):
                cfg_sources.append(cfg.get("provider"))

        cfg_by_id: dict[str, dict[str, Any]] = {}
        for source in cfg_sources:
            for item in source:
                if not isinstance(item, dict):
                    continue
                pid = str(item.get("id") or "").strip()
                ptype = str(item.get("type") or item.get("provider") or "").strip()
                if pid and ptype == PROVIDER_TYPE and pid not in cfg_by_id:
                    cfg_by_id[pid] = item

        for pid, inst in list(inst_map.items()):
            inst_cls = type(inst)
            is_bridge_inst = pid in cfg_by_id or (
                getattr(inst_cls, "_OWNED_BY", None) == PLUGIN_OWNER_TAG
                and inst_cls.__name__ == "GeminiDecisionBridgeProvider"
            )
            if not is_bridge_inst or isinstance(inst, GeminiDecisionBridgeProvider):
                continue

            entry = cfg_by_id.get(pid) or getattr(inst, "provider_config", None)
            if isinstance(entry, dict) and entry.get("enable", True):
                await pm.terminate_provider(pid)
                await pm.load_provider(deepcopy(entry))
                logger.info(
                    f"[DecisionBridge] Refreshed stale chat bridge provider '{pid}' after plugin reload."
                )

        for pid, entry in cfg_by_id.items():
            if entry.get("enable") and pid not in inst_map:
                await pm.load_provider(deepcopy(entry))
                logger.info(
                    f"[DecisionBridge] Loaded enabled chat bridge provider '{pid}' after plugin reload."
                )

    async def initialize(self) -> None:
        self.settings = BridgeSettings.from_dict(dict(self.config))
        self.client.update_settings(self.settings)
        set_runtime_client(self.client)
        try:
            await self.server.start()
            if self.server.bound_url:
                logger.info(
                    f"[DecisionBridge] System One bridge listening at {self.server.bound_url} "
                    f"(keys={len(self.settings.api_keys)}, threshold={self.settings.yes_threshold:.2f})"
                )
            else:
                logger.info(
                    f"[DecisionBridge] System One HTTP bridge disabled (keys={len(self.settings.api_keys)})"
                )
        except Exception as exc:
            logger.error(f"[DecisionBridge] Failed to start System One HTTP bridge: {exc}")

        try:
            await self._refresh_stale_bridge_providers()
        except Exception as exc:
            logger.error(f"[DecisionBridge] Failed to refresh stale chat bridge providers: {exc}")

        try:
            await self._sync_native_decision_provider(self.settings.enable_native_decision_provider)
        except Exception as exc:
            logger.error(f"[DecisionBridge] Failed to sync native 判断 provider: {exc}")

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("decision_bridge_status")
    async def cmd_status(self, event: AstrMessageEvent):
        """Show masked key pool status, native provider state, and System One bridge URL."""
        summary = self.client.status_summary()
        native_state = (
            "已加载"
            if self._is_native_decision_loaded()
            else ("已开启(待加载)" if self.settings.enable_native_decision_provider else "已关闭")
        )
        lines = [
            "Gemini Decision Bridge 状态：",
            f"- 模型: {summary['default_model']}",
            f"- yes 阈值: {summary['yes_threshold']:.2f}",
            f"- 代理: {summary['proxy'] or '未配置'}",
            f"- System One 回环地址: {self.server.bound_url or '未开启'}",
            f"- 原生「判断」提供商 ({NATIVE_DECISION_PROVIDER_TYPE}): {native_state}",
            f"- 密钥池: {summary['ready_keys']}/{summary['total_keys']} 可用",
        ]
        for slot in summary["slots"]:
            state = "就绪" if slot["cooling_sec"] == 0 else f"冷却中({slot['cooling_sec']}s)"
            lines.append(
                f"  #{slot['index']} {slot['key']} | {state} | 调用 {slot['calls']} / 错误 {slot['errors']} (HTTP {slot['last_status']})"
            )
        lines.append("- 自检提示: 发送 /decision_bridge_test 可联测三题型连通性")
        yield event.plain_result("\n".join(lines))

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("decision_bridge_test")
    async def cmd_test(self, event: AstrMessageEvent, model: str = ""):
        """Run a single 3-question batch test covering noul, choice, and score."""
        chosen_model = str(model or "").strip() or self.settings.default_model
        t0 = time.perf_counter()
        try:
            res = await self.client.evaluate_systemone(
                model=chosen_model,
                state={"msg": "生产接口连续报错 503，用户反馈无法登录，请尽快排查！"},
                questions={
                    "是否紧急": {
                        "type": "noul",
                        "instructions": "这条反馈是否属于需要立刻处理的线上故障？",
                    },
                    "任务路由": {
                        "type": "choice",
                        "instructions": "这条消息应当分配给哪个处理分类？",
                        "criteria": {
                            "ops": "线上故障与运维告警",
                            "qa": "日常功能咨询与问答",
                            "chat": "普通闲聊",
                        },
                    },
                    "严重程度": {
                        "type": "score",
                        "instructions": "评估问题严重等级",
                        "criteria": ["轻微", "中等", "严重"],
                    },
                },
            )
            elapsed_ms = (time.perf_counter() - t0) * 1000
            answers = res.get("answers", {})
            noul_ans = answers.get("是否紧急", {})
            choice_ans = answers.get("任务路由", {})
            score_ans = answers.get("严重程度", {})
            yield event.plain_result(
                "\n".join(
                    [
                        f"✅ Gemini Decision Bridge 三题型联测通过（{elapsed_ms:.0f} ms）",
                        f"- 模型: {res.get('model', chosen_model)}",
                        f"- [noul] 是否紧急: P(yes)={float(noul_ans.get('noul', 0.0)):.3f}",
                        f"- [choice] 任务路由: {choice_ans.get('choice', '?')} (conf={float(choice_ans.get('confidence', 0.0)):.3f})",
                        f"- [score] 严重程度: {float(score_ans.get('score', 0.0)):.2f} / 2.00 (conf={float(score_ans.get('confidence', 0.0)):.3f})",
                    ]
                )
            )
        except Exception as exc:
            elapsed_ms = (time.perf_counter() - t0) * 1000
            yield event.plain_result(f"❌ Gemini Decision Bridge 联测失败（{elapsed_ms:.0f} ms）：{exc}")

    async def terminate(self) -> None:
        pm = getattr(self.context, "provider_manager", None)
        if pm is not None and NATIVE_DECISION_PROVIDER_TYPE in getattr(pm, "inst_map", {}):
            try:
                await pm.terminate_provider(NATIVE_DECISION_PROVIDER_TYPE)
            except Exception as exc:
                logger.warning(f"[DecisionBridge] Failed to unload native 判断 provider on terminate: {exc}")
        _unregister_owned_adapters()
        clear_runtime_client(self.client)
        await self.server.stop()
        await self.client.close()
