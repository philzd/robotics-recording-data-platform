"""Compare serial and local Ray execution of the batch verifier."""

import argparse
import subprocess
import sys
from pathlib import Path
from time import perf_counter

import ray


VERIFIER = Path(__file__).resolve().with_name("verify_batch_export_once.py")
WORKERS = 2


def verify_manifest(manifest: str) -> str:
    """Run existing verifier and return its summary."""
    result = subprocess.run(
        [sys.executable, str(VERIFIER), manifest],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"Verification failed for {manifest}\n{result.stderr}")
    return result.stdout.strip()


def main() -> None:
    """Run same verification jobs serially and with two Ray workers."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifests", nargs="+", type=Path)
    args = parser.parse_args()

    # Absolute paths let each worker find its manifest.
    manifests = [str(path.resolve(strict=True)) for path in args.manifests]

    start = perf_counter()
    serial_results = [verify_manifest(manifest) for manifest in manifests]
    serial_seconds = perf_counter() - start

    start = perf_counter()
    ray.init(num_cpus=WORKERS, include_dashboard=False)
    startup_seconds = perf_counter() - start

    try:
        verify_task = ray.remote(num_cpus=1)(verify_manifest)
        start = perf_counter()
        parallel_results = ray.get([
            verify_task.remote(manifest) for manifest in manifests
        ])
        parallel_seconds = perf_counter() - start
    finally:
        ray.shutdown()

    if serial_results != parallel_results:
        raise ValueError("Serial and Ray verification summaries differ.")

    print(f"Verified {len(manifests)} jobs in both modes.")
    print(f"Serial: {serial_seconds:.2f} s")
    print(f"Ray startup: {startup_seconds:.2f} s")
    print(f"Ray jobs: {parallel_seconds:.2f} s")
    print(f"Ray including startup: {startup_seconds + parallel_seconds:.2f} s")


if __name__ == "__main__":
    main()
