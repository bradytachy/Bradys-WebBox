"""Install and manage WebBox's per-user macOS background services."""

import argparse
import http.client
import json
import os
import plistlib
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from archive import build_download


WEBBOX_LABEL = "com.bradytachy.webbox"
CADDY_LABEL = WEBBOX_LABEL + ".caddy"
VIDEO_NAME = "360p-watermark.mp4"
RUNTIME_FILES = (
    "webbox.py", "archive.py", "index.html", "site.css", "site.js",
    "downloads/" + VIDEO_NAME, "webbox_service.py", "WebBox-Service.command",
    "Install-WebBox-Service.command", "Caddyfile",
)


class ServiceError(RuntimeError):
    pass


@dataclass(frozen=True)
class Layout:
    home: Path

    @property
    def root(self):
        return self.home / "Library" / "Application Support" / "Bradys-WebBox"

    @property
    def app(self):
        return self.root / "app"

    @property
    def shared(self):
        return self.root / "shared"

    @property
    def config(self):
        return self.root / "service.json"

    @property
    def logs(self):
        return self.home / "Library" / "Logs" / "Bradys-WebBox"

    @property
    def agents(self):
        return self.home / "Library" / "LaunchAgents"

    def plist(self, label):
        return self.agents / (label + ".plist")


def _base_plist(layout, label, arguments):
    name = "caddy" if label == CADDY_LABEL else "webbox"
    return {
        "Label": label,
        "ProgramArguments": arguments,
        "WorkingDirectory": str(layout.app),
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 10,
        "StandardOutPath": str(layout.logs / (name + ".log")),
        "StandardErrorPath": str(layout.logs / (name + ".error.log")),
    }


def webbox_plist(layout, python, source):
    result = _base_plist(layout, WEBBOX_LABEL, [
        "/usr/bin/caffeinate", "-i", str(python), "-u", str(layout.app / "webbox.py"),
    ])
    result["EnvironmentVariables"] = {
        "WEBBOX_SOURCE": str(source), "PYTHONUNBUFFERED": "1",
    }
    return result


def caddy_plist(layout, executable):
    result = _base_plist(layout, CADDY_LABEL, [
        str(executable), "run", "--config", str(layout.app / "Caddyfile"),
        "--adapter", "caddyfile",
    ])
    result["EnvironmentVariables"] = {
        "XDG_DATA_HOME": str(layout.root / "caddy" / "data"),
        "XDG_CONFIG_HOME": str(layout.root / "caddy" / "config"),
    }
    return result


def domain():
    return "gui/" + str(os.getuid())


def launchctl(*arguments, check=True):
    result = subprocess.run(["/bin/launchctl", *arguments], capture_output=True, text=True)
    if check and result.returncode:
        detail = (result.stderr or result.stdout).strip()
        raise ServiceError("launchctl " + " ".join(arguments[:2]) + ": " + detail)
    return result


def loaded(label):
    result = launchctl("print", domain() + "/" + label, check=False)
    return result.stdout if result.returncode == 0 else None


def service_pid(label):
    match = re.search(r"^\s*pid = (\d+)\s*$", loaded(label) or "", re.MULTILINE)
    return int(match.group(1)) if match else None


def _descends_from(pid, ancestor):
    for _ in range(12):
        if pid == ancestor:
            return True
        result = subprocess.run(["/bin/ps", "-o", "ppid=", "-p", str(pid)],
                                capture_output=True, text=True)
        try:
            pid = int(result.stdout.strip())
        except ValueError:
            return False
        if pid <= 1:
            return False
    return False


def listening_pids(port):
    result = subprocess.run(["/usr/sbin/lsof", "-nP", "-t", "-iTCP:" + str(port),
                             "-sTCP:LISTEN"], capture_output=True, text=True)
    return {int(line) for line in result.stdout.splitlines() if line.isdigit()}


def owns_listener(port, label):
    listeners = listening_pids(port)
    own_pid = service_pid(label)
    return bool(listeners and own_pid and all(_descends_from(pid, own_pid) for pid in listeners))


def check_port(port, label):
    """Refuse an unrelated listener, including another manually started WebBox."""
    listeners = listening_pids(port)
    own_pid = service_pid(label)
    if listeners and own_pid and all(_descends_from(pid, own_pid) for pid in listeners):
        return
    # A bind also detects listeners that lsof cannot inspect (for example root).
    try:
        with socket.socket() as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind(("0.0.0.0", port))
    except OSError as error:
        if error.errno not in (13, 48, 98):
            raise
        raise ServiceError(
            "Port %s is already in use or unavailable. Stop the existing manual "
            "WebBox/Caddy process or service, then run the installer again. "
            "No unrelated process was stopped." % port
        ) from error
    if listeners:
        raise ServiceError("Port %s has a listener outside this WebBox service." % port)


