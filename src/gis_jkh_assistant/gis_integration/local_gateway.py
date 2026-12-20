"""Loopback-only message gateway used by the optional GIS helper."""

from __future__ import annotations

import json
import queue
import threading
import time
import uuid
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from urllib.parse import urlparse

from ..browser.helper_update import Installation, update_existing, version_parts
from .organization_context import (
    MIN_ORGANIZATION_ROUTING_HELPER_VERSION, helper_supports_organization_routing,
)


_CLIENT_HEADER = "X-GIS-JKH-Helper"
_CLIENT_VALUE = "desktop-helper"
_CLIENT_VERSION_HEADER = "X-GIS-JKH-Helper-Version"
_CLIENT_INSTANCE_HEADER = "X-GIS-JKH-Helper-Instance"


class IntegrationError(RuntimeError):
    """Raised when a GIS integration command cannot be completed."""


@dataclass(frozen=True, slots=True)
class IntegrationStatus:
    running: bool
    helper_connected: bool
    gis_page_ready: bool
    page_url: str | None = None
    helper_version: str | None = None
    session_keep_alive_enabled: bool = False
    last_keep_alive_success_at: str | None = None
    session_keep_alive_error: str | None = None
    last_seen_age: float | None = None
    error: str | None = None
    browser_names: tuple[str, ...] = ()
    managed_helper: bool | None = None
    prepared_version: str | None = None
    helper_update_error: str | None = None
    helper_reloading: bool = False
    session_tab_state: str | None = None
    last_probe_gap_seconds: int | None = None
    session_browser: str | None = None


def _browser_name(user_agent: str) -> str | None:
    """Display-only identification; never used for routing or permissions."""
    products = {part.split("/", 1)[0] for part in user_agent.split() if "/" in part}
    for product, name in (
        ("YaBrowser", "Яндекс Браузер"),
        ("Edg", "Microsoft Edge"),
        ("OPR", "Opera"),
        ("Vivaldi", "Vivaldi"),
        ("Chromium", "Chromium"),
        ("Chrome", "Google Chrome"),
    ):
        if product in products:
            return name
    return None


