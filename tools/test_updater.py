#!/usr/bin/env python3
"""Tests for tools/updater.py: the version it reads, the checks that stop an update (changes of
its own, a diverged clone), the run itself against a throwaway origin and clone in a temp folder
(nothing outside it is touched), the state the page shows, and the root-owned copy.
Run: python3 -m unittest tools/test_updater.py"""
import fcntl
import importlib.util
import json
import os
import pwd
import subprocess
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("updater", os.path.join(HERE, "updater.py"))
updater = importlib.util.module_from_spec(spec)
spec.loader.exec_module(updater)

ME = pwd.getpwuid(os.getuid()).pw_name


class RepoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        t = self.tmp.name
        self.env = {**os.environ, "HOME": t, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
                    "GIT_AUTHOR_NAME": "T", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "T",
                    "GIT_COMMITTER_EMAIL": "t@example.invalid", "GIT_COMMITTER_DATE": "2026-01-02T03:04:05+00:00"}
        self.origin, self.clone, self.other = (os.path.join(t, n) for n in ("origin.git", "clone", "other"))
        self.git(t, "init", "-q", "--bare", "-b", "main", self.origin)
        self.git(t, "clone", "-q", self.origin, self.other)
        self.commit(self.other, "app.txt", "one\n", "First version")
        self.git(self.other, "push", "-q", "origin", "main")
        self.git(t, "clone", "-q", self.origin, self.clone)
        self.cfg = updater.Config(self.clone, ME, os.path.join(t, "data"), os.path.join(t, "state"), drop=[])
        os.makedirs(self.cfg.admin)
        self.reader = updater.Git(self.clone)          # as the page reads it
        self.owner = updater.Git(self.clone, [])       # as the run does

    def git(self, cwd, *args):
        done = subprocess.run(["git", "-C", cwd, *args], env=self.env, capture_output=True, text=True)
        self.assertEqual(0, done.returncode, done.stderr)
        return done.stdout.strip()

    def commit(self, repo, name, text, message):
        with open(os.path.join(repo, name), "w") as f:
            f.write(text)
        self.git(repo, "add", name)
        self.git(repo, "commit", "-q", "-m", message)

    def publish(self, name="app.txt", text="two\n", message="Second version"):
        """A new commit on origin (made in another clone)."""
        self.git(self.other, "pull", "-q", "--ff-only")
        self.commit(self.other, name, text, message)
        self.git(self.other, "push", "-q", "origin", "main")
        return self.git(self.other, "rev-parse", "HEAD")

    def stub(self, code=0, marker=None):
        """An installer that says what it does, writes a marker, and ends with `code`."""
        script = os.path.join(self.tmp.name, "installer.sh")
        with open(script, "w") as f:
            f.write(f'echo "== Tile server"\necho working\n{f"touch {marker}" if marker else ""}\necho "== Checks"\nexit {code}\n')
        return ["/bin/sh", script], {"PATH": os.environ["PATH"]}

    def head(self):
        return self.git(self.clone, "rev-parse", "HEAD")


class ReadingTest(RepoTest):
    def test_version_has_commit_short_hash_date_subject_and_branch(self):
        v = updater.version(self.reader)
        self.assertEqual(self.head(), v["commit"])
        self.assertEqual(v["commit"][:len(v["short"])], v["short"])
        self.assertEqual(("2026-01-02", "First version", "main"), (v["date"], v["subject"], v["branch"]))

    def test_a_folder_that_is_not_a_clone_has_no_version(self):
        plain = os.path.join(self.tmp.name, "plain")
        os.makedirs(plain)
        self.assertIsNone(updater.version(updater.Git(plain)))
        self.assertIn("not a git clone", updater.assess(updater.Git(plain))["problem"])

    def test_up_to_date_and_behind(self):
        a = updater.assess(self.reader)
        self.assertEqual((0, 0, None, "origin/main"), (a["ahead"], a["behind"], a["problem"], a["upstream"]))
        self.publish()
        self.git(self.clone, "fetch", "-q")
        a = updater.assess(self.reader)
        self.assertEqual((0, 1, None), (a["ahead"], a["behind"], a["problem"]))

    def test_ahead_is_not_a_problem_but_diverged_is(self):
        self.commit(self.clone, "mine.txt", "x\n", "Local work")
        a = updater.assess(self.reader)
        self.assertEqual((1, 0, None), (a["ahead"], a["behind"], a["problem"]))
        self.publish()
        self.git(self.clone, "fetch", "-q")
        a = updater.assess(self.reader)
        self.assertEqual((1, 1), (a["ahead"], a["behind"]))
        self.assertIn("not on origin", a["problem"])
        self.assertIn("by hand", a["problem"])

    def test_changes_of_its_own_stop_it_but_untracked_files_do_not(self):
        with open(os.path.join(self.clone, "stray.txt"), "w") as f:
            f.write("not tracked\n")
        self.assertIsNone(updater.assess(self.reader)["problem"])
        with open(os.path.join(self.clone, "app.txt"), "w") as f:
            f.write("edited on the server\n")
        a = updater.assess(self.reader)
        self.assertEqual(["app.txt"], a["changed"])
        self.assertIn("1 file of the server software was changed", a["problem"])
        self.assertIn("never discards", a["problem"])

    def test_no_branch_and_no_upstream_are_said_in_plain_words(self):
        self.git(self.clone, "checkout", "-q", "--detach")
        self.assertIn("not on a branch", updater.assess(self.reader)["problem"])
        self.git(self.clone, "checkout", "-q", "-b", "local-only")
        self.assertIn("does not follow a branch of origin", updater.assess(self.reader)["problem"])


