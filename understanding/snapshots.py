"""Read and verify the published snapshot used by static discovery."""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from django.conf import settings

from project.worker import verify_published_snapshot

MAX_MANIFEST_BYTES = 16 * 1024 * 1024


class SnapshotIntegrityError(Exception):
    pass


@dataclass(frozen=True)
class Snapshot:
    workspace: Path
    manifest_sha256: str
    files: list[dict]

    def read_source(self, file):
        path = self.workspace.joinpath(*file["path"].split("/")).resolve()
        if not path.is_relative_to(self.workspace):
            raise SnapshotIntegrityError
        with path.open("rb") as stream:
            data = stream.read(file["size_bytes"] + 1)
        if len(data) != file["size_bytes"] or hashlib.sha256(data).hexdigest() != file["sha256"]:
            raise SnapshotIntegrityError
        return data


def _read_manifest(path):
    with path.open("rb") as stream:
        data = stream.read(MAX_MANIFEST_BYTES + 1)
    if len(data) > MAX_MANIFEST_BYTES:
        raise SnapshotIntegrityError
    return data


def load_snapshot(version):
    root = Path(settings.PROJECT_STORAGE_ROOT).resolve()
    published = root / "projects" / str(version.project.uuid) / "versions" / str(version.uuid) / "snapshot"
    workspace = (published / "workspace" / "extracted_project").resolve()
    manifest_path = (published / "metadata" / "manifest.json").resolve()
    if not workspace.is_relative_to(published) or not manifest_path.is_relative_to(published):
        raise SnapshotIntegrityError
    try:
        data = _read_manifest(manifest_path)
        manifest = json.loads(data)
        if (
            not isinstance(manifest, dict)
            or manifest.get("original_archive", {}).get("sha256") != version.original_sha256
            or not isinstance(manifest.get("files"), list)
            or len(manifest["files"]) != version.extracted_file_count
        ):
            raise SnapshotIntegrityError
        files = {}
        for entry in manifest["files"]:
            path, size, sha = entry["path"], entry["size_bytes"], entry["sha256"]
            if (
                not isinstance(path, str)
                or "\\" in path
                or ":" in path
                or any(part in ("", ".", "..") for part in path.split("/"))
                or path in files
                or type(size) is not int
                or not 0 <= size <= version.extracted_size
                or not isinstance(sha, str)
                or len(sha) != 64
            ):
                raise SnapshotIntegrityError
            files[path] = {"path": path, "size_bytes": size, "sha256": sha}
        if sum(file["size_bytes"] for file in files.values()) != version.extracted_size:
            raise SnapshotIntegrityError
        if not verify_published_snapshot(version) or _read_manifest(manifest_path) != data:
            raise SnapshotIntegrityError
    except (AttributeError, KeyError, OSError, TypeError, ValueError, RecursionError) as exc:
        raise SnapshotIntegrityError from exc
    return Snapshot(workspace, hashlib.sha256(data).hexdigest(), [files[path] for path in sorted(files)])