class _GatewayState:
    def __init__(self) -> None:
        self.commands: queue.Queue[dict[str, Any]] = queue.Queue()
        self.results: dict[str, queue.Queue[dict[str, Any]]] = {}
        self.lock = threading.Lock()
        self.last_seen: float | None = None
        self.gis_page_ready = False
        self.page_url: str | None = None
        self.helper_version: str | None = None
        self.session_keep_alive_enabled = False
        self.last_keep_alive_success_at: str | None = None
        self.session_keep_alive_error: str | None = None
        self.installation: Installation | None = None
        self.update_error: str | None = None
        self.awaiting_reload: dict[str, float] = {}
        self.clients: dict[str, tuple[float, dict]] = {}

    def _reload_version(self, payload, idle):
        target = self.installation
        if not (idle and target and payload.get("readyForUpdate") is True
                and payload.get("helperInstallation") == target.installation_id):
            return None
        try:
            current = version_parts(payload.get("helperVersion"))
        except ValueError:
            return None
        return target.version if current < version_parts(target.version) else None

    def update_hello(self, payload: dict[str, Any], *, user_agent: str = "", idle: bool = False) -> str | None:
        with self.lock:
            instance = str(payload.get("helperInstance") or "legacy")[:128]
            browser = _browser_name(user_agent) or "Браузер не определён"
            managed = self.installation and payload.get("helperInstallation") == self.installation.installation_id
            if managed and payload.get("helperVersion") == self.installation.version:
                self.awaiting_reload.pop(browser, None)
            reload_version = self._reload_version(payload, idle and browser not in self.awaiting_reload)
            if reload_version:
                self.awaiting_reload[browser] = time.monotonic()
                # A restarting worker must not be counted as ready for new commands.
                self.clients.pop(instance, None)
                if not self.clients:
                    self.last_seen = None
                return reload_version
            # Preserve arrival order for ties on a coarse Windows clock.
            self.clients.pop(instance, None)
            self.clients[instance] = (
                time.monotonic(), dict(payload, _browser_name=browser),
            )
            self.clients = {key: value for key, value in self.clients.items()
                            if time.monotonic() - value[0] < 35.0}
            self.last_seen = time.monotonic()
            self.gis_page_ready = bool(payload.get("gisPageReady"))
            self.page_url = _optional_text(payload.get("pageUrl"))
            self.helper_version = _optional_text(payload.get("helperVersion"))
            self.session_keep_alive_enabled = bool(
                payload.get("sessionKeepAliveEnabled")
            )
            self.last_keep_alive_success_at = _optional_text(
                payload.get("lastKeepAliveSuccessAt")
            )
            self.session_keep_alive_error = _optional_text(
                payload.get("sessionKeepAliveError")
            )

    def status(self, running: bool, error: str | None) -> IntegrationStatus:
        with self.lock:
            fresh = [(seen, payload) for seen, payload in self.clients.values()
                     if time.monotonic() - seen < 35.0]
            managed = None
            tab_state = gap = session_browser = None
            if fresh:
                seen, payload = max(reversed(fresh), key=lambda pair: (
                    bool(pair[1].get("gisPageReady")) and helper_supports_organization_routing(pair[1].get("helperVersion")),
                    bool(pair[1].get("gisPageReady")),
                    not pair[1].get("sessionTabState"), pair[0],
                ))
                if running and payload.get("gisPageReady"):
                    session_browser = payload["_browser_name"]
                    if payload.get("sessionTabState") in ("frozen", "discarded"):
                        tab_state = payload["sessionTabState"]
                    duration = payload.get("lastProbeGapSeconds")
                    if isinstance(duration, int) and 480 <= duration <= 31_536_000:
                        gap = duration
                managed = bool(self.installation and payload.get("helperInstallation") == self.installation.installation_id)
                self.last_seen = seen
                self.gis_page_ready = bool(payload.get("gisPageReady"))
                self.page_url = _optional_text(payload.get("pageUrl"))
                self.helper_version = _optional_text(payload.get("helperVersion"))
                self.session_keep_alive_enabled = bool(payload.get("sessionKeepAliveEnabled"))
                self.last_keep_alive_success_at = _optional_text(payload.get("lastKeepAliveSuccessAt"))
                self.session_keep_alive_error = _optional_text(payload.get("sessionKeepAliveError"))
            age = None if self.last_seen is None else max(0.0, time.monotonic() - self.last_seen)
            connected = age is not None and age < 35.0
            # Match the readiness shown in the UI. A helper without a GIS tab
            # must not replace the browser(s) that can actually handle commands.
            browser_clients = [payload for _, payload in fresh if payload.get("gisPageReady")]
            if not browser_clients:
                browser_clients = [payload for _, payload in fresh]
            browser_names = tuple(sorted({
                payload.get("_browser_name") or "Браузер не определён"
                for payload in browser_clients
            })) if running and connected else ()
            stalled = [name for name, started in self.awaiting_reload.items() if time.monotonic() - started >= 20]
            update_error = self.update_error
            if stalled:
                update_error = ("Нет подтверждения новой версии (" + ", ".join(stalled) + "). "
                                "Проверьте режим разработчика и перезагрузите помощник на странице расширений.")
            return IntegrationStatus(
                running=running,
                helper_connected=connected,
                gis_page_ready=connected and self.gis_page_ready,
                page_url=self.page_url,
                helper_version=self.helper_version,
                session_keep_alive_enabled=self.session_keep_alive_enabled,
                last_keep_alive_success_at=self.last_keep_alive_success_at,
                session_keep_alive_error=self.session_keep_alive_error,
                last_seen_age=age,
                error=error,
                browser_names=browser_names,
                managed_helper=managed,
                prepared_version=self.installation.version if self.installation else None,
                helper_update_error=update_error,
                helper_reloading=bool(self.awaiting_reload) and not stalled,
                session_tab_state=tab_state,
                last_probe_gap_seconds=gap,
                session_browser=session_browser,
            )

    def can_poll(self, instance: str | None) -> bool:
        with self.lock:
            fresh = {key: value for key, value in self.clients.items()
                     if time.monotonic() - value[0] < 35.0}
            if instance:
                client = fresh.get(instance)
                return bool(client and client[1].get("gisPageReady")
                            and client[1].get("sessionTabState") not in ("frozen", "discarded"))
            # Compatibility for an old helper when it is the only participant.
            # An unidentifiable browser cannot take an identified client's work.
            return not any(key != "legacy" and value[1].get("gisPageReady") for key, value in fresh.items())


