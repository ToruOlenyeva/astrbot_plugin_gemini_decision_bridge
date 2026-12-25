"""Offline unit tests for astrbot_plugin_gemini_decision_bridge."""

from __future__ import annotations

import json
import os
import sys
import time
import types
import unittest
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[1]
PKG_NAME = "astrbot_plugin_gemini_decision_bridge"


def _install_aiohttp_stub_if_missing() -> None:
    try:
        import aiohttp  # noqa: F401
        return
    except ModuleNotFoundError:
        pass

    aiohttp_mod = types.ModuleType("aiohttp")

    class ClientError(Exception):
        pass

    class ClientTimeout:
        def __init__(self, total=None):
            self.total = total

    class ClientSession:
        def __init__(self, trust_env: bool = True):
            self.trust_env = trust_env
            self.closed = False

        async def close(self) -> None:
            self.closed = True

        def post(self, url: str, **kwargs):  # pragma: no cover - patched in tests
            raise AssertionError(f"Unexpected network POST to {url}")

    web_mod = types.ModuleType("aiohttp.web")

    class Response:
        def __init__(self, text: str = "", status: int = 200, content_type: str = "application/json"):
            self.text = text
            self.body = text.encode("utf-8")
            self.status = status
            self.content_type = content_type
            self.headers = {}

    def json_response(data, status: int = 200) -> Response:
        return Response(text=json.dumps(data, ensure_ascii=False), status=status)

    class _Router:
        def __init__(self):
            self.routes = []

        def add_get(self, path: str, handler):
            self.routes.append(("GET", path, handler))

        def add_post(self, path: str, handler):
            self.routes.append(("POST", path, handler))

    class Application:
        def __init__(self, client_max_size=None):
            self.client_max_size = client_max_size
            self.router = _Router()

    class AppRunner:
        def __init__(self, app, access_log=None):
            self.app = app
            self.access_log = access_log

        async def setup(self) -> None:
            pass

        async def cleanup(self) -> None:
            pass

    class TCPSite:
        def __init__(self, runner, host: str = "127.0.0.1", port: int = 0):
            self.runner = runner
            self.host = host
            self.port = port

        async def start(self) -> None:
            pass

    class Request:
        pass

    web_mod.Response = Response
    web_mod.json_response = json_response
    web_mod.Application = Application
    web_mod.AppRunner = AppRunner
    web_mod.TCPSite = TCPSite
    web_mod.Request = Request

    aiohttp_mod.ClientError = ClientError
    aiohttp_mod.ClientTimeout = ClientTimeout
    aiohttp_mod.ClientSession = ClientSession
    aiohttp_mod.web = web_mod

    sys.modules["aiohttp"] = aiohttp_mod
    sys.modules["aiohttp.web"] = web_mod


