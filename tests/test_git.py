# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Paolo Iuliano
"""Backend tests against real temporary git repositories (python3 -m unittest)."""
import os
import subprocess
import tempfile
import unittest

from caygitgui.git.diff import hunk_patch, number_lines, parse_hunks
from caygitgui.git.graph import layout
from caygitgui.git.repo import (
    Commit, GitError, Repository, _git_env, gitignore_pattern, init_repo, is_https_auth_error,
    GitCancelled, Operation, running, ssh_rewrites,
)


def sh(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def sh_out(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def write(path, text):
    with open(path, "w") as f:
        f.write(text)


class TestDiffLineNumbers(unittest.TestCase):
    DIFF = (
        "diff --git a/f b/f\nindex 1..2 100644\n--- a/f\n+++ b/f\n"
        "@@ -14,4 +15,5 @@ def foo():\n ctx\n-old\n+new1\n+new2\n ctx\n\\ No newline at end of file\n"
        "@@ -30,2 +31,0 @@\n-gone\n-gone\n"
        "diff --git a/g b/g\n--- a/g\n+++ b/g\n@@ -1 +1 @@\n-a\n+b\n")

    def test_numbers(self):
        n = number_lines(self.DIFF)
        self.assertEqual(len(n), len(self.DIFF.split("\n")))
        h = n[4].hunk
        self.assertEqual((h.number, h.first, h.last, h.context), (1, 15, 19, "def foo():"))
        self.assertEqual([(x.old, x.new) for x in n[5:10]],
                         [(14, 15), (15, None), (None, 16), (None, 17), (16, 18)])
        self.assertEqual((n[10].old, n[10].new), (None, None))  # "\ No newline"
        h2 = n[11].hunk  # pure deletion: range of the old file
        self.assertEqual((h2.number, h2.first, h2.last), (2, 30, 31))
        h3 = n[17].hunk  # second file restarts the count
        self.assertEqual((h3.number, h3.first, h3.last), (1, 1, 1))


class TestErrorExplanations(unittest.TestCase):
    def test_known_errors(self):
        from caygitgui import i18n
        from caygitgui.git.errors import explain
        self.assertIn("Pull first", explain(
            " ! [rejected]        main -> main (fetch first)\nerror: failed to push some refs"))
        self.assertIn("'feature/x'", explain("fatal: A branch named 'feature/x' already exists."))
        self.assertIn(".lock", explain("fatal: Unable to create '/r/.git/index.lock': File exists."))
        self.assertIn("pinentry", explain("error: gpg failed to sign the data\nfatal: failed to write commit object"))
        self.assertIsNone(explain("something nobody has ever seen"))
        self.assertIsNone(explain(""))
        try:
            i18n.set_language("it")
            self.assertIn("pull", explain("Updates were rejected because the tip of your current branch is behind"))
            self.assertIn("Esiste già", explain("fatal: A branch named 'x' already exists."))
        finally:
            i18n.set_language("en")


class RepoTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = self.tmp.name
        self.repo = init_repo(self.path)
        sh(self.path, "config", "user.name", "Test")
        sh(self.path, "config", "user.email", "test@example.com")
        sh(self.path, "checkout", "-q", "-b", "main")

    def tearDown(self):
        self.tmp.cleanup()

    def commit_file(self, name, text, msg):
        write(os.path.join(self.path, name), text)
        self.repo.stage([name])
        self.repo.commit(msg)


class TestRepository(RepoTestCase):
    def test_empty_repo(self):
        self.assertEqual(self.repo.log(), [])
        self.assertFalse(self.repo.has_head())
        write(os.path.join(self.path, "a.txt"), "a\n")
        st = self.repo.status()
        self.assertEqual([(c.path, c.status) for c in st.unstaged], [("a.txt", "?")])
        self.repo.stage(["a.txt"])
        self.assertEqual([(c.path, c.status) for c in self.repo.status().staged], [("a.txt", "A")])
        self.repo.unstage(["a.txt"])  # works without HEAD
        self.assertEqual(self.repo.status().staged, [])

    def test_commit_log_and_files(self):
        self.commit_file("a.txt", "uno\n", "primo")
        self.commit_file("a.txt", "uno\ndue\n", "secondo")
        log = self.repo.log()
        self.assertEqual([c.subject for c in log], ["secondo", "primo"])
        self.assertIn("HEAD -> main", log[0].refs)
        self.assertEqual(log[0].parents, [log[1].sha])
        files = self.repo.commit_files(log[0].sha)
        self.assertEqual([(f.path, f.status) for f in files], [("a.txt", "M")])
        self.assertIn("+due", self.repo.commit_diff(log[0].sha, "a.txt"))
        root_files = self.repo.commit_files(log[1].sha)
        self.assertEqual([(f.path, f.status) for f in root_files], [("a.txt", "A")])
        self.assertIn("+uno", self.repo.commit_diff(log[1].sha, "a.txt"))
        info = self.repo.commit_info(log[0].sha)
        self.assertEqual(info["author"], "Test")
        self.assertEqual(info["message"].strip(), "secondo")

    def test_status_staged_and_unstaged_same_file(self):
        self.commit_file("a.txt", "1\n", "init")
        write(os.path.join(self.path, "a.txt"), "1\n2\n")
        self.repo.stage(["a.txt"])
        write(os.path.join(self.path, "a.txt"), "1\n2\n3\n")
        st = self.repo.status()
        self.assertEqual([c.path for c in st.staged], ["a.txt"])
        self.assertEqual([c.path for c in st.unstaged], ["a.txt"])
        self.assertIn("+2", self.repo.diff_file("a.txt", staged=True))
        self.assertIn("+3", self.repo.diff_file("a.txt", staged=False))

    def test_rename_and_untracked_diff(self):
        self.commit_file("old.txt", "contenuto\n" * 5, "init")
        sh(self.path, "mv", "old.txt", "new.txt")
        st = self.repo.status()
        self.assertEqual([(c.status, c.orig_path, c.path) for c in st.staged], [("R", "old.txt", "new.txt")])
        write(os.path.join(self.path, "u.txt"), "nuovo\n")
        self.assertIn("+nuovo", self.repo.diff_file("u.txt", staged=False, untracked=True))

    def test_discard(self):
        self.commit_file("a.txt", "1\n", "init")
        write(os.path.join(self.path, "a.txt"), "cambiato\n")
        write(os.path.join(self.path, "u.txt"), "x\n")
        self.repo.discard(self.repo.status().unstaged)
        self.assertTrue(self.repo.status().is_clean)
        with open(os.path.join(self.path, "a.txt")) as f:
            self.assertEqual(f.read(), "1\n")

    def test_hunk_staging(self):
        lines = [f"riga {i}\n" for i in range(40)]
        self.commit_file("a.txt", "".join(lines), "init")
        lines[2] = "cambiata in alto\n"
        lines[35] = "cambiata in basso\n"
        write(os.path.join(self.path, "a.txt"), "".join(lines))
        diff = self.repo.diff_file("a.txt", staged=False)
        _, hunks = parse_hunks(diff)
        self.assertEqual(len(hunks), 2)
        self.repo.apply_patch(hunk_patch(diff, 0), cached=True)
        staged = self.repo.diff_file("a.txt", staged=True)
        self.assertIn("+cambiata in alto", staged)
        self.assertNotIn("cambiata in basso", staged)
        # unstage it again
        self.repo.apply_patch(hunk_patch(staged, 0), cached=True, reverse=True)
        self.assertEqual(self.repo.status().staged, [])
        # discard the second hunk from the working copy
        diff = self.repo.diff_file("a.txt", staged=False)
        self.repo.apply_patch(hunk_patch(diff, 1), cached=False, reverse=True)
        diff = self.repo.diff_file("a.txt", staged=False)
        self.assertIn("cambiata in alto", diff)
        self.assertNotIn("cambiata in basso", diff)

    def test_branches_merge_tags_stash(self):
        self.commit_file("a.txt", "1\n", "init")
        self.repo.create_branch("feature")
        self.assertEqual(self.repo.current_branch(), "feature")
        self.commit_file("b.txt", "b\n", "feature work")
        self.repo.checkout("main")
        self.commit_file("c.txt", "c\n", "main work")
        self.repo.merge("feature", no_ff=True)
        log = self.repo.log()
        self.assertEqual(len(log[0].parents), 2)
        self.repo.create_tag("v1.0")
        refs = {r.name: r for r in self.repo.refs()}
        self.assertTrue(refs["main"].is_head)
        self.assertEqual(refs["v1.0"].kind, "tag")
        self.assertEqual(refs["feature"].kind, "branch")
        self.repo.delete_branch("feature")
        self.assertNotIn("feature", {r.name for r in self.repo.refs()})

        write(os.path.join(self.path, "a.txt"), "modificato\n")
        self.repo.stash_save("lavoro in corso")
        self.assertTrue(self.repo.status().is_clean)
        stashes = self.repo.stashes()
        self.assertEqual(len(stashes), 1)
        self.assertIn("lavoro in corso", stashes[0].message)
        # stash commits must not appear in the history graph
        self.assertNotIn("lavoro in corso", [c.subject for c in self.repo.log()])
        self.repo.stash_apply(stashes[0].ref, pop=True)
        self.assertEqual(self.repo.stashes(), [])
        self.assertFalse(self.repo.status().is_clean)

    def test_amend_and_reset(self):
        self.commit_file("a.txt", "1\n", "init")
        self.commit_file("a.txt", "2\n", "sbagliato")
        self.repo.commit("corretto", amend=True)
        self.assertEqual(self.repo.log()[0].subject, "corretto")
        first = self.repo.log()[1].sha
        self.repo.reset(first, "soft")
        self.assertEqual([c.path for c in self.repo.status().staged], ["a.txt"])

    def test_remote_push_pull(self):
        with tempfile.TemporaryDirectory() as remote_dir, tempfile.TemporaryDirectory() as other:
            sh(remote_dir, "init", "-q", "--bare")
            self.commit_file("a.txt", "1\n", "init")
            self.repo.add_remote("origin", remote_dir)
            self.repo.push()  # sets upstream automatically
            refs = {r.name: r for r in self.repo.refs()}
            self.assertEqual(refs["main"].upstream, "origin/main")
            self.assertIn("origin/main", refs)

            sh(other, "clone", "-q", "-b", "main", remote_dir, ".")
            sh(other, "config", "user.name", "Altro")
            sh(other, "config", "user.email", "altro@example.com")
            write(os.path.join(other, "z.txt"), "z\n")
            sh(other, "add", ".")
            sh(other, "commit", "-q", "-m", "dal clone")
            sh(other, "push", "-q")

            self.repo.fetch()
            main = next(r for r in self.repo.refs() if r.name == "main")
            self.assertIn("behind 1", main.track)
            self.repo.pull()
            self.assertEqual(self.repo.log()[0].subject, "dal clone")

    def test_upstream_and_suggested_branch_name(self):
        with tempfile.TemporaryDirectory() as remote_dir:
            sh(remote_dir, "init", "-q", "--bare")
            self.commit_file("a.txt", "1\n", "init")
            self.repo.add_remote("origin", remote_dir)
            self.repo.push()
            sh(self.path, "push", "-q", "origin", "main:feature/x")
            self.repo.fetch()
            sha = self.repo.head_sha()
            self.assertEqual(self.repo.suggested_branch_name("origin/feature/x"), "feature/x")
            self.assertEqual(self.repo.suggested_branch_name(sha), "feature/x")  # main exists locally
            self.assertEqual(self.repo.suggested_branch_name("main"), "")
            self.assertEqual(self.repo.suggested_branch_name(None), "")

            # A local branch with the same name but no tracking info (the pull error case).
            sh(self.path, "branch", "--no-track", "feature/x", "origin/feature/x")
            self.assertEqual(self.repo.upstream("feature/x"), "")
            self.assertEqual(self.repo.remote_branch_for("feature/x"), "origin/feature/x")
            self.assertIsNone(self.repo.remote_branch_for("nope"))
            self.repo.set_upstream("feature/x", "origin/feature/x")
            self.assertEqual(self.repo.upstream("feature/x"), "origin/feature/x")

    def _conflict(self, op):
        self.commit_file("f.txt", "base\n", "base")
        sh(self.path, "checkout", "-q", "-b", "other")
        self.commit_file("f.txt", "loro\n", "other change")
        sh(self.path, "checkout", "-q", "main")
        self.commit_file("f.txt", "mio\n", "main change")
        if op == "rebase":
            sh(self.path, "checkout", "-q", "other")
            with self.assertRaises(GitError):
                self.repo.rebase("main")
        else:
            with self.assertRaises(GitError):
                self.repo.merge("other")
        self.assertEqual(self.repo.operation_in_progress(), op)
        self.assertEqual([(c.path, c.status) for c in self.repo.status().unstaged], [("f.txt", "U")])

    def test_merge_conflict_resolve_and_continue(self):
        self._conflict("merge")
        self.repo.resolve_conflict(["f.txt"], "theirs")
        with open(os.path.join(self.path, "f.txt")) as f:
            self.assertEqual(f.read(), "loro\n")
        self.repo.continue_operation("merge")
        self.assertIsNone(self.repo.operation_in_progress())
        self.assertEqual(len(self.repo.log()[0].parents), 2)

    def test_rebase_conflict_continue_and_abort(self):
        self._conflict("rebase")
        self.repo.resolve_conflict(["f.txt"], "theirs")   # in a rebase "theirs" = my commit
        with open(os.path.join(self.path, "f.txt")) as f:
            self.assertEqual(f.read(), "loro\n")
        self.repo.continue_operation("rebase")           # must not hang on an editor
        self.assertIsNone(self.repo.operation_in_progress())
        self.assertEqual(self.repo.log()[0].subject, "other change")
        self.assertEqual(self.repo.log()[1].subject, "main change")

    def test_abort_merge(self):
        self._conflict("merge")
        self.repo.abort_operation("merge")
        self.assertIsNone(self.repo.operation_in_progress())
        self.assertTrue(self.repo.status().is_clean)

    def test_log_limit(self):
        for i in range(5):
            self.commit_file("a.txt", f"{i}\n", f"c{i}")
        self.assertEqual([c.subject for c in self.repo.log(limit=3)], ["c4", "c3", "c2"])
        self.assertEqual(len(self.repo.log(limit=10)), 5)

    def test_operation_streams_output(self):
        lines = []
        hook = os.path.join(self.path, ".git", "hooks", "pre-commit")
        write(hook, "#!/bin/sh\necho 'checking style' >&2\n")
        os.chmod(hook, 0o755)
        write(os.path.join(self.path, "a.txt"), "x\n")
        with running(Operation(lines.append)):
            self.repo.stage(["a.txt"])
            self.repo.commit("streamed")
            self.assertTrue(self.repo.head_sha())   # quiet plumbing still returns output
        self.assertIn("$ git commit -F -", lines)
        self.assertIn("checking style", lines)
        self.assertFalse(any(line.startswith("$ git rev-parse") for line in lines))
        self.assertEqual(self.repo.log()[0].subject, "streamed")

    def test_operation_can_be_stopped(self):
        import threading
        import time
        hook = os.path.join(self.path, ".git", "hooks", "pre-commit")
        write(hook, "#!/bin/sh\nsleep 30\n")
        os.chmod(hook, 0o755)
        write(os.path.join(self.path, "a.txt"), "x\n")
        self.repo.stage(["a.txt"])
        op = Operation()
        threading.Timer(0.5, op.cancel).start()
        start = time.time()
        with running(op), self.assertRaises(GitCancelled):
            self.repo.commit("never")
        self.assertLess(time.time() - start, 5)
        self.assertFalse(self.repo.has_head())
        with running(op), self.assertRaises(GitCancelled):   # later commands do not start
            self.repo.status()

    def test_submodules_and_lfs(self):
        with tempfile.TemporaryDirectory() as sub, tempfile.TemporaryDirectory() as clone:
            sh(sub, "init", "-q", "-b", "main")
            sh(sub, "-c", "user.name=T", "-c", "user.email=t@e.x", "commit", "-q", "--allow-empty", "-m", "s")
            self.commit_file("a.txt", "1\n", "init")
            self.assertEqual(self.repo.submodules(), [])
            self.assertEqual(self.repo.lfs_files(), [])
            sh(self.path, "-c", "protocol.file.allow=always", "submodule", "add", "-q", sub, "libs/sub")
            write(os.path.join(self.path, ".gitattributes"), "*.bin filter=lfs -text\n")
            write(os.path.join(self.path, "x.bin"), "p\n")
            self.repo.stage_all()
            self.repo.commit("sub")
            self.assertEqual([(s.path, s.state) for s in self.repo.submodules()], [("libs/sub", "ok")])
            self.assertEqual(self.repo.lfs_files(), ["x.bin"])
            # a fresh clone has the submodule not downloaded yet; "update" fetches it
            sh(clone, "clone", "-q", self.path, ".")
            other = Repository(clone)
            self.assertEqual([s.state for s in other.submodules()], ["uninitialized"])
            old = dict(os.environ)
            os.environ.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="protocol.file.allow",
                              GIT_CONFIG_VALUE_0="always")
            try:
                other.update_submodules()
            finally:
                os.environ.clear()
                os.environ.update(old)
            self.assertEqual([s.state for s in other.submodules()], ["ok"])

    def test_askpass_folder_is_private(self):
        import stat
        from unittest import mock
        from caygitgui import askpass
        with tempfile.TemporaryDirectory() as base:
            # the usual folder already exists but is readable by others: not used
            taken = os.path.join(base, f"caygitgui-{os.getuid()}")
            os.mkdir(taken, 0o755)
            os.chmod(taken, 0o755)
            with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": base}), \
                    mock.patch.object(askpass.tempfile, "gettempdir", return_value=base):
                folder = askpass._private_dir()
            self.assertNotEqual(folder, taken)
            st = os.lstat(folder)
            self.assertEqual(st.st_uid, os.getuid())
            self.assertEqual(stat.S_IMODE(st.st_mode) & 0o077, 0)
            # a private folder of ours is reused
            os.chmod(taken, 0o700)
            with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": base}):
                self.assertEqual(askpass._private_dir(), taken)
            # a symlink planted in its place is not followed
            os.rmdir(taken)
            os.symlink(folder, taken)
            with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": base}), \
                    mock.patch.object(askpass.tempfile, "gettempdir", return_value=base):
                self.assertNotEqual(askpass._private_dir(), taken)

    def test_push_without_remote_errors(self):
        self.commit_file("a.txt", "1\n", "init")
        with self.assertRaises(GitError):
            self.repo.push()

    def test_add_to_gitignore(self):
        os.makedirs(os.path.join(self.path, "build"))
        write(os.path.join(self.path, "build", "out.log"), "x\n")
        write(os.path.join(self.path, "a [1].txt"), "x\n")
        write(os.path.join(self.path, "keep.txt"), "x\n")
        write(os.path.join(self.path, ".gitignore"), "*.tmp")  # no trailing newline
        added = self.repo.add_to_gitignore([gitignore_pattern("build") + "/",
                                            gitignore_pattern("a [1].txt"), "*.tmp"])
        self.assertEqual(added, ["/build/", "/a \\[1].txt"])
        with open(os.path.join(self.path, ".gitignore")) as f:
            self.assertEqual(f.read(), "*.tmp\n/build/\n/a \\[1].txt\n")
        paths = sorted(c.path for c in self.repo.status().unstaged)
        self.assertEqual(paths, [".gitignore", "keep.txt"])

    def test_https_credentials_go_through_askpass(self):
        env = _git_env()
        self.assertTrue(os.access(env["GIT_ASKPASS"], os.X_OK))
        fake = os.path.join(self.path, "fake_askpass.sh")
        write(fake, '#!/bin/sh\ncase "$1" in Username*) echo me;; *) echo tok;; esac\n')
        os.chmod(fake, 0o700)
        env["GIT_ASKPASS"] = fake
        out = subprocess.run(["git", "credential", "fill"], input="protocol=https\nhost=example.invalid\n\n",
                             capture_output=True, text=True, env=env, check=True).stdout
        self.assertIn("username=me", out)
        self.assertIn("password=tok", out)

    def test_ssh_over_https(self):
        self.assertEqual(ssh_rewrites(["https://github.com/a/b.git", "git@x.org:c/d.git",
                                       "https://tok@github.com/e/f"]),
                         (("url.git@github.com:.insteadOf", "https://github.com/"),
                          ("url.git@github.com:.insteadOf", "http://github.com/")))
        sh(self.path, "remote", "add", "up", "https://example.invalid/team/proj.git")
        sh(self.path, "remote", "add", "origin", "git@example.invalid:me/proj.git")
        self.assertEqual(self.repo.https_remotes(), ["https://example.invalid/team/proj.git"])
        url = lambda: self.repo.git("ls-remote", "--get-url", "up").strip()
        self.assertEqual(url(), "https://example.invalid/team/proj.git")
        self.repo.set_ssh_over_https(True)
        self.assertEqual(url(), "git@example.invalid:team/proj.git")
        self.repo.set_ssh_over_https(False)
        self.assertEqual(url(), "https://example.invalid/team/proj.git")
        self.assertNotIn("insteadof", sh_out(self.path, "config", "--list").lower())
        self.assertTrue(is_https_auth_error(GitError(["pull"], 128,
            "fatal: could not read Username for 'https://github.com': terminal prompts disabled")))
        self.assertFalse(is_https_auth_error(GitError(["pull"], 1, "CONFLICT (content)")))

    def test_repository_from_subdir(self):
        os.makedirs(os.path.join(self.path, "sub"))
        r = Repository(os.path.join(self.path, "sub"))
        self.assertEqual(os.path.realpath(r.path), os.path.realpath(self.path))


def C(sha, *parents):
    return Commit(sha, list(parents), "a", "e", 0, [], sha)


class TestGraph(unittest.TestCase):
    def test_linear(self):
        rows = layout([C("c", "b"), C("b", "a"), C("a")])
        self.assertEqual([r.column for r in rows], [0, 0, 0])
        self.assertTrue(all(r.width == 1 for r in rows))

    def test_branch_and_merge(self):
        # m merges f into d; f and d both come from a
        commits = [C("m", "d", "f"), C("d", "a"), C("f", "a"), C("a")]
        rows = layout(commits)
        self.assertEqual(rows[0].column, 0)
        self.assertTrue(rows[0].is_merge)
        self.assertEqual(rows[1].column, 0)
        self.assertEqual(rows[2].column, 1)   # side branch in its own lane
        self.assertEqual(rows[3].column, 0)
        # f's line bends back into lane 0, where its parent a already waits
        self.assertTrue(any(e.x1 == 1 and e.y1 == 0.5 and e.x2 == 0 and e.y2 == 1.0 for e in rows[2].edges))
        self.assertEqual(rows[3].width, 1)

    def test_two_tips(self):
        rows = layout([C("x", "a"), C("y", "a"), C("a")])
        self.assertEqual([r.column for r in rows], [0, 1, 0])
        self.assertEqual(rows[1].width, 2)


if __name__ == "__main__":
    unittest.main()
