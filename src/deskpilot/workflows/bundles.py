"""Portable workflow export/import bundle format with integrity verification."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
from typing import Any
import zipfile

from deskpilot.workflows.base import WorkflowDefinition, WorkflowError

BUNDLE_SCHEMA_VERSION = "1.0"


class BundleError(WorkflowError):
    """Raised when a workflow bundle is malformed, incompatible, or fails checksum verification."""


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True, slots=True)
class BundleManifest:
    """Metadata and checksums describing the contents of a ``WorkflowBundle``."""

    schema_version: str
    bundle_name: str
    exported_at: str
    workflow_count: int
    checksums: dict[str, str] = field(default_factory=dict)
    author: str = "deskpilot"
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Serialize the manifest to a JSON-compatible dictionary."""
        return {
            "schema_version": self.schema_version,
            "bundle_name": self.bundle_name,
            "exported_at": self.exported_at,
            "workflow_count": self.workflow_count,
            "checksums": dict(self.checksums),
            "author": self.author,
            "description": self.description,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BundleManifest:
        """Deserialize and validate a manifest dictionary."""
        version = str(data.get("schema_version", ""))
        if version != BUNDLE_SCHEMA_VERSION:
            raise BundleError(
                f"Unsupported bundle schema_version '{version}' (expected '{BUNDLE_SCHEMA_VERSION}')"
            )
        return cls(
            schema_version=version,
            bundle_name=str(data.get("bundle_name", "unnamed")),
            exported_at=str(data.get("exported_at", "")),
            workflow_count=int(data.get("workflow_count", 0)),
            checksums=dict(data.get("checksums", {})),
            author=str(data.get("author", "deskpilot")),
            description=str(data.get("description", "")),
        )


@dataclass(slots=True)
class WorkflowBundle:
    """In-memory representation of a portable workflow package."""

    manifest: BundleManifest
    workflows: list[WorkflowDefinition]
    assets: dict[str, bytes] = field(default_factory=dict)


class BundleExporter:
    """Packages ``WorkflowDefinition`` objects and optional assets into ZIP bundles."""

    def export_bytes(
        self,
        bundle_name: str,
        workflows: list[WorkflowDefinition],
        *,
        assets: dict[str, bytes] | None = None,
        author: str = "deskpilot",
        description: str = "",
    ) -> bytes:
        """Serialize workflows into an in-memory ZIP archive with SHA-256 checksums."""
        checksums: dict[str, str] = {}
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
            for wf in workflows:
                entry = f"workflows/{wf.workflow_id}.json"
                payload = json.dumps(wf.to_dict(), indent=2, sort_keys=True).encode("utf-8")
                archive.writestr(entry, payload)
                checksums[entry] = _sha256_bytes(payload)

            for name, raw in (assets or {}).items():
                normalized = name.replace("\\", "/").lstrip("/")
                if ".." in normalized.split("/"):
                    raise BundleError(f"Unsafe asset path in bundle: '{name}'")
                entry = f"assets/{normalized}"
                archive.writestr(entry, raw)
                checksums[entry] = _sha256_bytes(raw)

            manifest = BundleManifest(
                schema_version=BUNDLE_SCHEMA_VERSION,
                bundle_name=bundle_name,
                exported_at=datetime.now(timezone.utc).isoformat(),
                workflow_count=len(workflows),
                checksums=checksums,
                author=author,
                description=description,
            )
            archive.writestr(
                "manifest.json",
                json.dumps(manifest.to_dict(), indent=2, sort_keys=True).encode("utf-8"),
            )
        return buffer.getvalue()

    def export_file(
        self,
        output_path: Path,
        bundle_name: str,
        workflows: list[WorkflowDefinition],
        **kwargs: Any,
    ) -> Path:
        """Write a serialized workflow bundle to ``output_path``."""
        target = Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(self.export_bytes(bundle_name, workflows, **kwargs))
        return target


class BundleImporter:
    """Validates and restores ``WorkflowBundle`` archives."""

    def import_bytes(self, data: bytes, *, verify_checksums: bool = True) -> WorkflowBundle:
        """Load and validate a bundle from raw ZIP bytes."""
        try:
            with zipfile.ZipFile(io.BytesIO(data), mode="r") as archive:
                if "manifest.json" not in archive.namelist():
                    raise BundleError("Bundle archive is missing manifest.json")
                manifest = BundleManifest.from_dict(
                    json.loads(archive.read("manifest.json").decode("utf-8"))
                )
                workflows: list[WorkflowDefinition] = []
                assets: dict[str, bytes] = {}

                for name in archive.namelist():
                    if name == "manifest.json" or name.endswith("/"):
                        continue
                    normalized = name.replace("\\", "/")
                    if normalized.startswith("/") or ".." in normalized.split("/"):
                        raise BundleError(f"Unsafe archive entry rejected: '{name}'")
                    raw = archive.read(name)
                    if verify_checksums:
                        expected = manifest.checksums.get(name)
                        if expected is None:
                            raise BundleError(f"Unlisted entry in bundle: '{name}'")
                        actual = _sha256_bytes(raw)
                        if actual != expected:
                            raise BundleError(f"Checksum mismatch for '{name}'")
                    if normalized.startswith("workflows/") and normalized.endswith(".json"):
                        wf_data = json.loads(raw.decode("utf-8"))
                        workflows.append(WorkflowDefinition.from_dict(wf_data))
                    elif normalized.startswith("assets/"):
                        assets[normalized.removeprefix("assets/")] = raw

                if len(workflows) != manifest.workflow_count:
                    raise BundleError(
                        f"Manifest expects {manifest.workflow_count} workflows, found {len(workflows)}"
                    )
                return WorkflowBundle(manifest=manifest, workflows=workflows, assets=assets)
        except zipfile.BadZipFile as exc:
            raise BundleError("Provided data is not a valid ZIP bundle") from exc
        except (UnicodeDecodeError, json.JSONDecodeError, KeyError, ValueError) as exc:
            raise BundleError(f"Failed to parse workflow bundle: {exc}") from exc

    def import_file(self, input_path: Path, *, verify_checksums: bool = True) -> WorkflowBundle:
        """Load and validate a bundle from disk."""
        return self.import_bytes(
            Path(input_path).read_bytes(),
            verify_checksums=verify_checksums,
        )
