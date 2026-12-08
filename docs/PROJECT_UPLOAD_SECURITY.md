# Project upload security

ZIP members are inspected before writing. The service rejects encrypted entries, unsupported compression, symlinks/special types, traversal or absolute paths, Windows drives/UNCs, duplicate/case/Unicode-normalized collisions, Windows reserved device names, invalid characters, trailing dots/spaces, alternate data streams, and file/directory prefix conflicts.

Defaults in `eQA/settings.py`: 100 MiB upload, 500 MiB extracted total, 50 MiB per file, 10,000 entries, 5,000 directories, 100:1 compression ratio, 1,024-character paths. Extraction streams 1 MiB chunks and independently enforces actual byte limits. Only ZIP_STORED and ZIP_DEFLATED are accepted. Source files are never executed or installed.

On POSIX, extracted files/directories are chmod 0600/0700. These modes do not provide equivalent Windows security. On Windows, place `PROJECT_STORAGE_ROOT` on an NTFS volume with an ACL restricted to the application/worker identity and administrators; verify inherited ACLs with Windows file security tools. Do not map this directory through static/media serving or a reverse proxy.

The API applies upload throttling, per-user stored-byte limits, pending/active-job limits, and a free-disk reserve check. Reverse-proxy body limits must also be configured to match `MAX_PROJECT_UPLOAD_SIZE`; Django validation alone cannot constrain request bodies rejected or buffered upstream.
