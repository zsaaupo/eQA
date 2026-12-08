# Ingestion security

Original ZIP files and snapshots are kept under private project storage. Upload handling performs size, ZIP readability, declared-size, quota, and disk-capacity checks. Full member validation runs in the background before extraction.

The reusable intake pipeline rejects traversal and absolute paths, Windows drive/UNC paths, encrypted entries, unsupported compression, symlinks and special files, duplicate/case/Unicode collisions, Windows reserved names, invalid components, excessive path/file/directory counts, file-size violations, and excessive compression ratios. Files are extracted as streams into a unique attempt staging directory. File and archive SHA-256 hashes are recorded in the manifest.

The complete snapshot is published by same-volume atomic rename. Existing snapshots are not overwritten. Publication and recovery retain lease-generation fencing. Do not extract uploaded entries into a public/static directory or serve the private storage root directly.

On POSIX, storage directories/files receive restrictive modes. On Windows, restrict the storage root with NTFS ACLs.
