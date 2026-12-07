"""Software updates from GitHub, installed with one tap in the control center.

The device is a git checkout of the release branch. An update is:

  1. `git fetch` the branch from GitHub,
  2. remember the commit we're on (so it can be put back),
  3. `git reset --hard` to the new commit,
  4. reinstall Python packages if requirements.txt changed,
  5. prove the new code at least imports, in a separate process,
  6. run deploy/post-update.sh if there is one (system-level changes),
  7. exit, and let systemd start the new version.

Any failure in 3-6 puts the old commit back before anything restarts. A new
version that imports fine but crashes on start is caught by app/boot.py: it
counts the starts of an unconfirmed update and rolls back after a few
failures. An update is "confirmed" once it has run for a couple of minutes.

Why git rather than downloading a zip: it's already installed, it only moves
what changed, and the previous version is still on disk to roll back to,
with no extra copy of the app eating the SD card.

The service runs as root but the checkout belongs to the login user, and git
refuses to work in a repository owned by someone else ("dubious ownership").
Every call passes safe.directory for this one repo, and the files are handed
back to their owner afterwards so a manual `git pull` over SSH still works.

Installing is refused off the Pi: on a laptop this checkout is someone's
working copy, and a hard reset would throw their work away. Checking is fine
anywhere.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_URL = os.environ.get("SPORTSBUG_UPDATE_URL",
                          "https://github.com/reese-hannam/LED-Sportsbug.git")
# The branch customers' devices follow. Overridable so the owner's own panel
# can follow a different one -- see /etc/default/sportsbug.
DEFAULT_BRANCH = "commercial"
STATE_FILE = os.path.join(ROOT, ".update-state.json")

# Starts of a new version allowed before it's judged broken and rolled back.
MAX_BOOTS = 3
# How long a new version has to stay up before it counts as good.
CONFIRM_AFTER_SECONDS = 120
# Don't hit GitHub more than this often on its own; a tap on "Check" forces it.
AUTO_CHECK_SECONDS = 12 * 3600
MIN_CHECK_GAP_SECONDS = 30

_lock = threading.Lock()
# One git operation on the checkout at a time: a background check and an
# install fetching at once would race on FETCH_HEAD.
_fetch_lock = threading.Lock()
_status: dict = {"checking": False, "installing": False, "step": None,
                 "available": None, "error": None, "checked_at": None,
                 "behind": 0, "notes": [], "latest": None}


# --- plumbing ---------------------------------------------------------------

def _off_panel_core() -> None:
    """Run in each child before it starts: keep git and pip off the CPU core
    reserved for the panel (CPUAffinity=3 in the service), so an update
    doesn't make the display stutter -- or crawl, sharing one core."""
    if hasattr(os, "sched_setaffinity"):
        cpus = os.cpu_count() or 1
        if cpus > 1:
            try:
                os.sched_setaffinity(0, set(range(cpus)) - {cpus - 1})
            except OSError:
                pass


def _git(*args, timeout=60) -> tuple[bool, str]:
    """(ok, output) -- never raises. No prompts: a credential prompt on a
    headless device would hang the call until the timeout."""
    if shutil.which("git") is None:
        return False, "git is not installed"
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
    try:
        done = subprocess.run(["git", "-c", f"safe.directory={ROOT}", *args], cwd=ROOT,
                              capture_output=True, text=True, timeout=timeout, env=env, check=False,
                              preexec_fn=_off_panel_core)
        out = (done.stdout or done.stderr or "").strip()
        return done.returncode == 0, out
    except (subprocess.SubprocessError, OSError) as e:
        return False, f"{type(e).__name__}: {e}"


def _read_state() -> dict:
    try:
        with open(STATE_FILE) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_state(data: dict) -> bool:
    tmp = STATE_FILE + ".tmp"
    try:
        with open(tmp, "w") as f:
            json.dump(data, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, STATE_FILE)
        return True
    except OSError:
        return False


def _clear_state() -> None:
    try:
        os.remove(STATE_FILE)
    except OSError:
        pass


def _on_pi() -> bool:
    try:
        with open("/proc/device-tree/model", "rb") as f:
            return b"raspberry" in f.read().lower()
    except OSError:
        return False


def install_allowed() -> bool:
    return _on_pi() or os.environ.get("SPORTSBUG_ALLOW_UPDATE") == "1"


def is_git_checkout() -> bool:
    return os.path.isdir(os.path.join(ROOT, ".git"))


def branch() -> str:
    env = os.environ.get("SPORTSBUG_UPDATE_BRANCH")
    if env:
        return env
    ok, name = _git("rev-parse", "--abbrev-ref", "HEAD", timeout=10)
    return name if ok and name and name != "HEAD" else DEFAULT_BRANCH


