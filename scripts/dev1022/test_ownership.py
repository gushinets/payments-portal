"""Ownership checks for disposable integration runs."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import joint


class OwnershipTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.marker = Path(temp.name) / "run"
        self.engine = ("first", "engine-a")

    def test_context_or_engine_switch_keeps_marker(self) -> None:
        run = joint.start_run(self.marker, self.engine)
        for engine in (("second", "engine-a"), ("first", "engine-b")):
            with (
                patch.object(joint, "engine", return_value=engine),
                patch.object(joint.subprocess, "run") as command,
            ):
                with self.assertRaises(SystemExit):
                    joint.cleanup(self.marker)
                command.assert_not_called()
                self.assertEqual(self.marker.read_text(), run.record())

    def test_empty_or_malformed_marker_cannot_select_a_project(self) -> None:
        for value in ("", "{}", "invalid"):
            self.marker.write_text(value)
            with self.assertRaises(SystemExit):
                joint.load_run(self.marker)

    def test_unique_project_and_exclusive_start(self) -> None:
        first = joint.start_run(self.marker, self.engine)
        with self.assertRaises(FileExistsError):
            joint.start_run(self.marker, self.engine)
        other = joint.start_run(self.marker.with_name("another"), self.engine)
        self.assertNotEqual(first.project, other.project)

    def test_foreign_volume_or_stale_marker_blocks_cleanup(self) -> None:
        joint.start_run(self.marker, self.engine)
        for volumes in ([], ["foreign"]):
            with (
                patch.object(joint, "engine", return_value=self.engine),
                patch.object(
                    joint, "resources", side_effect=[[], [], [], [], volumes, []]
                ),
                patch.object(joint.subprocess, "run") as command,
            ):
                with self.assertRaises(SystemExit):
                    joint.cleanup(self.marker)
                command.assert_not_called()
                self.assertTrue(self.marker.exists())

    def test_host_override_refused(self) -> None:
        with patch.dict(os.environ, DOCKER_HOST="tcp://example.invalid:2375"):
            with self.assertRaises(SystemExit):
                joint.engine()

    def test_down_never_uses_legacy_marker_after_context_change(self) -> None:
        location = self.marker.parent / "scripts" / "dev1022"
        marker = self.marker.parent / ".harness" / "dev1022-87383"
        marker.parent.mkdir()
        marker.touch()
        with (
            patch.object(joint, "HERE", location),
            patch("sys.argv", ["joint", "down"]),
            patch.dict(os.environ, DOCKER_CONTEXT="second"),
            patch.object(joint.subprocess, "run") as command,
        ):
            with self.assertRaises(SystemExit):
                joint.main()
            command.assert_not_called()
            self.assertTrue(marker.exists())

    def test_replaced_volume_is_not_removed_after_initial_check(self) -> None:
        joint.start_run(self.marker, self.engine)
        with (
            patch.object(joint, "engine", return_value=self.engine),
            patch.object(
                joint, "resources", side_effect=[[], [], [], [], ["db"], ["db"], []]
            ),
            patch.object(joint.subprocess, "run") as command,
        ):
            with self.assertRaises(SystemExit):
                joint.cleanup(self.marker)
            command.assert_not_called()
            self.assertTrue(self.marker.exists())

    def test_partial_cleanup_targets_owned_volume_only(self) -> None:
        run = joint.start_run(self.marker, self.engine)
        with (
            patch.object(joint, "engine", return_value=self.engine),
            patch.object(
                joint, "resources", side_effect=[[], [], [], [], ["db"], ["db"], ["db"]]
            ),
            patch.object(joint.subprocess, "run") as command,
        ):
            joint.cleanup(self.marker)
            command.assert_called_once_with(
                ["docker", "--context", run.context, "volume", "rm", "db"], check=True
            )
            self.assertFalse(self.marker.exists())
