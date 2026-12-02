# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Paolo Iuliano
"""Thin wrapper around the system ``git`` command.

Every method runs a git subprocess in the repository folder and parses its
machine-readable output. Nothing here touches Qt, so it can be tested alone.
"""
from __future__ import annotations

import os
import re
import signal
import subprocess
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Callable, Iterator

from ..i18n import _, current_language

FS = "\x1f"  # field separator used in --format strings
RS = "\x1e"  # record separator


class GitError(Exception):
    """A git command exited with an error."""

    def __init__(self, args: list[str], code: int, stderr: str):
        self.args_list = args
        self.code = code
        self.stderr = stderr.strip()
        super().__init__(f"git {' '.join(args)} (exit {code})\n{self.stderr}")


class GitCancelled(GitError):
    """The user stopped the operation."""

    def __init__(self, args: list[str]):
        super().__init__(args, -1, _("Operation stopped."))


class Operation:
    """A user operation (pull, commit, …) that may run several git commands.

    While it is active on a thread (see :func:`running`), every git command started
    there streams its output to ``on_output`` line by line and can be stopped with
    :meth:`cancel` (which kills git and its children, e.g. ssh)."""

    def __init__(self, on_output: Callable[[str], None] | None = None):
        self.on_output = on_output
        self.cancelled = False
        self._procs: set[subprocess.Popen] = set()
        self._lock = threading.Lock()

    def emit(self, text: str) -> None:
        if self.on_output:
            self.on_output(text)

    def cancel(self) -> None:
        with self._lock:
            self.cancelled = True
            procs = list(self._procs)
        for p in procs:
            try:
                os.killpg(p.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass

    def _add(self, p: subprocess.Popen) -> None:
        with self._lock:
            self._procs.add(p)
            if self.cancelled:
                os.killpg(p.pid, signal.SIGTERM)

    def _remove(self, p: subprocess.Popen) -> None:
        with self._lock:
            self._procs.discard(p)


_local = threading.local()


@contextmanager
def running(op: Operation) -> Iterator[Operation]:
    """Attach ``op`` to the git commands run by this thread inside the ``with`` block."""
    prev = getattr(_local, "op", None)
    _local.op = op
    try:
        yield op
    finally:
        _local.op = prev


@dataclass
class Commit:
    sha: str
    parents: list[str]
    author: str
    email: str
    timestamp: int
    refs: list[str]
    subject: str

    @property
    def short(self) -> str:
        return self.sha[:7]


@dataclass
class FileChange:
    path: str
    status: str  # one letter: M A D R C U ?
    orig_path: str | None = None

    @property
    def display(self) -> str:
        if self.orig_path:
            return f"{self.orig_path} → {self.path}"
        return self.path


@dataclass
class WorkingStatus:
    staged: list[FileChange] = field(default_factory=list)
    unstaged: list[FileChange] = field(default_factory=list)

    @property
    def is_clean(self) -> bool:
        return not self.staged and not self.unstaged


@dataclass
class Ref:
    name: str          # short name, e.g. "main", "origin/main", "v1.0"
    full: str          # full ref, e.g. "refs/heads/main"
    sha: str
    upstream: str = ""
    track: str = ""    # e.g. "[ahead 1, behind 2]"
    is_head: bool = False

    @property
    def kind(self) -> str:
        if self.full.startswith("refs/heads/"):
            return "branch"
        if self.full.startswith("refs/remotes/"):
            return "remote"
        if self.full.startswith("refs/tags/"):
            return "tag"
        return "other"


@dataclass
class Submodule:
    path: str      # relative to the repository root
    sha: str
    state: str     # "ok", "uninitialized", "modified" (checked out at another commit), "conflict"
    describe: str = ""


@dataclass
class Stash:
    ref: str      # stash@{0}
    message: str


def _git_env(extra_config: tuple[tuple[str, str], ...] = ()) -> dict[str, str]:
    env = dict(os.environ)
    env["LC_ALL"] = "C"
    env["GIT_TERMINAL_PROMPT"] = "0"   # never block on the (missing) terminal
    env["GIT_EDITOR"] = "true"          # "rebase --continue" etc. keep the prepared message
    # Usernames, passwords and SSH key passphrases are asked in a dialog. SSH keys
    # already unlocked in the agent / keyring are used without asking anything.
    from ..askpass import wrapper_path
    askpass = wrapper_path()
    env["GIT_ASKPASS"] = askpass
    env["SSH_ASKPASS"] = askpass
    env["SSH_ASKPASS_REQUIRE"] = "force"
    env.setdefault("GIT_SSH_COMMAND", "ssh -o ConnectTimeout=20")
    env["CAYGITGUI_LANG"] = current_language()
    # Keep HTTPS credentials in memory for an hour so a pull does not ask again for the push.
    config = [("credential.helper", "cache --timeout=3600"), *extra_config]
    n = int(env.get("GIT_CONFIG_COUNT", "0") or 0)
    for key, value in config:
        env[f"GIT_CONFIG_KEY_{n}"] = key
        env[f"GIT_CONFIG_VALUE_{n}"] = value
        n += 1
    env["GIT_CONFIG_COUNT"] = str(n)
    return env


def ssh_rewrites(urls: list[str]) -> tuple[tuple[str, str], ...]:
    """Config that makes git reach ``https://host/owner/repo`` as ``git@host:owner/repo``,
    i.e. with the SSH keys saved on this computer instead of a username/password."""
    hosts = []
    for url in urls:
        m = re.match(r"https?://(?:[^@/]+@)?([^/:]+)/", url)
        if m and m.group(1) not in hosts:
            hosts.append(m.group(1))
    pairs = []
    for host in hosts:
        for scheme in ("https", "http"):
            pairs.append((f"url.git@{host}:.insteadOf", f"{scheme}://{host}/"))
    return tuple(pairs)


def is_https_auth_error(exc: BaseException) -> bool:
    text = getattr(exc, "stderr", "") or ""
    return ("could not read Username" in text or "could not read Password" in text
            or "Authentication failed for 'http" in text)


def run_git(args: list[str], cwd: str | None = None, check: bool = True,
            input_text: str | None = None, ok_codes: tuple[int, ...] = (0,),
            extra_config: tuple[tuple[str, str], ...] = ()) -> str:
    op: Operation | None = getattr(_local, "op", None)
    if op is not None:
        return _run_streaming(op, args, cwd, check, input_text, ok_codes, extra_config)
    proc = subprocess.run(
        ["git", *args], cwd=cwd, input=input_text, capture_output=True,
        text=True, encoding="utf-8", errors="replace", env=_git_env(extra_config),
    )
    if check and proc.returncode not in ok_codes:
        raise GitError(args, proc.returncode, proc.stderr or proc.stdout)
    return proc.stdout


# Read-only plumbing commands are not worth showing in the progress log.
_QUIET = {"rev-parse", "for-each-ref", "config", "remote", "status", "log", "symbolic-ref",
          "rev-list", "ls-remote", "show", "diff", "stash list"}


def _run_streaming(op: Operation, args: list[str], cwd: str | None, check: bool,
                   input_text: str | None, ok_codes: tuple[int, ...],
                   extra_config: tuple[tuple[str, str], ...]) -> str:
    if op.cancelled:
        raise GitCancelled(args)
    quiet = args[0] in _QUIET or " ".join(args[:2]) in _QUIET
    if not quiet:
        op.emit("$ git " + " ".join(args))
    proc = subprocess.Popen(
        ["git", *args], cwd=cwd, env=_git_env(extra_config),
        stdin=subprocess.PIPE if input_text is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        start_new_session=True,   # its own process group: cancel() also stops ssh & co.
    )
    op._add(proc)
    out_chunks: list[bytes] = []

    def read_stdout():
        out_chunks.append(proc.stdout.read())

    reader = threading.Thread(target=read_stdout, daemon=True)
    reader.start()
    if input_text is not None:
        try:
            proc.stdin.write(input_text.encode("utf-8"))
            proc.stdin.close()
        except BrokenPipeError:
            pass
    err_lines: list[str] = []
    buf = b""
    # git prints progress ("Receiving objects: 42%") with \r: show each update.
    while True:
        chunk = proc.stderr.read1(4096)
        if not chunk:
            break
        buf += chunk
        parts = re.split(rb"[\r\n]", buf)
        buf = parts.pop()
        for raw in parts:
            line = raw.decode("utf-8", "replace").rstrip()
            if line:
                err_lines.append(line)
                if not quiet:
                    op.emit(line)
    if buf.strip():
        line = buf.decode("utf-8", "replace").rstrip()
        err_lines.append(line)
        if not quiet:
            op.emit(line)
    code = proc.wait()
    reader.join()
    op._remove(proc)
    proc.stdout.close()
    proc.stderr.close()
    stdout = b"".join(out_chunks).decode("utf-8", "replace")
    if op.cancelled:
        raise GitCancelled(args)
    if not quiet and stdout.strip() and args[0] not in ("cat-file",):
        for line in stdout.strip().splitlines()[-50:]:
            op.emit(line)
    if check and code not in ok_codes:
        # Keep only the last state of progress lines in the error text.
        stderr = "\n".join(l for l in err_lines if not re.search(r":\s+\d+% \(", l) or l.endswith("done."))
        raise GitError(args, code, stderr or stdout)
    return stdout


def init_repo(path: str) -> "Repository":
    os.makedirs(path, exist_ok=True)
    run_git(["init", path])
    return Repository(path)


def clone_repo(url: str, dest: str) -> "Repository":
    run_git(["clone", "--progress", url, dest])
    return Repository(dest)


class Repository:
    def __init__(self, path: str):
        top = run_git(["rev-parse", "--show-toplevel"], cwd=path).strip()
        self.path = top
        self.ssh_over_https = False
        self._rewrites: tuple[tuple[str, str], ...] = ()

    # -- helpers -----------------------------------------------------------
    def git(self, *args: str, **kw) -> str:
        return run_git(list(args), cwd=self.path, extra_config=self._rewrites, **kw)

    def remote_urls(self) -> list[str]:
        out = run_git(["config", "--get-regexp", r"^remote\..*\.url$"], cwd=self.path, check=False)
        return [line.split(" ", 1)[1] for line in out.splitlines() if " " in line]

    def https_remotes(self) -> list[str]:
        return [u for u in self.remote_urls() if re.match(r"https?://", u)]

    def set_ssh_over_https(self, on: bool) -> None:
        """Reach HTTPS remotes through SSH (saved keys) on every git call."""
        self.ssh_over_https = on
        self._rewrites = ssh_rewrites(self.https_remotes()) if on else ()

    @property
    def name(self) -> str:
        return os.path.basename(self.path.rstrip("/"))

    def has_head(self) -> bool:
        return bool(self.git("rev-parse", "--verify", "-q", "HEAD", check=False).strip())

    def current_branch(self) -> str | None:
        """Branch name, or None when HEAD is detached."""
        out = self.git("symbolic-ref", "--short", "-q", "HEAD", check=False).strip()
        return out or None

    def head_sha(self) -> str | None:
        out = self.git("rev-parse", "--verify", "-q", "HEAD", check=False).strip()
        return out or None

    # -- history -----------------------------------------------------------
    def log(self, limit: int = 3000) -> list[Commit]:
        if not self.has_head() and not self.git("for-each-ref", "--count=1").strip():
            return []
        fmt = FS.join(["%H", "%P", "%an", "%ae", "%at", "%D", "%s"]) + RS
        out = self.git("log", "--exclude=refs/stash", "--all", "--date-order", f"--max-count={limit}",
                       f"--format={fmt}", check=False)
        commits = []
        for rec in out.split(RS):
            rec = rec.strip("\n")
            if not rec:
                continue
            sha, parents, an, ae, at, refs, subject = rec.split(FS, 6)
            commits.append(Commit(
                sha=sha, parents=parents.split() if parents else [], author=an,
                email=ae, timestamp=int(at or 0),
                refs=[r.strip() for r in refs.split(",") if r.strip()],
                subject=subject,
            ))
        return commits

    def commit_message(self, sha: str) -> str:
        return self.git("show", "-s", "--format=%B", sha)

    def commit_info(self, sha: str) -> dict[str, str]:
        fmt = FS.join(["%H", "%P", "%an", "%ae", "%ad", "%cn", "%ce", "%cd", "%B"])
        out = self.git("show", "-s", "--date=format:%d/%m/%Y %H:%M:%S", f"--format={fmt}", sha)
        keys = ["sha", "parents", "author", "author_email", "author_date",
                "committer", "committer_email", "committer_date", "message"]
        return dict(zip(keys, out.split(FS, 8)))

    def commit_files(self, sha: str) -> list[FileChange]:
        parents = self.git("rev-list", "--parents", "-n1", sha).split()[1:]
        if parents:
            out = self.git("diff-tree", "--no-commit-id", "-r", "-M", "--name-status", "-z", parents[0], sha)
        else:
            out = self.git("diff-tree", "--no-commit-id", "-r", "--root", "-M", "--name-status", "-z", sha)
        return _parse_name_status_z(out)

    def commit_diff(self, sha: str, path: str | None = None) -> str:
        parents = self.git("rev-list", "--parents", "-n1", sha).split()[1:]
        paths = ["--", path] if path else []
        if parents:
            return self.git("diff", "-M", parents[0], sha, *paths)
        return self.git("show", "--format=", "-M", sha, *paths)

    # -- working copy ------------------------------------------------------
    def status(self) -> WorkingStatus:
        out = self.git("status", "--porcelain=v1", "-z", "-uall")
        st = WorkingStatus()
        parts = out.split("\0")
        i = 0
        while i < len(parts):
            entry = parts[i]
            i += 1
            if len(entry) < 4:
                continue
            x, y, path = entry[0], entry[1], entry[3:]
            orig = None
            if x in "RC" or y in "RC":
                orig = parts[i]
                i += 1
            if x == "?" and y == "?":
                st.unstaged.append(FileChange(path, "?"))
                continue
            if x == "!":
                continue
            if x in "U" or y in "U" or (x, y) in (("A", "A"), ("D", "D")):
                st.unstaged.append(FileChange(path, "U"))
                continue
            if x != " ":
                st.staged.append(FileChange(path, x, orig if x in "RC" else None))
            if y != " ":
                st.unstaged.append(FileChange(path, y, orig if y in "RC" else None))
        return st

    def diff_file(self, path: str, staged: bool, untracked: bool = False) -> str:
        if untracked:
            return self.git("diff", "--no-index", "--", "/dev/null", path, ok_codes=(0, 1))
        args = ["diff"]
        if staged:
            args.append("--cached")
        return self.git(*args, "--", path)

    def stage(self, paths: list[str]) -> None:
        if paths:
            self.git("add", "-A", "--", *paths)

    def stage_all(self) -> None:
        self.git("add", "-A")

    def unstage(self, paths: list[str]) -> None:
        if not paths:
            return
        if self.has_head():
            self.git("reset", "-q", "HEAD", "--", *paths)
        else:
            self.git("rm", "-r", "-q", "--cached", "--", *paths)

    def unstage_all(self) -> None:
        if self.has_head():
            self.git("reset", "-q", "HEAD")
        else:
            self.git("rm", "-r", "-q", "--cached", ".", check=False)

    def apply_patch(self, patch: str, cached: bool = True, reverse: bool = False) -> None:
        args = ["apply", "--whitespace=nowarn"]
        if cached:
            args.append("--cached")
        if reverse:
            args.append("--reverse")
        args.append("-")
        self.git(*args, input_text=patch)

    def discard(self, changes: list[FileChange]) -> None:
        untracked = [c.path for c in changes if c.status == "?"]
        tracked = [c.path for c in changes if c.status != "?"]
        if tracked:
            self.git("checkout", "--", *tracked)
        if untracked:
            self.git("clean", "-f", "-q", "--", *untracked)

    def add_to_gitignore(self, patterns: list[str]) -> list[str]:
        """Append patterns to the top-level .gitignore; returns the ones actually added."""
        path = os.path.join(self.path, ".gitignore")
        try:
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
        except FileNotFoundError:
            text = ""
        existing = {line.strip() for line in text.splitlines()}
        new = [p for p in dict.fromkeys(patterns) if p and p not in existing]
        if new:
            with open(path, "a", encoding="utf-8") as fh:
                if text and not text.endswith("\n"):
                    fh.write("\n")
                fh.write("\n".join(new) + "\n")
        return new

    def commit(self, message: str, amend: bool = False) -> None:
        args = ["commit", "-F", "-"]
        if amend:
            args.append("--amend")
        self.git(*args, input_text=message)

    # -- refs --------------------------------------------------------------
    def refs(self) -> list[Ref]:
        fmt = FS.join(["%(refname)", "%(refname:short)", "%(objectname)",
                       "%(upstream:short)", "%(upstream:track)", "%(HEAD)"])
        out = self.git("for-each-ref", f"--format={fmt}",
                       "refs/heads", "refs/remotes", "refs/tags")
        refs = []
        for line in out.splitlines():
            full, short, sha, up, track, head = line.split(FS)
            if full.endswith("/HEAD") and full.startswith("refs/remotes/"):
                continue
            refs.append(Ref(short, full, sha, up, track, head == "*"))
        return refs

    def remotes(self) -> list[str]:
        return self.git("remote").split()

    def stashes(self) -> list[Stash]:
        out = self.git("stash", "list", f"--format=%gd{FS}%s", check=False)
        return [Stash(*line.split(FS, 1)) for line in out.splitlines() if FS in line]

    def checkout(self, target: str) -> None:
        self.git("checkout", target)

    def checkout_remote(self, remote_branch: str) -> None:
        """Check out a remote branch, creating a tracking local branch."""
        local = remote_branch.split("/", 1)[1]
        existing = {r.name for r in self.refs() if r.kind == "branch"}
        if local in existing:
            self.git("checkout", local)
        else:
            self.git("checkout", "-b", local, "--track", remote_branch)

    def create_branch(self, name: str, start: str | None = None, checkout: bool = True) -> None:
        args = ["checkout", "-b", name] if checkout else ["branch", name]
        if start:
            args.append(start)
        self.git(*args)

    def suggested_branch_name(self, start: str | None) -> str:
        """Name git itself would use for a branch started at ``start``: "origin/feature/x"
        -> "feature/x"; for a commit, the remote branch pointing at it (if any)."""
        if not start:
            return ""
        refs = self.refs()
        local = {r.name for r in refs if r.kind == "branch"}
        remotes = self.remotes()

        def strip(name: str) -> str:
            for remote in remotes:
                if name.startswith(remote + "/"):
                    return name[len(remote) + 1:]
            return name

        for r in refs:
            if r.name == start:
                return strip(r.name) if r.kind == "remote" else ""
        at_commit = [r for r in refs if r.kind == "remote" and r.sha.startswith(start)]
        names = [strip(r.name) for r in at_commit]
        return next((n for n in names if n not in local), names[0] if names else "")

    def upstream(self, branch: str) -> str:
        return self.git("rev-parse", "--abbrev-ref", f"{branch}@{{upstream}}", check=False).strip()

    def set_upstream(self, branch: str, remote_branch: str) -> None:
        self.git("branch", f"--set-upstream-to={remote_branch}", branch)

    def remote_branch_for(self, branch: str) -> str | None:
        """Remote branch with the same name as ``branch`` (origin first), if any."""
        remotes = self.remotes()
        remotes.sort(key=lambda r: r != "origin")
        names = {r.name for r in self.refs() if r.kind == "remote"}
        return next((f"{rm}/{branch}" for rm in remotes if f"{rm}/{branch}" in names), None)

    def delete_branch(self, name: str, force: bool = False) -> None:
        self.git("branch", "-D" if force else "-d", name)

    def delete_remote_branch(self, remote_branch: str) -> None:
        remote, branch = remote_branch.split("/", 1)
        self.git("push", remote, "--delete", branch)

    def create_tag(self, name: str, target: str = "HEAD", message: str = "") -> None:
        if message:
            self.git("tag", "-a", name, "-m", message, target)
        else:
            self.git("tag", name, target)

    def delete_tag(self, name: str) -> None:
        self.git("tag", "-d", name)

    def merge(self, branch: str, no_ff: bool = False) -> str:
        args = ["merge"]
        if no_ff:
            args.append("--no-ff")
        return self.git(*args, branch)

    def state_fingerprint(self) -> str:
        """Cheap summary of everything the window shows: working tree, refs, HEAD, operation.
        Two equal fingerprints mean nothing visible changed (used for automatic refresh)."""
        return "\0".join((
            self.git("status", "--porcelain=v1", "-z", "-uall", check=False),
            self.git("for-each-ref", "--format=%(objectname) %(refname)", check=False),
            self.git("rev-parse", "--symbolic-full-name", "HEAD", "HEAD", check=False),
            self.operation_in_progress() or "",
        ))

    # -- submodules and Git LFS ------------------------------------------------
    def submodules(self) -> list[Submodule]:
        if not os.path.exists(os.path.join(self.path, ".gitmodules")):
            return []
        out = self.git("submodule", "status", check=False)
        states = {" ": "ok", "-": "uninitialized", "+": "modified", "U": "conflict"}
        subs = []
        for line in out.splitlines():
            if len(line) < 42:
                continue
            m = re.match(r"(\S+) (\S+)(?: \((.*)\))?$", line[1:])
            if m:
                subs.append(Submodule(m.group(2), m.group(1), states.get(line[0], "ok"), m.group(3) or ""))
        return subs

    def update_submodules(self, paths: list[str] | None = None) -> str:
        """Clone missing submodules and check them out at the commit the repository expects."""
        args = ["submodule", "update", "--init", "--recursive", "--progress"]
        if paths:
            args += ["--", *paths]
        return self.git(*args)

    def lfs_files(self) -> list[str]:
        """Files stored with Git LFS (empty if the repository does not use it)."""
        out = self.git("ls-files", ":(attr:filter=lfs)", check=False)
        return [line for line in out.splitlines() if line]

    @staticmethod
    def lfs_installed() -> bool:
        return run_git(["lfs", "version"], check=False).startswith("git-lfs")

    # -- merge / rebase / cherry-pick in progress ------------------------------
    def operation_in_progress(self) -> str | None:
        """"merge", "rebase", "cherry-pick", "revert" or None."""
        out = self.git("rev-parse", "--git-path", "MERGE_HEAD", "--git-path", "rebase-merge",
                       "--git-path", "rebase-apply", "--git-path", "CHERRY_PICK_HEAD",
                       "--git-path", "REVERT_HEAD").splitlines()
        paths = [p if os.path.isabs(p) else os.path.join(self.path, p) for p in out]
        merge, rebase_m, rebase_a, pick, revert = (os.path.exists(p) for p in paths)
        if rebase_m or rebase_a:
            return "rebase"
        if merge:
            return "merge"
        if pick:
            return "cherry-pick"
        if revert:
            return "revert"
        return None

    def abort_operation(self, op: str) -> None:
        self.git(op, "--abort")

    def continue_operation(self, op: str) -> str:
        if op == "merge":
            return self.git("commit", "--no-edit")
        return self.git(op, "--continue")

    def resolve_conflict(self, paths: list[str], side: str) -> None:
        """Resolve conflicted files keeping one whole side ("ours" / "theirs"), then stage them.
        A file deleted on that side is removed."""
        for path in paths:
            try:
                self.git("checkout", f"--{side}", "--", path)
            except GitError as exc:
                if "does not have" not in exc.stderr:
                    raise
                self.git("rm", "-q", "--", path)
                continue
            self.git("add", "--", path)

    def rebase(self, onto: str) -> str:
        return self.git("rebase", onto)

    def cherry_pick(self, sha: str) -> str:
        return self.git("cherry-pick", sha)

    def revert(self, sha: str) -> str:
        return self.git("revert", "--no-edit", sha)

    def reset(self, target: str, mode: str = "mixed") -> None:
        assert mode in ("soft", "mixed", "hard")
        self.git("reset", f"--{mode}", target)

    def stash_save(self, message: str = "", include_untracked: bool = True) -> None:
        args = ["stash", "push"]
        if include_untracked:
            args.append("-u")
        if message:
            args += ["-m", message]
        self.git(*args)

    def stash_apply(self, ref: str, pop: bool = False) -> None:
        self.git("stash", "pop" if pop else "apply", ref)

    def stash_drop(self, ref: str) -> None:
        self.git("stash", "drop", ref)

    # -- remotes (network; call from a worker thread) ----------------------
    def fetch(self) -> str:
        return self.git("fetch", "--all", "--prune", "--tags", "--progress")

    def pull(self, rebase: bool = False) -> str:
        return self.git("pull", "--progress", "--rebase" if rebase else "--no-rebase")

    def push(self, tags: bool = False) -> str:
        branch = self.current_branch()
        if branch is None:
            raise GitError(["push"], 1, _("HEAD is detached: check out a branch before pushing."))
        upstream = self.upstream(branch)
        args = ["push", "--progress"]
        if tags:
            args.append("--follow-tags")
        if not upstream:
            remotes = self.remotes()
            if not remotes:
                raise GitError(["push"], 1, _("No remote is configured."))
            remote = "origin" if "origin" in remotes else remotes[0]
            args += ["-u", remote, branch]
        out = self.git(*args)
        return out

    def push_tag(self, tag: str, remote: str = "origin") -> str:
        return self.git("push", "--progress", remote, f"refs/tags/{tag}")

    def add_remote(self, name: str, url: str) -> None:
        self.git("remote", "add", name, url)
        self.set_ssh_over_https(self.ssh_over_https)

    def remove_remote(self, name: str) -> None:
        self.git("remote", "remove", name)
        self.set_ssh_over_https(self.ssh_over_https)


def gitignore_pattern(path: str) -> str:
    """Pattern matching exactly this path (relative to the repository root)."""
    escaped = re.sub(r"([*?\[\\])", r"\\\1", path)
    if escaped.endswith(" "):
        escaped = escaped[:-1] + "\\ "
    return "/" + escaped


def _parse_name_status_z(out: str) -> list[FileChange]:
    parts = out.split("\0")
    files = []
    i = 0
    while i < len(parts):
        status = parts[i]
        i += 1
        if not status:
            continue
        letter = status[0]
        if letter in "RC":
            orig, path = parts[i], parts[i + 1]
            i += 2
            files.append(FileChange(path, letter, orig))
        else:
            files.append(FileChange(parts[i], letter))
            i += 1
    return files
