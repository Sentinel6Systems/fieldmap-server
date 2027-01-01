#!/usr/bin/env python3
"""Software Update: bring this server's own software up to date, from the Admin pages.

The page (tools/admin-server.py) shows the installed version and a button. The button does not
run anything itself: it touches one file, and systemd starts fieldmap-update.service, which runs
the root-owned copy of THIS file (made by scripts/update-setup.sh) as

    python3 /usr/local/lib/fieldmap-server/update-run run

That run, as root, does what a person does by hand: `git fetch`, a fast-forward `git merge`
(as the owner of the clone, never as root), then the installer the machine was installed with
(scripts/install.sh, or scripts/install-nginx.sh beside the machine's own nginx), which restarts
the services. It never resets, never discards a local change, and stops when the clone has
changes of its own or has diverged from origin.

What may reach it from a browser: nothing. The request is "a file was touched"; its content is
never read. The clone, its owner and the data folder are written into the root-owned copy when
scripts/update-setup.sh makes it (BAKED below); the git branch and remote are the clone's own
(the branch as checked out, its upstream); the installer is chosen from .env. Status and log are
written to /var/lib/fieldmap-server/update/, a folder only root can write in, so a link put in
the data folder cannot make root write somewhere else.

This file imports only the standard library and nothing from the clone, because the copy runs as
root. The page reads the same file from tools/ for the read-only parts (version, state).

    python3 tools/updater.py bake <clone> <owner> <data folder>     print the copy to install
"""
import fcntl
import json
import os
import pwd
import re
import subprocess
import sys
import time

# scripts/update-setup.sh replaces this line in the root-owned copy: {"repo", "owner", "data"}.
BAKED = None  # BAKED-BY-UPDATE-SETUP

STATE_DIR = "/var/lib/fieldmap-server/update"
HELPER = "/usr/local/lib/fieldmap-server/update-run"
UNITS = ("/etc/systemd/system/fieldmap-update.path", "/etc/systemd/system/fieldmap-update.service")
REQUEST = "update-request"          # in the data folder's admin/: the page touches it
PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
LIVE = ("active", "activating", "reloading")
WAIT = 90                           # seconds the page waits for the helper to start after a press
LOG_LINES = 40


class Config:
    """Where things are. Real runs take it from BAKED; tests make their own."""

    def __init__(self, repo, owner, data, state_dir=STATE_DIR, drop=None):
        self.repo, self.owner, self.data, self.state_dir = repo, owner, data, state_dir
        self.admin = os.path.join(data, "admin")
        self.status_file = os.path.join(state_dir, "status.json")
        self.log_file = os.path.join(state_dir, "log")
        self.lock_file = os.path.join(self.admin, "build.lock")
        self.request_file = os.path.join(self.admin, REQUEST)
        # What starts a command as the owner of the clone (root only: otherwise it is already the owner).
        if drop is None:
            drop = ["runuser", "-u", owner, "--"] if os.geteuid() == 0 and owner != "root" else []
        self.drop = drop

    @classmethod
    def baked(cls):
        if not BAKED:
            raise SystemExit("update-run: this is not the installed copy (scripts/update-setup.sh makes it).")
        return cls(BAKED["repo"], BAKED["owner"], BAKED["data"])


def from_clone(root):
    """What the page needs: the clone it runs from, its data folder (as .env says)."""
    data = setting(root, "FIELDMAP_DATA") or os.path.join(root, "data")
    return Config(root, pwd.getpwuid(os.stat(root).st_uid).pw_name, data, drop=[])


def setting(repo, name):
    """NAME from the clone's .env, as scripts/common.sh reads it: the last assignment, quotes off."""
    value = ""
    try:
        with open(os.path.join(repo, ".env")) as f:
            for line in f:
                if line.startswith(name + "="):
                    value = line.rstrip("\n").split("=", 1)[1]
    except OSError:
        return ""
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1]
    return value


# ---------- git ----------