def probe_webbox(source=None):
    """Check metadata and read a byte: metadata alone misses Downloads consent."""
    expected_download = build_download(Path(source)) if source is not None else None
    connection = http.client.HTTPConnection("127.0.0.1", 8767, timeout=2)
    try:
        connection.request("GET", "/status", headers={"Connection": "close"})
        response = connection.getresponse()
        body = response.read(65536)
        if response.status != 200:
            raise ServiceError("WebBox source is unavailable (HTTP %s)." % response.status)
        data = json.loads(body)
        if data.get("available") is not True or not isinstance(data.get("size"), int):
            raise ServiceError("WebBox has no readable download selected.")
        if expected_download and (data.get("version"), data.get("name"), data["size"]) != (
                expected_download.version, expected_download.name, expected_download.size):
            raise ServiceError("The running WebBox is not serving the selected file version.")
    finally:
        connection.close()
    connection = http.client.HTTPConnection("127.0.0.1", 8767, timeout=2)
    try:
        # A tar header is readable even if its backing file is not. Probe a
        # real file byte when sharing a folder; empty files need no Range.
        offset = 0
        if expected_download:
            offset = next((start for start, part in zip(expected_download.starts, expected_download.parts)
                           if not isinstance(part, bytes)), 0)
        headers = {"Connection": "close"}
        if data["size"]:
            headers["Range"] = "bytes=%s-%s" % (offset, offset)
        connection.request("GET", "/download", headers=headers)
        response = connection.getresponse()
        body = response.read(2)
        expected = (206, 1) if data["size"] else (200, 0)
        if (response.status, len(body)) != expected:
            raise ServiceError("WebBox cannot read the download (HTTP %s)." % response.status)
    finally:
        connection.close()
    return data


def wait_ready(layout, with_caddy=False, timeout=20):
    deadline = time.monotonic() + timeout
    last_error = "The process has not started."
    source = json.loads(layout.config.read_text())["source"]
    while True:
        try:
            if not owns_listener(8767, WEBBOX_LABEL):
                raise ServiceError("The WebBox background process has not opened its local port.")
            data = probe_webbox(source)
            if with_caddy and not all(owns_listener(port, CADDY_LABEL) for port in (80, 443, 2019)):
                raise ServiceError("The Caddy background process has not opened its HTTP, HTTPS and admin ports.")
            return data
        except (OSError, ValueError, http.client.HTTPException, ServiceError) as error:
            last_error = str(error)
        if time.monotonic() >= deadline:
            raise ServiceError(
                last_error + " Check logs in " + str(layout.logs) +
                ". For a protected-folder file, rerun install with --copy-source."
            )
        time.sleep(0.5)


def atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix="." + path.name, dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def validate_source(source):
    source = Path(source).expanduser().absolute()
    if source.is_symlink():
        raise ServiceError("Select the original file or folder rather than a symbolic link.")
    try:
        if source.is_file():
            with source.open("rb") as stream:
                stream.read(1)
        elif not source.is_dir():
            raise ServiceError("The selected source is not a regular file or folder.")
        # Validate the entire publication before copying files or touching a service.
        build_download(source)
    except OSError as error:
        raise ServiceError("Cannot publish this selection. Use a readable, dedicated public file or folder.") from error
    return source


