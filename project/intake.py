"""ZIP validation, streaming extraction, manifest generation and snapshot publication."""
import hashlib
import json
import os
import shutil
import stat
import time
import unicodedata
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath

from django.conf import settings
from django.utils import timezone

from .models import ProjectVersion


class LeaseLost(RuntimeError):
    """Raised when the processing worker no longer owns the job lease."""


def _limit(name, default):
    return getattr(settings, name, default)


def _safe_member_name(info):
    raw = info.filename
    if not raw or "\x00" in raw:
        raise ValueError("UNSAFE_ARCHIVE_PATH: Archive contains an empty or invalid path.")
    name = raw.replace("\\", "/")
    win = PureWindowsPath(raw)
    if name.startswith("/") or win.is_absolute() or win.drive or PurePosixPath(name).is_absolute():
        raise ValueError("UNSAFE_ARCHIVE_PATH: Archive contains an absolute or drive path.")
    parts = name.rstrip("/").split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError("UNSAFE_ARCHIVE_PATH: Archive path contains unsafe components.")
    if len(name) > _limit("MAX_PROJECT_PATH_LENGTH", 1024):
        raise ValueError("UNSAFE_ARCHIVE_PATH: Archive path exceeds the configured limit.")
    reserved = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
    for part in parts:
        if len(part) > 255:
            raise ValueError("WINDOWS_UNSAFE_NAME: Archive path component exceeds the portable filename limit.")
        if part.endswith((".", " ")) or any(ord(char) < 32 or char in '<>:"|?*' for char in part):
            raise ValueError("WINDOWS_UNSAFE_NAME: Archive path contains a Windows-invalid component.")
        stem = part.split(".", 1)[0].upper()
        if stem in reserved:
            raise ValueError("WINDOWS_UNSAFE_NAME: Archive path uses a reserved Windows device name.")
    normalized = "/".join(parts)
    if not normalized or normalized == ".":
        raise ValueError("UNSAFE_ARCHIVE_PATH: Archive entry has no usable path.")
    return normalized


def _inspect(zf):
    entries = []
    seen = {}
    files = directories = declared_total = 0
    for info in zf.infolist():
        if info.flag_bits & 0x1:
            raise ValueError("ENCRYPTED_ARCHIVE_UNSUPPORTED: Encrypted ZIP entries are not supported.")
        if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise ValueError("UNSUPPORTED_COMPRESSION: ZIP uses an unsupported compression method.")
        path = _safe_member_name(info)
        key = unicodedata.normalize("NFC", path).casefold()
        is_dir = info.is_dir() or info.filename.endswith(("/", "\\"))
        if key in seen:
            raise ValueError("DUPLICATE_ARCHIVE_PATH: ZIP contains duplicate or normalized path collisions.")
        seen[key] = is_dir
        mode = (info.external_attr >> 16) & 0xFFFF
        kind = stat.S_IFMT(mode)
        if kind == stat.S_IFLNK or kind not in (0, stat.S_IFREG, stat.S_IFDIR):
            raise ValueError("UNSUPPORTED_FILE_TYPE: ZIP contains a link or special file.")
        if (is_dir and kind == stat.S_IFREG) or (not is_dir and kind == stat.S_IFDIR):
            raise ValueError("UNSUPPORTED_FILE_TYPE: ZIP entry type does not match its path.")
        if info.file_size < 0 or info.file_size > _limit("MAX_PROJECT_FILE_SIZE", 50 * 1024 * 1024):
            raise ValueError("INDIVIDUAL_FILE_LIMIT_EXCEEDED: A file exceeds the configured limit.")
        if not is_dir:
            files += 1
            declared_total += info.file_size
            if info.file_size / max(info.compress_size, 1) > _limit("MAX_ZIP_COMPRESSION_RATIO", 100):
                raise ValueError("COMPRESSION_RATIO_EXCEEDED: ZIP compression ratio exceeds the configured limit.")
        else:
            directories += 1
        if files + directories > _limit("MAX_PROJECT_FILE_COUNT", 10000):
            raise ValueError("FILE_COUNT_LIMIT_EXCEEDED: ZIP contains too many entries.")
        if directories > _limit("MAX_PROJECT_DIRECTORY_COUNT", 5000):
            raise ValueError("DIRECTORY_COUNT_LIMIT_EXCEEDED: ZIP contains too many directories.")
        entries.append((info, path, is_dir))
    if not entries:
        raise ValueError("EMPTY_ARCHIVE: Empty ZIP archives are not accepted.")

    # Reject file/directory prefix conflicts independent of central-directory order.
    types = {unicodedata.normalize("NFC", path).casefold(): is_dir for _, path, is_dir in entries}
    for key, is_dir in types.items():
        parts = key.split("/")
        for index in range(1, len(parts)):
            if types.get("/".join(parts[:index])) is False:
                raise ValueError("PATH_COLLISION: A file is also used as a parent directory.")
        if not is_dir and any(other.startswith(key + "/") for other in types):
            raise ValueError("PATH_COLLISION: A file conflicts with a nested archive path.")
    if declared_total > _limit("MAX_PROJECT_EXTRACTED_SIZE", 500 * 1024 * 1024):
        raise ValueError("EXTRACTED_SIZE_LIMIT_EXCEEDED: Declared extracted size exceeds the configured limit.")
    return entries, files, directories, declared_total