class Git:
    """git in the clone. `drop` says how it is started: None, read-only for the page (git told that
    the clone is safe: the page may be another user than its owner); [] as the user already is the
    owner; or a command that becomes the owner (runuser, as root)."""

    def __init__(self, repo, drop=None, home=None):
        self.repo = repo
        self.drop = drop
        env = {"PATH": PATH, "LC_ALL": "C", "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"}
        if home:
            env["HOME"] = home
        elif os.environ.get("HOME"):
            env["HOME"] = os.environ["HOME"]
        self.env = env

    def run(self, *args, timeout=60):
        """(exit code, output) of one git command. The output is stdout, with stderr after it."""
        if self.drop is None:
            cmd = ["git", "-c", f"safe.directory={self.repo}", "-C", self.repo, *args]
        elif self.drop:
            # The environment goes in through env: the owner's home, so that git reads the owner's settings.
            cmd = [*self.drop, "env", *(f"{k}={v}" for k, v in self.env.items()), "git", "-C", self.repo, *args]
        else:
            cmd = ["git", "-C", self.repo, *args]
        try:
            done = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=self.env, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired) as e:
            return 124, f"{type(e).__name__}: {e}"
        return done.returncode, (done.stdout + done.stderr).strip()


def version(git):
    """The installed version: commit, short hash, date, subject, branch. None without a git clone."""
    rc, out = git.run("log", "-1", "--format=%H%n%h%n%cs%n%s")
    if rc != 0:
        return None
    commit, short, date, subject = (out.split("\n") + ["", "", "", ""])[:4]
    rc, branch = git.run("rev-parse", "--abbrev-ref", "HEAD")
    return {"commit": commit, "short": short, "date": date, "subject": subject, "branch": branch if rc == 0 else ""}


def checked_at(git):
    """When origin was last asked (git fetch), or None."""
    rc, path = git.run("rev-parse", "--git-path", "FETCH_HEAD")
    if rc != 0:
        return None
    path = path if os.path.isabs(path) else os.path.join(git.repo, path)
    try:
        return os.path.getmtime(path)
    except OSError:
        return None


def assess(git):
    """Whether the clone can be brought up to date by a fast-forward: its branch, upstream, how far
    ahead of and behind it is, and its own changes. `problem` is the reason in plain words when it
    cannot, else None."""
    out = {"branch": "", "upstream": "", "ahead": 0, "behind": 0, "changed": [], "problem": None, "kind": None}
    rc, branch = git.run("rev-parse", "--abbrev-ref", "HEAD")
    if rc != 0:
        out["problem"] = "This server's software is not a git clone, so it cannot update itself. Update it by hand on the server."
        out["kind"] = "not_clone"
        return out
    out["branch"] = branch
    if branch == "HEAD":
        out["problem"] = "The software is not on a branch (a fixed version is checked out), so there is nothing to update to. Check out a branch on the server first."
        out["kind"] = "detached"
        return out
    rc, upstream = git.run("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    if rc != 0:
        out["problem"] = f"The branch {branch} does not follow a branch of origin, so there is nothing to update to. Set one on the server with git branch --set-upstream-to."
        out["kind"] = "no_upstream"
        return out
    out["upstream"] = upstream
    rc, counts = git.run("rev-list", "--left-right", "--count", "HEAD...@{u}")
    if rc == 0 and len(counts.split()) == 2:
        out["ahead"], out["behind"] = (int(n) for n in counts.split())
    rc, names = git.run("diff", "--name-only", "HEAD")          # tracked files changed, staged or not
    out["changed"] = names.splitlines() if rc == 0 else []
    if out["changed"]:
        n = len(out["changed"])
        names = ", ".join(out["changed"][:3]) + (" and more" if n > 3 else "")
        out["kind"] = "dirty"
        out["problem"] = (f"{n} file{'s' if n != 1 else ''} of the server software "
                          f"{'were' if n != 1 else 'was'} changed on this server ({names}). The update never discards changes. "
                          "Nothing was changed. Save or undo them on the server, then press Update Now.")
    elif out["ahead"] and out["behind"]:
        out["kind"] = "diverged"
        out["problem"] = (f"This copy has {out['ahead']} change{'s' if out['ahead'] != 1 else ''} that "
                          f"{'are' if out['ahead'] != 1 else 'is'} not on origin, and origin has {out['behind']} new one"
                          f"{'s' if out['behind'] != 1 else ''}, so it cannot be brought up to date without a merge. "
                          "Nothing was changed. Update it by hand on the server.")
    return out


# ---------- status ----------

def read_status(cfg):
    try:
        with open(cfg.status_file) as f:
            value = json.load(f)
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def write_status(cfg, **fields):
    """Keeps the status of this run (merged with what was written before in it), atomically."""
    os.makedirs(cfg.state_dir, mode=0o755, exist_ok=True)
    now = read_status(cfg)
    now.update(fields)
    tmp = os.path.join(cfg.state_dir, f".status.{os.getpid()}")
    with open(tmp, "w") as f:
        json.dump(now, f)
    os.chmod(tmp, 0o644)
    os.replace(tmp, cfg.status_file)
    return now


def log_tail(cfg, lines=LOG_LINES):
    try:
        with open(cfg.log_file, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 20000))
            text = f.read().decode(errors="replace")
    except OSError:
        return []
    text = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", text)
    return text.splitlines()[-lines:]


