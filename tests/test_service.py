"""Exercise installer safety without loading services on the test host."""

import contextlib
import io
import json
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import webbox_service as service


REPOSITORY = Path(__file__).resolve().parents[1]


class ServiceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name) / "Brady's Mac & files"
        self.home.mkdir()
        self.layout = service.Layout(self.home)
        self.manager = service.Manager(layout=self.layout, repository=REPOSITORY)
        self.launchctl = self.enterContext(patch.object(
            service, "launchctl", return_value=subprocess.CompletedProcess([], 0, "", "")))
        self.loaded = self.enterContext(patch.object(service, "loaded", return_value=None))
        self.check_port = self.enterContext(patch.object(service, "check_port"))
        self.ready = self.enterContext(patch.object(
            service, "wait_ready", return_value={
                "name": "selected video", "size": 14, "version": "test-version"}))
        self.output = self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    # enterContext arrived after the oldest supported Python version.
    def enterContext(self, manager):
        value = manager.__enter__()
        self.addCleanup(manager.__exit__, None, None, None)
        return value

    def source_file(self, name="Downloads/360p-watermark.mp4", content=b"selected video"):
        path = self.home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def configuration(self):
        return json.loads(self.layout.config.read_text())

    def test_plist_survives_spaces_quotes_and_xml_metacharacters(self):
        source = self.source_file("Downloads/Brady's file & video.mp4")
        python = self.home / "Python 3 & tools/bin/python3"
        data = service.webbox_plist(self.layout, str(python), str(source))
        parsed = plistlib.loads(plistlib.dumps(data))
        arguments = parsed["ProgramArguments"]
        self.assertIn(str(python), arguments)
        self.assertIn(str(self.layout.app / "webbox.py"), arguments)
        self.assertEqual(parsed["EnvironmentVariables"]["WEBBOX_SOURCE"], str(source))
        self.assertEqual(parsed["WorkingDirectory"], str(self.layout.app))
        self.assertTrue(parsed["KeepAlive"])
        self.assertTrue(parsed["RunAtLoad"])

    def test_private_selection_stops_before_install(self):
        file = self.source_file("Downloads/credentials.json")
        with self.assertRaises(service.ServiceError):
            self.manager.install(source=file, copy_source=True)
        self.assertFalse(self.layout.root.exists())
        self.launchctl.assert_not_called()

    def test_default_source_is_copied_and_original_is_untouched(self):
        original = self.source_file()
        original_bytes = original.read_bytes()
        self.manager.install()
        selected = Path(self.configuration()["source"])
        self.assertNotEqual(selected, original)
        self.assertIn(self.layout.shared, selected.parents)
        self.assertEqual(selected.read_bytes(), original_bytes)
        self.assertEqual(original.read_bytes(), original_bytes)
        # Changing the original cannot silently change the published snapshot.
        original.write_bytes(b"new original")
        self.assertEqual(selected.read_bytes(), original_bytes)

    def test_bundled_video_is_used_when_downloads_file_is_absent(self):
        self.manager.install()
        selected = Path(self.configuration()["source"])
        self.assertIn(self.layout.shared, selected.parents)
        self.assertEqual(selected.read_bytes(),
                         (REPOSITORY / "downloads/360p-watermark.mp4").read_bytes())

    def test_explicit_source_is_preserved_when_updating(self):
        original = self.source_file("Big collection & files/archive.bin")
        self.manager.install(source=str(original))
        self.manager.install()
        self.assertEqual(Path(self.configuration()["source"]), original)
        self.assertEqual(original.read_bytes(), b"selected video")

    def test_runtime_still_works_after_checkout_is_removed(self):
        repository_copy = self.home / "Temporary checkout"
        shutil.copytree(REPOSITORY, repository_copy,
                        ignore=shutil.ignore_patterns(".git", "__pycache__"))
        manager = service.Manager(layout=self.layout, repository=repository_copy)
        manager.install()
        shutil.rmtree(repository_copy)
        result = subprocess.run(
            [sys.executable, str(self.layout.app / "webbox.py"), "--help"],
            cwd=self.home, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--port", result.stdout)
        for asset in ("index.html", "site.css", "site.js", "downloads/360p-watermark.mp4"):
            self.assertEqual((self.layout.app / asset).read_bytes(),
                             (REPOSITORY / asset).read_bytes())

    def test_port_conflict_leaves_existing_configuration_untouched(self):
        self.manager.install()
        config_before = self.layout.config.read_bytes()
        plist_path = self.layout.plist(service.WEBBOX_LABEL)
        plist_before = plist_path.read_bytes()
        source_before = Path(self.configuration()["source"]).read_bytes()
        replacement = self.source_file("New selection.bin", b"replacement")
        self.launchctl.reset_mock()
        self.check_port.side_effect = service.ServiceError("Port 8767 is already in use")
        with self.assertRaisesRegex(RuntimeError, "8767"):
            self.manager.install(source=str(replacement), copy_source=True)
        self.assertEqual(self.layout.config.read_bytes(), config_before)
        self.assertEqual(plist_path.read_bytes(), plist_before)
        self.assertEqual(Path(self.configuration()["source"]).read_bytes(), source_before)
        self.launchctl.assert_not_called()

    def test_failed_health_check_never_reports_a_successful_install(self):
        self.ready.side_effect = service.ServiceError("Shared file could not be read")
        with self.assertRaisesRegex(RuntimeError, "could not be read"):
            self.manager.install()

    def test_unhealthy_update_restores_previous_app_configuration_and_source(self):
        self.manager.install()
        selected_before = Path(self.configuration()["source"])
        config_before = self.layout.config.read_bytes()
        plist_path = self.layout.plist(service.WEBBOX_LABEL)
        plist_before = plist_path.read_bytes()
        # Distinguish the existing installation from the new runtime being staged.
        (self.layout.app / "installed-version.txt").write_text("working version")
        replacement = self.source_file("Next video.mp4", b"replacement")
        self.loaded.side_effect = lambda label: (
            "pid = 4321" if label == service.WEBBOX_LABEL else None)
        self.ready.side_effect = service.ServiceError("New background source is unreadable")
        with self.assertRaisesRegex(RuntimeError, "unreadable"):
            self.manager.install(source=str(replacement), copy_source=True)
        self.assertEqual(self.layout.config.read_bytes(), config_before)
        self.assertEqual(plist_path.read_bytes(), plist_before)
        self.assertEqual((self.layout.app / "installed-version.txt").read_text(),
                         "working version")
        self.assertEqual(selected_before.read_bytes(),
                         (REPOSITORY / "downloads/360p-watermark.mp4").read_bytes())
        self.assertEqual(Path(self.configuration()["source"]), selected_before)

    def test_failed_restore_keeps_the_last_working_application(self):
        self.manager.install()
        previous_app = (self.layout.app / "webbox.py").read_bytes()
        previous_config = self.layout.config.read_bytes()
        replace = service.os.replace

        def blocked_app_destination(source, target):
            if Path(target) == self.layout.app:
                raise PermissionError("Cannot restore the application destination")
            return replace(source, target)

        with patch.object(service.os, "replace", side_effect=blocked_app_destination), \
                contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(PermissionError):
                self.manager.install()
        backups = list(self.layout.root.glob(".install-*/previous-app"))
        self.assertEqual(len(backups), 1)
        self.assertEqual((backups[0] / "webbox.py").read_bytes(), previous_app)
        self.assertEqual(self.layout.config.read_bytes(), previous_config)

    def test_uninstall_removes_only_our_agents_and_preserves_downloads(self):
        original = self.source_file()
        self.manager.install()
        selected = Path(self.configuration()["source"])
        unrelated = self.layout.agents / "com.example.keep-me.plist"
        unrelated.write_bytes(b"other application")
        self.manager.stop()
        self.assertTrue(self.layout.plist(service.WEBBOX_LABEL).exists())
        self.assertEqual(selected.read_bytes(), original.read_bytes())
        self.manager.uninstall()
        self.assertFalse(self.layout.plist(service.WEBBOX_LABEL).exists())
        self.assertEqual(unrelated.read_bytes(), b"other application")
        self.assertTrue((self.layout.app / "webbox.py").is_file())
        self.assertTrue(self.layout.logs.is_dir())
        self.assertEqual(selected.read_bytes(), original.read_bytes())

    def test_missing_source_does_not_change_working_installation(self):
        self.manager.install()
        config_before = self.layout.config.read_bytes()
        self.launchctl.reset_mock()
        with self.assertRaises((OSError, RuntimeError)):
            self.manager.install(source=str(self.home / "missing.mp4"))
        self.assertEqual(self.layout.config.read_bytes(), config_before)
        self.launchctl.assert_not_called()

    def test_readable_metadata_cannot_mask_a_denied_download(self):
        metadata = Mock(status=200)
        metadata.read.return_value = json.dumps({
            "available": True, "name": "video.mp4", "size": 14}).encode()
        inaccessible = Mock(status=503)
        inaccessible.read.return_value = b"Er"
        connections = [Mock(), Mock()]
        connections[0].getresponse.return_value = metadata
        connections[1].getresponse.return_value = inaccessible
        with patch.object(service.http.client, "HTTPConnection", side_effect=connections):
            with self.assertRaisesRegex(RuntimeError, "cannot read"):
                service.probe_webbox()
        for connection in connections:
            connection.close.assert_called_once()

    def test_empty_file_probe_omits_an_unsatisfiable_byte_range(self):
        metadata = Mock(status=200)
        metadata.read.return_value = json.dumps({
            "available": True, "name": "empty.bin", "size": 0}).encode()
        empty = Mock(status=200)
        empty.read.return_value = b""
        connections = [Mock(), Mock()]
        connections[0].getresponse.return_value = metadata
        connections[1].getresponse.return_value = empty
        with patch.object(service.http.client, "HTTPConnection", side_effect=connections):
            self.assertEqual(service.probe_webbox()["size"], 0)
        request = connections[1].request.call_args
        self.assertNotIn("Range", request.kwargs["headers"])


if __name__ == "__main__":
    unittest.main()
