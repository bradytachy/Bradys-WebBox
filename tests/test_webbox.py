import http.client
import io
import json
import os
import socket
import tarfile
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from archive import build_download
from webbox import Handler, Publication, ROOT, VIDEO_NAME, VIDEO_URL, WebBoxServer


class QuietHandler(Handler):
    def log_message(self, *args):
        pass


class WebBoxTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "Collection"
        self.root.mkdir()
        self.source = Publication(self.root)

    def request(self, method, path, headers=None):
        # Exercise http.client and the real HTTP handler without needing a port.
        client, peer = socket.socketpair()
        client.settimeout(10)
        host = SimpleNamespace(publication=self.source)
        conn = http.client.HTTPConnection("localhost")
        with peer:
            thread = threading.Thread(target=QuietHandler, args=(peer, ("local", 0), host))
            thread.start()
            try:
                conn.sock = client
                conn.request(method, path, headers={"Connection": "close", **(headers or {})})
                response = conn.getresponse()
                return response.status, response.headers, response.read()
            finally:
                conn.close()
                thread.join(10)

    def test_protect_private_selections_and_nested_exports(self):
        (self.root / "public.txt").write_bytes(b"ok")
        nested = self.root / "photos"
        nested.mkdir()
        for name in ("credentials.json", "server.PEM", "backup.sql.gz", "secrets.yaml",
                     "passwords.csv", "id_ed25519", "bitwarden_export.json"):
            with self.subTest(name=name):
                item = nested / name
                item.write_bytes(b"fixture")
                with self.assertRaises(OSError):
                    build_download(item)
                with self.assertRaises(OSError):
                    build_download(self.root)
                item.unlink()
        self.assertEqual(build_download(self.root).file_count, 1)
        hidden = self.root / ".env"
        hidden.write_bytes(b"fixture")
        with self.assertRaises(OSError):
            build_download(hidden)
        self.assertEqual(build_download(self.root).file_count, 1)

    def test_reject_bulk_selection_and_hard_links(self):
        with patch.object(Path, "home", return_value=self.root):
            with self.assertRaises(OSError):
                build_download(self.root)
        broad = self.root / "Downloads"
        broad.mkdir()
        data = broad / "clip.mp4"
        data.write_bytes(b"video")
        with self.assertRaises(OSError):
            build_download(broad)
        self.assertEqual(build_download(data).file_count, 1)
        os.link(data, self.root / "second.mp4")
        with self.assertRaises(OSError):
            build_download(data)

    def test_unset_and_missing_sources(self):
        self.source = Publication(None)
        self.assertIn(('href=".' + VIDEO_URL + '" download').encode(), self.request("GET", "/")[2])
        self.assertEqual(json.loads(self.request("GET", "/status")[2]), {"available": False})
        self.assertEqual(self.request("GET", "/download")[0], 503)
        self.source = Publication(self.root / "missing")
        self.assertEqual(self.request("GET", "/status")[0], 503)

    def test_loopback_server_starts_when_name_resolution_is_unavailable(self):
        # A native macOS trace showed HTTPServer blocked in gethostbyaddr.
        # Startup and serving a real request must work without that resolver.
        with patch("socket.getfqdn", side_effect=AssertionError("DNS must not be used")):
            with WebBoxServer(("127.0.0.1", 0), QuietHandler) as server:
                server.publication = Publication(None)
                thread = threading.Thread(target=server.handle_request)
                thread.start()
                connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
                try:
                    connection.request("GET", "/status", headers={"Connection": "close"})
                    response = connection.getresponse()
                    self.assertEqual(response.status, 200)
                    self.assertEqual(json.loads(response.read()), {"available": False})
                finally:
                    connection.close()
                    thread.join(5)

    def test_published_video_stays_downloadable_without_a_mac_source(self):
        self.source = Publication(None)
        data = (ROOT / "downloads" / VIDEO_NAME).read_bytes()
        status, headers, body = self.request("GET", VIDEO_URL)
        self.assertEqual((status, body, int(headers["Content-Length"])), (200, data, len(data)))
        self.assertIn(VIDEO_NAME, headers["Content-Disposition"])
        self.assertEqual(self.request("GET", VIDEO_URL, {"Range": "bytes=-23"})[2], data[-23:])

    def test_archive_and_boundary_resume(self):
        nested = self.root / "system"
        nested.mkdir()
        payload = bytes(range(256)) * 39
        long_name = "é" * 60 + ".bin"
        (nested / long_name).write_bytes(payload)
        (nested / "empty").touch()
        (self.root / ".private").write_bytes(b"hidden")
        (self.root / "outside").symlink_to(self.root.parent, target_is_directory=True)
        status, headers, info = self.request("GET", "/status", {"Origin": "https://bradytachy.com"})
        meta = json.loads(info)
        self.assertEqual((status, meta["files"], meta["name"]), (200, 2, "Collection.tar"))
        self.assertEqual(headers["Access-Control-Allow-Origin"], "https://bradytachy.com")
        self.assertIsNone(self.request("GET", "/status", {"Origin": "https://example.org"})[1]["Access-Control-Allow-Origin"])
        url = "/download/" + meta["version"]
        status, headers, whole = self.request("GET", url)
        self.assertEqual((status, len(whole)), (200, meta["size"]))
        self.assertIn("attachment;", headers["Content-Disposition"])
        with tarfile.open(fileobj=io.BytesIO(whole)) as archive:
            self.assertEqual(set(archive.getnames()), {"Collection", "Collection/system",
                             "Collection/system/empty", "Collection/system/" + long_name})
            self.assertEqual(archive.extractfile("Collection/system/" + long_name).read(), payload)
        for spec, expected in (("17-1011", whole[17:1012]), ("790-", whole[790:]),
                               ("-89", whole[-89:]), ("0-0", whole[:1])):
            status, headers, part = self.request("GET", url, {"Range": "bytes=" + spec})
            self.assertEqual((status, part, int(headers["Content-Length"])), (206, expected, len(expected)))
        status, headers, body = self.request("HEAD", url)
        self.assertEqual((status, headers["Accept-Ranges"], int(headers["Content-Length"]), body),
                         (200, "bytes", len(whole), b""))
        self.assertEqual(self.request("GET", url, {"Range": "bytes=-0"})[0], 416)
        self.assertEqual(self.request("GET", url, {"Range": f"bytes={len(whole)}-"})[1]["Content-Range"],
                         f"bytes */{len(whole)}")
        (nested / long_name).write_bytes(b"replacement")
        self.source.invalidate()
        self.assertEqual(self.request("GET", url, {"Range": "bytes=100-"})[0], 410)

    def test_raw_file_validators_and_read_only_routes(self):
        file = self.root / 'the "file" é.bin'
        file.write_bytes(b"12345678")
        self.source = Publication(file)
        status, headers, body = self.request("GET", "/download")
        self.assertEqual((status, body), (200, b"12345678"))
        self.assertIn("%22file%22%20%C3%A9.bin", headers["Content-Disposition"])
        self.assertEqual(self.request("GET", "/download", {"Range": "bytes=-2", "If-Range": headers["ETag"]})[2], b"78")
        self.assertEqual(self.request("GET", "/download", {"Range": "bytes=-2", "If-Range": '"old"'})[0], 200)
        self.assertEqual(self.request("GET", "/download", {"If-Match": '"old"'})[0], 412)
        for path in ("/files", "/../LICENSE", "/LICENSE", "/LandD2.mkv"):
            self.assertEqual(self.request("GET", path)[0], 404)
        self.assertEqual(self.request("POST", "/download")[0], 405)
        file.write_bytes(b"")
        self.assertEqual(self.request("GET", "/download")[2], b"")
        self.assertEqual(self.request("GET", "/download", {"Range": "bytes=0-"})[0], 416)

    def test_snapshot_refuses_to_mix_changed_files(self):
        file = self.root / "item.bin"
        file.write_bytes(b"old")
        snapshot = build_download(file)
        replacement = self.root / "next.bin"
        replacement.write_bytes(b"new")
        os.replace(replacement, file)
        with self.assertRaises(OSError):
            list(snapshot.chunks(1, 3))


if __name__ == "__main__":
    unittest.main()