def unit_state():
    """What systemd says of the update service ('active', 'activating', 'inactive', ...)."""
    try:
        done = subprocess.run(["systemctl", "is-active", "fieldmap-update.service"], capture_output=True, text=True, timeout=10)
        return done.stdout.strip() or "unknown"
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"


def installed(cfg=None, helper=HELPER, units=UNITS):
    """True when scripts/update-setup.sh has been run here: the helper and both units are there."""
    return os.path.isfile(helper) and all(os.path.isfile(u) for u in units)


def state_of(cfg, requested=None, live=None, now=None):
    """What the page shows: (state, status). state: idle, requested (pressed, the helper has not
    started), running, done, current (nothing new), failed. `requested` is when the page last
    touched the request file; `live` says whether systemd runs the service."""
    now = time.time() if now is None else now
    status = read_status(cfg)
    state = status.get("state") or "idle"
    if state == "running":
        if live is None:
            live = unit_state() in LIVE
        if not live:
            status = {**status, "reason": "interrupted", "message": "The update was interrupted (the server restarted, or the helper was stopped). Look at the log, then try again."}
            state = "failed"
    if requested and (status.get("started") or 0) < requested and state != "running":
        state = "requested" if now - requested < WAIT else "failed"
        if state == "failed":
            status = {**status, "reason": "helper", "message": "The update helper did not start. Is fieldmap-update.path installed? Run the installer by hand once (see the guide)."}
    return state, status


def busy(state):
    return state in ("requested", "running")


def describe(state, status, version=None, blocked=None, installed=True):
    """The result area of the page: None when there is nothing to show, else {tone, heading, sentence,
    log_open, step}. `tone` is working, ok or failed (the page gives each its icon and colour, and the
    words say it too); `sentence` says what happened and what to do next, so that no log has to be read;
    the log is open on a failure only. `blocked` is why the button cannot be pressed now, if it cannot."""
    if not installed:
        return None
    step = status.get("step") or ""
    short = (version or {}).get("short") or ""
    seen = f"{short} ({version['date']})" if short and version.get("date") else short
    own = (lambda text: {"tone": "failed", "heading": "Update Failed", "sentence": text, "log_open": True, "step": ""})

    def result(tone, heading, sentence, log_open=False, step=""):
        return {"tone": tone, "heading": heading, "sentence": sentence, "log_open": log_open, "step": step}

    if state == "requested":
        return result("working", "Starting Update", "Waiting for the server to start the update.")
    if state == "running":
        now = f"Now: {step}. " if step else ""
        return result("working", "Update Running", f"{now}You can leave this page open or close it; the update carries on. "
                      "The page may be unavailable for a moment while the server restarts its services.", step=step)
    if blocked:
        return result("failed", "Update Not Possible", blocked)
    if state == "done":
        on = f" The server is on version {seen}." if seen else ""
        if status.get("from") and status.get("from") == status.get("to"):
            return result("ok", "Update Complete", f"The installer ran again and finished.{on} Nothing more is needed.")
        return result("ok", "Update Complete", (f"The server was updated to version {seen}." if seen else "The server was updated.") + " Nothing more is needed.")
    if state == "current":
        return result("ok", "Already Up to Date", "This server already has the newest software. Nothing was changed, and nothing more is needed.")
    if state == "failed":
        message = status.get("message") or ""
        sentence = {
            "dirty": message, "diverged": message, "not_clone": message, "detached": message, "no_upstream": message,
            "origin": "The server could not reach origin, so it cannot tell whether there is anything new. Nothing was changed. "
                      "Check the server's internet connection, then press Update Now again.",
            "build_running": "A map build, an aerial imagery change or Free Up Storage is running. Nothing was changed. Press Update Now again when it has finished.",
            "merge": "The new files could not be brought in, so nothing was installed. Press Update Now again; if it fails again, update by hand on the server.",
            "installer": "The new software was brought in, but the installer did not finish, so some services may still run the old software. "
                         "Fix what the log below says, then press Update Now again: it runs the installer again.",
            "installer_start": "The new software was brought in, but the installer could not be started. Press Update Now again; if it fails again, update by hand on the server.",
            "interrupted": "The update was interrupted before it finished (the server may have restarted). Press Update Now again to finish it.",
            "helper": "The update did not start. Software Update may not be set up on this server: update it by hand on the server once. "
                      "Or the update service is stopped.",
        }.get(status.get("reason") or "", "")
        return own(sentence or (f"The update stopped unexpectedly. {message} Look at the log below, then press Update Now again."
                                if message else "The update stopped unexpectedly. Look at the log below, then press Update Now again."))
    return None