def _install_astrbot_stub_if_missing() -> None:
    try:
        import astrbot  # noqa: F401
        return
    except ModuleNotFoundError:
        pass

    astrbot_mod = types.ModuleType("astrbot")
    api_mod = types.ModuleType("astrbot.api")
    api_event_mod = types.ModuleType("astrbot.api.event")
    api_provider_mod = types.ModuleType("astrbot.api.provider")
    api_star_mod = types.ModuleType("astrbot.api.star")
    core_mod = types.ModuleType("astrbot.core")
    core_provider_mod = types.ModuleType("astrbot.core.provider")
    core_entities_mod = types.ModuleType("astrbot.core.provider.entities")
    core_prov_cls_mod = types.ModuleType("astrbot.core.provider.provider")
    core_reg_mod = types.ModuleType("astrbot.core.provider.register")

    class _Logger:
        def __init__(self):
            self.records = []

        def info(self, msg):
            self.records.append(("info", str(msg)))

        def warning(self, msg):
            self.records.append(("warning", str(msg)))

        def error(self, msg):
            self.records.append(("error", str(msg)))

        def debug(self, msg):
            self.records.append(("debug", str(msg)))

    class AstrBotConfig(dict):
        def save_config(self):
            pass

    @dataclass
    class LLMResponse:
        role: str = "assistant"
        completion_text: str = ""
        is_chunk: bool = False

    class Provider:
        def __init__(self, provider_config: dict, provider_settings: dict):
            self.provider_config = provider_config
            self.provider_settings = provider_settings
            self.model_name = ""

        def set_model(self, model: str) -> None:
            self.model_name = model

    class ProviderType:
        DECISION = "decision"
        CHAT_COMPLETION = "chat_completion"

    class DecisionError(Exception):
        pass

    class DecisionQuestion:
        def __init__(self, instructions: str = "", criteria=None):
            self.instructions = instructions
            self.criteria = criteria

    class DecisionBooleanQuestion(DecisionQuestion):
        pass

    class DecisionChoiceQuestion(DecisionQuestion):
        pass

    class DecisionScoreQuestion(DecisionQuestion):
        pass

    class DecisionAnswer:
        pass

    @dataclass
    class DecisionBooleanAnswer(DecisionAnswer):
        probability: float

    @dataclass
    class DecisionChoiceAnswer(DecisionAnswer):
        choice: str
        probability: float
        probabilities: dict
        confidence: float

    @dataclass
    class DecisionScoreAnswer(DecisionAnswer):
        score: float
        legend: dict
        probabilities: dict
        confidence: float

    DecisionState = object

    class DecisionProvider:
        def __init__(self, provider_config: dict, provider_settings: dict) -> None:
            self.provider_config = provider_config
            self.provider_settings = provider_settings
            self.model_name = ""

        def set_model(self, model: str) -> None:
            self.model_name = model

    provider_cls_map: dict = {}
    provider_registry: list = []

    def register_provider_adapter(type_name: str, desc: str, **kwargs):
        def _decorator(cls):
            pm = SimpleNamespace(type=type_name, desc=desc, cls_type=cls, **kwargs)
            provider_cls_map[type_name] = pm
            provider_registry.append(pm)
            return cls

        return _decorator

    class AstrMessageEvent:
        def plain_result(self, text: str):
            return text

    class _Filter:
        class PermissionType:
            ADMIN = "admin"

        def permission_type(self, _perm):
            return lambda fn: fn

        def command(self, _name):
            return lambda fn: fn

    class Context:
        pass

    class Star:
        def __init__(self, context):
            self.context = context

    api_mod.AstrBotConfig = AstrBotConfig
    api_mod.logger = _Logger()
    api_event_mod.AstrMessageEvent = AstrMessageEvent
    api_event_mod.filter = _Filter()
    api_provider_mod.LLMResponse = LLMResponse
    api_provider_mod.Provider = Provider
    api_star_mod.Context = Context
    api_star_mod.Star = Star

    core_entities_mod.DecisionAnswer = DecisionAnswer
    core_entities_mod.DecisionBooleanAnswer = DecisionBooleanAnswer
    core_entities_mod.DecisionBooleanQuestion = DecisionBooleanQuestion
    core_entities_mod.DecisionChoiceAnswer = DecisionChoiceAnswer
    core_entities_mod.DecisionChoiceQuestion = DecisionChoiceQuestion
    core_entities_mod.DecisionError = DecisionError
    core_entities_mod.DecisionQuestion = DecisionQuestion
    core_entities_mod.DecisionScoreAnswer = DecisionScoreAnswer
    core_entities_mod.DecisionScoreQuestion = DecisionScoreQuestion
    core_entities_mod.DecisionState = DecisionState
    core_entities_mod.ProviderType = ProviderType

    core_prov_cls_mod.DecisionProvider = DecisionProvider
    core_reg_mod.provider_cls_map = provider_cls_map
    core_reg_mod.provider_registry = provider_registry
    core_reg_mod.register_provider_adapter = register_provider_adapter

    for name, mod in {
        "astrbot": astrbot_mod,
        "astrbot.api": api_mod,
        "astrbot.api.event": api_event_mod,
        "astrbot.api.provider": api_provider_mod,
        "astrbot.api.star": api_star_mod,
        "astrbot.core": core_mod,
        "astrbot.core.provider": core_provider_mod,
        "astrbot.core.provider.entities": core_entities_mod,
        "astrbot.core.provider.provider": core_prov_cls_mod,
        "astrbot.core.provider.register": core_reg_mod,
    }.items():
        sys.modules[name] = mod


