"""AstrBot plugin bridging Google Gemini Decisions API to System One, Chat, and Native Decision callers."""

from __future__ import annotations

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
    PROVIDER_TYPE,
    GeminiDecisionBridgeProvider,
    ProviderType,
)
if HAS_NATIVE_DECISION_API:
    from .decision_bridge.provider import GeminiNativeDecisionProvider

from .decision_bridge.runtime import set_runtime_client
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
    """Register or refresh an adapter safely across plugin reloads."""
    provider_cls_map.pop(type_name, None)
    provider_registry[:] = [pm for pm in provider_registry if pm.type != type_name]
    kwargs: dict[str, Any] = {
        "default_config_tmpl": default_config_tmpl,
        "provider_display_name": provider_display_name,
    }
    if provider_type is not None:
        kwargs["provider_type"] = provider_type
    register_provider_adapter(type_name, desc, **kwargs)(cls)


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
            "Google Gemini Decisions API (gemini-decision-1) 对话桥接提供商，适用于读空气插件",
            GeminiDecisionBridgeProvider,
            default_config_tmpl=template,
            provider_display_name="Gemini Decision Bridge",
        )

        if HAS_NATIVE_DECISION_API:
            native_tmpl = deepcopy(NATIVE_DECISION_DEFAULT_CONFIG)
            native_tmpl["model"] = self.settings.default_model
            _register_adapter_idempotent(
                NATIVE_DECISION_PROVIDER_TYPE,
                "Google Gemini Decisions API (gemini-decision-1) 原生「判断」分类提供商",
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
                if existing is not None and getattr(existing, "model_name", None) != desired_model:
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
            f"- System One 回环地址: {self.server.bound_url or '未开启'}",
            f"- 原生「判断」提供商 ({NATIVE_DECISION_PROVIDER_TYPE}): {native_state}",
            f"- 密钥池: {summary['ready_keys']}/{summary['total_keys']} 可用",
        ]
        for slot in summary["slots"]:
            state = "就绪" if slot["cooling_sec"] == 0 else f"冷却中({slot['cooling_sec']}s)"
            lines.append(
                f"  #{slot['index']} {slot['key']} | {state} | 调用 {slot['calls']} / 错误 {slot['errors']} (HTTP {slot['last_status']})"
            )
        yield event.plain_result("\n".join(lines))

    async def terminate(self) -> None:
        pm = getattr(self.context, "provider_manager", None)
        if pm is not None and NATIVE_DECISION_PROVIDER_TYPE in getattr(pm, "inst_map", {}):
            try:
                await pm.terminate_provider(NATIVE_DECISION_PROVIDER_TYPE)
            except Exception as exc:
                logger.warning(f"[DecisionBridge] Failed to unload native 判断 provider on terminate: {exc}")
        set_runtime_client(None)
        await self.server.stop()
        await self.client.close()
