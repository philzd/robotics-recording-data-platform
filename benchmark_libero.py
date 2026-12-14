"""Check 500 distinct LIBERO episodes with one camera stream."""

import argparse
import hashlib
import os
import re
import shutil
import subprocess
from bisect import bisect_left
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import perf_counter
from urllib.request import urlopen

import pyarrow.parquet as pq


ROOT = Path("data/libero-benchmark").resolve()
REVISION = "a1aaacb7f6cd6ee5fb43120f673cebb0cfea7dd4"
BASE_URL = f"https://huggingface.co/datasets/lerobot/libero/resolve/{REVISION}"
KEY = "videos/observation.images.image"


def checksum(path):
    """Hash the complete file."""
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def video_timestamps(path):
    """Decode all video frames and return their presentation timestamps."""
    output = subprocess.run(
        [
            "ffmpeg", "-v", "error", "-xerror", "-nostdin",
            "-i", str(path), "-map", "0:v:0", "-fps_mode", "passthrough",
            "-f", "framemd5", "-",
        ],
        check=True,
        capture_output=True,
        text=True,
    ).stdout

    scale = Fraction(re.search(r"^#tb 0: (\d+/\d+)", output, re.M).group(1))
    return sorted(
        int(line.split(",")[2]) * scale
        for line in output.splitlines()
        if line and not line.startswith("#")
    )


def verify(job):
    """Verify the file checksums and the episode frame and telemetry counts."""
    video, episodes, expected = job

    for path, digest in expected.items():
        if checksum(path) != digest:
            raise ValueError(f"Checksum mismatch: {path}")

    frames = video_timestamps(video)
    data = {}

    for path in expected.keys() - {video}:
        grouped = defaultdict(list)
        table = pq.read_table(
            path,
            columns=["episode_index", "frame_index", "timestamp"],
        )
        for row in table.to_pylist():
            grouped[row["episode_index"]].append(
                (row["frame_index"], row["timestamp"])
            )
        data[path] = grouped

    results = []
    for episode, path, count, start, end in episodes:
        ticks = [timestamp for _, timestamp in sorted(data[path][episode])]
        observed = bisect_left(frames, end) - bisect_left(frames, start)
        timestamps_pass = all(
            0 < current - previous <= 0.15
            for previous, current in zip(ticks, ticks[1:])
        )

        if len(ticks) != count or observed != count or not timestamps_pass:
            raise ValueError(
                f"Episode {episode}: expected {count}, read {len(ticks)} rows "
                f"and {observed} frames, timestamps passed: {timestamps_pass}"
            )

        results.append((episode, count))

    return results


def download(relative_path: str) -> Path:
    """Download one pinned source file and publish it only when complete."""
    path = ROOT / relative_path
    if path.is_file():
        return path

    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as output:
        temporary_path = Path(output.name)
        try:
            with urlopen(f"{BASE_URL}/{relative_path}", timeout=60) as response:
                shutil.copyfileobj(response, output)
            output.close()
            os.replace(temporary_path, path)
        finally:
            temporary_path.unlink(missing_ok=True)

    return path


def main():
    """Compare serial and parallel verification of the same source episodes."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=["threads", "ray"], default="ray")
    args = parser.parse_args()

    metadata = download("meta/episodes/chunk-000/file-000.parquet")
    groups = defaultdict(list)

    for row in pq.read_table(metadata).to_pylist():
        index = row[f"{KEY}/file_index"]
        if 10 <= index < 20:
            video = (
                ROOT / KEY / f"chunk-{row[f'{KEY}/chunk_index']:03d}"
                / f"file-{index:03d}.mp4"
            )
            data = (
                ROOT / "data" / f"chunk-{row['data/chunk_index']:03d}"
                / f"file-{row['data/file_index']:03d}.parquet"
            )
            start = Fraction(str(round(row[f"{KEY}/from_timestamp"], 6)))
            end = Fraction(str(round(row[f"{KEY}/to_timestamp"], 6)))
            groups[video].append(
                (row["episode_index"], data, row["length"], start, end)
            )

    assets = set(groups) | {
        episode[1] for episodes in groups.values() for episode in episodes
    }
    episode_count = sum(len(episodes) for episodes in groups.values())

    if len(groups) != 10 or episode_count != 500:
        raise ValueError(
            f"Unexpected workload: {len(groups)} MP4s and {episode_count} episodes"
        )

    print(f"Preparing {episode_count} episodes across {len(groups)} MP4s.", flush=True)
    relative_paths = sorted(path.relative_to(ROOT).as_posix() for path in assets)
    with ThreadPoolExecutor(6) as pool:
        list(pool.map(download, relative_paths))

    expected = {path: checksum(path) for path in assets}
    jobs = []
    for video, episodes in groups.items():
        job_paths = {video} | {episode[1] for episode in episodes}
        jobs.append((video, episodes, {path: expected[path] for path in job_paths}))

    input_bytes = sum(path.stat().st_size for path in assets)
    print(f"Input size: {input_bytes:,} bytes.", flush=True)

    start = perf_counter()
    serial = [verify(job) for job in jobs]
    serial_seconds = perf_counter() - start
    print(f"Serial: {serial_seconds:.2f} s", flush=True)

    start = perf_counter()
    if args.backend == "ray":
        import ray

        ray.init(num_cpus=2, include_dashboard=False)
        try:
            verify_task = ray.remote(num_cpus=1, max_retries=0)(verify)
            parallel = ray.get([verify_task.remote(job) for job in jobs])
            parallel_seconds = perf_counter() - start
        finally:
            ray.shutdown()
    else:
        with ThreadPoolExecutor(2) as pool:
            parallel = list(pool.map(verify, jobs))
        parallel_seconds = perf_counter() - start

    if serial != parallel:
        raise ValueError("Serial and parallel verification results differ.")

    results = [result for batch in serial for result in batch]
    if len({index for index, _ in results}) != episode_count:
        raise ValueError("Episode indices are not unique.")

    samples = sum(count for _, count in results)
    print(f"Verified {episode_count} distinct episodes and {samples:,} rows and frames.")
    print(f"{args.backend} including startup: {parallel_seconds:.2f} s")
    print(f"Serial: {episode_count / serial_seconds:.2f} episodes/s")
    print(f"Parallel: {episode_count / parallel_seconds:.2f} episodes/s")


if __name__ == "__main__":
    main()
