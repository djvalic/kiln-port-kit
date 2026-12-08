"""ext2/3/4 extraction through debugfs, driven file by file.

debugfs's own `rdump` creates symlinks while it writes, so a crafted image
could make it write through a symlink to outside the output. Here debugfs
only lists directories (`ls -p <inode>`) and dumps single inodes to work
files whose names kiln-unpack chooses; kiln-unpack then moves each file to
its checked place. Symlinks are recorded, never created.
"""

import os
import re
import shutil
import stat

from .util import FormatError, LimitError, make_dirs, safe_path

BATCH = 2000
_CMD = re.compile(r"^debugfs: (\w+) .*<(\d+)>")
_ENTRY = re.compile(r"^/(\d+)/([0-7]+)/\d+/\d+/(.*)/(\d*)/$")
_FAST = re.compile(r'^Fast link dest: "(.*)"$')


def _batch(ctx, exe, image, work, cmds):
    """Run debugfs on a list of commands; return {inode: [output lines]} per command."""
    cf = os.path.join(work, "cmds")
    with open(cf, "w", encoding="utf-8") as f:
        f.write("\n".join(cmds) + "\n")
    r = ctx.run([exe, "-f", cf, image], timeout=7200)
    os.unlink(cf)
    out = {}
    cur = None
    for ln in r.stdout.decode("utf-8", "surrogateescape").splitlines():
        m = _CMD.match(ln)
        if m:
            cur = out.setdefault(int(m.group(2)), [])
            continue
        if cur is not None:
            cur.append(ln)
    return out


def extract(ctx, exe, image, dest, symlinks):
    make_dirs(ctx, dest)
    work = dest + ".work"
    if os.path.lexists(work):
        raise FormatError("work directory already exists: %s" % work)
    make_dirs(ctx, work)
    if '"' in work:
        raise FormatError("output path must not contain a double quote")
    counts = {"files": 0, "dirs": 0, "symlinks": 0, "skipped_special": 0, "refused": 0}
    try:
        files = []   # (inode, rel, size, mode)
        links = []   # (inode, rel)
        level = [(2, "")]
        seen = {2}
        depth = 0
        planned = 0
        while level:
            depth += 1
            if depth > 128:
                raise FormatError("ext: directory tree too deep")
            nxt = []
            for i in range(0, len(level), BATCH):
                chunk = level[i:i + BATCH]
                res = _batch(ctx, exe, image, work, ["ls -p <%d>" % ino for ino, _ in chunk])
                for ino, rel in chunk:
                    for ln in res.get(ino, []):
                        m = _ENTRY.match(ln)
                        if not m:
                            continue
                        cino, mode, name = int(m.group(1)), int(m.group(2), 8), m.group(3)
                        if name in (".", "..") or cino == 0:
                            continue
                        child = rel + "/" + name if rel else name
                        target = safe_path(dest, child)
                        if target is None:
                            counts["refused"] += 1
                            ctx.note("ext: refused unsafe name %r" % child)
                            continue
                        if stat.S_ISDIR(mode):
                            if cino in seen:
                                continue
                            seen.add(cino)
                            make_dirs(ctx, target)
                            counts["dirs"] += 1
                            nxt.append((cino, child))
                        elif stat.S_ISREG(mode):
                            size = int(m.group(4) or 0)
                            if size > ctx.limits.max_file_bytes:
                                raise LimitError("ext file over the single file limit: %s"
                                                 % child)
                            planned += size
                            files.append((cino, child, size, mode))
                        elif stat.S_ISLNK(mode):
                            links.append((cino, child))
                        else:
                            counts["skipped_special"] += 1
            level = nxt
        if planned > ctx.limits.max_bytes - ctx.bytes_written:
            raise LimitError("ext image holds %d bytes of files, more than the output budget "
                             "left" % planned)
        if len(files) > ctx.limits.max_files - ctx.files_written:
            raise LimitError("ext image holds more files than the file count limit allows")
        for i in range(0, len(files), BATCH):
            chunk = files[i:i + BATCH]
            cmds = ['dump <%d> "%s"' % (ino, os.path.join(work, "f%d" % k))
                    for k, (ino, _rel, _s, _m) in enumerate(chunk)]
            _batch(ctx, exe, image, work, cmds)
            for k, (ino, rel, size, mode) in enumerate(chunk):
                wf = os.path.join(work, "f%d" % k)
                target = safe_path(dest, rel)
                if target is None or not os.path.isfile(wf) or os.path.islink(wf):
                    continue
                make_dirs(ctx, os.path.dirname(target))
                if os.path.lexists(target):
                    if os.path.islink(target) or not os.path.isfile(target):
                        os.unlink(wf)
                        continue
                os.replace(wf, target)
                os.chmod(target, (mode & 0o755) | 0o600)
                ctx.charge(nbytes=os.path.getsize(target), nfiles=1)
                counts["files"] += 1
        for i in range(0, len(links), BATCH):
            chunk = links[i:i + BATCH]
            res = _batch(ctx, exe, image, work, ["stat <%d>" % ino for ino, _ in chunk])
            slow = []
            for ino, rel in chunk:
                target = None
                for ln in res.get(ino, []):
                    m = _FAST.match(ln.strip())
                    if m:
                        target = m.group(1)
                        break
                if target is None:
                    slow.append((ino, rel))
                else:
                    symlinks.append((rel, target))
                    counts["symlinks"] += 1
            if slow:
                cmds = ['dump <%d> "%s"' % (ino, os.path.join(work, "l%d" % k))
                        for k, (ino, _rel) in enumerate(slow)]
                _batch(ctx, exe, image, work, cmds)
                for k, (ino, rel) in enumerate(slow):
                    wf = os.path.join(work, "l%d" % k)
                    t = ""
                    if os.path.isfile(wf) and not os.path.islink(wf):
                        with open(wf, "rb") as f:
                            t = f.read(4096).decode("utf-8", "surrogateescape")
                        os.unlink(wf)
                    symlinks.append((rel, t))
                    counts["symlinks"] += 1
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return counts
