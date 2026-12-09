"""Upstream sources at the checkout's pins, with Kiln's patches, cached in
/work/cache.

Klipper and Moonraker: the GitHub archive of the commit NAME.mk pins
(Buildroot's download in /work/dl is used when a build already fetched it),
its sha256 checked against NAME.hash, Kiln's patches applied in Buildroot's
order. Fluidd and Mainsail: the release zip of the version NAME.mk pins,
checked against NAME.hash.
"""

import hashlib
import os
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request
import zipfile

WORK = os.environ.get("KILN_DEV_WORK", "/work")
CACHE = os.path.join(WORK, "cache")
DL = os.path.join(WORK, "dl")
REPOS = {"klipper": "Klipper3d/klipper", "moonraker": "Arksine/moonraker"}


class FetchError(Exception):
    pass


def log(msg):
    print("kiln-dev: " + msg, flush=True)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def download(url, dest, want_sha):
    """URL to DEST, sha256 checked (an existing DEST with the right sum is
    kept)"""
    if os.path.isfile(dest) and (not want_sha or sha256(dest) == want_sha):
        return dest
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    log("downloading %s" % url)
    tmp = dest + ".part"
    req = urllib.request.Request(url, headers={"User-Agent": "kiln-dev"})
    with urllib.request.urlopen(req, timeout=120) as r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f)
    got = sha256(tmp)
    if want_sha and got != want_sha:
        os.unlink(tmp)
        raise FetchError("%s: sha256 %s, the checkout pins %s" % (url, got, want_sha))
    os.rename(tmp, dest)
    return dest


def upstream_tree(repo, pkg):
    """The patched source tree of PKG (klipper or moonraker) at the pin:
    (path, describe)"""
    ver, desc, want = repo.upstream(pkg)
    digest = repo.patches_digest(pkg)
    tree = os.path.join(CACHE, pkg, "%s-%s" % (ver[:12], digest))
    if os.path.isfile(os.path.join(tree, ".kiln-dev-ok")):
        return tree, desc
    fn = "%s-%s.tar.gz" % (pkg, ver)
    tarball = os.path.join(DL, pkg, fn)
    if not (os.path.isfile(tarball) and (not want or sha256(tarball) == want)):
        tarball = download("https://github.com/%s/archive/%s/%s" % (REPOS[pkg], ver, fn),
                           os.path.join(CACHE, "dl", fn), want)
    if not want:
        log("warning: no sha256 for %s in %s.hash, not checked" % (fn, pkg))
    shutil.rmtree(tree, ignore_errors=True)
    tmp = tempfile.mkdtemp(dir=os.path.join(CACHE))
    with tarfile.open(tarball) as t:
        t.extractall(tmp, filter="tar") if hasattr(tarfile, "data_filter") else t.extractall(tmp)
    top = [d for d in os.listdir(tmp)]
    if len(top) != 1:
        raise FetchError("%s: unexpected archive layout" % fn)
    os.makedirs(os.path.dirname(tree), exist_ok=True)
    os.rename(os.path.join(tmp, top[0]), tree)
    os.rmdir(tmp)
    for p in repo.patches(pkg):
        r = subprocess.run(["patch", "-p1", "--no-backup-if-mismatch", "-s", "-i", p],
                           cwd=tree, capture_output=True, text=True)
        if r.returncode != 0:
            shutil.rmtree(tree, ignore_errors=True)
            raise FetchError("Kiln patch %s doesn't apply to %s %s:\n%s" % (
                os.path.basename(p), pkg, desc, (r.stdout + r.stderr)[-2000:]))
    with open(os.path.join(tree, ".kiln-dev-ok"), "w") as f:
        f.write("%s %s, %d Kiln patches\n" % (pkg, desc, len(repo.patches(pkg))))
    log("%s %s with %d Kiln patches in %s" % (pkg, desc, len(repo.patches(pkg)), tree))
    return tree, desc


def web_ui(repo, name):
    """The unpacked release zip of fluidd or mainsail: (path, version)"""
    ver, url, want = repo.web_ui(name)
    tree = os.path.join(CACHE, name, ver)
    if os.path.isfile(os.path.join(tree, "index.html")):
        return tree, ver
    z = download(url, os.path.join(CACHE, "dl", "%s-%s.zip" % (name, ver)), want)
    if not want:
        log("warning: no sha256 for %s's zip in %s.hash, not checked" % (name, name))
    tmp = tree + ".tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    with zipfile.ZipFile(z) as zf:
        zf.extractall(tmp)
    shutil.rmtree(tree, ignore_errors=True)
    os.rename(tmp, tree)
    return tree, ver
