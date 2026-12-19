"""Update only the unpacked copy explicitly prepared by the desktop wizard."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
import secrets
import tempfile

from .helper_installation import (
    HELPER_FILES, MAX_BUNDLE_SIZE, HelperBundle, _plain_directory, content_digest,
    installation_root, read_bundle,
)


_RECEIPT = "installation.json"
_FILES = {*HELPER_FILES, _RECEIPT}
_PLACEHOLDER = b'const HELPER_INSTALLATION = "";'


@dataclass(frozen=True)
class Installation:
    version: str
    installation_id: str


def version_parts(version: str) -> tuple[int, ...]:
    if not isinstance(version, str) or not re.fullmatch(r"[0-9]{1,5}(?:[.][0-9]{1,5}){0,3}", version):
        raise ValueError("Не удалось определить версию помощника.")
    return tuple(map(int, version.split(".")))


def _check_path(root: Path) -> None:
    for folder in (root, *root.parents):
        _plain_directory(folder)


def _read(folder: Path) -> Installation:
    _check_path(folder)
    invalid = "Папка помощника изменена. Сохраните её отдельно и повторите установку через мастер."
    if not folder.is_dir() or {p.name for p in folder.iterdir()} != _FILES:
        raise ValueError(invalid)
    for name in _FILES:
        path = folder / name
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_BUNDLE_SIZE:
            raise ValueError(invalid)
    try:
        receipt = json.loads((folder / _RECEIPT).read_bytes())
    except (ValueError, RecursionError) as exc:
        raise ValueError(invalid) from exc
    content = tuple((name, (folder / name).read_bytes()) for name in HELPER_FILES)
    if not isinstance(receipt, dict) or receipt.get("digest") != content_digest(content):
        raise ValueError(invalid)
    identity = receipt.get("id")
    if not isinstance(identity, str) or not re.fullmatch("[0-9a-f]{32}", identity):
        raise ValueError(invalid)
    try:
        manifest = json.loads(dict(content)["manifest.json"])
    except (ValueError, RecursionError) as exc:
        raise ValueError(invalid) from exc
    if not isinstance(manifest, dict) or manifest.get("version") != receipt.get("version"):
        raise ValueError(invalid)
    version_parts(receipt.get("version"))
    if _script_marker(identity) not in dict(content)["background.js"]:
        raise ValueError(invalid)
    return Installation(receipt["version"], identity)


def _script_marker(identity: str) -> bytes:
    return _PLACEHOLDER.replace(b'""', b'"' + identity.encode("ascii") + b'"')


def _content(bundle: HelperBundle, identity: str) -> tuple[tuple[str, bytes], ...]:
    files = dict(bundle.content)
    script = files["background.js"]
    if script.count(_PLACEHOLDER) != 1:
        raise ValueError("Эта версия помощника не поддерживает автоматическое обновление.")
    files["background.js"] = script.replace(_PLACEHOLDER, _script_marker(identity))
    return tuple((name, files[name]) for name in HELPER_FILES)


def verify_managed(folder: Path, bundle: HelperBundle) -> Installation:
    installed = _read(folder)
    if version_parts(installed.version) > version_parts(bundle.version):
        raise ValueError("Уже установлена более новая версия помощника. Обновите программу.")
    for name, data in _content(bundle, installed.installation_id):
        if (folder / name).read_bytes() != data:
            raise ValueError("Файлы отличаются от комплекта программы. Проверьте папку помощника.")
    return installed


def _remove_previous(previous: Path) -> None:
    # Never recursively remove a directory supplied by a user.
    _read(previous)
    for name in sorted(_FILES):
        (previous / name).unlink()
    previous.rmdir()


def prepare_managed(bundle: HelperBundle, root: Path | None = None) -> Path:
    root = root if root is not None else installation_root()
    _check_path(root)
    root.mkdir(parents=True, exist_ok=True)
    folder = root / "browser-extension"
    previous = root / ".previous-extension"
    _check_path(folder)
    _check_path(previous)
    if previous.exists():
        # A previous process may have stopped between the two renames.
        backup = _read(previous)
        if not folder.exists():
            previous.rename(folder)
        elif _read(folder).installation_id == backup.installation_id:
            _remove_previous(previous)
        else:
            raise ValueError("В папке обновления обнаружена другая установка помощника.")
    installed = _read(folder) if folder.exists() else None
    if installed:
        if version_parts(installed.version) >= version_parts(bundle.version):
            verify_managed(folder, bundle)
            return folder
        identity = installed.installation_id
    else:
        identity = secrets.token_hex(16)

    content = _content(bundle, identity)
    with tempfile.TemporaryDirectory(prefix=".update-", dir=root) as staging:
        ready = Path(staging) / "browser-extension"
        ready.mkdir()
        for name, data in content:
            (ready / name).write_bytes(data)
        receipt = {"id": identity, "version": bundle.version, "digest": content_digest(content)}
        (ready / _RECEIPT).write_text(json.dumps(receipt), encoding="utf-8")
        verify_managed(ready, bundle)
        if installed:
            if _read(folder) != installed:
                raise ValueError("Папка помощника изменилась во время обновления.")
            folder.rename(previous)
        try:
            ready.rename(folder)
        except OSError:
            if previous.exists() and not folder.exists():
                previous.rename(folder)
            raise
        if previous.exists():
            _remove_previous(previous)
    return folder


def update_existing(root: Path | None = None) -> Installation | None:
    """Startup never opts in a user who has not used the wizard."""
    root = root if root is not None else installation_root()
    if not any((root / name).exists() for name in ("browser-extension", ".previous-extension")):
        return None
    bundle = read_bundle()
    return verify_managed(prepare_managed(bundle, root), bundle)
