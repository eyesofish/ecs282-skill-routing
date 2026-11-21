import signal
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import local_elasticsearch as node


class LocalElasticsearchTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        local = Path(directory.name)
        for name, path in (("LOCAL", local), ("DIST", local / "dist")):
            override = patch.object(node, name, path)
            override.start()
            self.addCleanup(override.stop)
        self.pid_file = local / "pid"
        self.pid_file.write_text("42")

    def test_stop_waits_for_live_group_members_after_launcher_exits(self):
        listing = [
            f"42 S {node.DIST}/bin/elasticsearch\n42 R java\n",
            "42 R java\n",
            "42 Z [java] <defunct>\n84 R another-node\n",
        ]
        with patch.object(node.subprocess, "check_output", side_effect=listing), \
                patch.object(node.os, "killpg", create=True) as kill, \
                patch.object(node.time, "sleep", side_effect=lambda _: self.assertTrue(self.pid_file.exists())) as wait:
            node.stop()
        kill.assert_called_once_with(42, signal.SIGTERM)
        wait.assert_called_once()
        self.assertFalse(self.pid_file.exists())

    def test_stop_times_out_with_pid_file_intact(self):
        with patch.object(node, "_running_group_commands", return_value=[str(node.DIST)]), \
                patch.object(node.os, "killpg", create=True), \
                patch.object(node.time, "monotonic", side_effect=[100, 160]):
            with self.assertRaisesRegex(RuntimeError, "still running"):
                node.stop()
        self.assertEqual(self.pid_file.read_text(), "42")

    def test_start_refuses_live_group_after_launcher_exits(self):
        launcher = node.DIST / "bin/elasticsearch"
        launcher.parent.mkdir(parents=True)
        launcher.touch()
        with patch.object(node.subprocess, "check_output", return_value="42 S remaining-server\n"), \
                patch.object(node.subprocess, "Popen") as popen:
            with self.assertRaisesRegex(RuntimeError, "already running"):
                node.start()
        popen.assert_not_called()

    def test_stop_refuses_unrelated_group(self):
        with patch.object(node, "_running_group_commands", return_value=["another distribution"]), \
                patch.object(node.os, "killpg", create=True) as kill:
            with self.assertRaisesRegex(RuntimeError, "unrelated"):
                node.stop()
        kill.assert_not_called()
        self.assertTrue(self.pid_file.exists())
