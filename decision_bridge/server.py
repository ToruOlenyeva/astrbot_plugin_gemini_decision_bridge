"""Loopback HTTP server implementing System One /v1/models and /v1/systemone."""

from __future__ import annotations

import hmac
import json
from typing import Any

from aiohttp import web

from .client import BridgeUpstreamError, GeminiDecisionClient


class SystemOneBridgeServer:
    """Lightweight loopback server forwarding System One calls to GeminiDecisionClient."""

    def __init__(self, client: GeminiDecisionClient, logger: Any = None):
        self.client = client
        self.logger = logger
        self._runner: web.AppRunner | None = None
        self._site: web.TCPSite | None = None
        self.bound_url: str = ""

    def _authorized(self, request: web.Request) -> bool:
        expected = self.client.settings.bridge_token
        if not expected:
            return True
        auth = request.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            return False
        token = auth[len("Bearer "):].strip()
        return hmac.compare_digest(token, expected)

    async def _handle_models(self, _request: web.Request) -> web.Response:
        # System One /models catalog intentionally omits Bearer auth (no credentials sent on discovery).
        return web.json_response(self.client.list_models_catalog(), status=200)

    async def _handle_systemone(self, request: web.Request) -> web.Response:
        if not self._authorized(request):
            return web.json_response({"error": {"code": "unauthorized", "message": "Invalid bearer token"}}, status=401)
        try:
            raw = await request.read()
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeError, ValueError):
            return web.json_response({"error": {"code": "invalid_request", "message": "Invalid JSON body"}}, status=400)

        if not isinstance(payload, dict):
            return web.json_response({"error": {"code": "invalid_request", "message": "Body must be a JSON object"}}, status=400)

        state = payload.get("state")
        questions = payload.get("questions")
        model = str(payload.get("model") or "").strip()

        if state is None or not isinstance(questions, dict):
            return web.json_response(
                {"error": {"code": "invalid_request", "message": "Fields 'state' and 'questions' are required"}},
                status=400,
            )

        try:
            result = await self.client.evaluate_systemone(state=state, questions=questions, model=model)
            return web.json_response(result, status=200)
        except BridgeUpstreamError as exc:
            status = exc.status if 400 <= exc.status <= 599 else 502
            return web.json_response({"error": {"code": exc.code, "message": exc.message}}, status=status)
        except Exception as exc:
            if self.logger:
                self.logger.error(f"[DecisionBridge] unexpected server error: {exc}")
            return web.json_response({"error": {"code": "server_error", "message": "Internal bridge error"}}, status=500)

    async def start(self) -> None:
        await self.stop()
        settings = self.client.settings
        if not settings.enable_systemone_bridge:
            self.bound_url = ""
            return
        app = web.Application(client_max_size=1024 * 1024)
        app.router.add_get("/v1/models", self._handle_models)
        app.router.add_get("/models", self._handle_models)
        app.router.add_post("/v1/systemone", self._handle_systemone)
        app.router.add_post("/systemone", self._handle_systemone)

        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        site = web.TCPSite(runner, host=settings.bridge_host, port=settings.bridge_port)
        await site.start()
        self._runner = runner
        self._site = site
        self.bound_url = f"http://{settings.bridge_host}:{settings.bridge_port}/v1"

    async def stop(self) -> None:
        if self._runner is not None:
            try:
                await self._runner.cleanup()
            finally:
                self._runner = None
                self._site = None
                self.bound_url = ""