def _head() -> str | None:
    ok, sha = _git("rev-parse", "HEAD", timeout=10)
    return sha if ok and sha else None


_version_cache: dict | None = None


def version(refresh: bool = False) -> dict:
    """What's installed, for Settings > About."""
    global _version_cache
    if _version_cache is not None and not refresh:
        return _version_cache
    info = {"commit": None, "short": None, "date": None, "subject": None,
            "branch": None, "label": "unknown"}
    if is_git_checkout():
        ok, out = _git("log", "-1", "--format=%H%n%h%n%cI%n%s", timeout=10)
        if ok:
            parts = out.split("\n", 3) + [None] * 4
            info.update(commit=parts[0], short=parts[1], date=parts[2], subject=parts[3])
            info["branch"] = branch()
            day = (parts[2] or "")[:10]
            info["label"] = f"{day} ({parts[1]})" if day else parts[1]
    _version_cache = info
    return info


def _sha256(path: str) -> str:
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return ""


# --- checking ---------------------------------------------------------------

def status() -> dict:
    with _lock:
        out = dict(_status)
    out["version"] = version()
    out["can_install"] = install_allowed() and is_git_checkout()
    out["last_result"] = _read_state().get("result")
    return out


def check(force: bool = False) -> dict:
    """Ask GitHub whether the branch has moved. Cheap: fetches only the
    branch, and nothing at all if there's nothing new."""
    with _lock:
        if _status["checking"] or _status["installing"]:
            return dict(_status)
        last = _status["checked_at"] or 0
        if not force and time.time() - last < MIN_CHECK_GAP_SECONDS:
            return dict(_status)
        _status["checking"] = True
    try:
        with _fetch_lock:
            result = _check()
            # The fetch ran as root; hand .git back to the checkout's owner.
            _give_back_ownership(os.path.join(ROOT, ".git"))
    finally:
        with _lock:
            _status.update(result, checking=False, checked_at=time.time())
    return status()


def _check() -> dict:
    if not is_git_checkout():
        return {"available": False, "error": "This copy wasn't installed with git, "
                                             "so it can't update itself."}
    ok, out = _git("fetch", "--quiet", "--no-tags", REPO_URL, branch(), timeout=120)
    if not ok:
        return {"error": "Couldn't reach GitHub. Check the internet connection and try again.",
                "detail": out[-300:]}
    ok, latest = _git("rev-parse", "FETCH_HEAD", timeout=10)
    head = _head()
    if not ok or not head:
        return {"error": "The update check gave an unexpected answer.", "detail": latest}
    if latest == head:
        return {"available": False, "error": None, "behind": 0, "notes": [], "latest": latest}
    # Normally the new commit is ahead of ours. If the branch was rewritten it
    # isn't, and the newest few commit titles are the best "what's new" there is.
    ok, behind = _git("rev-list", "--count", f"HEAD..{latest}", timeout=20)
    ok_log, log = _git("log", "--format=%s", "-n", "8", f"HEAD..{latest}", timeout=20)
    if not ok_log or not log:
        ok_log, log = _git("log", "--format=%s", "-n", "5", latest, timeout=20)
    notes = [line for line in (log.splitlines() if ok_log else []) if line.strip()]
    return {"available": True, "error": None, "latest": latest,
            "behind": int(behind) if ok and behind.isdigit() else len(notes),
            "notes": notes}


def auto_check_loop(stop_event) -> None:
    """Look for updates now and then, so the control center can show a badge.
    Never installs on its own: an update changes how the device behaves, and
    the owner should choose when."""
    stop_event.wait(300)  # let a cold boot settle and the network come up
    while not stop_event.is_set():
        try:
            check(force=True)
        except Exception as e:  # noqa: BLE001 -- a background check must never kill anything
            print(f"update check failed: {type(e).__name__}: {e}", flush=True)
        stop_event.wait(AUTO_CHECK_SECONDS)


# --- installing -------------------------------------------------------------
#
# The state file records how far an install got, so a power cut at any point
# is recoverable on the next start (app/boot.py):
#   phase "installing"  the tree may be half-changed  -> roll back at once
#   phase "installed"   new version, not yet proven   -> count starts, roll back after 3
#   confirmed           the new version has run well  -> nothing to do

# Room an update needs: a git checkout of the new files plus, at worst, new
# wheels. Starting with less risks a full disk halfway through a reset.
MIN_FREE_BYTES = 200 * 1024 * 1024
FREEZE_FILE = os.path.join(ROOT, ".update-freeze.txt")


