"""Organization routing uses snapshots and a gateway with no live sockets."""

import os
import json
import threading
from types import SimpleNamespace
from urllib.request import Request, urlopen

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication, QComboBox, QWidget  # noqa: E402

from gis_jkh_assistant.app.gis_integration_worker import GisIntegrationWorker  # noqa: E402
from gis_jkh_assistant.database import Repository  # noqa: E402
from gis_jkh_assistant.gis_integration import (  # noqa: E402
    IntegrationError, IntegrationStatus, LocalIntegrationGateway,
)
from gis_jkh_assistant.gis_integration.organization_context import (  # noqa: E402
    helper_supports_organization_routing, with_organization_context,
)
from gis_jkh_assistant.gis_integration.local_gateway import _GatewayState  # noqa: E402


@pytest.mark.parametrize("version,supported", [
    (None, False), ("unknown", False), ("0.1.29", False), ("0.1.30", True),
    ("0.1.31", True), ("1.0.0", True),
])
def test_routing_requires_a_helper_that_understands_organization_context(version, supported):
    assert helper_supports_organization_routing(version) is supported


def test_context_captures_the_selected_organization_before_a_queued_worker_runs(tmp_path):
    app = QApplication.instance() or QApplication([])
    repository = Repository(tmp_path / "routing.db")
    org_a = repository.create_organization(name="УО А", ogrn="1022600000000")
    org_b = repository.create_organization(name="УО Б", ogrn="1022600000001")
    repository.update_organization(org_a.id, gis_organization_root_guid="root-a")
    page = QWidget()
    page.repository = repository
    page.organization_combo = QComboBox(page)
    for organization in (org_a, org_b):
        page.organization_combo.addItem(organization.name, organization.id)
    payload = {"workListGuid": "list-a", "month": 7, "year": 2020}
    worker = GisIntegrationWorker(SimpleNamespace(), "save_work_fixation", payload, parent=page)
    page.organization_combo.setCurrentIndex(1)
    assert worker.payload["organizationContext"] == {
        "ogrn": org_a.ogrn, "organizationRootGuid": "root-a",
    }
    assert payload == {"workListGuid": "list-a", "month": 7, "year": 2020}
    second = GisIntegrationWorker(SimpleNamespace(), "save_work_fixation", payload, parent=page)
    assert second.payload["organizationContext"] == {"ogrn": org_b.ogrn}
    importer = GisIntegrationWorker(SimpleNamespace(), "get_current_organization", {}, parent=page)
    assert importer.payload == {}, "Import discovers the cabinet before choosing a local organization"
    page.deleteLater()
    app.processEvents()
    repository.close()


def test_missing_local_organization_cannot_create_an_unscoped_command(tmp_path):
    repository = Repository(tmp_path / "missing.db")
    with pytest.raises(IntegrationError, match="Выберите управляющую организацию"):
        with_organization_context(repository, None, {})
    repository.close()


@pytest.mark.parametrize("version", [None, "0.1.27", "0.1.29"])
def test_old_helper_is_rejected_before_a_scoped_command_enters_the_queue(version):
    gateway = LocalIntegrationGateway()
    gateway._server = object()
    gateway.status = lambda: IntegrationStatus(True, True, True, helper_version=version)
    with pytest.raises(IntegrationError, match=r"0\.1\.30"):
        gateway.execute("approve_work_list", {"organizationContext": {"ogrn": "1022600000000"}})
    assert gateway._state.commands.empty()
    assert gateway._state.results == {}


def test_gateway_preserves_organization_context_in_the_command_sent_to_a_new_helper():
    gateway = LocalIntegrationGateway()
    gateway._server = object()
    gateway.status = lambda: IntegrationStatus(True, True, True, helper_version="0.1.30")
    received = []

    def respond():
        command = gateway._state.commands.get(timeout=2)
        received.append(command)
        gateway._state.results[command["id"]].put({"ok": True, "result": {"saved": True}})

    thread = threading.Thread(target=respond)
    thread.start()
    payload = {"organizationContext": {"ogrn": "1022600000001", "organizationRootGuid": "root-b"}}
    result = gateway.execute("save_work_plan", payload, timeout=2)
    thread.join(timeout=2)
    assert result == {"saved": True}
    assert received[0]["payload"] == payload
    assert gateway._state.results == {}


def test_http_poll_from_an_older_helper_cannot_consume_a_new_command():
    gateway = LocalIntegrationGateway(port=0)
    gateway.start()
    try:
        assert gateway._server is not None
        command = {"id": "isolated-command", "type": "save_work_plan",
                   "payload": {"organizationContext": {"ogrn": "1022600000000"}}}
        gateway._state.commands.put(command)
        url = f"http://127.0.0.1:{gateway._server.server_port}/api/integration/next"
        for version in (None, "0.1.29", "0.1.30"):
            headers = {"X-GIS-JKH-Helper": "desktop-helper"}
            if version:
                headers["X-GIS-JKH-Helper-Version"] = version
            with urlopen(Request(url, headers=headers), timeout=2) as response:
                reply = json.load(response)
            if version != "0.1.30":
                assert reply["idle"] is True
                assert gateway._state.commands.qsize() == 1
            else:
                assert reply == command
                assert gateway._state.commands.empty()
    finally:
        gateway.stop()


