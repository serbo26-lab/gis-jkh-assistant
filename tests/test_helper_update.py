"""Managed extension updates use a temporary folder and loopback only."""

from dataclasses import replace
import json
from pathlib import Path
import time
from urllib.request import Request, urlopen

import pytest

from gis_jkh_assistant.browser import helper_update as update
from gis_jkh_assistant.browser.helper_installation import content_digest, read_bundle
from gis_jkh_assistant.gis_integration.local_gateway import LocalIntegrationGateway


def previous_bundle():
    bundle = read_bundle()
    content = tuple((name, data.replace(bundle.version.encode(), b"0.1.1")) for name, data in bundle.content)
    return replace(bundle, version="0.1.1", content=content, digest=content_digest(content))


def test_startup_only_updates_managed_installation(tmp_path):
    root = tmp_path / "helper"
    assert update.update_existing(root) is None
    assert not root.exists()
    old = previous_bundle()
    bundle = read_bundle()
    folder = update.prepare_managed(old, root)
    identity = update.verify_managed(folder, old).installation_id
    installed = update.update_existing(root)
    assert installed.installation_id == identity
    assert installed.version == bundle.version
    assert update.verify_managed(folder, bundle) == installed
    assert update.prepare_managed(bundle, root) == folder
    with pytest.raises(ValueError, match="более новая"):
        update.prepare_managed(old, root)
    assert update.verify_managed(folder, bundle) == installed


@pytest.mark.parametrize("filename", ["manifest.json", "background.js", "installation.json", "personal.txt"])
def test_modified_contents_are_never_overwritten(tmp_path, filename):
    folder = update.prepare_managed(previous_bundle(), tmp_path)
    (folder / filename).write_bytes(b"modified")
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    with pytest.raises(ValueError):
        update.update_existing(tmp_path)
    assert before == {p.name: p.read_bytes() for p in folder.iterdir()}


def test_failed_swap_restores_previous_copy_and_interrupted_swap_recovers(tmp_path, monkeypatch):
    old = previous_bundle()
    folder = update.prepare_managed(old, tmp_path)
    original = Path.rename

    def fail_publish(self, destination):
        if self.parent.name.startswith(".update-"):
            raise PermissionError("locked")
        return original(self, destination)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", fail_publish)
        with pytest.raises(PermissionError):
            update.update_existing(tmp_path)
    identity = update.verify_managed(folder, old).installation_id
    folder.rename(tmp_path / ".previous-extension")
    assert update.update_existing(tmp_path).installation_id == identity
    assert update.verify_managed(folder, read_bundle()).installation_id == identity


def test_update_rejects_junction(tmp_path, monkeypatch):
    folder = update.prepare_managed(previous_bundle(), tmp_path)
    monkeypatch.setattr(Path, "is_junction", lambda path: path == folder)
    with pytest.raises(ValueError, match="перенаправлен"):
        update.update_existing(tmp_path)


def test_managed_reload_only_when_idle_then_wait_for_right_version(tmp_path, monkeypatch):
    folder = update.prepare_managed(previous_bundle(), tmp_path)
    monkeypatch.setattr(update, "installation_root", lambda: tmp_path)
    gateway = LocalIntegrationGateway(port=0)
    gateway.start()
    try:
        gateway.update_helper()
        target = update.verify_managed(folder, read_bundle())
        url = f"http://127.0.0.1:{gateway._server.server_port}/api/integration/hello"

        def greet(**overrides):
            body = dict(helperInstance="worker", helperVersion="0.1.1", helperInstallation=target.installation_id,
                        readyForUpdate=True, gisPageReady=False)
            body.update(overrides)
            request = Request(url, data=json.dumps(body).encode(), headers={
                "X-GIS-JKH-Helper": "desktop-helper", "User-Agent": "Chrome/134.0",
            })
            with urlopen(request, timeout=3) as response:
                return json.load(response)

        assert greet(helperInstallation="other") == {"ok": True}
        assert gateway.status().managed_helper is False
        assert greet(helperVersion="9.9.9") == {"ok": True}
        assert greet(readyForUpdate=False) == {"ok": True}
        with gateway._execution_lock:
            assert greet() == {"ok": True}
        assert greet() == {"ok": True, "reloadVersion": target.version}
        assert gateway.status().helper_reloading
        assert not gateway.status().helper_connected
        assert greet() == {"ok": True}  # No restart loop.
        gateway._state.awaiting_reload["Google Chrome"] = time.monotonic() - 21
        assert "режим разработчика" in gateway.status().helper_update_error
        # Simulate the coarse timer resolution seen on Windows.
        assert greet(helperInstance="restarted", helperVersion=target.version) == {"ok": True}
        with gateway._state.lock:
            _, payload = gateway._state.clients["worker"]
            newest, _ = gateway._state.clients["restarted"]
            gateway._state.clients["worker"] = (newest, payload)
        status = gateway.status()
        assert status.helper_connected and status.managed_helper and not status.helper_reloading
        assert not status.helper_update_error
        assert status.prepared_version == status.helper_version == target.version
        assert gateway._state.commands.empty()
    finally:
        gateway.stop()


def test_startup_error_is_visible_and_does_not_block_gateway(tmp_path, monkeypatch):
    folder = update.prepare_managed(previous_bundle(), tmp_path)
    (folder / "background.js").write_bytes(b"manual")
    monkeypatch.setattr(update, "installation_root", lambda: tmp_path)
    gateway = LocalIntegrationGateway(port=0)
    gateway.start()
    try:
        gateway.update_helper()
        assert gateway.status().running and gateway.status().helper_update_error
        assert not gateway.status().prepared_version
        assert (folder / "background.js").read_bytes() == b"manual"
    finally:
        gateway.stop()
