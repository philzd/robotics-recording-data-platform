# Robotics Recording Data Platform

I built this project to check robot recordings before they are used for
training or evaluation. It reads camera video and telemetry, saves validation
results in a local SQLite catalog, and lets users search for episodes by task
and quality. Users can export a selection and verify the files after download
from Google Cloud Storage.

## How it works

1. **Validate the recording.** Check that the expected streams can be read,
   inspect telemetry timestamps, and compare the number of telemetry rows and
   video frames with the expected counts.
2. **Catalog the episode.** Store the episode ID, dataset revision, task label
   when available, and validation result in SQLite.
3. **Export the selection.** Write a versioned JSON manifest with the selected
   episodes, source files, row and video time ranges, and file checksums.
4. **Verify the files.** Use the manifest to check that the files match the
   export and that the selected episodes can be read.

Camera video is stored in MP4 files. Telemetry such as robot state, actions, and
timestamps is stored in Parquet files. An export can reference a whole MP4 or
Parquet file that contains several episodes. The manifest tells the reader
which rows and video time ranges belong to the selected episodes.

A SHA-256 checksum is a fingerprint of a file's bytes. The verifier recomputes
it after download and compares it with the value in the manifest.

## Results

| Demo | Result |
| --- | --- |
| Search and export | Indexed 500 LIBERO episodes across 21 tasks. The query `turn on the stove` returned 50 episodes that passed recording validation. Running the same export twice produced the same manifest version. |
| Google Cloud Storage | Uploaded and downloaded 47 objects from a private bucket, then verified the 50 selected episodes, including 4,454 telemetry rows and 4,454 video frames. |
| Parallel verification | Verified 500 distinct episodes across 10 MP4 files. Two local Ray workers reduced runtime from 40.66 s to 26.04 s, a 36% reduction including Ray startup. Both runs verified 62,800 telemetry rows and 62,800 video frames. |
| Transfer recovery | Resumed a simulated local transfer of a 68.6 MB bundle after the first 8 MiB without resending that data. Processing the same delivery twice left one receipt. |
| Recording correction | Detected a 220 ms telemetry gap in an ALOHA recording, kept the failed revision in its history, and verified an export containing one copy of the corrected revision after it was processed twice. |

The Ray benchmark ran on one Mac. Throughput increased from 12.30 to 19.20
episodes per second. Download time was excluded from both runs.

## Setup

Use Python 3.11 and have FFmpeg available on your `PATH`. Run the commands from
the repository root.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install pyarrow ray google-cloud-storage
ffmpeg -version
```

If you already have an FFmpeg executable in `.venv/bin` and your shell cannot
find it, run `export PATH="$PWD/.venv/bin:$PATH"`.

## Demo 1. Search, export, and verify LIBERO episodes

### Download the dataset subset and run the benchmark

```bash
python benchmark_libero.py --backend ray
```

This downloads the pinned files into `data/libero-benchmark/` and runs both the
serial and Ray verification passes.

### Prepare the catalog

On a fresh clone, create the table that stores validation results:

```bash
python - <<'PY'
import sqlite3
from pathlib import Path

output = Path("demo-output")
output.mkdir(exist_ok=True)

with sqlite3.connect(output / "episode_catalog.sqlite3") as db:
    db.execute("""
        CREATE TABLE IF NOT EXISTS episode_checks (
            dataset TEXT NOT NULL,
            dataset_revision TEXT NOT NULL,
            timestamp_ruleset TEXT NOT NULL,
            episode_index INTEGER NOT NULL,
            passed INTEGER NOT NULL CHECK (passed IN (0, 1)),
            camera_start_seconds REAL,
            camera_end_seconds REAL,
            telemetry_rows INTEGER,
            video_frames INTEGER,
            result_json TEXT NOT NULL,
            PRIMARY KEY (
                dataset, dataset_revision, timestamp_ruleset, episode_index
            )
        )
    """)
PY
```

Download the task labels from the same LIBERO revision, then index the labels
and save the validation results.

```bash
curl --fail --location \
  --output data/libero-benchmark/meta/tasks.parquet \
  'https://huggingface.co/datasets/lerobot/libero/resolve/a1aaacb7f6cd6ee5fb43120f673cebb0cfea7dd4/meta/tasks.parquet'

python index_libero_tasks.py
python catalog_libero_checks.py
```

### Search and export

```bash
python search_episodes.py --task-query "turn on the stove" --quality passed
python export_libero_task.py --task-query "turn on the stove"
```

The task label comes from LIBERO. The quality result comes from the platform's
recording checks. This query returned 50 passing episodes.

Set `MANIFEST` to the path printed by the export command and run the verifier.
The verifier uses the saved manifest and the referenced files, so the recipient
can run it without the SQLite catalog.

```bash
MANIFEST="demo-output/libero-task-export-<hash>.json"
python verify_libero_task_export.py "$MANIFEST"
```

### Verify after download from Google Cloud Storage

This step requires a private bucket and Google Application Default Credentials
with permission to create and read objects in it. Replace the project and bucket
placeholders with your own values.

```bash
python gcs_libero_roundtrip.py \
  --project YOUR_GCP_PROJECT_ID \
  --bucket YOUR_PRIVATE_BUCKET \
  "$MANIFEST"
