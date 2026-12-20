"""Immutable content-addressed Python source bundles for trusted REAL execution."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from evoagent.core.contracts import ScorerSourceFile
from evoagent.core.hashing import canonical_json_v1, canonical_sha256
from evoagent.storage.process_supervision import run_supervised_process

_BUNDLE_VERSION = "evoagent-python-source-bundle-v1"
_MANIFEST_PATH = "META-INF/evoagent-source-manifest.json"
_DIGEST_PATTERN = re.compile(r"^sha256:([0-9a-f]{64})$")
_ACTIVE_DIGEST_ENV = "EVOAGENT_SOURCE_BUNDLE_DIGEST"
_ACTIVE_PATH_ENV = "EVOAGENT_SOURCE_BUNDLE_PATH"
_FROZEN_CHILD_ENV = "EVOAGENT_FROZEN_RUNTIME"


class SourceBundleError(RuntimeError):
    """A frozen source bundle is missing, corrupt, or not the active code source."""

    diagnostic_record = (
        "source_bundle_status=invalid;category=source_bundle_integrity;"
        "recovery=manual_reconciliation"
    )


@dataclass(frozen=True)
class SourceBundlePayload:
    """A deterministic archive and the manifest needed to bind it to an identity."""

    archive: bytes
    digest: str
    manifest_digest: str
    files: tuple[ScorerSourceFile, ...]
    reference: str


@dataclass(frozen=True)
class SourceBundleStore:
    """Publish and verify source bundles stored beside one experiment database."""

    root: Path

    @classmethod
    def for_database(cls, database_path: str | Path | None) -> SourceBundleStore:
        if database_path is None:
            raise SourceBundleError("REAL source bundles require a file-backed SQLite database")
        database = Path(database_path).expanduser().resolve(strict=False)
        return cls(Path(f"{database}.source-bundles"))

    def build_and_publish(self, source_root: str | Path) -> SourceBundlePayload:
        payload = build_source_bundle(source_root)
        self.publish(payload)
        return payload

    def path_for_digest(self, digest: str) -> Path:
        match = _DIGEST_PATTERN.fullmatch(digest)
        if match is None:
            raise SourceBundleError("source bundle digest is invalid")
        hexadecimal = match.group(1)
        return self.root / "sha256" / hexadecimal[:2] / f"{hexadecimal}.zip"

    def path_for_reference(self, reference: str) -> Path:
        normalized = PurePosixPath(reference)
        if (
            normalized.is_absolute()
            or normalized.parts[:1] != ("sha256",)
            or len(normalized.parts) != 3
            or any(part in {"", ".", ".."} for part in normalized.parts)
            or "\\" in reference
        ):
            raise SourceBundleError("source bundle reference is invalid")
        path = self.root.joinpath(*normalized.parts)
        if path.name != f"{normalized.parts[2].removesuffix('.zip')}.zip":
            raise SourceBundleError("source bundle reference is invalid")
        return path

    def verify(
        self,
        *,
        digest: str,
        manifest_digest: str,
        files: tuple[ScorerSourceFile, ...],
    ) -> Path:
        path = self.path_for_digest(digest)
        _assert_no_symlink(self.root, path.parent)
        _assert_no_symlink(self.root, path)
        verify_source_bundle_file(
            path,
            expected_digest=digest,
            expected_manifest_digest=manifest_digest,
            expected_files=files,
        )
        return path

    def publish(self, payload: SourceBundlePayload) -> Path:
        destination = self.path_for_digest(payload.digest)
        _create_safe_directories(self.root, destination.parent)
        _assert_no_symlink(self.root, destination)
        if destination.exists():
            verify_source_bundle_file(
                destination,
                expected_digest=payload.digest,
                expected_manifest_digest=payload.manifest_digest,
                expected_files=payload.files,
            )
            return destination

        temporary_path: Path | None = None
        try:
            descriptor, name = tempfile.mkstemp(
                prefix=".pending-", suffix=".zip", dir=destination.parent
            )
            temporary_path = Path(name)
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(payload.archive)
                stream.flush()
                os.fsync(stream.fileno())
            verify_source_bundle_file(
                temporary_path,
                expected_digest=payload.digest,
                expected_manifest_digest=payload.manifest_digest,
                expected_files=payload.files,
            )
            _publish_no_replace(temporary_path, destination)
            try:
                destination.chmod(stat.S_IREAD)
            except OSError:
                # Digest verification and no-replace publication remain mandatory;
                # read-only mode is an additional accident-prevention measure.
                pass
        except FileExistsError:
            verify_source_bundle_file(
                destination,
                expected_digest=payload.digest,
                expected_manifest_digest=payload.manifest_digest,
                expected_files=payload.files,
            )
        except (OSError, zipfile.BadZipFile) as exc:
            raise SourceBundleError("source bundle could not be atomically published") from exc
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)
        return destination


def build_source_bundle(source_root: str | Path) -> SourceBundlePayload:
    """Snapshot every first-party Python module, including uncommitted worktree bytes."""
    root = Path(source_root).expanduser().resolve(strict=True)
    package_root = root / "evoagent"
    if not package_root.is_dir() or package_root.is_symlink():
        raise SourceBundleError("source root has no safe evoagent package directory")
    entries: list[tuple[str, bytes]] = []
    for path in sorted(package_root.rglob("*.py"), key=lambda item: item.as_posix()):
        if path.is_symlink() or any(part == "__pycache__" for part in path.parts):
            raise SourceBundleError("source bundle refuses symlinked or cache source files")
        resolved = path.resolve(strict=True)
        try:
            relative = resolved.relative_to(root).as_posix()
        except ValueError as exc:
            raise SourceBundleError("source module escapes the source root") from exc
        if not relative.startswith("evoagent/") or not relative.endswith(".py"):
            raise SourceBundleError("source bundle contains a noncanonical module path")
        entries.append((relative, resolved.read_bytes()))
    if not entries:
        raise SourceBundleError("source bundle contains no Python modules")

    files = tuple(
        ScorerSourceFile(
            path=name,
            source_digest=f"sha256:{hashlib.sha256(content).hexdigest()}",
            byte_length=len(content),
        )
        for name, content in entries
    )
    manifest_payload = {
        "bundle_version": _BUNDLE_VERSION,
        "files": [item.model_dump(mode="json") for item in files],
    }
    manifest_digest = canonical_sha256(manifest_payload)
    archive_stream = io.BytesIO()
    with zipfile.ZipFile(archive_stream, mode="w", compression=zipfile.ZIP_STORED) as archive:
        for name, content in entries:
            _write_deterministic_entry(archive, name, content)
        _write_deterministic_entry(
            archive,
            _MANIFEST_PATH,
            canonical_json_v1(manifest_payload).encode("utf-8"),
        )
    archive_bytes = archive_stream.getvalue()
    digest = f"sha256:{hashlib.sha256(archive_bytes).hexdigest()}"
    hexadecimal = digest.removeprefix("sha256:")
    return SourceBundlePayload(
        archive=archive_bytes,
        digest=digest,
        manifest_digest=manifest_digest,
        files=files,
        reference=f"sha256/{hexadecimal[:2]}/{hexadecimal}.zip",
    )


def verify_source_bundle_file(
    path: str | Path,
    *,
    expected_digest: str,
    expected_manifest_digest: str | None = None,
    expected_files: tuple[ScorerSourceFile, ...] | None = None,
) -> SourceBundlePayload:
    """Verify archive bytes, canonical manifest, exact member set, and each source hash."""
    match = _DIGEST_PATTERN.fullmatch(expected_digest)
    if match is None:
        raise SourceBundleError("source bundle digest is invalid")
    source_path = Path(path)
    try:
        archive_bytes = source_path.read_bytes()
    except OSError as exc:
        raise SourceBundleError("source bundle is unavailable") from exc
    actual_digest = f"sha256:{hashlib.sha256(archive_bytes).hexdigest()}"
    if actual_digest != expected_digest:
        raise SourceBundleError("source bundle archive digest mismatch")

    try:
        with zipfile.ZipFile(io.BytesIO(archive_bytes), mode="r") as archive:
            if archive.testzip() is not None:
                raise SourceBundleError("source bundle has a corrupt zip member")
            infos = archive.infolist()
            names = [item.filename for item in infos]
            folded_names = [name.casefold() for name in names]
            if (
                len(names) != len(set(names))
                or len(folded_names) != len(set(folded_names))
                or _MANIFEST_PATH not in names
            ):
                raise SourceBundleError("source bundle member list is invalid")
            if any(not _is_regular_zip_member(item) for item in infos):
                raise SourceBundleError("source bundle contains a non-regular member")
            manifest_envelope = json.loads(archive.read(_MANIFEST_PATH).decode("utf-8"))
            manifest_payload = manifest_envelope.get("value")
            if not isinstance(manifest_payload, dict):
                raise SourceBundleError("source bundle manifest is invalid")
            if canonical_json_v1(manifest_payload).encode("utf-8") != archive.read(_MANIFEST_PATH):
                raise SourceBundleError("source bundle manifest is not canonical")
            if manifest_payload.get("bundle_version") != _BUNDLE_VERSION:
                raise SourceBundleError("source bundle version is unsupported")
            raw_files = manifest_payload.get("files")
            if not isinstance(raw_files, list):
                raise SourceBundleError("source bundle file list is invalid")
            files = tuple(ScorerSourceFile.model_validate(item) for item in raw_files)
            file_names = tuple(item.path for item in files)
            if file_names != tuple(sorted(file_names)) or len(file_names) != len(set(file_names)):
                raise SourceBundleError("source bundle file paths are not canonical")
            _validate_bundle_paths(file_names)
            if set(names) != {*file_names, _MANIFEST_PATH}:
                raise SourceBundleError("source bundle members do not match its manifest")
            for item in files:
                content = archive.read(item.path)
                if (
                    len(content) != item.byte_length
                    or f"sha256:{hashlib.sha256(content).hexdigest()}" != item.source_digest
                ):
                    raise SourceBundleError("source bundle file digest mismatch")
            manifest_digest = canonical_sha256(manifest_payload)
    except (
        OSError,
        UnicodeDecodeError,
        json.JSONDecodeError,
        zipfile.BadZipFile,
        ValueError,
    ) as exc:
        if isinstance(exc, SourceBundleError):
            raise
        raise SourceBundleError("source bundle manifest verification failed") from exc

    if expected_manifest_digest is not None and manifest_digest != expected_manifest_digest:
        raise SourceBundleError("source bundle manifest digest mismatch")
    if expected_files is not None and files != expected_files:
        raise SourceBundleError("source bundle files do not match the frozen identity")
    hexadecimal = match.group(1)
    return SourceBundlePayload(
        archive=archive_bytes,
        digest=actual_digest,
        manifest_digest=manifest_digest,
        files=files,
        reference=f"sha256/{hexadecimal[:2]}/{hexadecimal}.zip",
    )


def verify_loaded_source_bundle(
    *,
    expected_digest: str,
    expected_manifest_digest: str,
    bundle_path: str | Path,
) -> None:
    """Require every loaded EvoAgent module to originate inside the active verified ZIP."""
    path = Path(bundle_path).expanduser().resolve(strict=True)
    verify_source_bundle_file(
        path,
        expected_digest=expected_digest,
        expected_manifest_digest=expected_manifest_digest,
    )
    expected_prefix = os.path.normcase(str(path))
    package_prefix = expected_prefix + os.sep
    loaded = [
        (name, module)
        for name, module in tuple(sys.modules.items())
        if name == "evoagent" or name.startswith("evoagent.")
    ]
    if not loaded:
        raise SourceBundleError("no EvoAgent modules have been loaded from the frozen bundle")
    for name, module in loaded:
        origin = getattr(module, "__file__", None)
        if not isinstance(origin, str) or not os.path.normcase(origin).startswith(package_prefix):
            raise SourceBundleError(f"EvoAgent module loaded outside the frozen bundle: {name}")
    package = sys.modules.get("evoagent")
    package_paths = getattr(package, "__path__", ())
    if not package_paths or any(
        not os.path.normcase(str(item)).startswith(package_prefix) for item in package_paths
    ):
        raise SourceBundleError("EvoAgent package path does not point at the frozen bundle")


def active_bundle_identity() -> tuple[str, str]:
    """Return the active bundle digest and path or fail closed outside a child runtime."""
    digest = os.environ.get(_ACTIVE_DIGEST_ENV)
    path = os.environ.get(_ACTIVE_PATH_ENV)
    if not digest or not path:
        raise SourceBundleError("frozen source bundle execution context is missing")
    return digest, path


def verify_active_bundle(
    *,
    expected_digest: str,
    expected_manifest_digest: str,
) -> None:
    active_digest, active_path = active_bundle_identity()
    if active_digest != expected_digest:
        raise SourceBundleError("active source bundle identity does not match the experiment")
    verify_loaded_source_bundle(
        expected_digest=expected_digest,
        expected_manifest_digest=expected_manifest_digest,
        bundle_path=active_path,
    )


def launch_frozen_process(
    *,
    bundle_path: str | Path,
    bundle_digest: str,
    manifest_digest: str,
    mode: str,
    arguments: tuple[str, ...],
    env: dict[str, str],
    timeout_seconds: float | None = None,
) -> subprocess.CompletedProcess[str]:
    """Start a clean isolated interpreter whose first-party package is the verified ZIP."""
    if mode not in {"worker", "replay"}:
        raise ValueError("unsupported frozen runtime mode")
    path = Path(bundle_path).expanduser().resolve(strict=True)
    verify_source_bundle_file(
        path,
        expected_digest=bundle_digest,
        expected_manifest_digest=manifest_digest,
    )
    child_env = dict(env)
    child_env[_ACTIVE_DIGEST_ENV] = bundle_digest
    child_env[_ACTIVE_PATH_ENV] = str(path)
    child_env[_FROZEN_CHILD_ENV] = "1"
    bootstrap = _frozen_bootstrap_source()
    return run_supervised_process(
        [
            sys.executable,
            "-I",
            "-c",
            bootstrap,
            str(path),
            bundle_digest,
            manifest_digest,
            mode,
            *arguments,
        ],
        cwd=str(Path.cwd()),
        env=child_env,
        timeout_seconds=timeout_seconds,
    )


def _frozen_bootstrap_source() -> str:
    """Use only stdlib before verifying the archive and importing the frozen package."""
    return "\n".join(
        (
            "import hashlib, os, sys, zipfile",
            "bundle_path, expected, manifest_digest, mode, *args = sys.argv[1:]",
            "bundle_path = os.path.abspath(bundle_path)",
            "if sys.platform.startswith('linux'):",
            "    import ctypes, signal",
            "    expected_parent = int(os.environ.pop('EVOAGENT_EXPECTED_PARENT_PID'))",
            "    libc = ctypes.CDLL(None, use_errno=True)",
            "    if libc.prctl(1, signal.SIGTERM, 0, 0, 0) != 0:",
            "        raise OSError(ctypes.get_errno(), 'could not set parent-death signal')",
            "    def _stop_process_group(signum, frame):",
            "        del signum, frame",
            "        try:",
            "            os.killpg(os.getpgrp(), signal.SIGKILL)",
            "        finally:",
            "            os._exit(128 + signal.SIGTERM)",
            "    signal.signal(signal.SIGTERM, _stop_process_group)",
            "    if os.getppid() != expected_parent:",
            "        _stop_process_group(signal.SIGTERM, None)",
            "with open(bundle_path, 'rb') as source:",
            "    actual = 'sha256:' + hashlib.file_digest(source, 'sha256').hexdigest()",
            "if actual != expected:",
            "    raise SystemExit('source bundle archive digest mismatch')",
            "with zipfile.ZipFile(bundle_path, 'r') as archive:",
            "    bad_member = archive.testzip()",
            "if bad_member is not None:",
            "    raise SystemExit('source bundle archive is corrupt')",
            "sys.path.insert(0, bundle_path)",
            f"os.environ[{_ACTIVE_DIGEST_ENV!r}] = expected",
            f"os.environ[{_ACTIVE_PATH_ENV!r}] = bundle_path",
            f"os.environ[{_FROZEN_CHILD_ENV!r}] = '1'",
            "if any(name == 'evoagent' or name.startswith('evoagent.') for name in sys.modules):",
            "    raise SystemExit('unexpected preloaded EvoAgent module')",
            "import evoagent.core.engine, evoagent.core.mutation",
            "import evoagent.evaluation.coding_benchmark, evoagent.evaluation.fake",
            "import evoagent.evaluation.offline_replay, evoagent.evaluation.receipts",
            "import evoagent.evaluation.scorer_identity, evoagent.evaluation.scoring",
            "import evoagent.runtime.provider, evoagent.runtime.sandbox",
            "import evoagent.storage.model_artifacts, evoagent.storage.source_bundle",
            "import evoagent.storage.sqlite_store, evoagent.worker",
            "from evoagent.storage.source_bundle import verify_loaded_source_bundle",
            "verify_loaded_source_bundle(expected_digest=expected, ",
            "    expected_manifest_digest=manifest_digest, bundle_path=bundle_path)",
            "if mode == 'worker':",
            "    from evoagent.worker import run_frozen_job",
            "    raise SystemExit(run_frozen_job(*args))",
            "if mode == 'replay':",
            "    from evoagent.evaluation.offline_replay import run_frozen_replay",
            "    raise SystemExit(run_frozen_replay(*args))",
            "raise SystemExit('unknown frozen runtime mode')",
        )
    )


def _write_deterministic_entry(
    archive: zipfile.ZipFile,
    name: str,
    content: bytes,
) -> None:
    info = zipfile.ZipInfo(filename=name, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_STORED
    info.create_system = 3
    info.external_attr = (stat.S_IFREG | 0o444) << 16
    info.flag_bits = 0
    archive.writestr(info, content)


def _validate_bundle_paths(paths: tuple[str, ...]) -> None:
    for name in paths:
        item = PurePosixPath(name)
        if (
            item.is_absolute()
            or item.parts[:1] != ("evoagent",)
            or any(part in {"", ".", ".."} for part in item.parts)
            or "\\" in name
            or not name.endswith(".py")
        ):
            raise SourceBundleError("source bundle contains an unsafe path")


def _is_regular_zip_member(info: zipfile.ZipInfo) -> bool:
    if info.is_dir():
        return False
    if info.create_system == 3:
        member_type = stat.S_IFMT(info.external_attr >> 16)
        return member_type == stat.S_IFREG
    return True


def _create_safe_directories(root: Path, directory: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    _assert_no_symlink(root, directory)
    directory.mkdir(parents=True, exist_ok=True)
    _assert_no_symlink(root, directory)


def _assert_no_symlink(root: Path, path: Path) -> None:
    absolute_root = Path(os.path.abspath(root))
    absolute_path = Path(os.path.abspath(path))
    try:
        absolute_path.relative_to(absolute_root)
    except ValueError as exc:
        raise SourceBundleError("source bundle path escapes its storage root") from exc
    current = absolute_path
    while True:
        if current.is_symlink():
            raise SourceBundleError("source bundle storage path contains a symbolic link")
        if current == absolute_root:
            return
        current = current.parent


def _publish_no_replace(source: Path, destination: Path) -> None:
    if os.name == "nt":
        os.rename(source, destination)
    else:
        os.link(source, destination)

