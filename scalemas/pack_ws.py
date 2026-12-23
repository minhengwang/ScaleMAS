#!/usr/bin/env python3
"""pack_ws.py WORK SRC_DIR TASK [--max-bytes N] : an agent's workspace as a ProgramBench submission (Python 3.6+).

The submission is what `git add -A` would take in WORK: `git ls-files -z -co --exclude-standard` (tracked files
that still exist, plus untracked files not ignored by .gitignore), never .git. Without a usable git repository
(the agent removed .git, say), every regular file and symlink under WORK but .git directories. The tar has the
files' modes (compile.sh's exec bit matters), symlinks as symlinks, owner 0/0, mtime 0, sorted names; gzip mtime 0.
Writes SRC_DIR/TASK/submission.tar.gz (nothing else goes in the TASK dir: it is what the official evaluation reads)
and SRC_DIR/pack.json (how, files, bytes, skipped). Each is written to a temp file of this process's own in
SRC_DIR/.pack_tmp (same mount as the target, so the rename is atomic) and renamed; a temp left by a killed packer stays
there, never next to the submission.

docker/build_image.sh copies this file into the agent image as /opt/scalemas/pack_ws.py. run.py runs it inside an
agent's container once the run is over (scalemas/runtime.py Docker.export: the container is stopped and restarted
idle first, so no agent process can still change the workspace). The workspace is agent-written, so git runs with
no system/global config, hooks and fsmonitor off.
"""
import gzip
import io
import json
import os
import stat
import subprocess
import sys
import tarfile
import tempfile

GIT_ENV_KEEP = ("PATH", "LANG", "LC_ALL")


def git_list(work):
    """Paths (relative, sorted) git would add, or None when git cannot tell."""
    if not os.path.isdir(os.path.join(work, ".git")) or os.path.islink(os.path.join(work, ".git")):
        return None
    with tempfile.TemporaryDirectory() as home:
        env = {k: os.environ[k] for k in GIT_ENV_KEEP if k in os.environ}
        env.update(HOME=home, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0",
                   GIT_OPTIONAL_LOCKS="0")
        try:
            done = subprocess.run(
                ["git", "-c", "core.fsmonitor=", "-c", "core.hooksPath=" + os.devnull, "-c", "safe.directory=*",
                 "-c", "core.untrackedCache=false", "ls-files", "-z", "-co", "--exclude-standard"],
                cwd=work, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300)
        except (OSError, subprocess.SubprocessError):
            return None
    if done.returncode != 0:
        return None
    names = set()
    for raw in done.stdout.split(b"\0"):
        if not raw:
            continue
        rel = os.fsdecode(raw).rstrip("/")
        p = os.path.join(work, rel)
        if os.path.isdir(p) and not os.path.islink(p):     # a nested repository git shows as one entry
            names.update(walk(p, rel))
        else:
            names.add(rel)
    return sorted(names)


def walk(root, prefix=""):
    out = []
    for d, dirs, files in os.walk(root):
        dirs[:] = sorted(x for x in dirs if x != ".git")
        rel_d = os.path.relpath(d, root)
        for f in files + [x for x in dirs if os.path.islink(os.path.join(d, x))]:
            rel = os.path.normpath(os.path.join(prefix, rel_d, f))
            out.append(rel)
    return sorted(set(out))


def pack(work, src, task, max_bytes=512 << 20):
    tmpdir = os.path.join(src, ".pack_tmp")
    os.makedirs(os.path.join(src, task), exist_ok=True)
    os.makedirs(tmpdir, exist_ok=True)
    out = os.path.join(src, task, "submission.tar.gz")
    files = git_list(work)
    how = "git" if files is not None else "walk"
    if files is None:
        files = walk(work)
    buf, skipped, total, n = io.BytesIO(), [], 0, 0
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.GNU_FORMAT) as tar:
        for rel in files:
            if rel.split("/")[0] == ".git" or "/.git/" in "/" + rel + "/" or rel.startswith(".."):
                continue
            p = os.path.join(work, rel)
            try:
                st = os.lstat(p)
            except OSError:
                continue                                  # tracked but deleted: not in the submission
            info = tarfile.TarInfo(rel)
            info.mtime, info.uid, info.gid, info.uname, info.gname = 0, 0, 0, "", ""
            info.mode = stat.S_IMODE(st.st_mode)
            if stat.S_ISLNK(st.st_mode):
                info.type, info.linkname = tarfile.SYMTYPE, os.readlink(p)
                tar.addfile(info)
            elif stat.S_ISREG(st.st_mode):
                if total + st.st_size > max_bytes:
                    skipped.append([rel, "over the size cap"])
                    continue
                try:
                    with open(p, "rb") as fh:
                        data = fh.read()
                except OSError as exc:
                    skipped.append([rel, str(exc)])
                    continue
                info.size = len(data)
                total += len(data)
                tar.addfile(info, io.BytesIO(data))
            else:
                skipped.append([rel, "not a regular file or symlink"])
                continue
            n += 1
    with atomic(out, tmpdir) as fh:                       # GzipFile(mtime=0): Python 3.6+ (gzip.compress(mtime=) is 3.8+)
        with gzip.GzipFile(filename="", mode="wb", fileobj=fh, mtime=0) as gz:
            gz.write(buf.getvalue())
    meta = {"how": how, "files": n, "bytes": total, "skipped": skipped[:50], "n_skipped": len(skipped)}
    with atomic(os.path.join(src, "pack.json"), tmpdir) as fh:
        fh.write(json.dumps(meta).encode())
    return meta


class atomic:
    """Write PATH through a temp file of this process's own (mkstemp: two packers never share one) and rename it."""

    def __init__(self, path, tmpdir):
        self.path, self.tmpdir = path, tmpdir

    def __enter__(self):
        fd, self.tmp = tempfile.mkstemp(prefix="pack.", dir=self.tmpdir)
        self.fh = os.fdopen(fd, "wb")
        return self.fh

    def __exit__(self, kind, value, tb):
        self.fh.close()
        if kind is None:
            os.chmod(self.tmp, 0o644)
            os.replace(self.tmp, self.path)
        else:
            os.unlink(self.tmp)
        return False


def main(argv):
    if len(argv) not in (4, 6) or (len(argv) == 6 and argv[4] != "--max-bytes"):
        sys.stderr.write(__doc__.split("\n\n")[0] + "\n")
        return 2
    meta = pack(argv[1], argv[2], argv[3], int(argv[5]) if len(argv) == 6 else 512 << 20)
    print("packed %s: %d files, %d bytes (%s)%s" % (argv[1], meta["files"], meta["bytes"], meta["how"],
                                                     ", %d skipped" % meta["n_skipped"] if meta["n_skipped"] else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
