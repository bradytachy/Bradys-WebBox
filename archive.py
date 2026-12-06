"""A seekable download backed by one file or a folder of uncompressed tar members."""

import hashlib
import os
import stat
import sys
import tarfile
from bisect import bisect_right
from dataclasses import dataclass
from pathlib import Path


BLOCK = tarfile.BLOCKSIZE
READ_SIZE = 256 * 1024


def stamp(st):
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


@dataclass(frozen=True)
class DiskFile:
    path: Path
    identity: tuple

    def chunks(self, offset, length):
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(self.path, flags | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(fd, "rb") as stream:
            if stamp(os.fstat(fd)) != self.identity:
                raise OSError("The shared file changed")
            stream.seek(offset)
            while length:
                data = stream.read(min(length, READ_SIZE))
                if not data:
                    raise OSError("The shared file ended early")
                length -= len(data)
                if not length and stamp(os.fstat(fd)) != self.identity:
                    raise OSError("The shared file changed during the transfer")
                yield data


class Download:
    def __init__(self, name):
        self.name = name
        self.size = 0
        self.file_count = 0
        self.starts = []
        self.parts = []
        self._digest = hashlib.sha256(b"WebBox/1\0" + os.fsencode(name))

    @property
    def version(self):
        return self._digest.hexdigest()

    def _append(self, part, size):
        if size:
            self.starts.append(self.size)
            self.parts.append(part)
            self.size += size

    def add_bytes(self, data):
        self._digest.update(data)
        self._append(data, len(data))

    def add_file(self, path, st):
        # macOS can report the full size of an iCloud placeholder without
        # having its bytes on disk. A visitor must not trigger its download.
        if sys.platform == "darwin" and st.st_flags & 0x40000000:  # SF_DATALESS
            raise OSError("Download the source to the Mac before sharing it")
        identity = stamp(st)
        self._digest.update(repr(identity).encode("ascii"))
        self._append(DiskFile(path, identity), st.st_size)
        self.file_count += 1

    def chunks(self, start, stop):
        """Yield exactly [start, stop), seeking directly to the first part."""
        if not 0 <= start <= stop <= self.size:
            raise ValueError("Range outside the download")
        if start == stop:
            return
        index = bisect_right(self.starts, start) - 1
        while start < stop:
            base = self.starts[index]
            end = self.starts[index + 1] if index + 1 < len(self.starts) else self.size
            length = min(end, stop) - start
            offset = start - base
            part = self.parts[index]
            if isinstance(part, bytes):
                yield part[offset:offset + length]
            else:
                yield from part.chunks(offset, length)
            start += length
            index += 1


def _add_member(download, root, path, st):
    name = path.relative_to(root.parent).as_posix()
    info = tarfile.TarInfo(name)
    info.mtime = st.st_mtime_ns // 1_000_000_000
    is_dir = stat.S_ISDIR(st.st_mode)
    info.type = tarfile.DIRTYPE if is_dir else tarfile.REGTYPE
    info.mode = 0o755 if is_dir else 0o644
    info.size = 0 if is_dir else st.st_size
    download.add_bytes(info.tobuf(format=tarfile.PAX_FORMAT))
    if not is_dir:
        download.add_file(path, st)
        download.add_bytes(bytes(-st.st_size % BLOCK))


def build_download(source):
    root_stat = source.lstat()
    if stat.S_ISREG(root_stat.st_mode):
        download = Download(source.name)
        download.add_file(source, root_stat)
        return download
    if not stat.S_ISDIR(root_stat.st_mode):
        raise OSError("Choose a regular file or directory")

    download = Download(source.name + ".tar")

    def walk(directory, directory_stat):
        _add_member(download, source, directory, directory_stat)
        with os.scandir(directory) as entries:
            children = sorted(entries, key=lambda entry: entry.name)
        for entry in children:
            if entry.name.startswith("."):
                continue
            st = entry.stat(follow_symlinks=False)
            path = Path(entry.path)
            if stat.S_ISDIR(st.st_mode):
                walk(path, st)
            elif stat.S_ISREG(st.st_mode):
                _add_member(download, source, path, st)
        if stamp(directory.lstat()) != stamp(directory_stat):
            raise OSError("The shared folder changed during indexing")

    walk(source, root_stat)
    if not download.file_count:
        raise OSError("The shared folder is empty")
    download.add_bytes(bytes(BLOCK * 2))
    return download
