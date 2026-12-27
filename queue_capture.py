"""Package one recording and add it to the local upload queue."""

import argparse
import hashlib
import json
import re
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZIP_STORED, ZipFile, ZipInfo

from build_export_manifest import OUTPUT_DIR, PROJECT_ROOT, sha256_file
from verify_export import verify_file


SITE_DIR = OUTPUT_DIR / "capture-site"
BUNDLE_DIR = SITE_DIR / "bundles"
QUEUE_PATH = SITE_DIR / "upload_queue.sqlite3"


def build_bundle(manifest_path: Path, recording_id: str | None = None) -> Path:
    """Package the manifest and its verified source files into a ZIP."""
    if recording_id is not None and not re.fullmatch(
        r"[A-Za-z0-9_-]{1,128}", recording_id
    ):
        raise ValueError(
            "Recording IDs must contain 1 to 128 letters, digits, hyphens, "
            "or underscores."
        )

    body = manifest_path.read_bytes()
    manifest_checksum = hashlib.sha256(body).hexdigest()
    if manifest_path.name != f"export-{manifest_checksum}.json":
        raise ValueError("The manifest contents do not match its versioned filename.")

    manifest = json.loads(body)
    if manifest["schema_version"] != 1:
        raise ValueError("The manifest schema version is unsupported.")

    source_files = [
        verify_file(manifest["streams"][name])
        for name in ("telemetry", "camera")
    ]
    BUNDLE_DIR.mkdir(parents=True, exist_ok=True)

    with NamedTemporaryFile(dir=BUNDLE_DIR, delete=False) as temporary_file:
        temporary_path = Path(temporary_file.name)
        try:
            with ZipFile(temporary_file, "w", compression=ZIP_STORED) as archive:
                # Fixed ZIP metadata keeps the bundle identical on repeat runs.
                archive.writestr(ZipInfo("manifest.json"), body)
                if recording_id is not None:
                    capture = {"schema_version": 1, "recording_id": recording_id}
                    archive.writestr(
                        ZipInfo("capture.json"),
                        json.dumps(capture, sort_keys=True),
                    )

                for source_path in source_files:
                    member = ZipInfo(source_path.relative_to(PROJECT_ROOT).as_posix())
                    with source_path.open("rb") as source:
                        with archive.open(member, "w") as destination:
                            shutil.copyfileobj(source, destination)

            temporary_file.close()
            bundle_path = BUNDLE_DIR / f"{sha256_file(temporary_path)}.zip"
            temporary_path.replace(bundle_path)
        finally:
            temporary_path.unlink(missing_ok=True)

    return bundle_path


def queue_bundle(bundle_path: Path) -> tuple[int, str]:
    """Add a pending job and return the queue size and job status."""
    with closing(sqlite3.connect(QUEUE_PATH)) as connection:
        with connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS uploads (
                    bundle_sha256 TEXT PRIMARY KEY,
                    bundle_path TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('pending', 'uploaded'))
                )
            """)
            connection.execute(
                """
                INSERT INTO uploads (bundle_sha256, bundle_path, size_bytes, status)
                VALUES (?, ?, ?, 'pending')
                ON CONFLICT (bundle_sha256) DO NOTHING
                """,
                (
                    bundle_path.stem,
                    bundle_path.relative_to(SITE_DIR).as_posix(),
                    bundle_path.stat().st_size,
                ),
            )

            count, = connection.execute("SELECT COUNT(*) FROM uploads").fetchone()
            status, = connection.execute(
                "SELECT status FROM uploads WHERE bundle_sha256 = ?",
                (bundle_path.stem,),
            ).fetchone()

    return count, status


def main() -> None:
    """Create a capture bundle and queue it for transfer."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument(
        "--recording-id",
        help="Stable ID to reuse when submitting a correction.",
    )
    args = parser.parse_args()

    bundle_path = build_bundle(args.manifest, args.recording_id)
    count, status = queue_bundle(bundle_path)

    print(f"Bundle: {bundle_path.name}")
    print(f"Size: {bundle_path.stat().st_size:,} bytes")
    print(f"Queue entries: {count} | This bundle: {status}")


if __name__ == "__main__":
    main()
