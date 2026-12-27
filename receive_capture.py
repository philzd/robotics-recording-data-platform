"""Verify received captures and record their validation history."""

import argparse
import hashlib
import json
import re
import shutil
import sqlite3
from contextlib import closing
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

import verify_export
from build_export_manifest import sha256_file
from check_aloha_episode import load_episode_timestamps
from telemetry_quality import RULESET_VERSION, check_timestamps
from upload_capture import RECEIVER_DIR


CATALOG_PATH = RECEIVER_DIR / "received_captures.sqlite3"


def verify_bundle(bundle_path: Path) -> tuple[str | None, list[dict]]:
    """Check the bundle and return its recording ID and telemetry findings."""
    if bundle_path.name != f"{sha256_file(bundle_path)}.zip":
        raise ValueError("The received bundle does not match its checksum filename.")

    recording_id = None
    with TemporaryDirectory(prefix="capture-readback-") as directory:
        restore_root = Path(directory).resolve()

        with ZipFile(bundle_path) as archive:
            if "capture.json" in archive.namelist():
                capture = json.loads(archive.read("capture.json"))
                recording_id = capture.get("recording_id")
                if (
                    capture.get("schema_version") != 1
                    or not isinstance(recording_id, str)
                    or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", recording_id)
                ):
                    raise ValueError("The bundle contains invalid capture metadata.")

            body = archive.read("manifest.json")
            manifest = json.loads(body)
            manifest_version = hashlib.sha256(body).hexdigest()
            manifest_path = restore_root / f"export-{manifest_version}.json"
            manifest_path.write_bytes(body)

            for stream_name in ("telemetry", "camera"):
                member = manifest["streams"][stream_name]["path"]
                relative_path = Path(member)
                destination = (restore_root / relative_path).resolve()

                if (
                    relative_path.is_absolute()
                    or ".." in relative_path.parts
                    or not destination.is_relative_to(restore_root)
                ):
                    raise ValueError(f"Invalid bundle path: {member}")

                # Copy the files referenced by the manifest into the restore folder.
                destination.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member) as source, destination.open("xb") as output:
                    shutil.copyfileobj(source, output)

        with patch.object(verify_export, "PROJECT_ROOT", restore_root):
            if recording_id is not None:
                if (
                    manifest["schema_version"] != 1
                    or manifest["timestamp_ruleset"] != RULESET_VERSION
                ):
                    raise ValueError("The manifest schema or timestamp ruleset is unsupported.")

                telemetry = verify_export.verify_file(manifest["streams"]["telemetry"])
                verify_export.verify_file(manifest["streams"]["camera"])
                timestamps = load_episode_timestamps(
                    telemetry, manifest["episode_index"]
                )
                findings = [
                    {"stream": "telemetry", **asdict(finding)}
                    for finding in check_timestamps(timestamps)
                ]
                if findings:
                    return recording_id, findings

            verify_export.verify_export(manifest_path)

    return recording_id, []


def record_receipt(bundle_path: Path) -> tuple[bool, int]:
    """Record a verified legacy bundle once and return the receipt count."""
    with closing(sqlite3.connect(CATALOG_PATH)) as connection, connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS received_captures (
                bundle_sha256 TEXT PRIMARY KEY,
                bundle_name TEXT NOT NULL,
                size_bytes INTEGER NOT NULL
            )
        """)
        result = connection.execute(
            """
            INSERT INTO received_captures (bundle_sha256, bundle_name, size_bytes)
            VALUES (?, ?, ?)
            ON CONFLICT (bundle_sha256) DO NOTHING
            """,
            (bundle_path.stem, bundle_path.name, bundle_path.stat().st_size),
        )
        count, = connection.execute(
            "SELECT COUNT(*) FROM received_captures"
        ).fetchone()

    return result.rowcount == 1, count


def record_revision(
    bundle_path: Path, recording_id: str, findings: list[dict]
) -> bool:
    """Save one validation result for each distinct revision."""
    with closing(sqlite3.connect(CATALOG_PATH)) as connection, connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS recording_revisions (
                revision_order INTEGER PRIMARY KEY,
                recording_id TEXT NOT NULL,
                bundle_sha256 TEXT NOT NULL,
                passed INTEGER NOT NULL CHECK (passed IN (0, 1)),
                findings_json TEXT NOT NULL,
                UNIQUE (recording_id, bundle_sha256)
            )
        """)
        result = connection.execute(
            """
            INSERT INTO recording_revisions (
                recording_id, bundle_sha256, passed, findings_json
            )
            VALUES (?, ?, ?, ?)
            ON CONFLICT (recording_id, bundle_sha256) DO NOTHING
            """,
            (
                recording_id,
                bundle_path.stem,
                int(not findings),
                json.dumps(findings, sort_keys=True),
            ),
        )

    return result.rowcount == 1


def print_history(recording_id: str) -> None:
    """Print the revisions and identify the latest passing one."""
    catalog_uri = f"{CATALOG_PATH.as_uri()}?mode=ro"
    with closing(sqlite3.connect(catalog_uri, uri=True)) as connection:
        rows = connection.execute(
            """
            SELECT bundle_sha256, passed, findings_json
            FROM recording_revisions
            WHERE recording_id = ?
            ORDER BY revision_order
            """,
            (recording_id,),
        ).fetchall()

    active = next((checksum for checksum, passed, _ in reversed(rows) if passed), None)
    history = {
        "recording_id": recording_id,
        "active_bundle_sha256": active,
        "revisions": [
            {
                "bundle_sha256": checksum,
                "passed": bool(passed),
                "findings": json.loads(findings_json),
            }
            for checksum, passed, findings_json in rows
        ],
    }
    print(json.dumps(history, indent=2))


def main() -> None:
    """Receive a bundle or show a recording's history."""
    parser = argparse.ArgumentParser(description=__doc__)
    operation = parser.add_mutually_exclusive_group(required=True)
    operation.add_argument("bundle", nargs="?", type=Path)
    operation.add_argument("--history", metavar="RECORDING_ID")
    args = parser.parse_args()

    if args.history is not None:
        print_history(args.history)
        return

    recording_id, findings = verify_bundle(args.bundle)
    if recording_id is None:
        inserted, count = record_receipt(args.bundle)
        print("Recorded new receipt." if inserted else "Receipt already exists.")
        print(f"Receiver catalog entries: {count}")
        return

    inserted = record_revision(args.bundle, recording_id, findings)
    print("Recorded new revision." if inserted else "Revision already exists.")
    print_history(recording_id)


if __name__ == "__main__":
    main()
