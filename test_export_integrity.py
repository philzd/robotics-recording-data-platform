"""Test that the export reader detects changes to a source file."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from build_export_manifest import sha256_file
from verify_export import verify_file


class TestExportIntegrity(unittest.TestCase):
    """Check how the reader handles unchanged and modified files."""

    def setUp(self) -> None:
        """Create a temporary file and record its size and checksum."""
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()

        root_patch = patch("verify_export.PROJECT_ROOT", self.root)
        root_patch.start()
        self.addCleanup(root_patch.stop)

        self.path = self.root / "sample.bin"
        self.path.write_bytes(b"original")
        self.stream = {
            "path": self.path.name,
            "size_bytes": self.path.stat().st_size,
            "sha256": sha256_file(self.path),
        }

    def test_accepts_unchanged_file(self) -> None:
        """Accept a file that still matches the manifest."""
        self.assertEqual(verify_file(self.stream), self.path)

    def test_rejects_changed_file_with_same_size(self) -> None:
        """Reject changed contents even when the file size is unchanged."""
        self.path.write_bytes(b"modified")

        with self.assertRaisesRegex(ValueError, "File checksum changed"):
            verify_file(self.stream)
