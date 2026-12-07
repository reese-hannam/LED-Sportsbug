"""What the service runs: a guard around app.main that undoes a bad update.

    python -m app.boot

An update that imports cleanly can still crash on start -- on the real
hardware, with the owner's settings, in a way no check on the way in could
see. Left alone, systemd would restart it forever and the panel would stay
dark until someone with a keyboard came along. So every start of a new,
not-yet-confirmed version is counted here, BEFORE any of the app is imported
(an import error is one of the ways a new version breaks), and after a few
failed starts the previous version is put back.

It also finishes what a power cut interrupted: an install that never reached
"installed" left a half-changed tree, which is rolled back at once.

Deliberately standard-library only and small: this file is the one part of
an update that can't protect itself, so it should rarely need to change.
"""

import json
import os
import subprocess
import sys
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE_FILE = os.path.join(ROOT, ".update-state.json")
FREEZE_FILE = os.path.join(ROOT, ".update-freeze.txt")
MAX_BOOTS = 3


def _read() -> dict:
    try:
        with open(STATE_FILE) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(data: dict) -> None:
    tmp = STATE_FILE + ".tmp"
    try:
        with open(tmp, "w") as f:
            json.dump(data, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, STATE_FILE)
    except OSError:
        pass


def _git(*args) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-c", f"safe.directory={ROOT}", *args], cwd=ROOT,
                          capture_output=True, text=True, timeout=180, check=False)


def _clear_locks() -> None:
    """A power cut mid-update can leave git's .lock files, which make every
    later git command -- this rollback included -- fail."""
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


def _rollback(state: dict, why: str) -> None:
    previous = state.get("previous")
    print(f"boot: {why}; rolling back to {str(previous)[:7]}", flush=True)
    if not previous:
        _write({})
        return
    _clear_locks()
    _git("reset", "--hard", previous)
    head = _git("rev-parse", "HEAD").stdout.strip()
    dirty = _git("status", "--porcelain", "--untracked-files=no").stdout.strip()
    if head != previous or dirty:
        # Keep the record so the next start tries again, rather than running
        # a half-changed tree with nothing watching it.
        print(f"boot: rollback incomplete (HEAD {head[:7]}, dirty={bool(dirty)})", flush=True)
        return
    if state.get("pip") and os.path.isfile(FREEZE_FILE):
        subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--prefer-binary",
                        "-r", FREEZE_FILE], capture_output=True, timeout=1500, check=False)
    if os.geteuid() == 0:
        hook = os.path.join(ROOT, "deploy", "post-update.sh")
        if os.path.isfile(hook):
            subprocess.run(["bash", hook], capture_output=True, timeout=600, check=False)
        st = os.stat(ROOT)
        if st.st_uid != 0:
            subprocess.run(["chown", "-R", f"{st.st_uid}:{st.st_gid}", ROOT],
                           capture_output=True, timeout=300, check=False)
    _write({"result": {"ok": False, "rolled_back": True,
                       "message": "The last update didn't start properly, "
                                  "so the previous version was put back."}})


def guard() -> None:
    state = _read()
    if not state.get("target") or state.get("confirmed"):
        return
    if state.get("phase") == "installing":
        _rollback(state, "an update was interrupted before it finished")
        return
    state["boots"] = int(state.get("boots") or 0) + 1
    _write(state)
    if state["boots"] > MAX_BOOTS:
        _rollback(state, f"the new version failed {state['boots'] - 1} starts")


def run() -> None:
    try:
        guard()
    except Exception:  # noqa: BLE001 -- never let the guard itself stop a start
        traceback.print_exc()
    from . import main as app_main
    app_main.main()


if __name__ == "__main__":
    try:
        run()
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException:  # noqa: BLE001 -- log it, then let systemd restart us
        traceback.print_exc()
        sys.exit(1)
