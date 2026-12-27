"""Build a test bundle with ten missing telemetry rows."""

import argparse
import hashlib
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

import pyarrow.compute as pc
import pyarrow.parquet as parquet

from build_export_manifest import OUTPUT_DIR, PROJECT_ROOT, sha256_file
from queue_capture import build_bundle
from verify_export import verify_file


MISSING_FRAME_START = 100
MISSING_FRAME_END = 109


def write_gap_telemetry(source: Path, destination: Path, episode_index: int) -> None:
    """Copy the telemetry and remove ten frames from the selected episode."""
    table = parquet.read_table(source)
    remove = pc.and_(
        pc.equal(table["episode_index"], episode_index),
        pc.and_(
            pc.greater_equal(table["frame_index"], MISSING_FRAME_START),
            pc.less_equal(table["frame_index"], MISSING_FRAME_END),
        ),
    )
    kept = table.filter(pc.invert(remove))
    removed_count = table.num_rows - kept.num_rows
    if removed_count != 10:
        raise ValueError(f"Expected to remove 10 telemetry rows, removed {removed_count}.")

    with NamedTemporaryFile(dir=destination.parent, delete=False) as output:
        temporary_path = Path(output.name)

    try:
        parquet.write_table(kept, temporary_path)
        temporary_path.replace(destination)
    finally:
        temporary_path.unlink(missing_ok=True)


def build_gap_fixture(manifest_path: Path, recording_id: str) -> Path:
    """Build a bundle whose telemetry has a deliberate timestamp gap."""
    body = manifest_path.read_bytes()
    version = hashlib.sha256(body).hexdigest()
    if manifest_path.name != f"export-{version}.json":
        raise ValueError("The source manifest does not match its versioned filename.")

    manifest = json.loads(body)
    if manifest["schema_version"] != 1:
        raise ValueError("The source manifest schema version is unsupported.")

    source_telemetry = verify_file(manifest["streams"]["telemetry"])
    fixture_dir = OUTPUT_DIR / "gap-fixtures" / version
    fixture_dir.mkdir(parents=True, exist_ok=True)
    fixture_telemetry = fixture_dir / "telemetry-gap.parquet"

    write_gap_telemetry(
        source_telemetry, fixture_telemetry, manifest["episode_index"]
    )

    # The original quality report describes the clean recording.
    manifest.pop("quality_report_sha256", None)
    manifest["selected_case"] = "injected_gap"
    manifest["streams"]["telemetry"] = {
        "path": fixture_telemetry.relative_to(PROJECT_ROOT).as_posix(),
        "size_bytes": fixture_telemetry.stat().st_size,
        "sha256": sha256_file(fixture_telemetry),
    }

    fixture_body = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8")
    fixture_version = hashlib.sha256(fixture_body).hexdigest()
    fixture_manifest = fixture_dir / f"export-{fixture_version}.json"
    fixture_manifest.write_bytes(fixture_body)
    return build_bundle(fixture_manifest, recording_id)


def main() -> None:
    """Build the defective bundle and print its path."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--recording-id", required=True)
    args = parser.parse_args()

    bundle = build_gap_fixture(args.manifest, args.recording_id)
    print(f"Recording ID: {args.recording_id}")
    print(f"Removed telemetry frames {MISSING_FRAME_START}–{MISSING_FRAME_END}.")
    print(f"Defective bundle: {bundle.relative_to(PROJECT_ROOT)}")


if __name__ == "__main__":
    main()
