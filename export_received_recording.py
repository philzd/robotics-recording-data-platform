"""Export and verify the latest passing revision of a received recording."""

import argparse
import hashlib
import json
import re
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile

from build_export_manifest import OUTPUT_DIR, sha256_file
from receive_capture import CATALOG_PATH, verify_bundle
from upload_capture import RECEIVER_DIR


EXPORT_DIR = OUTPUT_DIR / "received-exports"


def active_checksum(recording_id: str, catalog_path: Path) -> str:
    """Find the most recent passing bundle for the recording."""
    catalog_uri = f"{catalog_path.resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(catalog_uri, uri=True)) as connection:
        row = connection.execute(
            """
            SELECT bundle_sha256
            FROM recording_revisions
            WHERE recording_id = ? AND passed = 1
            ORDER BY revision_order DESC
            LIMIT 1
            """,
            (recording_id,),
        ).fetchone()

    if row is None:
        raise ValueError(f"No passing revision for {recording_id!r}.")
    checksum, = row
    if not re.fullmatch(r"[0-9a-f]{64}", checksum):
        raise ValueError("The catalog contains an invalid bundle checksum.")
    return checksum


def write_file(destination: Path, *, body: bytes | None = None, source: Path | None = None) -> None:
    """Write a complete file before publishing it at its final path."""
    destination.parent.mkdir(parents=True, exist_ok=True)

    with NamedTemporaryFile(dir=destination.parent, delete=False) as output:
        temporary_path = Path(output.name)
        try:
            if source is not None:
                with source.open("rb") as incoming:
                    shutil.copyfileobj(incoming, output)
            else:
                if body is None:
                    raise ValueError("Expected file contents.")
                output.write(body)

            output.close()
            temporary_path.replace(destination)
        finally:
            temporary_path.unlink(missing_ok=True)


def verify_entry(export_dir: Path, entry: dict) -> None:
    """Check that the exported ZIP matches the recording ID and checksum."""
    checksum = entry["bundle_sha256"]
    if not re.fullmatch(r"[0-9a-f]{64}", checksum):
        raise ValueError("The manifest contains an invalid bundle checksum.")

    bundle = export_dir / "bundles" / f"{checksum}.zip"
    recording_id, findings = verify_bundle(bundle)
    if recording_id != entry["recording_id"] or findings:
        raise ValueError("The exported bundle failed recording verification.")


def build_export(recording_id: str, catalog_path: Path, export_dir: Path) -> Path:
    """Export one passing revision and publish its manifest after readback."""
    checksum = active_checksum(recording_id, catalog_path)
    source = RECEIVER_DIR / f"{checksum}.zip"
    bundle = export_dir / "bundles" / source.name

    if sha256_file(source) != checksum:
        raise ValueError("The received ZIP does not match its catalog checksum.")

    if not bundle.exists():
        write_file(bundle, source=source)

    entry = {"recording_id": recording_id, "bundle_sha256": checksum}
    verify_entry(export_dir, entry)

    manifest = {"schema_version": 1, "recordings": [entry]}
    body = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8")
    version = hashlib.sha256(body).hexdigest()
    destination = export_dir / f"received-export-{version}.json"
    write_file(destination, body=body)
    return destination


def verify_manifest(manifest_path: Path) -> None:
    """Read back exactly one recording from a saved export manifest."""
    body = manifest_path.read_bytes()
    version = hashlib.sha256(body).hexdigest()
    if manifest_path.name != f"received-export-{version}.json":
        raise ValueError("The manifest contents do not match its versioned filename.")

    manifest = json.loads(body)
    if manifest["schema_version"] != 1 or len(manifest["recordings"]) != 1:
        raise ValueError("Expected a version 1 export with exactly one recording.")

    entry, = manifest["recordings"]
    verify_entry(manifest_path.parent, entry)
    print(f"Verified exactly one exported recording: {entry['recording_id']}")


def main() -> None:
    """Build an export or verify an existing manifest."""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    build = commands.add_parser("build", help="Export the active revision.")
    build.add_argument("recording_id")
    build.add_argument("--catalog", type=Path, default=CATALOG_PATH)
    build.add_argument("--output-dir", type=Path, default=EXPORT_DIR)

    verify = commands.add_parser("verify", help="Read back a saved export.")
    verify.add_argument("manifest", type=Path)

    args = parser.parse_args()
    if args.command == "build":
        destination = build_export(args.recording_id, args.catalog, args.output_dir)
        print(f"Wrote {destination}")
    else:
        verify_manifest(args.manifest)


if __name__ == "__main__":
    main()
