# Robotics Recording Data Platform

A data platform for validating robot recordings, searching episodes, and exporting
datasets with verified video and telemetry.

The platform uses SQLite to store episode metadata and validation results. An
export manifest records the selected episodes, where their files are stored, and
how to verify the files after download.

## Motivation

Robot recordings can include video, state, and actions stored across several
files. Before using that data for training or evaluation, a researcher needs to
find the right episodes and check that the recordings can be read.

This project explores three questions:

- How can we check recordings for missing streams and timestamp gaps?
- How can we find recordings for a specific task that passed validation?
- How can we deliver a dataset so the recipient can open the same episodes and
  verify the files they received?

## Demonstration

The main demonstration uses 500 episodes from the LIBERO dataset. The catalog
contains 21 task labels. We search for episodes labeled `turn on the stove` that
passed recording validation.

### 1. Search for passing episodes

The search returns 50 episodes. The task label comes from the dataset, and the
quality result comes from the platform's checks. A passing quality result means
the recording passed those checks.

### 2. Create a versioned export

The platform writes a JSON manifest with the selected episode IDs, source files,
camera time ranges, and SHA-256 checksums. Running the same export twice produced
the same manifest version.

### 3. Verify the export after download

The platform uploads the manifest and referenced files to a private Google Cloud
Storage bucket, then downloads the exact object versions into an empty temporary
directory.

The readback verified 47 objects and reopened all 50 selected episodes, reading
4,454 telemetry rows and 4,454 video frames.

## Architecture

```text
Video and telemetry → Validation → SQLite catalog
                                        ↓
                                 Search and export
                                        ↓
                         Versioned manifest and source files
                                        ↓
                          Google Cloud Storage → Verified readback
```

MP4 files contain camera video, and Parquet files contain telemetry such as robot
state, actions, and timestamps. The export includes only the selected episodes. It references whole MP4 and Parquet files, which may contain other episodes. The manifest tells the reader which rows and video time ranges to use.

The project uses Python, PyArrow, FFmpeg, SQLite, Ray, and Google Cloud Storage.
Verification runs on the local machine. Cloud Storage holds the exported files.

## Performance Evaluation

### Parallel verification

The benchmark ran the same 500 distinct LIBERO episodes across 10 video files
serially and with two local Ray workers. Both runs verified 62,800 telemetry rows
and 62,800 video frames and returned matching episode results.

| Execution | Runtime | Throughput |
| --- | ---: | ---: |
| Serial | 40.66 s | 12.30 episodes/s |
| Ray, two local workers | 26.04 s | 19.20 episodes/s |

Ray reduced elapsed time by **36%**, including startup. Download time was
excluded from both measurements. These results are from one Mac.

### Transfer recovery

In a simulated local transfer, the uploader stopped after writing the first
8 MiB of a 68.6 MB recording bundle. It resumed from that offset without
resending the first chunk. The receiver verified the completed recording, and
processing the same delivery twice left one receipt in SQLite.

## Getting Started

### Prerequisites

- Python 3.11
- FFmpeg available on your `PATH`
- Access to a private Google Cloud Storage bucket for the optional cloud demo

### Set up the environment

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install pyarrow ray google-cloud-storage
ffmpeg -version
```

## Running the Demonstration

Run the commands from the repository root.

### 1. Download and verify the LIBERO subset

```bash
python benchmark_libero.py --backend ray
```

The benchmark downloads the pinned dataset files into `data/libero-benchmark/`
and runs the serial and Ray comparisons. The catalog is populated separately in
the next step.

### 2. Prepare the catalog

On a fresh clone, create the validation table:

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

Download the task labels from the same dataset revision, then index the labels
and save the validation results:

```bash
curl --fail --location \
  --output data/libero-benchmark/meta/tasks.parquet \
  'https://huggingface.co/datasets/lerobot/libero/resolve/a1aaacb7f6cd6ee5fb43120f673cebb0cfea7dd4/meta/tasks.parquet'

python index_libero_tasks.py
python catalog_libero_checks.py
```

### 3. Search, export, and verify locally

```bash
python search_episodes.py --task-query "turn on the stove" --quality passed
python export_libero_task.py --task-query "turn on the stove"
```

Set `MANIFEST` to the path printed by the export command:

```bash
MANIFEST="demo-output/libero-task-export-<hash>.json"
python verify_libero_task_export.py "$MANIFEST"
```

The verifier starts from the manifest and source files. The recipient can run it
without the SQLite catalog.

### 4. Verify the cloud round trip

Configure Google Application Default Credentials with permission to create
and read objects in your private bucket. Then run:

```bash
python gcs_libero_roundtrip.py \
  --project YOUR_GCP_PROJECT_ID \
  --bucket YOUR_PRIVATE_BUCKET \
  "$MANIFEST"
```

The expected result is `GCS round trip passed` after the verifier reports
50 episodes, 4,454 telemetry rows, and 4,454 video frames.

## Current Scope and Limitations

- The platform is operated through CLI scripts. The catalog supports task and
  recording quality filters.
- A passing recording check describes the video and telemetry. Task success
  would require an outcome label.
- The LIBERO demonstration checks one camera stream per episode. Matching
  row and frame counts are checked alongside the telemetry timestamps.
  Frame-by-frame synchronization is outside the current checks.
- The interrupted-transfer demonstration uses a local receiver. The cloud
  demonstration verifies upload and readback from GCS.

## Data

The project uses public LeRobot versions of the
[ALOHA cube-transfer dataset](https://huggingface.co/datasets/lerobot/aloha_sim_transfer_cube_human)
and the [LIBERO dataset](https://huggingface.co/datasets/lerobot/libero).
Downloaded recordings, SQLite catalogs, and generated exports are stored locally
outside Git.