def _ensure_package_loaded():
    _install_aiohttp_stub_if_missing()
    _install_astrbot_stub_if_missing()
    if PKG_NAME not in sys.modules:
        pkg = types.ModuleType(PKG_NAME)
        pkg.__path__ = [str(REPO_ROOT)]
        pkg.__package__ = PKG_NAME
        sys.modules[PKG_NAME] = pkg


_ensure_package_loaded()

import importlib  # noqa: E402
from astrbot.core.provider.entities import (  # noqa: E402
    DecisionBooleanQuestion,
    DecisionChoiceQuestion,
    DecisionScoreQuestion,
)
from astrbot.core.provider.register import provider_cls_map, provider_registry  # noqa: E402

client_mod = importlib.import_module(f"{PKG_NAME}.decision_bridge.client")
provider_mod = importlib.import_module(f"{PKG_NAME}.decision_bridge.provider")
runtime_mod = importlib.import_module(f"{PKG_NAME}.decision_bridge.runtime")
server_mod = importlib.import_module(f"{PKG_NAME}.decision_bridge.server")
main_mod = importlib.import_module(f"{PKG_NAME}.main")


class _FakeResponse:
    def __init__(self, status: int, body: dict | str, headers: dict | None = None):
        self.status = status
        self._text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
        self.headers = headers or {}

    async def text(self) -> str:
        return self._text

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _FakeSession:
    def __init__(self, handler):
        self.handler = handler
        self.calls = []
        self.closed = False

    def post(self, url: str, *, data=None, headers=None, timeout=None, proxy=None):
        payload = json.loads(data.decode("utf-8")) if isinstance(data, (bytes, bytearray)) else data
        call = {
            "url": url,
            "payload": payload,
            "headers": dict(headers or {}),
            "timeout": timeout,
            "proxy": proxy,
        }
        self.calls.append(call)
        return self.handler(call)

    async def close(self) -> None:
        self.closed = True


class _FakeWebRequest:
    def __init__(self, raw_body: bytes = b"", headers: dict | None = None):
        self._raw_body = raw_body
        self.headers = headers or {}

    async def read(self) -> bytes:
        return self._raw_body