def _step(text: str | None) -> None:
    with _lock:
        _status["step"] = text
    if text:
        print(f"update: {text}", flush=True)


def _run(args, timeout) -> tuple[bool, str]:
    try:
        done = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=timeout,
                              check=False, preexec_fn=_off_panel_core)
        return done.returncode == 0, ((done.stdout or "") + (done.stderr or "")).strip()
    except (subprocess.SubprocessError, OSError) as e:
        return False, f"{type(e).__name__}: {e}"


def _owner() -> tuple[int, int] | None:
    st = os.stat(ROOT)
    return None if st.st_uid == 0 else (st.st_uid, st.st_gid)


def _give_back_ownership(path: str = ROOT) -> None:
    """Files git wrote as root go back to whoever owns the checkout, so a
    manual `git pull` over SSH still works."""
    if not hasattr(os, "geteuid") or os.geteuid() != 0:
        return
    owner = _owner()
    if owner:
        _run(["chown", "-R", f"{owner[0]}:{owner[1]}", path], timeout=300)


def _clear_locks() -> None:
    """A power cut during a git command leaves its .lock file behind, and
    every later command then fails with "File exists" -- which would make a
    rollback impossible. Nothing else runs git on this device while an update
    holds _fetch_lock, so any lock found here is a leftover."""
    git_dir = os.path.join(ROOT, ".git")
    for dirpath, _dirs, files in os.walk(git_dir):
        if os.path.relpath(dirpath, git_dir).startswith("objects"):
            continue
        for name in files:
            if name.endswith(".lock"):
                try:
                    os.remove(os.path.join(dirpath, name))
                except OSError:
                    pass


def _reset_to(sha: str) -> tuple[bool, str]:
    """Hard reset, then PROVE it: HEAD is `sha` and no tracked file differs."""
    _clear_locks()
    ok, out = _git("reset", "--hard", sha, timeout=180)
    if not ok:
        return False, out
    if _head() != sha:
        return False, "HEAD did not move"
    ok, dirty = _git("status", "--porcelain", "--untracked-files=no", timeout=60)
    if not ok or dirty:
        return False, f"tree not clean after reset: {dirty[:300]}"
    return True, ""


def install() -> tuple[bool, str]:
    """Start installing in the background. Returns at once; progress shows in
    status()['step'], and the service restarts itself when it's done."""
    if not install_allowed():
        return False, "Updates install on the SportsBug itself, not on this computer."
    if not is_git_checkout():
        return False, "This copy wasn't installed with git, so it can't update itself."
    with _lock:
        if _status["installing"]:
            return False, "An update is already installing."
        _status.update(installing=True, error=None, step="Starting")
    threading.Thread(target=_install_guarded, name="update", daemon=True).start()
    return True, "Installing"


def _install_guarded() -> None:
    try:
        with _fetch_lock:
            ok, message = _install()
    except Exception as e:  # noqa: BLE001 -- report, never leave "installing" stuck on
        ok, message = False, f"Update failed: {type(e).__name__}: {e}"
    with _lock:
        _status["installing"] = ok  # stays True through the restart on success
        _status["step"] = "Restarting" if ok else None
        _status["error"] = None if ok else message
        if not ok:
            _status["available"] = None  # make the page check again
    if ok:
        _restart()


def _install() -> tuple[bool, str]:
    _step("Downloading")
    found = _check()
    if found.get("error"):
        return False, found["error"]
    if not found.get("available"):
        return False, "Already up to date."
    target = found["latest"]
    previous = _head()
    if not previous:
        return False, "Couldn't read the installed version."
    try:
        free = shutil.disk_usage(ROOT).free
    except OSError:
        free = MIN_FREE_BYTES
    if free < MIN_FREE_BYTES:
        return False, "The SportsBug's storage is too full to update safely."

    state = {"previous": previous, "target": target, "phase": "installing", "boots": 0,
             "started": time.time(), "confirmed": False, "pip": False}
    # No record, no update: without it a power cut mid-install couldn't be undone.
    if not _write_state(state):
        return False, "Couldn't save the update's progress, so it wasn't started."

    reqs_before = _sha256(os.path.join(ROOT, "requirements.txt"))
    _step("Installing")
    ok, out = _reset_to(target)
    if not ok:
        return _rollback(previous, "Couldn't apply the update.", out)

    if _sha256(os.path.join(ROOT, "requirements.txt")) != reqs_before:
        _step("Installing new components")
        # Remember the exact packages first, so a rollback can put them back.
        ok, frozen = _run([sys.executable, "-m", "pip", "freeze"], timeout=120)
        if ok:
            try:
                with open(FREEZE_FILE, "w") as f:
                    f.write(frozen + "\n")
            except OSError:
                ok = False
        if not ok:
            return _rollback(previous, "Couldn't prepare the update's components.", frozen)
        state["pip"] = True
        _write_state(state)
        ok, out = _run([sys.executable, "-m", "pip", "install", "--quiet", "--prefer-binary",
                        "-r", os.path.join(ROOT, "requirements.txt")], timeout=1500)
        if not ok:
            return _rollback(previous, "Couldn't install the update's components.", out)

    _step("Checking")
    # A fresh interpreter, so it imports the NEW files rather than the ones
    # this process already has loaded. Catches syntax errors and missing
    # modules before anything is restarted. Importing doesn't touch the panel
    # hardware: that only happens in main(), which isn't called.
    ok, out = _run([sys.executable, "-c",
                    "import app.main, app.boot, app.web.server, app.wall.render, app.updater"],
                   timeout=240)
    if not ok:
        return _rollback(previous, "The update didn't pass its checks, so it was undone.", out)

    hook = os.path.join(ROOT, "deploy", "post-update.sh")
    if os.path.isfile(hook) and os.geteuid() == 0:
        _step("Finishing")
        ok, out = _run(["bash", hook], timeout=600)
        if not ok:
            return _rollback(previous, "The update's setup step failed, so it was undone.", out)

    _give_back_ownership()
    version(refresh=True)
    state.update(phase="installed", result={"ok": True, "at": time.time(), "to": target[:7]})
    _write_state(state)
    return True, "Installed"


