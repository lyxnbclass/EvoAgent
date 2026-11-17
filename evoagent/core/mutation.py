"""Path rules for candidate mutations across Windows and POSIX hosts."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from difflib import SequenceMatcher
from hashlib import sha256


class MutationPathError(ValueError):
    """A candidate path is malformed or outside its configured surface."""


_WINDOWS_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    "CONIN$",
    "CONOUT$",
    *(f"COM{number}" for number in range(1, 10)),
    *(f"COM{number}" for number in ("¹", "²", "³")),
    *(f"LPT{number}" for number in range(1, 10)),
    *(f"LPT{number}" for number in ("¹", "²", "³")),
}
_CONTROL_CHARACTERS = re.compile(r"[\x00-\x1f\x7f]")
_INVALID_WINDOWS_CHARACTERS = re.compile(r'[<>"|]')


@dataclass(frozen=True, slots=True)
class CandidateDiffSummary:
    """Exact content diff identity and size, independent of Git commit metadata."""

    changed_paths: tuple[str, ...]
    changed_lines: int
    fingerprint: str


def _validated_parts(path: str, *, allow_pattern: bool) -> tuple[str, ...]:
    if not isinstance(path, str) or not path or "\\" in path or ":" in path:
        raise MutationPathError(f"invalid candidate path: {path!r}")
    if path.startswith("/") or path != unicodedata.normalize("NFC", path):
        raise MutationPathError(f"candidate path must be relative NFC text: {path!r}")
    if _CONTROL_CHARACTERS.search(path):
        raise MutationPathError("candidate path contains a control character")
    if _INVALID_WINDOWS_CHARACTERS.search(path):
        raise MutationPathError("candidate path contains a Windows-invalid character")

    parts = tuple(path.split("/"))
    if len(path) > 240:
        raise MutationPathError("candidate paths cannot exceed 240 characters")
    if any(part in {"", ".", ".."} for part in parts):
        raise MutationPathError(f"candidate path contains an unsafe component: {path!r}")
    pattern = parts[-1] == "**"
    if pattern and not allow_pattern:
        raise MutationPathError("candidate file paths cannot contain wildcard components")
    literal_parts = parts[:-1] if pattern else parts
    if any("*" in part or "?" in part or "[" in part or "]" in part for part in literal_parts):
        raise MutationPathError("candidate paths only support a trailing /** allowlist pattern")

    for part in literal_parts:
        if part.endswith((".", " ")):
            raise MutationPathError("candidate path components cannot end in a dot or space")
        device_name = part.split(".", 1)[0].upper()
        if device_name in _WINDOWS_RESERVED_NAMES:
            raise MutationPathError("candidate path contains a reserved Windows name")

    if len(parts) < 3 or parts[0] != "target" or parts[1] not in {"prompts", "skills"}:
        raise MutationPathError("candidate paths must be beneath target/prompts/ or target/skills/")
    if pattern and parts[1] == "skills" and len(parts) < 4:
        raise MutationPathError("a skill wildcard must name an approved skill directory")
    return parts


def validate_candidate_file_paths(paths: Iterable[str]) -> tuple[str, ...]:
    """Validate concrete candidate file paths and reject case-fold collisions."""
    validated = tuple(paths)
    folded: set[str] = set()
    for path in validated:
        _validated_parts(path, allow_pattern=False)
        collision_key = unicodedata.normalize("NFC", path).casefold()
        if collision_key in folded:
            raise MutationPathError("candidate paths collide on a case-insensitive filesystem")
        folded.add(collision_key)
    return validated


def validate_mutation_allowlist(paths: Iterable[str]) -> tuple[str, ...]:
    """Validate exact paths and narrowly scoped directory patterns in config."""
    validated = tuple(paths)
    if not validated or len(validated) != len(set(validated)):
        raise MutationPathError("mutable_paths must be non-empty and must not contain duplicates")
    folded: set[str] = set()
    for path in validated:
        _validated_parts(path, allow_pattern=True)
        collision_key = unicodedata.normalize("NFC", path).casefold()
        if collision_key in folded:
            raise MutationPathError("mutable paths collide on a case-insensitive filesystem")
        folded.add(collision_key)
    return validated


def is_mutation_path_allowed(path: str, allowlist: Iterable[str]) -> bool:
    """Match a concrete path against exact paths or trailing /** patterns."""
    _validated_parts(path, allow_pattern=False)
    for configured in allowlist:
        parts = _validated_parts(configured, allow_pattern=True)
        if parts[-1] == "**":
            prefix = configured.removesuffix("**")
            if path.startswith(prefix):
                return True
        elif path == configured:
            return True
    return False


def validate_candidate_changes(
    parent_files: dict[str, str],
    candidate_files: dict[str, str],
    allowlist: Iterable[str],
) -> tuple[str, ...]:
    """Return the actual changed paths, rejecting any protected or empty diff."""
    validate_mutation_allowlist(allowlist)
    validate_candidate_file_paths(set(parent_files) | set(candidate_files))
    unauthorized = {
        path
        for path in (*parent_files, *candidate_files)
        if not is_mutation_path_allowed(path, allowlist)
    }
    if unauthorized:
        raise MutationPathError("candidate snapshot includes a path outside the configured surface")
    diff = candidate_diff_summary(parent_files, candidate_files)
    if not diff.changed_paths:
        raise MutationPathError("candidate does not change any files")
    return diff.changed_paths


def candidate_diff_summary(
    parent_files: dict[str, str],
    candidate_files: dict[str, str],
) -> CandidateDiffSummary:
    """Measure line edits and hash the byte-exact old/new contents for changed paths."""
    paths = validate_candidate_file_paths(set(parent_files) | set(candidate_files))
    changed_paths = tuple(
        sorted(
            path
            for path in paths
            if parent_files.get(path) != candidate_files.get(path)
        )
    )
    changed_lines = 0
    fingerprint_fields = bytearray(b"evoagent.exact-candidate-diff.v1\0")
    for path in changed_paths:
        old_content = parent_files.get(path)
        new_content = candidate_files.get(path)
        _append_fingerprint_field(fingerprint_fields, path.encode("utf-8"))
        _append_fingerprint_field(
            fingerprint_fields,
            b"\x00" if old_content is None else b"\x01" + old_content.encode("utf-8"),
        )
        _append_fingerprint_field(
            fingerprint_fields,
            b"\x00" if new_content is None else b"\x01" + new_content.encode("utf-8"),
        )
        old_lines = [] if old_content is None else old_content.splitlines(keepends=True)
        new_lines = [] if new_content is None else new_content.splitlines(keepends=True)
        for tag, old_start, old_end, new_start, new_end in SequenceMatcher(
            a=old_lines,
            b=new_lines,
            autojunk=False,
        ).get_opcodes():
            if tag in {"delete", "replace"}:
                changed_lines += old_end - old_start
            if tag in {"insert", "replace"}:
                changed_lines += new_end - new_start
    return CandidateDiffSummary(
        changed_paths=changed_paths,
        changed_lines=changed_lines,
        fingerprint=f"sha256:{sha256(fingerprint_fields).hexdigest()}",
    )


def _append_fingerprint_field(target: bytearray, value: bytes) -> None:
    """Length-prefix values so exact diff fields cannot collide by concatenation."""
    target.extend(len(value).to_bytes(8, "big"))
    target.extend(value)


def default_candidate_file_path(configured_path: str) -> str:
    """Choose a harmless concrete fixture file beneath a configured directory pattern."""
    parts = _validated_parts(configured_path, allow_pattern=True)
    if parts[-1] != "**":
        return configured_path
    filename = "SKILL.md" if parts[1] == "skills" else "agent.md"
    return "/".join((*parts[:-1], filename))