def _secure_permissions(path, directory=False):
    # POSIX modes are meaningful on POSIX. Windows privacy must be provided by
    # restrictive NTFS ACLs on PROJECT_STORAGE_ROOT, documented for operators.
    if os.name != "nt":
        path.chmod(0o700 if directory else 0o600)


def extract_project_version(version, job, heartbeat=None, begin_finalizing=None, still_owner=None):
    storage_root = Path(getattr(settings, "PROJECT_STORAGE_ROOT", settings.BASE_DIR / "private_storage")).resolve()
    archive_path = (storage_root / version.original_storage_key).resolve()
    if storage_root not in archive_path.parents or not archive_path.is_file():
        raise ValueError("STORAGE_ERROR: Original archive is missing from private storage.")
    original_digest = hashlib.sha256()
    with archive_path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            original_digest.update(chunk)
    if original_digest.hexdigest() != version.original_sha256:
        raise ValueError("CORRUPTED_ARCHIVE: Stored original archive failed its SHA-256 integrity check.")
    attempt_path = storage_root / ".staging" / str(job.uuid) / f"attempt_{job.attempt_count}_{job.lease_generation}"
    staged_snapshot = attempt_path / "snapshot"
    final_root = storage_root / "projects" / str(version.project.uuid) / "versions" / str(version.uuid)
    final_snapshot = final_root / "snapshot"
    (storage_root / ".staging" / str(job.uuid)).mkdir(parents=True, exist_ok=True)
    _secure_permissions(storage_root, directory=True)
    _secure_permissions(storage_root / ".staging", directory=True)
    _secure_permissions(storage_root / ".staging" / str(job.uuid), directory=True)
    attempt_path.mkdir(parents=True, exist_ok=False)
    _secure_permissions(attempt_path, directory=True)
    started = time.monotonic()
    file_manifest = []
    file_count = total_size = 0
    try:
        with zipfile.ZipFile(archive_path, "r") as zf:
            entries, expected_files, declared_dirs, expected_bytes = _inspect(zf)
            user_versions = ProjectVersion.objects.filter(project__owner_id=version.project.owner_id)
            user_used = sum(user_versions.values_list("original_size", flat=True)) + sum(user_versions.values_list("extracted_size", flat=True))
            user_used += sum(user_versions.values_list("reserved_extracted_size", flat=True))
            additional_reservation = max(0, expected_bytes - max(version.reserved_extracted_size, version.extracted_size))
            if user_used + additional_reservation > _limit("PROJECT_MAX_STORAGE_PER_USER", 2 * 1024 * 1024 * 1024):
                raise ValueError("STORAGE_QUOTA_EXCEEDED: Extracted snapshot would exceed the owner's project storage quota.")
            if additional_reservation:
                version.reserved_extracted_size = additional_reservation
                version.save(update_fields=("reserved_extracted_size",))
            free_space = shutil.disk_usage(storage_root).free
            reserve = _limit("PROJECT_MIN_FREE_DISK_SPACE", 1024 * 1024 * 1024)
            if free_space < expected_bytes + reserve:
                raise OSError("STORAGE_CAPACITY: Not enough free disk space for safe extraction.")
            if heartbeat:
                heartbeat(files=0, total=expected_files, byte_count=0, expected=expected_bytes, stage="EXTRACTION")
            workspace = staged_snapshot / "workspace" / "extracted_project"
            workspace.mkdir(parents=True)
            _secure_permissions(workspace.parent, directory=True)
            _secure_permissions(workspace, directory=True)
            directories = set()
            last_heartbeat = time.monotonic()
            for info, relative, is_dir in entries:
                if still_owner and not still_owner():
                    raise LeaseLost("Worker lease expired before extraction completed.")
                target = (workspace / Path(*relative.split("/"))).resolve()
                if workspace.resolve() not in target.parents:
                    raise ValueError("UNSAFE_ARCHIVE_PATH: Normalized ZIP path escapes the workspace.")
                parent = target if is_dir else target.parent
                while parent != workspace.resolve() and workspace.resolve() in parent.parents:
                    directories.add(unicodedata.normalize("NFC", parent.relative_to(workspace).as_posix()).casefold())
                    parent = parent.parent
                if len(directories) > _limit("MAX_PROJECT_DIRECTORY_COUNT", 5000):
                    raise ValueError("DIRECTORY_COUNT_LIMIT_EXCEEDED: Extracted workspace contains too many directories.")
                if is_dir:
                    target.mkdir(parents=True, exist_ok=True)
                    _secure_permissions(target, directory=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                directory_cursor = target.parent
                while directory_cursor != workspace:
                    _secure_permissions(directory_cursor, directory=True)
                    directory_cursor = directory_cursor.parent
                digest, written = hashlib.sha256(), 0
                with zf.open(info, "r") as source, target.open("xb") as destination:
                    while True:
                        chunk = source.read(1024 * 1024)
                        if not chunk:
                            break
                        written += len(chunk)
                        total_size += len(chunk)
                        if written > _limit("MAX_PROJECT_FILE_SIZE", 50 * 1024 * 1024):
                            raise ValueError("INDIVIDUAL_FILE_LIMIT_EXCEEDED: Actual file size exceeds the configured limit.")
                        if total_size > _limit("MAX_PROJECT_EXTRACTED_SIZE", 500 * 1024 * 1024):
                            raise ValueError("EXTRACTED_SIZE_LIMIT_EXCEEDED: Actual extracted size exceeds the configured limit.")
                        digest.update(chunk)
                        destination.write(chunk)
                        if heartbeat and time.monotonic() - last_heartbeat >= _limit("PROJECT_JOB_HEARTBEAT_INTERVAL", 15):
                            heartbeat(files=file_count, total=expected_files, byte_count=total_size, expected=expected_bytes)
                            last_heartbeat = time.monotonic()
                _secure_permissions(target)
                file_manifest.append({"path": relative, "size_bytes": written, "extension": Path(relative).suffix, "sha256": digest.hexdigest()})
                file_count += 1
                if heartbeat:
                    heartbeat(files=file_count, total=expected_files, byte_count=total_size, expected=expected_bytes)

        if heartbeat:
            heartbeat(files=file_count, total=expected_files, byte_count=total_size,
                      expected=expected_bytes, stage="MANIFEST_GENERATION")
        completed = timezone.now()
        manifest = {
            "schema_version": "1.1",
            "manifest_created_at": completed.isoformat(),
            "extraction_completed_at": completed.isoformat(),
            "extraction_policy_version": _limit("PROJECT_EXTRACTION_POLICY_VERSION", "1.0"),
            "project_id": str(version.project.uuid), "snapshot_id": str(version.uuid),
            "source_type": version.source_type,
            "original_archive": {"filename": version.original_filename, "size_bytes": version.original_size, "sha256": version.original_sha256},
            "workspace": {"root": "extracted_project", "extraction_completed": True, "file_count": file_count,
                          "directory_count": len(directories), "archive_entry_count": len(entries), "total_size_bytes": total_size},
            "files": file_manifest,
        }
        metadata = staged_snapshot / "metadata"
        metadata.mkdir(parents=True)
        _secure_permissions(staged_snapshot, directory=True)
        _secure_permissions(metadata, directory=True)
        (metadata / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        if still_owner and not still_owner():
            raise LeaseLost("Worker lease expired before snapshot publication.")
        if begin_finalizing:
            begin_finalizing()
        if still_owner and not still_owner():
            raise LeaseLost("Worker lease expired before snapshot publication.")
        final_root.mkdir(parents=True, exist_ok=True)
        if final_snapshot.exists():
            raise ValueError("SNAPSHOT_CONFLICT: A snapshot already exists for this version.")
        # Staging and final paths share PROJECT_STORAGE_ROOT, so this is a same-volume rename.
        os.replace(staged_snapshot, final_snapshot)
        manifest_path = final_snapshot / "metadata" / "manifest.json"
        if not manifest_path.is_file() or not (final_snapshot / "workspace" / "extracted_project").is_dir():
            raise OSError("SNAPSHOT_VERIFY_FAILED: Published snapshot is incomplete.")
        if still_owner and not still_owner():
            raise LeaseLost("Worker lease expired after publication; recovery will reconcile the snapshot.")
        version.workspace_storage_key = f"projects/{version.project.uuid}/versions/{version.uuid}/snapshot/workspace/extracted_project"
        version.manifest_storage_key = f"projects/{version.project.uuid}/versions/{version.uuid}/snapshot/metadata/manifest.json"
        version.extracted_file_count = file_count
        version.extracted_directory_count = len(directories)
        version.extracted_size = total_size
        version.reserved_extracted_size = 0
        version.extraction_status = ProjectVersion.Status.READY
        version.save(update_fields=("workspace_storage_key", "manifest_storage_key", "extracted_file_count", "extracted_directory_count", "extracted_size", "reserved_extracted_size", "extraction_status"))
        return {"files": file_count, "directories": len(directories), "size": total_size, "duration": time.monotonic() - started}
    finally:
        shutil.rmtree(attempt_path, ignore_errors=True)