```

The script uploads the manifest and its source files, then downloads the exact
object versions into a temporary directory. The recorded run printed
`GCS round trip passed for 47 objects` after verifying 50 episodes.

## Demo 2. Reject a recording, then export its correction

This demo uses episode 0 from the ALOHA cube-transfer dataset. Both revisions
have the same recording ID. Each ZIP has its own checksum, so the receiver can
tell a corrected revision from a repeat delivery of the same bundle.

### Prepare the clean recording

If you already have a verified single-episode ALOHA manifest, use its path in
the next code block. Otherwise, download the pinned files and build the
manifest:

```bash
mkdir -p data demo-output
ALOHA_BASE="https://huggingface.co/datasets/lerobot/aloha_sim_transfer_cube_human/resolve/6a43d500f101255823a9d2b9dc244eeb01a2cd31"

curl --fail --location --output data/aloha_file_000.parquet \
  "$ALOHA_BASE/data/chunk-000/file-000.parquet"

curl --fail --location --output data/aloha_camera_000.mp4 \
  "$ALOHA_BASE/videos/observation.images.top/chunk-000/file-000.mp4"

python build_episode_report.py > demo-output/episode_report.json &&
python build_export_manifest.py
```

Set `ALOHA_MANIFEST` to the actual manifest path. If you have already run this
demo, pick a recording ID that has no history in your local catalog. Start
with no unrelated pending uploads.

```bash
ALOHA_MANIFEST="demo-output/export-<hash>.json"
RECORDING_ID="aloha-ep0"

python verify_export.py "$ALOHA_MANIFEST"
```

### 1. Deliver the version with a telemetry gap

Build a copy with ten telemetry rows removed. Keep the original manifest
for the corrected delivery.

```bash
python build_gap_fixture.py "$ALOHA_MANIFEST" \
  --recording-id "$RECORDING_ID"
```

Set `DEFECT_BUNDLE` to the path printed by the fixture script. Queue the ZIP,
transfer it to the local receiver, and run validation.

```bash
DEFECT_BUNDLE="demo-output/capture-site/bundles/<defect-checksum>.zip"

python - "$DEFECT_BUNDLE" <<'PY'
import sys
from pathlib import Path

from queue_capture import queue_bundle

count, status = queue_bundle(Path(sys.argv[1]).resolve())
print(f"Queue entries: {count} | Defective bundle: {status}")
PY

python upload_capture.py
python receive_capture.py "demo-output/local-receiver/${DEFECT_BUNDLE##*/}"
```

The recorded run found a 220 ms telemetry gap between 1.98 s and 2.20 s.
The receiver saved the finding and reported `"active_bundle_sha256": null`.

Try building the export before delivering the correction:

```bash
python export_received_recording.py build "$RECORDING_ID"
```

The export command reported `No passing revision` and wrote no manifest.

### 2. Deliver the correction and process it twice

Queue the intact data under the same recording ID.

```bash
python queue_capture.py "$ALOHA_MANIFEST" \
  --recording-id "$RECORDING_ID"

python upload_capture.py
```

Use the corrected ZIP filename printed by `queue_capture.py`.

```bash
CORRECTED_BUNDLE="demo-output/local-receiver/<corrected-checksum>.zip"

python receive_capture.py "$CORRECTED_BUNDLE"
python receive_capture.py "$CORRECTED_BUNDLE"
python receive_capture.py --history "$RECORDING_ID"
```

The corrected recording passed validation with 400 telemetry rows and 400 video
frames and became the active revision. The second delivery reported
`Revision already exists`. The history still showed the original failure and
one passing revision.

### 3. Export and verify the correction

```bash
python export_received_recording.py build "$RECORDING_ID"
```

Use the manifest path printed by the build command.

```bash
RECEIVED_EXPORT="demo-output/received-exports/received-export-<hash>.json"
python export_received_recording.py verify "$RECEIVED_EXPORT"
```

The saved manifest contained exactly one recording entry and referenced the
corrected bundle. The verifier reopened it and read the same 400 telemetry
rows and 400 video frames.

## Scope

- The catalog and validation run locally. The cloud demo stores the export
  files in Google Cloud Storage and verifies them after download.
- Search supports task labels and recording quality. Quality describes whether
  the recording passed validation. Task success requires a separate outcome
  label.
- The LIBERO demo checks one camera stream per episode. It checks telemetry
  timestamps and row and frame counts. Frame-by-frame synchronization is
  outside the current checks.
- The transfer recovery and correction demos use a local receiver.

## Data

The demos use the LeRobot versions of the
[ALOHA cube-transfer dataset](https://huggingface.co/datasets/lerobot/aloha_sim_transfer_cube_human)
and the [LIBERO dataset](https://huggingface.co/datasets/lerobot/libero).
Downloaded recordings, SQLite databases, and generated exports are kept
outside Git.