class Manager:
    def __init__(self, layout=None, repository=None):
        self.layout = layout or Layout(Path.home())
        self.repository = Path(repository) if repository else Path(__file__).absolute().parent

    def settings(self):
        if not self.layout.config.exists():
            return {}
        try:
            value = json.loads(self.layout.config.read_text())
            if not isinstance(value, dict):
                raise ValueError("expected an object")
            return value
        except (OSError, ValueError) as error:
            raise ServiceError("Cannot read " + str(self.layout.config) + ": " + str(error)) from error

    def _labels(self):
        return [WEBBOX_LABEL] + ([CADDY_LABEL] if self.settings().get("caddy") else [])

    def _bootout(self, label):
        if loaded(label) is not None:
            launchctl("bootout", domain() + "/" + label)

    def _bootstrap(self, label):
        launchctl("enable", domain() + "/" + label)
        if loaded(label) is None:
            launchctl("bootstrap", domain(), str(self.layout.plist(label)))
        # Registration can succeed without starting a recently unloaded job.
        # Without -k, kickstart leaves an already-running process undisturbed.
        launchctl("kickstart", domain() + "/" + label)

    def install(self, source=None, copy_source=False, with_caddy=False):
        layout = self.layout
        previous = self.settings()
        if source is None and copy_source:
            raise ServiceError("--copy-source needs an explicit file path.")
        if source is None and previous.get("source"):
            source = previous["source"]
            copied = previous.get("copied_source", False)
            original = previous.get("original_source")
        elif source is None:
            candidate = layout.home / "Downloads" / VIDEO_NAME
            source = candidate if candidate.exists() else self.repository / "downloads" / VIDEO_NAME
            copy_source, copied, original = True, True, str(source)
        else:
            copied, original = copy_source, str(Path(source).expanduser().absolute())
        source = validate_source(source)
        if copy_source and not source.is_file():
            raise ServiceError("--copy-source accepts one regular file. A folder is served in place.")
        executable = previous.get("caddy")
        if with_caddy or executable:
            executable = next((candidate for candidate in (
                shutil.which("caddy"), executable, "/opt/homebrew/bin/caddy", "/usr/local/bin/caddy")
                if candidate and os.access(candidate, os.X_OK)), None)
            if not executable or not os.access(executable, os.X_OK):
                raise ServiceError("Caddy was not found. Install it with brew install caddy, then retry --with-caddy.")
        for name in RUNTIME_FILES:
            if not (self.repository / name).is_file():
                raise ServiceError("The WebBox download is incomplete: missing " + name)
        # All listener/source checks happen before changing the installed files.
        check_port(8767, WEBBOX_LABEL)
        if executable:
            for port in (80, 443, 2019):
                check_port(port, CADDY_LABEL)
        launchctl("print", domain())
        layout.root.mkdir(parents=True, exist_ok=True)
        layout.logs.mkdir(parents=True, exist_ok=True)
        layout.agents.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=".install-", dir=layout.root))
        backup = staging / "previous-app"
        app = staging / "app"
        app.mkdir()
        saved = {path: path.read_bytes() if path.exists() else None for path in
                 (layout.config, layout.plist(WEBBOX_LABEL), layout.plist(CADDY_LABEL))}
        running = [label for label in (WEBBOX_LABEL, CADDY_LABEL) if loaded(label) is not None]
        switched = False
        completed = False
        try:
            for name in RUNTIME_FILES:
                target = app / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(self.repository / name, target)
                if name.endswith(".command"):
                    target.chmod(0o755)
            if copy_source:
                # A separate slot makes updates reversible and never replaces an
                # original file or changes the source of an active download.
                layout.shared.mkdir(parents=True, exist_ok=True)
                slot = Path(tempfile.mkdtemp(prefix="item-", dir=layout.shared))
                target = slot / source.name
                shutil.copy2(source, target)
                source = target
            python = os.path.abspath(sys.executable)
            settings = {"source": str(source), "python": python, "caddy": executable,
                        "copied_source": copied, "original_source": original}
            plists = {WEBBOX_LABEL: webbox_plist(layout, python, source)}
            if executable:
                plists[CADDY_LABEL] = caddy_plist(layout, executable)
                environment = dict(os.environ, **plists[CADDY_LABEL]["EnvironmentVariables"])
                result = subprocess.run([executable, "validate", "--config", str(app / "Caddyfile"),
                                         "--adapter", "caddyfile"], capture_output=True, text=True,
                                        env=environment)
                if result.returncode:
                    raise ServiceError("Caddy configuration failed: " + result.stderr.strip())
            for label in (CADDY_LABEL, WEBBOX_LABEL):
                self._bootout(label)
            if layout.app.exists():
                os.replace(layout.app, backup)
            try:
                os.replace(app, layout.app)
            except Exception:
                if backup.exists():
                    os.replace(backup, layout.app)
                raise
            switched = True
            for label, value in plists.items():
                atomic_write(layout.plist(label), plistlib.dumps(value))
            atomic_write(layout.config, (json.dumps(settings, indent=2) + "\n").encode())
            for label in plists:
                self._bootstrap(label)
            data = wait_ready(layout, with_caddy=bool(executable))
            completed = True
        except Exception:
            if switched:
                for label in (CADDY_LABEL, WEBBOX_LABEL):
                    try:
                        self._bootout(label)
                    except ServiceError:
                        pass
                if layout.app.exists():
                    shutil.rmtree(layout.app)
                if backup.exists():
                    os.replace(backup, layout.app)
                for path, content in saved.items():
                    if content is None:
                        path.unlink(missing_ok=True)
                    else:
                        atomic_write(path, content)
            for label in running:
                try:
                    self._bootstrap(label)
                except ServiceError as error:
                    print("Previous service could not restart: " + str(error), file=sys.stderr)
            raise
        finally:
            if backup.exists() and not completed:
                print("The previous application was preserved at " + str(backup) +
                      ". Restore it before removing this backup.", file=sys.stderr)
            else:
                shutil.rmtree(staging, ignore_errors=True)
        print("WebBox is running in the background: http://127.0.0.1:8767/")
        print("Download: " + data["name"] + " (" + str(data["size"]) + " bytes)")
        print("Source: " + str(source))
        print("Starts when you log in and restarts if it exits. You can close Terminal.")
        if executable:
            print("Caddy is running in the background. Public HTTPS still depends on DNS, ports and certificate issuance.")
        else:
            print("Caddy is not managed. To include the HTTPS proxy, rerun install --with-caddy.")

    def start(self):
        settings = self.settings()
        if not settings or not self.layout.plist(WEBBOX_LABEL).exists():
            raise ServiceError("WebBox is not installed. Run Install-WebBox-Service.command first.")
        validate_source(settings["source"])
        check_port(8767, WEBBOX_LABEL)
        if settings.get("caddy"):
            for port in (80, 443, 2019):
                check_port(port, CADDY_LABEL)
        for label in self._labels():
            self._bootstrap(label)
        wait_ready(self.layout, with_caddy=bool(settings.get("caddy")))
        print("WebBox is running in the background: http://127.0.0.1:8767/")

    def stop(self):
        for label in (CADDY_LABEL, WEBBOX_LABEL):
            self._bootout(label)
        print("WebBox services stopped. They will start again at your next login.")

    def restart(self):
        self.stop()
        self.start()

    def status(self):
        settings = self.settings()
        if not settings or not self.layout.plist(WEBBOX_LABEL).exists():
            print("WebBox background service is not installed.")
            return False
        healthy = owns_listener(8767, WEBBOX_LABEL)
        print("WebBox: " + ("running" if healthy else "stopped or waiting to restart"))
        print("Source: " + str(settings.get("source")))
        if healthy:
            try:
                data = probe_webbox(settings["source"])
                print("Download ready: " + data["name"] + " (" + str(data["size"]) + " bytes)")
            except (OSError, ValueError, http.client.HTTPException, ServiceError) as error:
                print("Download check failed: " + str(error))
                healthy = False
        if settings.get("caddy"):
            caddy_running = all(owns_listener(port, CADDY_LABEL) for port in (80, 443, 2019))
            print("Caddy: " + ("running" if caddy_running else "stopped or waiting to restart"))
            healthy = healthy and caddy_running
        print("Logs: " + str(self.layout.logs))
        return healthy

    def uninstall(self):
        self.stop()
        for label in (WEBBOX_LABEL, CADDY_LABEL):
            self.layout.plist(label).unlink(missing_ok=True)
        print("Automatic startup removed. Shared files, app files, settings and logs were retained.")

    def logs(self):
        for name in ("webbox.log", "webbox.error.log", "caddy.log", "caddy.error.log"):
            path = self.layout.logs / name
            if path.exists():
                print("\n" + str(path))
                with path.open("rb") as stream:
                    stream.seek(max(0, path.stat().st_size - 16000))
                    print("\n".join(stream.read().decode(errors="replace").splitlines()[-60:]))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    install = commands.add_parser("install", help="install or update and start the service")
    install.add_argument("source", nargs="?", help="one file or folder; omit to preserve the installed selection")
    install.add_argument("--copy-source", action="store_true", help="copy the selected regular file into WebBox's own folder")
    install.add_argument("--with-caddy", action="store_true", help="also manage an installed Caddy as a user service")
    for action in ("status", "start", "stop", "restart", "uninstall", "logs"):
        commands.add_parser(action)
    args = parser.parse_args(argv)
    try:
        if sys.platform != "darwin":
            raise ServiceError("These background services require macOS.")
        if os.getuid() == 0:
            raise ServiceError("Run this as your normal Mac user, without sudo.")
        manager = Manager()
        if args.action == "install":
            manager.install(args.source, args.copy_source, args.with_caddy)
        elif args.action == "status":
            return 0 if manager.status() else 1
        else:
            getattr(manager, args.action)()
        return 0
    except (OSError, ServiceError) as error:
        print("WebBox: " + str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
