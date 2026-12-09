"""Check that published discovery evidence refers to the assessed snapshot."""


def validate_source_evidence(inventory):
    files = {file["path"]: file for file in inventory["files"]}
    remaining = [inventory]
    while remaining:
        value = remaining.pop()
        if isinstance(value, list):
            remaining.extend(value)
        elif isinstance(value, dict):
            if "file_sha256" in value:
                file = files.get(value["path"])
                if (
                    not file
                    or file["sha256"] != value["file_sha256"]
                    or not 1 <= value["line_start"] <= value["line_end"] <= file.get("line_count", 0)
                ):
                    raise ValueError("Discovery evidence does not match the assessed source file.")
            else:
                remaining.extend(value.values())