class LocalIntegrationGateway:
    """Exchange short-lived commands over localhost without persisting web data."""

    def __init__(self, host: str = "127.0.0.1", port: int = 8765) -> None:
        self.host = host
        self.port = int(port)
        self._state = _GatewayState()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._error: str | None = None
        self._execution_lock = threading.Lock()

    def configure_helper(self, installation: Installation) -> None:
        with self._state.lock:
            if self._state.installation != installation:
                self._state.awaiting_reload.clear()
            self._state.installation = installation
            self._state.update_error = None

    def update_helper(self) -> None:
        # Only the process owning the gateway may replace the active files.
        if self._server is None:
            return
        try:
            installation = update_existing()
            if installation:
                self.configure_helper(installation)
        except (OSError, ValueError) as exc:
            with self._state.lock:
                self._state.update_error = (str(exc) if isinstance(exc, ValueError)
                                            else "Проверьте доступ к папке помощника и повторите подготовку в настройках.")

    def start(self) -> None:
        if self._server is not None:
            return

        state = self._state
        execution = self._execution_lock

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:  # noqa: A002
                return

            def _allowed(self) -> bool:
                return self.headers.get(_CLIENT_HEADER) == _CLIENT_VALUE

            def _headers(self) -> None:
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header(
                    "Access-Control-Allow-Headers",
                    f"Content-Type, {_CLIENT_HEADER}, {_CLIENT_VERSION_HEADER}, {_CLIENT_INSTANCE_HEADER}",
                )
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")

            def _send_json(self, status: int, payload: dict[str, Any]) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self._headers()
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _read_json(self) -> dict[str, Any]:
                length = int(self.headers.get("Content-Length", "0") or "0")
                raw = self.rfile.read(length) if length > 0 else b"{}"
                value = json.loads(raw.decode("utf-8"))
                return value if isinstance(value, dict) else {}

            def do_OPTIONS(self) -> None:  # noqa: N802
                self.send_response(HTTPStatus.NO_CONTENT)
                self._headers()
                self.end_headers()

            def do_POST(self) -> None:  # noqa: N802
                if not self._allowed():
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "helper header missing"})
                    return

                try:
                    payload = self._read_json()
                except (ValueError, UnicodeDecodeError):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid json"})
                    return

                path = urlparse(self.path).path
                if path == "/api/integration/hello":
                    idle = execution.acquire(blocking=False)
                    try:
                        version = state.update_hello(payload, user_agent=self.headers.get("User-Agent", ""), idle=idle)
                    finally:
                        if idle:
                            execution.release()
                    reply = {"ok": True}
                    if version:
                        reply["reloadVersion"] = version
                    self._send_json(HTTPStatus.OK, reply)
                    return

                if path == "/api/integration/progress":
                    command_id = _optional_text(payload.get("id"))
                    progress = payload.get("progress")
                    if not command_id or not isinstance(progress, dict):
                        self._send_json(
                            HTTPStatus.BAD_REQUEST,
                            {"error": "id and progress required"},
                        )
                        return
                    with state.lock:
                        target = state.results.get(command_id)
                    if target is not None:
                        target.put({"_progress": progress})
                    self._send_json(HTTPStatus.OK, {"ok": True})
                    return

                if path == "/api/integration/result":
                    command_id = _optional_text(payload.get("id"))
                    if not command_id:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": "id required"})
                        return
                    with state.lock:
                        target = state.results.get(command_id)
                    if target is not None:
                        target.put(payload)
                    self._send_json(HTTPStatus.OK, {"ok": True})
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

            def do_GET(self) -> None:  # noqa: N802
                if not self._allowed():
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "helper header missing"})
                    return

                if urlparse(self.path).path != "/api/integration/next":
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})
                    return

                # A second, older extension must not consume commands after a
                # newer helper's hello made the desktop capability check pass.
                if not helper_supports_organization_routing(self.headers.get(_CLIENT_VERSION_HEADER)):
                    self._send_json(HTTPStatus.OK, {"idle": True, "error": "helper update required"})
                    return
                if not state.can_poll(self.headers.get(_CLIENT_INSTANCE_HEADER)):
                    self._send_json(HTTPStatus.OK, {"idle": True, "error": "GIS tab unavailable in this helper"})
                    return

                try:
                    command = state.commands.get(timeout=15.0)
                except queue.Empty:
                    self._send_json(HTTPStatus.OK, {"idle": True})
                    return
                if not state.can_poll(self.headers.get(_CLIENT_INSTANCE_HEADER)):
                    state.commands.put(command)
                    self._send_json(HTTPStatus.OK, {"idle": True})
                    return
                self._send_json(HTTPStatus.OK, command)

        try:
            server = ThreadingHTTPServer((self.host, self.port), Handler)
        except OSError as exc:
            self._error = str(exc)
            return

        self._server = server
        self._thread = threading.Thread(
            target=server.serve_forever,
            name="gis-jkh-local-integration",
            daemon=True,
        )
        self._thread.start()
        self._error = None

    def stop(self) -> None:
        server = self._server
        self._server = None
        if server is not None:
            server.shutdown()
            server.server_close()
        thread = self._thread
        self._thread = None
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)

    def status(self) -> IntegrationStatus:
        return self._state.status(self._server is not None, self._error)

    def execute(
        self,
        command_type: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout: float = 120.0,
        progress_callback: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        """Run one GIS command at a time; later callers wait in a local queue."""

        if self._execution_lock.locked() and progress_callback is not None:
            progress_callback({"phase": "queued"})

        with self._execution_lock:
            return self._execute_locked(
                command_type,
                payload,
                timeout=timeout,
                progress_callback=progress_callback,
            )

    def _execute_locked(
        self,
        command_type: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout: float = 120.0,
        progress_callback: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        if self._server is None:
            detail = f": {self._error}" if self._error else ""
            raise IntegrationError(f"Локальный шлюз интеграции не запущен{detail}.")

        status = self.status()
        if not status.helper_connected:
            raise IntegrationError(
                "Помощник браузера не подключен. Откройте ГИС ЖКХ в браузере "
                "и проверьте установку расширения."
            )
        if not status.gis_page_ready:
            raise IntegrationError(
                "Откройте личный кабинет ГИС ЖКХ в браузере и обновите страницу."
            )
        if status.session_tab_state:
            raise IntegrationError("Откройте приостановленную или выгруженную вкладку ГИС ЖКХ и дождитесь загрузки.")

        if (payload or {}).get("organizationContext") and not helper_supports_organization_routing(
            status.helper_version
        ):
            minimum = ".".join(map(str, MIN_ORGANIZATION_ROUTING_HELPER_VERSION))
            raise IntegrationError(
                f"Для выбора вкладки нужной УО требуется ГИС ЖКХ помощник {minimum}+. "
                "Обновите расширение и нажмите «Перезагрузить» на его карточке в браузере."
            )

        command_id = str(uuid.uuid4())
        result_queue: queue.Queue[dict[str, Any]] = queue.Queue()

        with self._state.lock:
            self._state.results[command_id] = result_queue
        self._state.commands.put(
            {"id": command_id, "type": str(command_type), "payload": payload or {}}
        )

        deadline = time.monotonic() + float(timeout)
        response: dict[str, Any] | None = None
        try:
            while response is None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise queue.Empty
                message = result_queue.get(timeout=remaining)
                progress = message.get("_progress")
                if isinstance(progress, dict):
                    if progress_callback is not None:
                        progress_callback(progress)
                    continue
                response = message
        except queue.Empty as exc:
            raise IntegrationError(
                "Помощник браузера не ответил вовремя. Проверьте открытую вкладку ГИС ЖКХ."
            ) from exc
        finally:
            with self._state.lock:
                self._state.results.pop(command_id, None)

        if not bool(response.get("ok")):
            raise IntegrationError(
                _optional_text(response.get("error"))
                or "Неизвестная ошибка интеграции с ГИС ЖКХ."
            )

        result = response.get("result")
        return result if isinstance(result, dict) else {}


def _optional_text(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None
