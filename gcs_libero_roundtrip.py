"""Upload a filtered LIBERO export to GCS and verify a fresh download."""

import argparse
import hashlib
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from google.api_core.exceptions import PreconditionFailed
from google.cloud import storage

import export_libero_task
import verify_libero_task_export


def sha256(path: Path) -> str:
    """Hash a file without loading it all into memory."""
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def collect_files(manifest_path: Path) -> tuple[str, dict[Path, tuple[Path, str]]]:
    """Collect the manifest and each unique file it references."""
    root = export_libero_task.PROJECT_ROOT
    body = manifest_path.read_bytes()
    version = hashlib.sha256(body).hexdigest()

    if manifest_path.name != f"libero-task-export-{version}.json":
        raise ValueError("The manifest contents do not match its versioned filename.")

    manifest = json.loads(body)
    if not manifest["episodes"]:
        raise ValueError("The manifest contains no episodes.")

    files = {}
    for episode in manifest["episodes"]:
        sources = episode["sources"]
        for stream in ("camera", "telemetry"):
            relative_path = Path(sources[f"{stream}_path"])
            source_path = (root / relative_path).resolve()
            if (
                relative_path.is_absolute()
                or ".." in relative_path.parts
                or not source_path.is_relative_to(root)
            ):
                raise ValueError(f"Invalid source path: {relative_path}")

            entry = (source_path, sources[f"{stream}_sha256"])
            if files.setdefault(relative_path, entry) != entry:
                raise ValueError(f"Conflicting checksums for {relative_path}")

    # Upload the manifest after its source files.
    manifest_key = Path("demo-output") / manifest_path.name
    if manifest_key in files:
        raise ValueError("A source file conflicts with the manifest path.")
    files[manifest_key] = (manifest_path, version)
    return version, files


def main() -> None:
    """Upload, restore, and verify the filtered export."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True)
    parser.add_argument("--bucket", required=True)
    parser.add_argument("manifest", type=Path)
    args = parser.parse_args()

    version, files = collect_files(args.manifest)
    for relative_path, (source_path, expected_hash) in files.items():
        if sha256(source_path) != expected_hash:
            raise ValueError(f"Local checksum mismatch: {relative_path}")

    client = storage.Client(project=args.project)
    bucket = client.bucket(args.bucket)
    prefix = f"libero-task-exports/{version}"
    generations: dict[Path, int] = {}

    print(f"Checking {len(files)} files into GCS.", flush=True)
    for relative_path, (source_path, _) in files.items():
        name = f"{prefix}/{relative_path.as_posix()}"
        blob = bucket.blob(name)
        try:
            # Reuse an existing object on retry and verify its bytes after download.
            blob.upload_from_filename(str(source_path), if_generation_match=0)
        except PreconditionFailed:
            blob.reload()

        if blob.generation is None:
            raise ValueError(f"No GCS generation returned for {name}")
        generations[relative_path] = int(blob.generation)

    with TemporaryDirectory(prefix="libero-gcs-readback-") as directory:
        restore_root = Path(directory).resolve()
        print(f"Downloading {len(files)} pinned object generations.", flush=True)

        for relative_path, (_, expected_hash) in files.items():
            destination = restore_root / relative_path
            destination.parent.mkdir(parents=True, exist_ok=True)
            name = f"{prefix}/{relative_path.as_posix()}"
            blob = bucket.blob(name, generation=generations[relative_path])
            blob.download_to_filename(str(destination))

            if sha256(destination) != expected_hash:
                raise ValueError(f"GCS readback checksum mismatch: {relative_path}")

        restored_manifest = restore_root / "demo-output" / args.manifest.name
        # Resolve the manifest's relative paths against the downloaded copy.
        with (
            patch.object(export_libero_task, "PROJECT_ROOT", restore_root),
            patch.object(sys, "argv", ["verify_libero_task_export.py", str(restored_manifest)]),
        ):
            verify_libero_task_export.main()

    print(f"GCS round trip passed for {len(files)} objects.")
    print(f"Export: gs://{args.bucket}/{prefix}/")


if __name__ == "__main__":
    main()