def test_browser_instance_header_preflight_and_inactive_poll_are_supported():
    gateway = LocalIntegrationGateway(port=0)
    gateway.start()
    try:
        url = f"http://127.0.0.1:{gateway._server.server_port}/api/integration/next"
        with urlopen(Request(url, method="OPTIONS", headers={
            "Origin": "chrome-extension://isolated-test",
            "Access-Control-Request-Headers": "X-GIS-JKH-Helper-Instance",
        }), timeout=2) as response:
            assert "X-GIS-JKH-Helper-Instance" in response.headers["Access-Control-Allow-Headers"]
        for instance, ready in (("active", True), ("inactive", False)):
            gateway._state.update_hello({"helperInstance": instance,
                                        "gisPageReady": ready, "helperVersion": "0.1.31"})
        command = {"id": "isolated-read", "type": "list_houses", "payload": {}}
        gateway._state.commands.put(command)
        for instance in ("inactive", "active"):
            with urlopen(Request(url, headers={
                "X-GIS-JKH-Helper": "desktop-helper", "X-GIS-JKH-Helper-Version": "0.1.31",
                "X-GIS-JKH-Helper-Instance": instance,
            }), timeout=2) as response:
                reply = json.load(response)
            if instance == "inactive":
                assert reply["idle"] and gateway._state.commands.qsize() == 1
                assert gateway.status().gis_page_ready
            else:
                assert reply == command and gateway._state.commands.empty()
    finally:
        gateway.stop()


def test_hello_browser_identification_works_without_changing_helper_payload():
    gateway = LocalIntegrationGateway(port=0)
    gateway.start()
    try:
        url = f"http://127.0.0.1:{gateway._server.server_port}/api/integration/hello"
        payload = json.dumps({"gisPageReady": True, "helperVersion": "0.1.31"}).encode()
        for agent, expected in (
            ("Mozilla/5.0 Chrome/141.0.0.0 Safari/537.36", "Google Chrome"),
            ("Mozilla/5.0 Chromium/141.0 Chrome/141.0 Safari/537.36", "Chromium"),
            ("Mozilla/5.0 Chrome/141.0.0.0 Safari/537.36 Edg/141.0.0.0", "Microsoft Edge"),
            ("Mozilla/5.0 Chrome/141.0.0.0 YaBrowser/25.10.0.0 Safari/537.36", "Яндекс Браузер"),
            ("Mozilla/5.0 Chrome/154.0.0.0 YaBrowser/26.11.0.0 Safari/537.36", "Яндекс Браузер"),
            ("unknown", "Браузер не определён"),
        ):
            with urlopen(Request(url, data=payload, headers={
                "X-GIS-JKH-Helper": "desktop-helper", "User-Agent": agent,
                "Content-Type": "application/json",
            }), timeout=2) as response:
                assert json.load(response) == {"ok": True}
            assert gateway.status().browser_names == (expected,)
    finally:
        gateway.stop()


def test_sleep_diagnostics_follow_the_available_browser():
    state = _GatewayState()
    ready = dict(gisPageReady=True, helperVersion="0.1.42")
    state.update_hello(dict(ready, helperInstance="chrome", lastProbeGapSeconds=600), user_agent="Chrome/141")
    state.update_hello(dict(ready, helperInstance="edge", sessionTabState="frozen"), user_agent="Edg/141")
    status = state.status(True, None)
    assert status.session_browser == "Google Chrome"
    assert state.can_poll("chrome") and not state.can_poll("edge")
    assert status.session_tab_state is None and status.last_probe_gap_seconds == 600
    state.update_hello({"helperInstance": "chrome", "gisPageReady": False}, user_agent="Chrome/141")
    status = state.status(True, None)
    assert status.session_browser == "Microsoft Edge" and status.session_tab_state == "frozen"
    assert status.last_probe_gap_seconds is None
    state.update_hello(dict(ready, helperInstance="edge", sessionTabState="unknown", lastProbeGapSeconds="oops"))
    assert state.status(True, None).session_tab_state is None
    assert state.status(True, None).last_probe_gap_seconds is None


def test_suspended_browser_never_queues_a_command_for_later_execution():
    gateway = LocalIntegrationGateway(port=0)
    gateway.start()
    try:
        gateway._state.update_hello({
            "helperInstance": "paused", "gisPageReady": True, "sessionTabState": "discarded",
            "helperVersion": "0.1.42",
        })
        with pytest.raises(IntegrationError, match="вкладку"):
            gateway.execute("save_work_plan", timeout=0.1)
        assert gateway._state.commands.empty()
    finally:
        gateway.stop()


def test_browser_status_follows_ready_clients_and_expires_with_them(monkeypatch):
    from gis_jkh_assistant.gis_integration import local_gateway

    clock = [100.0]
    monkeypatch.setattr(local_gateway.time, "monotonic", lambda: clock[0])
    state = _GatewayState()
    state.update_hello({"helperInstance": "chrome", "gisPageReady": True},
                       user_agent="Chrome/141.0")
    clock[0] += 1
    state.update_hello({"helperInstance": "edge", "gisPageReady": False},
                       user_agent="Chrome/141.0 Edg/141.0")
    assert state.status(True, None).browser_names == ("Google Chrome",)
    state.update_hello({"helperInstance": "edge", "gisPageReady": True},
                       user_agent="Chrome/141.0 Edg/141.0")
    assert state.status(True, None).browser_names == ("Google Chrome", "Microsoft Edge")
    assert state.status(False, None).browser_names == ()
    clock[0] += 34.5
    assert state.status(True, None).browser_names == ("Microsoft Edge",)
    clock[0] += 1
    status = state.status(True, None)
    assert not status.helper_connected and status.browser_names == ()
