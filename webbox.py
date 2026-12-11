"""Serve a single downloadable file or virtual tar archive on loopback."""

import argparse
import json
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import TCPServer
from urllib.parse import quote

from archive import build_download, stamp


DEFAULT_PORT = 8767
ROOT = Path(__file__).parent
VIDEO_NAME = "360p-watermark.mp4"
VIDEO_URL = "/downloads/" + VIDEO_NAME
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/site.css": ("site.css", "text/css; charset=utf-8"),
    "/site.js": ("site.js", "text/javascript; charset=utf-8"),
}
PAGE_ORIGINS = {"https://bradytachy.com", "https://bradytachy.github.io"}


class WebBoxServer(ThreadingHTTPServer):
    def server_bind(self):
        # HTTPServer normally resolves the bind address before listening. The
        # loopback-only server needs no DNS, which can stall macOS restarts.
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class Publication:
    """Share one immutable index across clients; hot-plug and edits refresh it."""

    def __init__(self, path):
        self.path = Path(path).expanduser().absolute() if path else None
        self.lock = threading.Lock()
        self.item = None
        self.root_stamp = None
        self.expires = 0

    def current(self):
        if self.path is None:
            return None
        with self.lock:
            key = stamp(self.path.lstat())
            if key != self.root_stamp or time.monotonic() >= self.expires:
                self.item = build_download(self.path)
                self.root_stamp = key
                self.expires = time.monotonic() + 60
            return self.item

    def invalidate(self):
        with self.lock:
            self.expires = 0


def byte_range(header, size):
    """Return exclusive bounds. Ignore unsupported units and multipart ranges."""
    match = re.fullmatch(r"bytes=([0-9]*)-([0-9]*)", header, re.IGNORECASE)
    if not match or not any(match.groups()):
        return 0, size, False
    first, last = match.groups()
    # All file offsets fit in fewer decimal digits than this. Avoid converting
    # arbitrarily long integers when a client sends an oversized bound.
    def number(digits):
        digits = digits.lstrip("0")
        return size + 1 if len(digits) > len(str(size)) else int(digits or "0")

    if first:
        start = number(first)
        stop = min(size, number(last) + 1) if last else size
    else:
        start = max(0, size - number(last))
        stop = size
    if start >= stop:
        raise ValueError("Unsatisfiable range")
    return start, stop, True


def disposition(name):
    safe = re.sub(r"[^a-zA-Z0-9._ -]", "_", name) or "download"
    encoded = quote(name, safe="", errors="replace")
    return f"""attachment; filename="{safe}"; filename*=UTF-8''{encoded}"""


class Handler(BaseHTTPRequestHandler):
    server_version = "WebBox"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = 60

    def _headers(self, status, kind, length, extra=()):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store, no-transform")
        self.send_header("X-Content-Type-Options", "nosniff")
        for name, value in extra:
            self.send_header(name, value)
        self.end_headers()

    def _message(self, status, message, extra=()):
        body = (message + "\n").encode()
        self._headers(status, "text/plain; charset=utf-8", len(body), extra)
        if self.command != "HEAD":
            self.wfile.write(body)

    def _status(self, item, status):
        data = {"available": False}
        if item is not None:
            data = {"available": True, "name": item.name, "size": item.size,
                    "files": item.file_count, "version": item.version}
        body = json.dumps(data).encode()
        headers = [("Vary", "Origin")]
        origin = self.headers.get("Origin")
        if origin in PAGE_ORIGINS:
            headers.append(("Access-Control-Allow-Origin", origin))
        self._headers(status, "application/json", len(body), headers)
        if self.command != "HEAD":
            self.wfile.write(body)

    def _download(self, item, version):
        if version and version != item.version:
            self._message(410, "This download has changed. Open the home page for the current file.")
            return
        tag = f'"{item.version}"'
        validators = (("Accept-Ranges", "bytes"), ("ETag", tag))
        if_match = self.headers.get("If-Match")
        if if_match and if_match != "*" and tag not in [t.strip() for t in if_match.split(",")]:
            self._message(412, "The shared file has changed.", validators)
            return
        start, stop, partial = 0, item.size, False
        requested = self.headers.get("Range")
        if self.command == "GET" and requested and self.headers.get("If-Range", tag) == tag:
            try:
                start, stop, partial = byte_range(requested.strip(), item.size)
            except ValueError:
                self._message(416, "Range unavailable.", validators + (("Content-Range", f"bytes */{item.size}"),))
                return

        extra = validators + (("Content-Disposition", disposition(item.name)),)
        if partial:
            extra += (("Content-Range", f"bytes {start}-{stop - 1}/{item.size}"),)
        if self.command == "HEAD":
            self._headers(200, "application/octet-stream", item.size, extra)
            return

        chunks = item.chunks(start, stop)
        try:
            # Catch missing media before committing the response when possible.
            first = next(chunks, b"")
        except OSError:
            self.server.publication.invalidate()
            self._message(503, "The shared file is unavailable.", (("Retry-After", "30"),))
            return
        try:
            self._headers(206 if partial else 200, "application/octet-stream", stop - start, extra)
            self.wfile.write(first)
            for data in chunks:
                self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except OSError:
            # The declared Content-Length lets the client detect a truncated
            # transfer if media changes or disconnects after headers were sent.
            self.server.publication.invalidate()
            self.close_connection = True
        finally:
            chunks.close()

    def do_GET(self):
        path = self.path.partition("?")[0]
        if path == VIDEO_URL:
            try:
                item = build_download(ROOT / "downloads" / VIDEO_NAME)
            except OSError:
                self._message(404, "The published video is missing.")
                return
            self._download(item, None)
            return
        if path in ASSETS:
            name, kind = ASSETS[path]
            body = (ROOT / name).read_bytes()
            self._headers(200, kind, len(body))
            if self.command != "HEAD":
                self.wfile.write(body)
            return
        route = re.fullmatch(r"/download(?:/([0-9a-f]{64}))?", path)
        if path != "/status" and not route:
            self._message(404, "Page not found.")
            return
        status = 200
        try:
            item = self.server.publication.current()
        except OSError:
            item, status = None, 503
        if path == "/status":
            self._status(item, status)
        elif item is None:
            self._message(503, "No download is available.", (("Retry-After", "30"),))
        else:
            self._download(item, route.group(1))

    do_HEAD = do_GET

    def _read_only(self):
        self.close_connection = True
        self._message(405, "Use GET or HEAD.", (("Allow", "GET, HEAD"), ("Connection", "close")))

    do_POST = do_PUT = do_PATCH = do_DELETE = _read_only


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", nargs="?", default=os.environ.get("WEBBOX_SOURCE", Path.home() / "Downloads" / VIDEO_NAME),
                        help="file or folder to share; defaults to the selected video in Downloads")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args()
    source = Publication(args.source)
    with WebBoxServer(("127.0.0.1", args.port), Handler) as server:
        server.publication = source
        print(f"WebBox: http://127.0.0.1:{server.server_port}/", flush=True)
        print(f"Source: {source.path or 'none selected'}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
