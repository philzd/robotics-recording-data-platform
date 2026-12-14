"""Create an export manifest for the selected ALOHA episode."""

import hashlib
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from build_episode_report import DATASET_NAME, DATASET_REVISION
from check_aloha_episode import EPISODE_INDEX, TELEMETRY_PATH
from check_recording_streams import CAMERA_PATH, check_required_streams


PROJECT_ROOT = Path(__file__).resolve().parent
OUTPUT_DIR = PROJECT_ROOT / "demo-output"
REPORT_PATH = OUTPUT_DIR / "episode_report.json"

# Episode 0 uses the first eight seconds of the shared video file.
CAMERA_START_SECONDS = 0.0
CAMERA_END_SECONDS = 8.0


def sha256_file(path: Path) -> str:
    """Calculate a file checksum one block at a time."""
    checksum = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            checksum.update(block)
    return checksum.hexdigest()


def describe_file(path: Path) -> dict[str, str | int]:
    """Record the file path, size, and checksum."""
    return {
        "path": path.relative_to(PROJECT_ROOT).as_posix(),
        "size_bytes": path.stat().st_size,
        "sha256": sha256_file(path),
    }


def main() -> None:
    """Write the manifest if the report selects the original episode."""
    report = json.loads(REPORT_PATH.read_text(encoding="utf-8"))
    if (
        report["dataset"] != DATASET_NAME
        or report["dataset_revision"] != DATASET_REVISION
        or report["episode_index"] != EPISODE_INDEX
    ):
        raise ValueError("The quality report refers to a different source episode.")

    selected = [
        case["case"]
        for case in report["cases"]
        if case["eligible_for_export"]
    ]
    if selected != ["original"]:
        raise ValueError("The report must select only the original episode.")

    streams = {"telemetry": TELEMETRY_PATH, "camera": CAMERA_PATH}
    findings = check_required_streams(streams)
    if findings:
        raise ValueError(f"Required files are missing or empty: {findings}")

    manifest = {
        "schema_version": 1,
        "dataset": DATASET_NAME,
        "dataset_revision": DATASET_REVISION,
        "episode_index": EPISODE_INDEX,
        "timestamp_ruleset": report["timestamp_ruleset"],
        "quality_report_sha256": sha256_file(REPORT_PATH),
        "selected_case": "original",
        "streams": {
            "telemetry": describe_file(TELEMETRY_PATH),
            "camera": {
                **describe_file(CAMERA_PATH),
                "start_seconds": CAMERA_START_SECONDS,
                "end_seconds_exclusive": CAMERA_END_SECONDS,
            },
        },
    }

    content = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    version = hashlib.sha256(content.encode("utf-8")).hexdigest()
    output_path = OUTPUT_DIR / f"export-{version}.json"

    # Finish writing the temporary file before moving it to the final path.
    with NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=OUTPUT_DIR, delete=False
    ) as temporary_file:
        temporary_path = Path(temporary_file.name)
        try:
            temporary_file.write(content)
            temporary_file.close()
            temporary_path.replace(output_path)
        finally:
            temporary_path.unlink(missing_ok=True)

    print(f"Wrote {output_path.relative_to(PROJECT_ROOT)}")


if __name__ == "__main__":
    main()