class RunTest(RepoTest):
    def run_update(self, command=None):
        return updater.run(self.cfg, command or self.stub())

    def status(self):
        return updater.read_status(self.cfg)

    def test_nothing_new_changes_nothing_and_runs_no_installer(self):
        marker = os.path.join(self.tmp.name, "ran")
        before = self.head()
        self.assertEqual("current", self.run_update(self.stub(marker=marker)))
        self.assertEqual(before, self.head())
        self.assertFalse(os.path.exists(marker))
        self.assertIn("Already up to date", self.status()["message"])

    def test_new_changes_are_fast_forwarded_then_the_installer_runs(self):
        marker = os.path.join(self.tmp.name, "ran")
        old, new = self.head(), self.publish()
        self.assertEqual("done", self.run_update(self.stub(marker=marker)))
        self.assertEqual(new, self.head())
        self.assertTrue(os.path.exists(marker))
        s = self.status()
        self.assertEqual((old, new, 0), (s["from"], s["to"], s["exit"]))
        self.assertTrue(s["finished"] >= s["started"])
        log = "\n".join(updater.log_tail(self.cfg))
        self.assertIn("== Tile server", log)
        self.assertIn("working", log)

    def test_a_failing_installer_is_failed_with_the_log_and_runs_again_on_the_next_press(self):
        new = self.publish()
        self.assertEqual("failed", self.run_update(self.stub(code=3)))
        s = self.status()
        self.assertEqual((3, new), (s["exit"], s["to"]))
        self.assertIn("did not finish", s["message"])
        self.assertIn("== The installer ended with exit code 3", updater.log_tail(self.cfg)[-1])
        self.assertEqual(new, self.head())
        # The software is new now, so nothing is to be fetched; the next press runs the installer again.
        marker = os.path.join(self.tmp.name, "ran")
        self.assertEqual("done", self.run_update(self.stub(marker=marker)))
        self.assertTrue(os.path.exists(marker))
        self.assertFalse(self.status()["install_pending"])
        self.assertEqual("current", self.run_update(), "and after that there is nothing to do")

    def test_changes_of_its_own_stop_before_anything_is_touched(self):
        marker = os.path.join(self.tmp.name, "ran")
        self.publish()
        path = os.path.join(self.clone, "app.txt")
        with open(path, "w") as f:
            f.write("edited on the server\n")
        old = self.head()
        self.assertEqual("failed", self.run_update(self.stub(marker=marker)))
        self.assertEqual(old, self.head())
        with open(path) as f:
            self.assertEqual("edited on the server\n", f.read())
        self.assertFalse(os.path.exists(marker))
        self.assertIn("changed on this server", self.status()["message"])

    def test_a_diverged_clone_is_left_as_it_is(self):
        marker = os.path.join(self.tmp.name, "ran")
        self.commit(self.clone, "mine.txt", "x\n", "Local work")
        self.publish()
        mine = self.head()
        self.assertEqual("failed", self.run_update(self.stub(marker=marker)))
        self.assertEqual(mine, self.head())
        self.assertFalse(os.path.exists(marker))
        self.assertIn("not on origin", self.status()["message"])

    def test_a_clone_that_is_only_ahead_is_up_to_date(self):
        self.commit(self.clone, "mine.txt", "x\n", "Local work")
        mine = self.head()
        self.assertEqual("current", self.run_update())
        self.assertEqual(mine, self.head())

    def test_origin_that_cannot_be_reached_is_said(self):
        self.git(self.clone, "remote", "set-url", "origin", os.path.join(self.tmp.name, "nowhere.git"))
        self.assertEqual("failed", self.run_update())
        self.assertIn("could not be reached", self.status()["message"])

    def test_a_build_holding_the_lock_refuses_the_update_and_nothing_changes(self):
        marker = os.path.join(self.tmp.name, "ran")
        self.publish()
        old = self.head()
        with open(self.cfg.lock_file, "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertEqual("failed", self.run_update(self.stub(marker=marker)))
        self.assertEqual(old, self.head())
        self.assertFalse(os.path.exists(marker))
        self.assertIn("map build", self.status()["message"])

    def test_the_lock_is_held_during_the_install_and_let_go_after(self):
        self.publish()
        check = os.path.join(self.tmp.name, "check.py")
        mark = os.path.join(self.tmp.name, "held")
        with open(check, "w") as f:
            f.write(f"import fcntl, sys\nf = open({self.cfg.lock_file!r}, 'a')\n"
                    f"try:\n    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)\nexcept OSError:\n    open({mark!r}, 'w').close()\n")
        self.assertEqual("done", self.run_update((["python3", check], {"PATH": os.environ["PATH"]})))
        self.assertTrue(os.path.exists(mark), "a build could not start while the installer ran")
        again = updater.take_lock(self.cfg)
        self.assertIsNotNone(again, "the lock is let go at the end")
        again.close()

    def test_status_and_log_are_in_the_state_folder_only(self):
        self.publish()
        before = set(os.listdir(self.cfg.admin))
        self.run_update()
        self.assertEqual({"status.json", "log"}, set(os.listdir(self.cfg.state_dir)))
        self.assertEqual(before | {"build.lock"}, set(os.listdir(self.cfg.admin)))

    def test_the_log_replaces_the_last_one_and_has_no_colour_codes(self):
        self.publish()
        script = os.path.join(self.tmp.name, "colour.sh")
        with open(script, "w") as f:
            f.write("printf '\\033[32mgreen line\\033[0m\\n'\n")
        self.run_update((["/bin/sh", script], {"PATH": os.environ["PATH"]}))
        self.assertIn("green line", updater.log_tail(self.cfg))
        self.run_update()          # nothing new this time
        self.assertNotIn("green line", updater.log_tail(self.cfg))


class DescribeTest(RepoTest):
    """The result area of the page: heading, sentence and whether the log is open, for each state."""

    def describe(self, state=None, **kw):
        status = updater.read_status(self.cfg)
        version = updater.version(self.reader)
        return updater.describe(state or status.get("state"), status, version, **kw)

    def run_update(self, command=None):
        return updater.run(self.cfg, command or self.stub())

    def test_working_says_the_step_and_that_the_update_carries_on(self):
        r = updater.describe("running", {"step": "Installing"}, None)
        self.assertEqual(("working", "Update Running", False), (r["tone"], r["heading"], r["log_open"]))
        self.assertTrue(r["sentence"].startswith("Now: Installing. "))
        self.assertIn("carries on", r["sentence"])
        self.assertIn("unavailable for a moment", r["sentence"])
        r = updater.describe("requested", {}, None)
        self.assertEqual(("working", "Starting Update"), (r["tone"], r["heading"]))

    def test_updated_says_the_new_version_and_that_nothing_more_is_needed(self):
        self.publish()
        self.run_update()
        v = updater.version(self.reader)
        r = self.describe()
        self.assertEqual(("ok", "Update Complete", False), (r["tone"], r["heading"], r["log_open"]))
        self.assertEqual(f"The server was updated to version {v['short']} ({v['date']}). Nothing more is needed.", r["sentence"])

    def test_the_installer_run_again_is_a_success_that_says_so(self):
        self.publish()
        self.run_update(self.stub(code=1))          # fails: the next press runs the installer again
        self.run_update()
        r = self.describe()
        self.assertEqual(("ok", "Update Complete"), (r["tone"], r["heading"]))
        self.assertIn("The installer ran again and finished.", r["sentence"])
        self.assertIn("Nothing more is needed.", r["sentence"])

    def test_already_up_to_date_is_a_success_with_nothing_to_do(self):
        self.run_update()
        r = self.describe()
        self.assertEqual(("ok", "Already Up to Date", False), (r["tone"], r["heading"], r["log_open"]))
        self.assertEqual("This server already has the newest software. Nothing was changed, and nothing more is needed.", r["sentence"])

    def test_each_way_to_fail_says_what_stopped_it_and_what_to_do_and_opens_the_log(self):
        cases = {}
        # changed files
        self.publish()
        path = os.path.join(self.clone, "app.txt")
        with open(path, "w") as f:
            f.write("edited\n")
        self.run_update()
        cases["dirty"] = self.describe()
        self.git(self.clone, "checkout", "-q", "--", "app.txt")
        # diverged
        self.commit(self.clone, "mine.txt", "x\n", "Local work")
        self.run_update()
        cases["diverged"] = self.describe()
        self.git(self.clone, "reset", "-q", "--hard", "HEAD~1")
        # no connection to origin
        good = self.git(self.clone, "remote", "get-url", "origin")
        self.git(self.clone, "remote", "set-url", "origin", os.path.join(self.tmp.name, "nowhere.git"))
        self.run_update()
        cases["origin"] = self.describe()
        self.git(self.clone, "remote", "set-url", "origin", good)
        # a build is running
        with open(self.cfg.lock_file, "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.run_update()
        cases["build"] = self.describe()
        # the installer fails
        self.run_update(self.stub(code=2))
        cases["installer"] = self.describe()
        for name, r in cases.items():
            self.assertEqual(("failed", "Update Failed", True), (r["tone"], r["heading"], r["log_open"]), name)
        self.assertIn("changed on this server", cases["dirty"]["sentence"])
        self.assertIn("Save or undo them on the server, then press Update Now.", cases["dirty"]["sentence"])
        self.assertIn("Nothing was changed.", cases["dirty"]["sentence"])
        self.assertIn("not on origin", cases["diverged"]["sentence"])
        self.assertIn("Update it by hand on the server.", cases["diverged"]["sentence"])
        self.assertEqual("The server could not reach origin, so it cannot tell whether there is anything new. Nothing was changed. "
                         "Check the server's internet connection, then press Update Now again.", cases["origin"]["sentence"])
        self.assertEqual("A map build, an aerial imagery change or Free Up Storage is running. Nothing was changed. Press Update Now again when it has finished.",
                         cases["build"]["sentence"])
        self.assertIn("installer did not finish", cases["installer"]["sentence"])
        self.assertIn("press Update Now again: it runs the installer again", cases["installer"]["sentence"])

    def test_an_interrupted_update_and_a_helper_that_did_not_start(self):
        updater.write_status(self.cfg, state="running", started=1001)
        state, status = updater.state_of(self.cfg, 1000, live=False, now=1100)
        r = updater.describe(state, status, None)
        self.assertEqual(("failed", "Update Failed", True), (r["tone"], r["heading"], r["log_open"]))
        self.assertEqual("The update was interrupted before it finished (the server may have restarted). Press Update Now again to finish it.", r["sentence"])
        updater.write_status(self.cfg, state="idle", started=0)
        state, status = updater.state_of(self.cfg, 1000, live=False, now=1000 + updater.WAIT + 1)
        r = updater.describe(state, status, None)
        self.assertEqual("failed", r["tone"])
        self.assertIn("did not start", r["sentence"])

    def test_an_interrupted_install_is_run_again_by_the_next_press(self):
        # The run stopped after the files came in, before the installer ended: nothing is new, yet it must install.
        self.publish()
        script = os.path.join(self.tmp.name, "hang.sh")
        with open(script, "w") as f:
            f.write("exit 0\n")
        self.git(self.clone, "pull", "-q", "--ff-only")
        new = self.head()
        updater.write_status(self.cfg, state="running", started=1, install_pending=True, to=new)
        marker = os.path.join(self.tmp.name, "ran")
        self.assertEqual("done", updater.run(self.cfg, self.stub(marker=marker)))
        self.assertTrue(os.path.exists(marker))

    def test_blocked_is_one_area_too_and_an_unset_up_server_has_none(self):
        r = updater.describe("idle", {}, None, blocked="A map build, or Free Up Storage, is running. Update when it has finished.")
        self.assertEqual(("failed", "Update Not Possible", False), (r["tone"], r["heading"], r["log_open"]))
        self.assertIn("Update when it has finished", r["sentence"])
        self.assertIsNone(updater.describe("failed", {"reason": "origin"}, None, blocked="x", installed=False))
        self.assertIsNone(updater.describe("idle", {}, None))
        # While one runs, "working" wins over any reason it could not be started again.
        self.assertEqual("working", updater.describe("running", {"step": "Installing"}, None, blocked="x")["tone"])

    def test_an_unknown_reason_still_says_something_and_points_to_the_log(self):
        r = updater.describe("failed", {"reason": "other", "message": "The update stopped: boom"}, None)
        self.assertEqual(("failed", True), (r["tone"], r["log_open"]))
        self.assertIn("boom", r["sentence"])
        self.assertIn("press Update Now again", r["sentence"])

    def test_every_sentence_is_a_sentence_in_the_approved_terms(self):
        spots = []
        for state, status in (("running", {"step": "Installing"}), ("requested", {}), ("done", {"from": "a", "to": "b"}), ("current", {}),
                              *(("failed", {"reason": k, "message": "m."}) for k in
                                ("dirty", "diverged", "origin", "build_running", "merge", "installer", "installer_start", "interrupted", "helper", "other"))):
            r = updater.describe(state, status, {"short": "abc1234", "date": "2026-01-02"})
            spots.append(r)
            self.assertTrue(r["sentence"].rstrip().endswith((".", "…")), r)
            self.assertNotIn("  ", r["sentence"])
            self.assertEqual(r["heading"], r["heading"].strip())
            self.assertFalse({"box"} & set(r["sentence"].lower().split()), "'server', not 'box'")
        self.assertEqual({"Update Running", "Starting Update", "Update Complete", "Already Up to Date", "Update Failed"}, {r["heading"] for r in spots})


class StateTest(RepoTest):
    def test_the_state_the_page_shows(self):
        cfg = self.cfg
        self.assertEqual("idle", updater.state_of(cfg, None, live=False)[0])
        # Pressed, the helper not started yet: requested; after a while: failed with the reason.
        self.assertEqual("requested", updater.state_of(cfg, 1000, live=False, now=1010)[0])
        state, status = updater.state_of(cfg, 1000, live=False, now=1000 + updater.WAIT + 1)
        self.assertEqual("failed", state)
        self.assertIn("did not start", status["message"])
        # Running, and systemd says so.
        updater.write_status(cfg, state="running", started=1001, step="Installing")
        self.assertEqual("running", updater.state_of(cfg, 1000, live=True, now=1100)[0])
        self.assertTrue(updater.busy("running") and updater.busy("requested") and not updater.busy("done"))
        # Running in the file, but the service is gone (a restart of the machine): failed, said so.
        state, status = updater.state_of(cfg, 1000, live=False, now=1100)
        self.assertEqual("failed", state)
        self.assertIn("interrupted", status["message"])
        # Finished after the press: what it ended in.
        updater.write_status(cfg, state="done", started=1001, finished=1050)
        self.assertEqual("done", updater.state_of(cfg, 1000, live=False, now=1100)[0])
        # Finished before the press (an old result), and the press is new: requested.
        self.assertEqual("requested", updater.state_of(cfg, 2000, live=False, now=2001)[0])

    def test_it_is_installed_only_when_the_helper_and_both_units_are_there(self):
        helper = os.path.join(self.tmp.name, "update-run")
        units = tuple(os.path.join(self.tmp.name, n) for n in ("a.path", "a.service"))
        self.assertFalse(updater.installed(None, helper, units))
        for p in (helper, *units):
            open(p, "w").close()
        self.assertTrue(updater.installed(None, helper, units))
        os.remove(units[1])
        self.assertFalse(updater.installed(None, helper, units))


class InstallerChoiceTest(RepoTest):
    def write_env(self, text):
        with open(os.path.join(self.clone, ".env"), "w") as f:
            f.write(text)

    def test_a_machine_with_its_own_nginx_uses_install_nginx(self):
        self.write_env("FIELDMAP_NGINX_DIR='/etc/nginx/fieldmap.d'\n")
        cmd, env = updater.installer_command(self.cfg)
        self.assertEqual(["/bin/bash", os.path.join(self.clone, "scripts", "install-nginx.sh")], cmd)
        self.assertNotIn("REMOTE", env)

    def test_the_others_use_install_sh_and_leave_remote_access_out_where_it_was(self):
        cmd, env = updater.installer_command(self.cfg)
        self.assertEqual(["/bin/bash", os.path.join(self.clone, "scripts", "install.sh")], cmd)
        self.assertEqual("1", env["FIELDMAP_UPDATE_RUN"])
        os.makedirs(os.path.join(self.cfg.data, "remote", "run"))
        open(os.path.join(self.cfg.data, "remote", "run", "no-remote"), "w").close()
        self.assertEqual("--no-remote", updater.installer_command(self.cfg)[0][-1])
        self.write_env("FIELDMAP_NGINX_DIR=/x\n")
        self.assertEqual("no", updater.installer_command(self.cfg)[1]["REMOTE"])

    def test_nothing_from_a_request_reaches_the_command(self):
        # The request is a file that is touched; the run reads .env and the clone, never the request.
        with open(self.cfg.request_file, "w") as f:
            f.write("--evil; rm -rf /\n")
        cmd, env = updater.installer_command(self.cfg)
        self.assertNotIn("evil", " ".join(cmd) + json.dumps(env))


class CopyTest(RepoTest):
    def test_the_installed_copy_has_the_clone_owner_and_data_written_in(self):
        text = updater.bake("/opt/fieldmap-server", "someone", "/srv/maps")
        self.assertEqual(1, text.count('\nBAKED = {"repo"'))
        out = os.path.join(self.tmp.name, "update-run")
        with open(out, "w") as f:
            f.write(text)
        import importlib.machinery
        loader = importlib.machinery.SourceFileLoader("baked", out)          # the real file has no .py
        s = importlib.util.spec_from_loader("baked", loader)
        m = importlib.util.module_from_spec(s)
        loader.exec_module(m)
        self.assertEqual({"repo": "/opt/fieldmap-server", "owner": "someone", "data": "/srv/maps"}, m.BAKED)
        cfg = m.Config.baked()
        self.assertEqual(("/opt/fieldmap-server", "/srv/maps/admin/build.lock"), (cfg.repo, cfg.lock_file))

    def test_the_copy_imports_only_the_standard_library(self):
        import ast
        with open(os.path.join(HERE, "updater.py")) as f:
            tree = ast.parse(f.read())
        names = {n.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import) for n in node.names}
        names |= {node.module.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        import sys
        self.assertTrue(names <= set(sys.stdlib_module_names), names - set(sys.stdlib_module_names))

    def test_the_source_file_is_not_an_installed_copy(self):
        with self.assertRaises(SystemExit):
            updater.Config.baked()

    def test_the_command_line_takes_nothing_but_run_and_bake(self):
        for argv in (["x"], ["x", "run", "--branch", "evil"], ["x", "pull"], ["x", "bake", "a"]):
            with self.assertRaises(SystemExit):
                updater.main(argv)


class UnitsTest(unittest.TestCase):
    """The privileged path as it is written down: what the units run, and that the installers put it in."""
    REPO = os.path.dirname(HERE)

    def text(self, *parts):
        with open(os.path.join(self.REPO, *parts)) as f:
            return f.read()

    def test_the_path_unit_watches_one_file_and_starts_one_service(self):
        lines = [l for l in self.text("systemd", "fieldmap-update.path").splitlines() if l and not l.startswith("#")]
        self.assertIn("PathChanged=/opt/fieldmap-server/data/admin/update-request", lines)
        self.assertIn("Unit=fieldmap-update.service", lines)

    def test_the_service_runs_the_root_owned_copy_with_one_fixed_argument(self):
        lines = [l for l in self.text("systemd", "fieldmap-update.service").splitlines() if l and not l.startswith("#")]
        self.assertEqual(["ExecStart=/usr/bin/python3 /usr/local/lib/fieldmap-server/update-run run"], [l for l in lines if l.startswith("Exec")])
        self.assertIn("User=root", lines)
        self.assertIn("Type=oneshot", lines)
        self.assertFalse([l for l in lines if l.startswith("Environment") or "%" in l], "nothing a request could fill in")

    def test_both_installers_set_it_up_and_install_sh_only_lets_root_in_for_the_update(self):
        for name in ("install.sh", "install-nginx.sh"):
            self.assertIn("./scripts/update-setup.sh", self.text("scripts", name), name)
        installer = self.text("scripts", "install.sh")
        self.assertIn('[ "${FIELDMAP_UPDATE_RUN:-}" = 1 ] && [ "$(id -u)" -eq 0 ]', installer)
        self.assertIn("die \"run this script as $OWNER", installer)

    def test_the_setup_makes_no_sudoers_rule_and_opens_no_port(self):
        setup = self.text("scripts", "update-setup.sh")
        code = "\n".join(l for l in setup.splitlines() if not l.lstrip().startswith("#"))
        for word in ("sudoers", "visudo", "ufw", "iptables", "nft", "listen"):
            self.assertNotIn(word, code)


if __name__ == "__main__":
    unittest.main()
