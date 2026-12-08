"""Shared helpers: limits, safe paths, safe file writes, external tools."""

import hashlib
import os
import shutil
import stat
import subprocess

CHUNK = 1 << 20


class LimitError(Exception):
    """A size, file-count or depth limit was reached."""


class FormatError(Exception):
    """The input is not what its header says, or is damaged."""


class Limits:
    def __init__(self, max_bytes=16 << 30, max_files=500_000,
                 max_file_bytes=8 << 30, max_depth=6):
        self.max_bytes = max_bytes
        self.max_files = max_files
        self.max_file_bytes = max_file_bytes
        self.max_depth = max_depth


class Context:
    """State for one run: output root, limits, notes, symlink records."""

    def __init__(self, outdir, limits=None, password_file=None,
                 recurse_all=False, builtin_only=False, log=None):
        self.out = os.path.realpath(outdir)
        self.limits = limits or Limits()
        self.password_file = password_file
        self.recurse_all = recurse_all
        self.builtin_only = builtin_only
        self.bytes_written = 0
        self.files_written = 0
        self.notes = []
        self.missing_tools = {}
        self.used_tools = set()
        self.log = log or (lambda msg: None)

    # -- bookkeeping ---------------------------------------------------
    def note(self, msg):
        if msg not in self.notes:
            self.notes.append(msg)

    def charge(self, nbytes=0, nfiles=0):
        self.bytes_written += nbytes
        self.files_written += nfiles
        if self.bytes_written > self.limits.max_bytes:
            raise LimitError("output size limit reached (%d bytes); raise --max-bytes"
                             % self.limits.max_bytes)
        if self.files_written > self.limits.max_files:
            raise LimitError("file count limit reached (%d files); raise --max-files"
                             % self.limits.max_files)

    def rel(self, path):
        return os.path.relpath(path, self.out).replace(os.sep, "/")

    def inside(self, path):
        real = os.path.realpath(path)
        return real == self.out or real.startswith(self.out + os.sep)

    # -- external tools ------------------------------------------------
    def tool(self, name, why):
        """Return the path of an external tool, or None (and remember why it was wanted)."""
        if self.builtin_only:
            return None
        path = shutil.which(name)
        if path is None:
            self.missing_tools.setdefault(name, why)
        return path

    def run(self, argv, timeout=3600, stdin=None):
        """Run an external tool (never anything from the input). Returns CompletedProcess."""
        self.used_tools.add(os.path.basename(argv[0]))
        return subprocess.run(argv, stdin=stdin if stdin is not None else subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=timeout, check=False)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(CHUNK)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def clean_parts(name):
    """Split an archive member name into safe parts, or None if it must be refused."""
    if not isinstance(name, str):
        try:
            name = name.decode("utf-8", "surrogateescape")
        except Exception:
            return None
    name = name.replace("\\", "/")
    parts = []
    for p in name.split("/"):
        if p in ("", "."):
            continue
        if p == ".." or "\x00" in p or len(p.encode("utf-8", "surrogateescape")) > 255:
            return None
        parts.append(p)
    return parts or None


def safe_path(root, name):
    """Return root/name if it stays inside root and crosses no symlink; else None.

    Absolute names are made relative. Names with '..' are refused outright.
    """
    parts = clean_parts(name)
    if parts is None:
        return None
    real_root = os.path.realpath(root)
    cur = real_root
    for p in parts[:-1]:
        cur = os.path.join(cur, p)
        if os.path.islink(cur):
            return None
        if os.path.exists(cur) and not os.path.isdir(cur):
            return None
    path = os.path.join(real_root, *parts)
    if os.path.islink(path):
        return None
    if os.path.commonpath([real_root, os.path.abspath(path)]) != real_root:
        return None
    return path


def make_dirs(ctx, path):
    if not ctx.inside(path):
        raise FormatError("refusing to create a directory outside the output: %s" % path)
    if os.path.isdir(path) and not os.path.islink(path):
        return
    os.makedirs(path, exist_ok=True)


def open_new(ctx, path, mode=0o644):
    """Create path for writing (replacing a regular file), never through a symlink."""
    if not ctx.inside(os.path.dirname(path)):
        raise FormatError("refusing to write outside the output: %s" % path)
    make_dirs(ctx, os.path.dirname(path))
    if os.path.lexists(path):
        if os.path.islink(path) or not os.path.isfile(path):
            raise FormatError("refusing to replace a non-regular file: %s" % path)
        os.unlink(path)
    mode &= 0o755  # never setuid/setgid/sticky
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
                 mode | 0o600)
    ctx.charge(nfiles=1)
    return os.fdopen(fd, "wb")


def copy_stream(ctx, src, dst, size=None):
    """Copy src to dst (file objects), at most `size` bytes if given, charging the budget."""
    done = 0
    while True:
        want = CHUNK if size is None else min(CHUNK, size - done)
        if want <= 0:
            break
        b = src.read(want)
        if not b:
            break
        done += len(b)
        if done > ctx.limits.max_file_bytes:
            raise LimitError("single file size limit reached (%d bytes); raise --max-file-bytes"
                             % ctx.limits.max_file_bytes)
        ctx.charge(nbytes=len(b))
        dst.write(b)
    return done


def write_bytes(ctx, path, data, mode=0o644):
    with open_new(ctx, path, mode) as f:
        if len(data) > ctx.limits.max_file_bytes:
            raise LimitError("single file size limit reached")
        ctx.charge(nbytes=len(data))
        f.write(data)


def copy_range(ctx, src_path, offset, length, dst_path):
    with open(src_path, "rb") as src, open_new(ctx, dst_path) as dst:
        src.seek(offset)
        return copy_stream(ctx, src, dst, length)


def unique_dir(path):
    """path if free, else path-2, path-3, ..."""
    if not os.path.lexists(path):
        return path
    n = 2
    while os.path.lexists("%s-%d" % (path, n)):
        n += 1
    return "%s-%d" % (path, n)


def sanitize_tree(ctx, root, symlinks):
    """After an external tool wrote into root: drop symlinks (recording them),
    special files and setuid bits; make everything readable; charge the budget.
    Returns the number of special files removed."""
    removed = 0
    nbytes = 0
    nfiles = 0
    real_root = os.path.realpath(root)
    for dirpath, dirnames, filenames in os.walk(real_root, topdown=True, followlinks=False):
        try:
            os.chmod(dirpath, 0o755)
        except OSError:
            pass
        for name in list(dirnames) + filenames:
            p = os.path.join(dirpath, name)
            try:
                st = os.lstat(p)
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode):
                try:
                    target = os.readlink(p)
                except OSError:
                    target = ""
                symlinks.append((os.path.relpath(p, real_root).replace(os.sep, "/"), target))
                os.unlink(p)
                if name in dirnames:
                    dirnames.remove(name)
            elif stat.S_ISDIR(st.st_mode):
                continue
            elif stat.S_ISREG(st.st_mode):
                os.chmod(p, (st.st_mode & 0o755) | 0o600)
                nbytes += st.st_size
                nfiles += 1
            else:
                os.unlink(p)
                removed += 1
    ctx.charge(nbytes=nbytes, nfiles=nfiles)
    return removed


def read_head(path, n=65536):
    with open(path, "rb") as f:
        return f.read(n)


def read_at(path, offset, n):
    with open(path, "rb") as f:
        f.seek(offset)
        return f.read(n)


def human(n):
    for unit in ("B", "KiB", "MiB", "GiB"):
        if n < 1024 or unit == "GiB":
            return ("%d %s" % (n, unit)) if unit == "B" else ("%.1f %s" % (n, unit))
        n /= 1024.0
    return str(n)
