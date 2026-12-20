"""Content-addressed storage for generated coding-task source files."""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

from evoagent.core.contracts import (
    BaselineProtocol,
    EvaluationIdentityManifest,
    ExperimentDefinition,
)
from evoagent.evaluation.coding_tasks import (
    CODING_SCORER_VERSION,
    coding_public_context_digest,
    coding_task,
)
from evoagent.evaluation.scorer_identity import build_scorer_identity
from evoagent.runtime.sandbox import SandboxLimits

_DIGEST_RE = re.compile(r"^sha256:([0-9a-f]{64})$")
DEFAULT_MAX_ARTIFACT_BYTES = 100_000


class ModelOutputArtifactError(ValueError):
    """A generated-code artifact could not be validated or persisted."""


class ModelOutputArtifactIntegrityError(ModelOutputArtifactError):
    """Stored artifact bytes do not match their immutable identity."""


class ModelOutputArtifactPersistenceError(ModelOutputArtifactError):
    """An artifact could not be written atomically and durably."""


@dataclass(frozen=True)
class ModelOutputArtifactRef:
    """Safe reference to one immutable source object."""

    artifact_id: str
    digest: str
    byte_length: int
    storage_path: str


class ModelOutputArtifactStore:
    """Persist source bytes beside one SQLite database using SHA-256 identities."""

    def __init__(
        self,
        root: str | Path,
        *,
        max_artifact_bytes: int = DEFAULT_MAX_ARTIFACT_BYTES,
    ) -> None:
        if max_artifact_bytes < 1 or max_artifact_bytes > DEFAULT_MAX_ARTIFACT_BYTES:
            raise ValueError("model output artifact limit must be between 1 and 100000 bytes")
        # Keep the lexical path so _assert_safe_path can still detect a symlink at
        # the configured root instead of resolving it away during construction.
        self.root = Path(os.path.abspath(Path(root).expanduser()))
        self.max_artifact_bytes = max_artifact_bytes

    @classmethod
    def for_database(cls, database_path: str | Path | None) -> ModelOutputArtifactStore:
        if database_path is None:
            raise ValueError("REAL model output artifacts require a file-backed SQLite database")
        database = Path(database_path).expanduser().resolve(strict=False)
        return cls(Path(f"{database}.artifacts"))

    @staticmethod
    def storage_path_for_digest(digest: str) -> str:
        match = _DIGEST_RE.fullmatch(digest)
        if match is None:
            raise ValueError("model output artifact digest is invalid")
        hexadecimal = match.group(1)
        return f"sha256/{hexadecimal[:2]}/{hexadecimal}.py"

    def put_source(self, source: str) -> ModelOutputArtifactRef:
        if not isinstance(source, str):
            raise ModelOutputArtifactError("model output source must be text")
        try:
            content = source.encode("utf-8", errors="strict")
        except UnicodeEncodeError as exc:
            raise ModelOutputArtifactError("model output source is not valid UTF-8 text") from exc
        if not content or not source.strip():
            raise ModelOutputArtifactError("model output source is empty")
        if len(content) > self.max_artifact_bytes:
            raise ModelOutputArtifactError("model output source exceeds its byte limit")
        return self.put_bytes(content)

    def put_bytes(self, content: bytes) -> ModelOutputArtifactRef:
        if not content:
            raise ModelOutputArtifactError("model output source is empty")
        if len(content) > self.max_artifact_bytes:
            raise ModelOutputArtifactError("model output source exceeds its byte limit")
        try:
            content.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise ModelOutputArtifactError("model output source is not valid UTF-8") from exc

        digest = f"sha256:{hashlib.sha256(content).hexdigest()}"
        storage_path = self.storage_path_for_digest(digest)
        destination = self._path_for_digest(digest, create_parent=True)
        temporary_path: Path | None = None
        try:
            descriptor, temporary_name = tempfile.mkstemp(
                prefix=".pending-",
                suffix=".tmp",
                dir=destination.parent,
            )
            temporary_path = Path(temporary_name)
            with os.fdopen(descriptor, "wb") as output:
                output.write(content)
                output.flush()
                os.fsync(output.fileno())
            try:
                self._publish_no_replace(temporary_path, destination)
            except FileExistsError:
                existing = self._read_path(destination)
                if existing != content:
                    raise ModelOutputArtifactIntegrityError(
                        "existing model output artifact conflicts with its SHA-256 identity"
                    ) from None
            self._fsync_directory(destination.parent)
        except ModelOutputArtifactError:
            raise
        except OSError as exc:
            raise ModelOutputArtifactPersistenceError(
                "model output artifact could not be atomically persisted"
            ) from exc
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)

        reference = ModelOutputArtifactRef(
            artifact_id=f"artifact-{digest.removeprefix('sha256:')}",
            digest=digest,
            byte_length=len(content),
            storage_path=storage_path,
        )
        if self.read_bytes(reference) != content:
            raise ModelOutputArtifactIntegrityError(
                "model output artifact changed after atomic publication"
            )
        return reference

    @staticmethod
    def _publish_no_replace(source: Path, destination: Path) -> None:
        if os.name == "nt":
            # MoveFile-style rename is atomic on one volume and Windows refuses to
            # replace an existing destination. This also works where hard links are
            # disabled by the host or sandbox policy.
            os.rename(source, destination)
            return
        # POSIX hard-link creation is atomic and fails if the destination exists.
        os.link(source, destination)

    def read_bytes(self, reference: ModelOutputArtifactRef) -> bytes:
        match = _DIGEST_RE.fullmatch(reference.digest)
        if match is None:
            raise ModelOutputArtifactIntegrityError("model output artifact digest is invalid")
        hexadecimal = match.group(1)
        expected_id = f"artifact-{hexadecimal}"
        expected_path = self.storage_path_for_digest(reference.digest)
        if reference.artifact_id != expected_id or reference.storage_path != expected_path:
            raise ModelOutputArtifactIntegrityError("model output artifact reference is invalid")
        if reference.byte_length < 1 or reference.byte_length > self.max_artifact_bytes:
            raise ModelOutputArtifactIntegrityError("model output artifact size is invalid")

        path = self._path_for_digest(reference.digest, create_parent=False)
        content = self._read_path(path)
        if len(content) != reference.byte_length:
            raise ModelOutputArtifactIntegrityError("model output artifact size does not match")
        actual_digest = f"sha256:{hashlib.sha256(content).hexdigest()}"
        if actual_digest != reference.digest:
            raise ModelOutputArtifactIntegrityError("model output artifact digest does not match")
        return content

    def _path_for_digest(self, digest: str, *, create_parent: bool) -> Path:
        relative = Path(self.storage_path_for_digest(digest))
        parent = self.root / relative.parent
        if create_parent:
            self._create_safe_directories(parent)
        self._assert_safe_path(parent)
        return self.root / relative

    def _create_safe_directories(self, directory: Path) -> None:
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            self._assert_safe_path(self.root)
            sha_directory = self.root / "sha256"
            sha_directory.mkdir(exist_ok=True)
            self._assert_safe_path(sha_directory)
            directory.mkdir(exist_ok=True)
            self._assert_safe_path(directory)
        except OSError as exc:
            raise ModelOutputArtifactPersistenceError(
                "model output artifact directory is unavailable"
            ) from exc

    def _assert_safe_path(self, path: Path) -> None:
        absolute_path = Path(os.path.abspath(path))
        absolute_root = Path(os.path.abspath(self.root))
        try:
            absolute_path.relative_to(absolute_root)
        except ValueError as exc:
            raise ModelOutputArtifactIntegrityError(
                "model output artifact path escapes its storage root"
            ) from exc
        current = absolute_path
        while True:
            if current.is_symlink():
                raise ModelOutputArtifactIntegrityError(
                    "model output artifact path contains a symbolic link"
                )
            if current == absolute_root:
                break
            current = current.parent
        try:
            absolute_path.resolve(strict=False).relative_to(absolute_root.resolve(strict=False))
        except ValueError as exc:
            raise ModelOutputArtifactIntegrityError(
                "model output artifact path escapes its storage root"
            ) from exc

    def _read_path(self, path: Path) -> bytes:
        self._assert_safe_path(path.parent)
        if path.is_symlink() or not path.is_file():
            raise ModelOutputArtifactIntegrityError("model output artifact file is missing")
        try:
            with path.open("rb") as source:
                content = source.read(self.max_artifact_bytes + 1)
        except OSError as exc:
            raise ModelOutputArtifactIntegrityError("model output artifact cannot be read") from exc
        if len(content) > self.max_artifact_bytes:
            raise ModelOutputArtifactIntegrityError("model output artifact exceeds its byte limit")
        return content

    @staticmethod
    def _fsync_directory(directory: Path) -> None:
        if os.name == "nt":
            return
        descriptor = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def model_output_provenance(
    config: ExperimentDefinition,
    *,
    evaluation_identity: EvaluationIdentityManifest | None = None,
    task_id: str,
    task_digest: str,
    candidate_tree_digest: str,
    candidate_generation: int,
    candidate_commit_id: str,
    artifact_origin_attempt_id: str | None = None,
    artifact_origin_task_id: str | None = None,
) -> dict[str, object]:
    """Capture safe replay parameters while excluding host secrets and environment."""
    evaluation = config.evaluation
    model = evaluation.model
    task = coding_task(task_id)
    provenance: dict[str, object] = {
        "provenance_version": 1,
        "scorer_version": CODING_SCORER_VERSION,
        "mode": evaluation.mode.value,
        "dataset_id": config.dataset.dataset_id,
        "dataset_revision": config.dataset.revision,
        "task_id": task_id,
        "task_version": task.logical_task_id,
        "task_digest": task_digest,
        "model": {
            "provider_id": model.provider_id,
            "profile_id": model.profile_id,
            "model_id": model.model_id,
            "request_timeout_seconds": model.request_timeout_seconds,
            "settings": model.settings.model_dump(mode="json"),
        },
        "evaluator": evaluation.evaluator.model_dump(mode="json"),
        "runtime": evaluation.runtime.model_dump(mode="json"),
        "sandbox_limits": SandboxLimits(
            runtime_seconds=min(5, evaluation.task_limits.max_wall_seconds)
        ).model_dump(mode="json"),
        "task_limits": evaluation.task_limits.model_dump(mode="json"),
        "budgets": config.budgets.model_dump(mode="json"),
        "run_seed": config.run_seed,
        "evaluation_seed": evaluation.evaluation_seed,
        "candidate_tree_digest": candidate_tree_digest,
        "candidate_generation": candidate_generation,
        "candidate_commit_id": candidate_commit_id,
    }
    if evaluation_identity is not None:
        context = next(
            (
                item
                for item in evaluation_identity.public_task_contexts
                if item.logical_task_id == task.logical_task_id
            ),
            None,
        )
        if context is None:
            raise ModelOutputArtifactIntegrityError(
                "frozen public context is missing for the output task"
            )
        provenance.update(
            {
                "provenance_version": (
                    5
                    if evaluation_identity.manifest_version
                    == "evoagent-evaluation-identity-v4"
                    else 4
                ),
                "baseline_protocol": evaluation.baseline_protocol.value,
                "artifact_origin_attempt_id": artifact_origin_attempt_id,
                "artifact_origin_task_id": artifact_origin_task_id,
                "public_context_version": context.context_version,
                "public_context_digest": evaluation_identity.public_context_digest,
                "evaluation_identity_digest": evaluation_identity.digest,
            }
        )
        if evaluation_identity.source_bundle_digest is not None:
            provenance["source_bundle_digest"] = evaluation_identity.source_bundle_digest
    elif evaluation.baseline_protocol is BaselineProtocol.MODEL_GENERATED_SHARED_CONTEXT:
        public_context = coding_public_context_digest(task, evaluation.baseline_protocol)
        scorer_identity = build_scorer_identity(config)
        provenance.update(
            {
                "provenance_version": 3,
                "baseline_protocol": evaluation.baseline_protocol.value,
                "artifact_origin_attempt_id": artifact_origin_attempt_id,
                "artifact_origin_task_id": artifact_origin_task_id,
                "public_context_version": "coding-public-context-v2",
                "public_context_digest": public_context,
                "scorer_identity_digest": scorer_identity.digest,
            }
        )
    elif (
        evaluation.baseline_protocol.is_model_generated
        or artifact_origin_attempt_id is not None
        or artifact_origin_task_id is not None
    ):
        provenance.update(
            {
                "provenance_version": 2,
                "baseline_protocol": evaluation.baseline_protocol.value,
                "artifact_origin_attempt_id": artifact_origin_attempt_id,
                "artifact_origin_task_id": artifact_origin_task_id,
            }
        )
    return provenance