# ---------- the run ----------

def installer_command(cfg):
    """The installer this machine was installed with, named by .env: install-nginx.sh beside the
    machine's own nginx, else install.sh (a PC or a Raspberry Pi); the same options as the first
    install where they matter (remote access left out)."""
    left_out = os.path.exists(os.path.join(cfg.data, "remote", "run", "no-remote"))
    env = {"PATH": PATH, "LC_ALL": "C", "TERM": "dumb", "DEBIAN_FRONTEND": "noninteractive", "HOME": "/root", "FIELDMAP_UPDATE_RUN": "1"}
    if setting(cfg.repo, "FIELDMAP_NGINX_DIR"):
        if left_out:
            env["REMOTE"] = "no"
        return ["/bin/bash", os.path.join(cfg.repo, "scripts", "install-nginx.sh")], env
    return ["/bin/bash", os.path.join(cfg.repo, "scripts", "install.sh"), *(["--no-remote"] if left_out else [])], env


def take_lock(cfg):
    """The build lock (the one builds, aerial imagery changes and Free Up Storage hold): the open file, or None while held.
    Opened without following a link, and never chmod-ed: a flock needs no write access, and the file is
    made with the mode the Map Builder's user needs when it is not there yet."""
    flags = getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(cfg.lock_file, os.O_RDONLY | flags)
    except FileNotFoundError:
        old = os.umask(0)
        try:
            fd = os.open(cfg.lock_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL | flags, 0o666)
        except OSError:
            return None
        finally:
            os.umask(old)
    except OSError:
        return None
    f = os.fdopen(fd)
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def run(cfg, command=None):
    """The whole update. Writes its progress to the status file and the log; returns the final state."""
    os.makedirs(cfg.state_dir, mode=0o755, exist_ok=True)
    fd = os.open(cfg.log_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o644)
    log = os.fdopen(fd, "w", buffering=1)

    def say(text):
        log.write(text + "\n")

    def finish(state, message, reason=None, **more):
        write_status(cfg, state=state, message=message, reason=reason, finished=time.time(), step="", **more)
        return state

    # An installer that failed after the files were brought in: the next run runs it again, though nothing is new.
    unfinished = read_status(cfg)
    write_status(cfg, state="running", step="Starting", started=time.time(), finished=None, message="", **{"from": None, "to": None})
    lock = take_lock(cfg)
    if lock is None:
        say("A map build, an aerial imagery change or Free Up Storage holds the build lock.")
        log.close()
        return finish("failed", "A map build, an aerial imagery change or Free Up Storage is running. Update when it has finished.", "build_running")
    try:
        try:
            home = pwd.getpwnam(cfg.owner).pw_dir
        except KeyError:
            return finish("failed", f"The owner of the software ({cfg.owner}) is not a user of this server.", "other")
        git = Git(cfg.repo, cfg.drop, home)
        before = version(git)
        if not before:
            return finish("failed", "This folder is not a git clone, so it cannot update itself.", "not_clone")
        write_status(cfg, step="Checking for updates", **{"from": before["commit"]})
        say(f"== Checking for updates (now {before['short']} on {before['branch']})")
        rc, out = git.run("fetch", "--quiet", timeout=180)
        say(out)
        if rc != 0:
            return finish("failed", "Origin could not be reached, so there is nothing to compare with. Check the server's internet connection.", "origin")
        found = assess(git)
        if found["problem"]:
            say(found["problem"])
            return finish("failed", found["problem"], found["kind"])
        again = bool(unfinished.get("install_pending")) and unfinished.get("to") == before["commit"]
        if not found["behind"] and not again:
            say("Nothing new on origin.")
            return finish("current", "Already up to date. Nothing was changed.", to=before["commit"])
        if found["behind"]:
            write_status(cfg, step=f"Getting {found['behind']} new change{'s' if found['behind'] != 1 else ''}")
            say(f"== Getting {found['behind']} new change(s) from {found['upstream']}")
            rc, out = git.run("merge", "--ff-only", "@{u}", timeout=300)
            say(out)
            if rc != 0:
                return finish("failed", "The new files could not be brought in (git merge --ff-only stopped). Nothing was installed.", "merge")
        else:
            say("== Nothing new on origin, but the installer of the last update did not finish: running it again")
        after = version(git)
        # From here on a run that stops (an error, a restart of the machine) leaves the installer to be run again.
        write_status(cfg, step="Installing", install_pending=True, to=after["commit"] if after else None)
        cmd, env = command if command else installer_command(cfg)
        say(f"== Installing: {' '.join(cmd)}")
        step = "Installing"
        try:
            with subprocess.Popen(cmd, cwd=cfg.repo, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  text=True, errors="replace") as proc:
                for line in proc.stdout:
                    log.write(line)
                    m = re.match(r"^(?:\x1b\[[0-9;]*m)*== (.+?)\s*$", line)
                    if m and m.group(1) != step:
                        step = m.group(1)
                        write_status(cfg, step=step)
                code = proc.wait()
        except OSError as e:
            say(str(e))
            return finish("failed", "The installer could not be started.", "installer_start", install_pending=True, **{"to": after["commit"] if after else None})
        say(f"== The installer ended with exit code {code}")
        if code != 0:
            return finish("failed", "The software was updated, but the installer did not finish. The last lines of the log say why. "
                          "Fix that, then press Update Now again: it runs the installer again.", "installer", exit=code, install_pending=True,
                          **{"to": after["commit"] if after else None})
        return finish("done", "Updated.", exit=0, install_pending=False, **{"to": after["commit"] if after else None})
    except Exception as e:      # whatever it was: it ends in the status, not in a silent stop
        say(f"{type(e).__name__}: {e}")
        return finish("failed", f"The update stopped: {e}", "other")
    finally:
        lock.close()
        log.close()


# ---------- the installed copy ----------

def bake(repo, owner, data):
    """This file with the clone, its owner and the data folder written in: the copy to install."""
    with open(os.path.abspath(__file__)) as f:
        text = f.read()
    line = "\nBAKED = None  # BAKED-BY-UPDATE-SETUP\n"
    if text.count(line) != 1:
        raise SystemExit("updater.py: the line to replace is not there exactly once.")
    return text.replace(line, f"\nBAKED = {json.dumps({'repo': repo, 'owner': owner, 'data': data})}  # written by scripts/update-setup.sh\n")


def main(argv):
    if argv[1:] == ["run"]:
        return 0 if run(Config.baked()) in ("done", "current") else 1
    if len(argv) == 5 and argv[1] == "bake":
        sys.stdout.write(bake(*argv[2:5]))
        return 0
    sys.exit(__doc__)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