class GeminiDecisionBridgeTests(unittest.IsolatedAsyncioTestCase):
    def tearDown(self) -> None:
        runtime_mod.set_runtime_client(None)

    def test_resolve_decisions_url(self) -> None:
        self.assertEqual(
            client_mod._resolve_decisions_url(""),
            "https://generativelanguage.googleapis.com/v1beta/decisions",
        )
        self.assertEqual(
            client_mod._resolve_decisions_url("https://proxy.example.com/"),
            "https://proxy.example.com/v1beta/decisions",
        )
        self.assertEqual(
            client_mod._resolve_decisions_url("https://proxy.example.com/v1beta/"),
            "https://proxy.example.com/v1beta/decisions",
        )
        self.assertEqual(
            client_mod._resolve_decisions_url("https://proxy.example.com/v1beta/decisions"),
            "https://proxy.example.com/v1beta/decisions",
        )

    def test_encode_state_empty_and_truncation(self) -> None:
        self.assertEqual(client_mod._encode_state(None), "{}")
        self.assertEqual(client_mod._encode_state(""), "{}")
        self.assertEqual(client_mod._encode_state("   \n\t "), "{}")
        self.assertEqual(client_mod._encode_state({"ok": True}), '{"ok":true}')
        long_text = "x" * (client_mod.MAX_TEXT_INPUT_CHARS + 50)
        encoded = client_mod._encode_state(long_text)
        self.assertEqual(len(encoded), client_mod.MAX_TEXT_INPUT_CHARS)

    async def test_chinese_keys_and_single_choice_shortcut(self) -> None:
        settings = client_mod.BridgeSettings.from_dict({"api_keys": ["AIzaSyTestKey123456"]})
        client = client_mod.GeminiDecisionClient(settings)

        def handler(call):
            questions = call["payload"]["questions"]
            self.assertEqual(set(questions.keys()), {"q0", "q1", "q2"})
            self.assertNotIn("criteria", questions["q0"])
            return _FakeResponse(
                200,
                {
                    "answers": {
                        "q0": {"type": "noul", "noul": 0.82},
                        "q1": {"type": "choice", "choice": "ops", "confidence": 0.91, "probabilities": {"ops": 0.91, "chat": 0.09}},
                        "q2": {"type": "score", "score": 1.8, "confidence": 0.88, "probabilities": {"0": 0.05, "1": 0.15, "2": 0.80}},
                    },
                    "usage": {"total_input_tokens": 42, "total_output_tokens": 0, "total_tokens": 42},
                },
            )

        fake_sess = _FakeSession(handler)
        client._session = fake_sess
        client._session_trust_env = True

        res = await client.evaluate_systemone(
            state="",
            questions={
                "是否紧急": {"type": "noul", "instructions": "是否线上故障", "criteria": {"true": "", "false": ""}},
                "任务路由": {"type": "choice", "instructions": "分配分支", "criteria": {"ops": "运维", "chat": "闲聊"}},
                "严重程度": {"type": "score", "instructions": "评分", "criteria": ["轻", "中", "重"]},
                "唯一选项": {"type": "choice", "instructions": "单选短路", "criteria": {"only": "唯一"}},
            },
        )
        self.assertEqual(fake_sess.calls[0]["payload"]["input"], "{}")
        self.assertEqual(list(res["answers"].keys()), ["是否紧急", "任务路由", "严重程度", "唯一选项"])
        self.assertAlmostEqual(res["answers"]["是否紧急"]["noul"], 0.82)
        self.assertEqual(res["answers"]["任务路由"]["choice"], "ops")
        self.assertEqual(res["answers"]["唯一选项"]["choice"], "only")
        self.assertEqual(res["usage"]["output_tokens"], 0)

    async def test_safety_block_and_secret_scrubbing(self) -> None:
        secret = "AIzaSySuperSecretKey999"
        settings = client_mod.BridgeSettings.from_dict({"api_keys": [secret]})
        client = client_mod.GeminiDecisionClient(settings)

        # HTTP 200 prompt_feedback block should raise safety_blocked without cooling key
        client._session = _FakeSession(
            lambda _call: _FakeResponse(200, {"prompt_feedback": {"block_reason": "SAFETY"}})
        )
        client._session_trust_env = True
        with self.assertRaises(client_mod.BridgeUpstreamError) as ctx200:
            await client.evaluate_systemone(
                state="unsafe",
                questions={"q": {"type": "noul", "instructions": "check"}},
            )
        self.assertEqual(ctx200.exception.code, "safety_blocked")
        self.assertEqual(client._slots[0].cooldown_until, 0.0)

        # HTTP 400 safety payload with leaked secret should scrub secret
        client._session = _FakeSession(
            lambda _call: _FakeResponse(
                400,
                {"error": {"code": "SAFETY", "message": f"blocked for key {secret}"}},
            )
        )
        with self.assertRaises(client_mod.BridgeUpstreamError) as ctx400:
            await client.evaluate_systemone(
                state="unsafe",
                questions={"q": {"type": "noul", "instructions": "check"}},
            )
        self.assertEqual(ctx400.exception.code, "safety_blocked")
        self.assertNotIn(secret, str(ctx400.exception))
        self.assertIn("***", str(ctx400.exception))

    async def test_retry_after_and_failover(self) -> None:
        settings = client_mod.BridgeSettings.from_dict(
            {
                "api_keys": ["AIzaSyKeyOne111111", "AIzaSyKeyTwo222222"],
                "proxy": "http://user:pass@127.0.0.1:7890",
                "cooldown_sec": 60,
            }
        )
        client = client_mod.GeminiDecisionClient(settings)
        self.assertEqual(client.status_summary()["proxy"], "http://127.0.0.1:7890")

        attempt = 0

        def handler(call):
            nonlocal attempt
            attempt += 1
            self.assertEqual(call["proxy"], "http://user:pass@127.0.0.1:7890")
            if attempt == 1:
                return _FakeResponse(
                    429,
                    {"error": {"details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "23s"}]}},
                )
            return _FakeResponse(200, {"answers": {"q0": {"type": "noul", "noul": 0.91}}})

        client._session = _FakeSession(handler)
        client._session_trust_env = False
        prob, _ = await client.decide_noul("hello", "check")
        self.assertAlmostEqual(prob, 0.91)
        self.assertGreater(client._slots[0].cooldown_until, time.time() + 15)
        self.assertEqual(client._slots[1].last_status, 200)

        # Retry-After header test
        self.assertEqual(
            client_mod._parse_retry_after_seconds({"Retry-After": "12"}, "", 60.0),
            12.0,
        )

    async def test_bridge_and_native_provider_model_test_and_override_keys(self) -> None:
        settings = client_mod.BridgeSettings.from_dict({"api_keys": ["AIzaSyGlobalPoolKey11"]})
        client = client_mod.GeminiDecisionClient(settings)
        fake_sess = _FakeSession(
            lambda _call: _FakeResponse(
                200,
                {
                    "answers": {
                        "q0": {"type": "noul", "noul": 0.77},
                    }
                },
            )
        )
        client._session = fake_sess
        client._session_trust_env = True
        runtime_mod.set_runtime_client(client)

        with patch.dict(os.environ, {"CUSTOM_GEMINI_KEY": "AIzaSyCardEnvKey88888"}):
            bridge_provider = provider_mod.GeminiDecisionBridgeProvider(
                {"id": "b1", "model": "gemini-decision-test-model", "key": ["$CUSTOM_GEMINI_KEY"]},
                {},
            )
            self.assertEqual(await bridge_provider.get_models(), ["gemini-decision-test-model"])
            await bridge_provider.test()
            self.assertEqual(fake_sess.calls[-1]["payload"]["model"], "gemini-decision-test-model")
            self.assertEqual(fake_sess.calls[-1]["headers"]["x-goog-api-key"], "AIzaSyCardEnvKey88888")

            resp = await bridge_provider.text_chat(prompt="hi", model="gemini-decision-override")
            self.assertEqual(resp.completion_text, "yes")
            self.assertEqual(fake_sess.calls[-1]["payload"]["model"], "gemini-decision-override")

            native_provider = provider_mod.GeminiNativeDecisionProvider(
                {"id": "n1", "model": "gemini-decision-native-v2", "key": []},
                {},
            )
            self.assertEqual(await native_provider.get_models(), ["gemini-decision-native-v2"])
            await native_provider.test()
            self.assertEqual(fake_sess.calls[-1]["payload"]["model"], "gemini-decision-native-v2")
            self.assertEqual(fake_sess.calls[-1]["headers"]["x-goog-api-key"], "AIzaSyGlobalPoolKey11")

            # Score criteria up to 255 levels + Chinese question head on native provider
            fake_sess2 = _FakeSession(
                lambda _call: _FakeResponse(
                    200,
                    {
                        "answers": {
                            "q0": {
                                "type": "score",
                                "score": 2.0,
                                "confidence": 0.9,
                                "probabilities": {"0": 0.1, "1": 0.2, "2": 0.7},
                            },
                            "q1": {
                                "type": "choice",
                                "choice": "fast",
                                "confidence": 0.95,
                                "probabilities": {"fast": 0.95, "deep": 0.05},
                            },
                        }
                    },
                )
            )
            client._session = fake_sess2
            answers = await native_provider.ask(
                {
                    "评分": DecisionScoreQuestion("rate", criteria=["低", "中", "高"]),
                    "路由": DecisionChoiceQuestion("route", criteria={"fast": "快", "deep": "慢"}),
                },
                state={"text": "ping"},
            )
            self.assertEqual(answers["评分"].score, 2.0)
            self.assertEqual(answers["路由"].choice, "fast")

    async def test_systemone_server_and_main_commands(self) -> None:
        settings = client_mod.BridgeSettings.from_dict(
            {"api_keys": ["AIzaSyServerKey12345"], "bridge_token": "secret-token"}
        )
        client = client_mod.GeminiDecisionClient(settings)
        client._session = _FakeSession(
            lambda _call: _FakeResponse(
                200,
                {
                    "answers": {
                        "q0": {"type": "noul", "noul": 0.88},
                        "q1": {"type": "choice", "choice": "ops", "confidence": 0.9},
                        "q2": {"type": "score", "score": 1.5, "confidence": 0.85},
                    }
                },
            )
        )
        client._session_trust_env = True
        server = server_mod.SystemOneBridgeServer(client)

        models_resp = await server._handle_models(_FakeWebRequest())
        self.assertEqual(models_resp.status, 200)

        unauth_resp = await server._handle_systemone(_FakeWebRequest(b"{}"))
        self.assertEqual(unauth_resp.status, 401)

        ok_req = _FakeWebRequest(
            raw_body=json.dumps(
                {"state": "", "questions": {"是否触发": {"type": "noul", "instructions": "check"}}}
            ).encode("utf-8"),
            headers={"Authorization": "Bearer secret-token"},
        )
        ok_resp = await server._handle_systemone(ok_req)
        self.assertEqual(ok_resp.status, 200)
        body = json.loads(ok_resp.text)
        self.assertAlmostEqual(body["answers"]["是否触发"]["noul"], 0.88)

        # Verify ownership-guarded unregister and /decision_bridge_test command
        ctx = SimpleNamespace(provider_manager=None)
        plugin = main_mod.GeminiDecisionBridgePlugin(ctx, {"api_keys": ["AIzaSyServerKey12345"]})
        plugin.client._session = client._session
        plugin.client._session_trust_env = True
        self.assertIn(provider_mod.PROVIDER_TYPE, provider_cls_map)

        ev = SimpleNamespace(plain_result=lambda text: text)
        outputs = []
        async for item in plugin.cmd_test(ev, model="gemini-decision-custom"):
            outputs.append(item)
        self.assertEqual(len(outputs), 1)
        self.assertIn("gemini-decision-custom", outputs[0])
        self.assertIn("三题型联测通过", outputs[0])

        # Foreign adapter guard: foreign adapter must NOT be removed on unregister
        foreign_pm = SimpleNamespace(type="foreign_type", cls_type=type("ForeignCls", (), {}))
        provider_cls_map["foreign_type"] = foreign_pm
        provider_registry.append(foreign_pm)
        main_mod._unregister_owned_adapters()
        self.assertNotIn(provider_mod.PROVIDER_TYPE, provider_cls_map)
        self.assertIn("foreign_type", provider_cls_map)

    async def test_bearer_auth_detection_and_model_catalog_display_name(self) -> None:
        def make_ok_session():
            return _FakeSession(
                lambda _call: _FakeResponse(
                    200,
                    {"answers": {"q0": {"type": "noul", "noul": 0.66}}},
                )
            )

        # 1. Official Google host + AIza key -> x-goog-api-key only
        c_google = client_mod.GeminiDecisionClient(
            client_mod.BridgeSettings.from_dict(
                {
                    "api_keys": ["AIzaSyOfficialKey12345"],
                    "api_base_url": "https://generativelanguage.googleapis.com",
                    "default_model": "gemini-decision-1",
                }
            )
        )
        s_google = make_ok_session()
        c_google._session = s_google
        c_google._session_trust_env = True
        await c_google.decide_noul("hi", "check")
        self.assertIn("x-goog-api-key", s_google.calls[-1]["headers"])
        self.assertNotIn("Authorization", s_google.calls[-1]["headers"])
        self.assertEqual(
            c_google.list_models_catalog()["models"][0]["displayName"],
            "Gemini Decision 1 (Google Decisions API)",
        )

        # 2. Custom New API gateway + sk- token -> Authorization: Bearer only
        c_newapi = client_mod.GeminiDecisionClient(
            client_mod.BridgeSettings.from_dict(
                {
                    "api_keys": ["sk-NewApiToken12345678"],
                    "api_base_url": "http://127.0.0.1:3100",
                    "default_model": "gemini-decision-2",
                }
            )
        )
        s_newapi = make_ok_session()
        c_newapi._session = s_newapi
        c_newapi._session_trust_env = True
        await c_newapi.decide_noul("hi", "check")
        self.assertEqual(s_newapi.calls[-1]["headers"].get("Authorization"), "Bearer sk-NewApiToken12345678")
        self.assertNotIn("x-goog-api-key", s_newapi.calls[-1]["headers"])
        self.assertEqual(s_newapi.calls[-1]["url"], "http://127.0.0.1:3100/v1beta/decisions")
        self.assertEqual(
            c_newapi.list_models_catalog()["models"][0]["displayName"],
            "Gemini Decision 2 (Google Decisions API)",
        )

        # 3. Custom gateway with non-sk key -> Authorization: Bearer only
        c_custom = client_mod.GeminiDecisionClient(
            client_mod.BridgeSettings.from_dict(
                {
                    "api_keys": ["gw-token-abcdef123"],
                    "api_base_url": "https://relay.example.com",
                    "default_model": "gemini-decision-custom-9",
                }
            )
        )
        s_custom = make_ok_session()
        c_custom._session = s_custom
        c_custom._session_trust_env = True
        await c_custom.decide_noul("hi", "check")
        self.assertEqual(s_custom.calls[-1]["headers"].get("Authorization"), "Bearer gw-token-abcdef123")
        self.assertNotIn("x-goog-api-key", s_custom.calls[-1]["headers"])
        self.assertEqual(
            c_custom.list_models_catalog()["models"][0]["displayName"],
            "gemini-decision-custom-9 (Google Decisions API)",
        )

        # 4. Official host + sk- token -> Authorization: Bearer only
        c_sk_official = client_mod.GeminiDecisionClient(
            client_mod.BridgeSettings.from_dict(
                {
                    "api_keys": ["sk-OnOfficialHost9999"],
                    "api_base_url": "https://generativelanguage.googleapis.com",
                }
            )
        )
        s_sk_official = make_ok_session()
        c_sk_official._session = s_sk_official
        c_sk_official._session_trust_env = True
        await c_sk_official.decide_noul("hi", "check")
        self.assertEqual(s_sk_official.calls[-1]["headers"].get("Authorization"), "Bearer sk-OnOfficialHost9999")
        self.assertNotIn("x-goog-api-key", s_sk_official.calls[-1]["headers"])

    async def test_hot_reload_process_anchor_and_stale_provider_refresh(self) -> None:
        old_client = client_mod.GeminiDecisionClient(
            client_mod.BridgeSettings.from_dict({"api_keys": ["AIzaSyOldReloadKey11"]})
        )
        new_client = client_mod.GeminiDecisionClient(
            client_mod.BridgeSettings.from_dict({"api_keys": ["AIzaSyNewReloadKey22"]})
        )
        runtime_mod.set_runtime_client(old_client)
        reloaded_runtime = importlib.reload(runtime_mod)
        self.assertIs(reloaded_runtime.get_runtime_client(), old_client)

        reloaded_runtime.set_runtime_client(new_client)
        reloaded_runtime.clear_runtime_client(old_client)
        self.assertIs(reloaded_runtime.get_runtime_client(), new_client)

        StaleBridgeCls = type(
            "GeminiDecisionBridgeProvider",
            (),
            {"_OWNED_BY": provider_mod.PLUGIN_OWNER_TAG},
        )
        stale_inst = StaleBridgeCls()
        stale_inst.provider_config = {
            "id": provider_mod.PROVIDER_TYPE,
            "type": provider_mod.PROVIDER_TYPE,
            "provider": provider_mod.PROVIDER_TYPE,
            "enable": True,
            "model": "gemini-decision-2",
            "key": [""],
        }
        bridge_entry = dict(stale_inst.provider_config)
        terminated: list[str] = []
        loaded: list[dict] = []

        class _FakeProviderManager:
            def __init__(self):
                self.providers_config = [dict(bridge_entry)]
                self.inst_map = {provider_mod.PROVIDER_TYPE: stale_inst}

            async def terminate_provider(self, pid: str) -> None:
                terminated.append(pid)
                self.inst_map.pop(pid, None)

            async def load_provider(self, entry: dict) -> None:
                loaded.append(dict(entry))
                self.inst_map[entry["id"]] = provider_mod.GeminiDecisionBridgeProvider(entry, {})

        pm = _FakeProviderManager()
        ctx = SimpleNamespace(provider_manager=pm, get_config=lambda: {"provider": pm.providers_config})
        plugin = main_mod.GeminiDecisionBridgePlugin(
            ctx,
            {
                "api_keys": ["AIzaSyReloadBridgeKey33"],
                "enable_systemone_bridge": False,
                "enable_native_decision_provider": False,
            },
        )
        await plugin.initialize()
        self.assertEqual(terminated, [provider_mod.PROVIDER_TYPE])
        self.assertEqual(len(loaded), 1)
        self.assertIsInstance(
            pm.inst_map[provider_mod.PROVIDER_TYPE],
            provider_mod.GeminiDecisionBridgeProvider,
        )
        self.assertIs(reloaded_runtime.get_runtime_client(), plugin.client)

        await plugin.terminate()
        self.assertIsNone(reloaded_runtime.get_runtime_client())


if __name__ == "__main__":
    unittest.main()