def _rollback(previous: str, message: str, detail: str) -> tuple[bool, str]:
    print(f"update failed, rolling back to {previous[:7]}: {detail[-800:]}", flush=True)
    state = _read_state()
    ok, why = _reset_to(previous)
    if not ok:
        # Keep the record: app/boot.py tries the rollback again on the next
        # start rather than running a half-changed tree unguarded.
        print(f"rollback failed: {why}", flush=True)
        state.update(phase="installing", result={"ok": False, "at": time.time(),
                                                  "message": message})
        _write_state(state)
        return False, message + " Restart the SportsBug to finish undoing it."
    restore_packages(state)
    hook = os.path.join(ROOT, "deploy", "post-update.sh")
    if os.path.isfile(hook) and hasattr(os, "geteuid") and os.geteuid() == 0:
        _run(["bash", hook], timeout=600)  # the OLD version's system settings
    _give_back_ownership()
    _write_state({"result": {"ok": False, "at": time.time(), "message": message}})
    version(refresh=True)
    return False, message


def restore_packages(state: dict) -> None:
    """Put back the exact packages from before an update, if it changed them.
    Best effort: offline it can't download, but the old wheels are usually
    still in pip's cache."""
    if not state.get("pip") or not os.path.isfile(FREEZE_FILE):
        return
    ok, out = _run([sys.executable, "-m", "pip", "install", "--quiet", "--prefer-binary",
                    "-r", FREEZE_FILE], timeout=1500)
    if not ok:
        print(f"couldn't restore packages: {out[-500:]}", flush=True)


def _restart() -> None:
    """Under systemd, exiting IS restarting (Restart=always). Anywhere else
    there's nobody to start us again, so just say so."""
    if not os.environ.get("INVOCATION_ID"):
        _step("Installed. Restart the app to finish.")
        with _lock:
            _status["installing"] = False
        return

    def _exit():
        time.sleep(2)  # let the reply to the phone go out first
        os._exit(0)
    threading.Thread(target=_exit, daemon=True).start()


# --- after a restart --------------------------------------------------------

_last_frame = 0.0


def frame_drawn() -> None:
    """Called by the render loop each frame: proof the panel is really running."""
    global _last_frame
    _last_frame = time.monotonic()


def confirm_later(stop_event=None) -> None:
    """Called once at start. If this start is a new version's, count it good
    once it has stayed up for a while AND is still drawing frames -- app/boot.py
    rolls back otherwise."""
    state = _read_state()
    if not state.get("target") or state.get("confirmed"):
        return

    def _confirm():
        waited = 0.0
        while True:
            if stop_event is not None and stop_event.wait(10):
                return
            if stop_event is None:
                time.sleep(10)
            waited += 10
            drawing = time.monotonic() - _last_frame < 15
            if waited >= CONFIRM_AFTER_SECONDS and drawing:
                break
        s = _read_state()
        if s.get("target") and not s.get("confirmed"):
            s.update(confirmed=True, boots=0, phase="confirmed")
            _write_state(s)
            try:
                os.remove(FREEZE_FILE)
            except OSError:
                pass
            print("update confirmed", flush=True)
    threading.Thread(target=_confirm, name="update-confirm", daemon=True).start()
