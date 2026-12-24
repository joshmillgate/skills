#!/usr/bin/env python3
"""Start and message Claude Code cloud sessions from a shell with no terminal.

`claude --cloud "<task>"` refuses to run without an interactive terminal, and a
Conductor chat's shell has none. This gives it a pseudo-terminal, reads the
session id and link it prints, and exits. Follow-ups use the documented
non-interactive form (`claude -p "<msg>" --cloud <id>`).

  cloud.py check                          is this folder ready to start from?
  cloud.py start --name N [--model M] [--allow-stale] [--raw] [--global-rules]
                 [--print-task] (--task T | --task-file F)
  cloud.py send <session_id> (--message T | --message-file F)
  cloud.py list [--all]                   sessions started from this folder

Every command prints one JSON object. Exit code 0 means ok.
"""
import argparse
import fcntl
import json
import os
import pty
import re
import select
import signal
import struct
import subprocess
import sys
import termios
import time

LEDGER = os.path.expanduser("~/.claude/cloud-sessions.jsonl")
START_TIMEOUT_S = 180  # measured 2026-12-24: the CLI printed its link and exited in under 10 s
SESSION_RE = re.compile(r"https://claude\.ai/code/(session_[A-Za-z0-9]+)")

# Appended to every task unless --raw. The watcher reads the CLOUD-* lines.
FOOTER = """

---
How to finish (this task was started from the owner's computer):
- Follow the repository's CLAUDE.md and rules. You have no access to the owner's computer, its .env files or its databases.
- Commit your work to your current branch and push it. Do not open, merge or close a pull request unless the task above says to.
- If you are blocked or need a decision, stop and say exactly what you need.
- End your final message with these three lines, exactly in this shape:
CLOUD-STATUS: done | blocked | no-changes
CLOUD-BRANCH: <the branch you pushed, or none>
CLOUD-COMMIT: <full sha of the pushed head commit, or none>
- Above those lines, say what you checked by running it and what you only read.
"""


def out(obj, code=0):
    print(json.dumps(obj, indent=2))
    sys.exit(code)


def git(*args):
    r = subprocess.run(["git", *args], capture_output=True, text=True)
    return r.returncode, r.stdout.strip()


def child_env():
    # A claude started from inside another claude session inherits variables
    # that mark it as that session's child. Drop them; keep the config folder.
    keep = {"CLAUDE_CONFIG_DIR"}
    env = {
        k: v
        for k, v in os.environ.items()
        if k in keep or not (k.startswith("CLAUDE") or k == "AI_AGENT")
    }
    env["TERM"] = "xterm-256color"
    return env


def clean(raw):
    t = raw.decode("utf-8", "replace")
    t = re.sub(r"\x1b\][^\x07\x1b]*(\x07|\x1b\\)", "", t)
    t = re.sub(r"\x1b\[[0-9;?<>=]*[A-Za-z]", " ", t)
    t = re.sub(r"\x1b[()][A-Z0-9]|\x1b[=>78]", "", t)
    t = re.sub(r"[ \t]+", " ", t)
    return re.sub(r"[\r\n]+", "\n", t).strip()


def preflight():
    code, top = git("rev-parse", "--show-toplevel")
    if code != 0:
        return {"ok": False, "error": "not a git repository"}
    _, branch = git("branch", "--show-current")
    _, head = git("rev-parse", "HEAD")
    _, origin = git("remote", "get-url", "origin")
    origin = re.sub(r"(https://)[^@/]*@", r"\1", origin)
    # Tracked changes only: the cloud clone never sees untracked files either way.
    _, dirty = git("status", "--porcelain", "--untracked-files=no")
    _, untracked = git("status", "--porcelain", "--untracked-files=normal")
    untracked_n = len([l for l in untracked.splitlines() if l.startswith("??")])
    git("fetch", "--quiet", "origin")
    _, remotes = git("branch", "-r", "--contains", "HEAD")
    remote_branches = [l.strip() for l in remotes.splitlines() if "->" not in l]
    own = f"origin/{branch}" in remote_branches
    return {
        "ok": True,
        "repo": top,
        "origin": origin,
        "on_github": "github.com" in origin,
        "branch": branch,
        "head": head,
        "uncommitted_tracked_files": len(dirty.splitlines()),
        "untracked_files": untracked_n,
        "head_is_on_github": bool(remote_branches),
        "branch_is_on_github_at_head": own,
        # Ready = what the cloud clones is exactly what is in this folder.
        "ready": bool(remote_branches) and not dirty and "github.com" in origin,
    }


def global_rules(a):
    # The cloud machine has no ~/.claude. With --global-rules the owner's rules
    # travel in the task text. Off by default: the file can hold private notes.
    path = os.path.join(os.environ.get("CLAUDE_CONFIG_DIR", os.path.expanduser("~/.claude")), "CLAUDE.md")
    if not a.global_rules or not os.path.exists(path):
        return ""
    with open(path, encoding="utf-8") as f:
        rules = f.read().strip()
    if not rules:
        return ""
    return (
        "\n\n---\nThe owner's global rules (from ~/.claude/CLAUDE.md on their computer, which this "
        "machine does not have). Follow them together with the repository's own rules; "
        "where one is about that computer itself, apply its intent here:\n\n" + rules
    )


def read_text(inline, path, what):
    if path:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    else:
        text = inline or ""
    if not text.strip():
        out({"ok": False, "error": f"empty {what}"}, 2)
    return text.strip()


def cmd_check(_):
    p = preflight()
    out(p, 0 if p.get("ready") else 1)


def cmd_start(a):
    task = read_text(a.task, a.task_file, "task")
    p = preflight()
    if not p["ok"]:
        out(p, 2)
    if not p["ready"] and not a.allow_stale:
        p["ok"] = False
        p["error"] = (
            "This folder is ahead of GitHub (unpushed commits, uncommitted tracked "
            "changes, or no GitHub origin), so the cloud session would start from "
            "older code. Commit and push first, or pass --allow-stale."
        )
        out(p, 3)

    prompt = task if a.raw else task + global_rules(a) + FOOTER
    if a.print_task:
        print(prompt)
        sys.exit(0)
    args = ["claude", "--cloud", prompt, "-n", a.name]
    if a.model:
        args += ["--model", a.model]

    pid, fd = pty.fork()
    if pid == 0:
        os.execvpe(args[0], args, child_env())
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 220, 0, 0))
    buf = b""
    deadline = time.time() + START_TIMEOUT_S
    exited = False
    try:
        while time.time() < deadline:
            r, _, _ = select.select([fd], [], [], 0.5)
            if r:
                try:
                    d = os.read(fd, 65536)
                except OSError:
                    d = b""
                if not d:
                    exited = True
                    break
                buf += d
            else:
                done, _ = os.waitpid(pid, os.WNOHANG)
                if done:
                    exited = True
                    break
    finally:
        if not exited:
            # Still on screen after the deadline: it is waiting for a person
            # (sign-in, GitHub connect, a trust prompt). Never leave it running.
            try:
                os.kill(pid, signal.SIGTERM)
                time.sleep(1)
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        # Close our end before waiting: on macOS a process with unread terminal
        # output cannot finish exiting, so waiting first hangs forever.
        os.close(fd)
        try:
            os.waitpid(pid, 0)
        except ChildProcessError:
            pass

    screen = clean(buf)
    m = SESSION_RE.search(screen)
    if not m:
        out(
            {
                "ok": False,
                "error": "claude --cloud did not print a session link",
                "waited_for_a_person": not exited,
                "screen": screen[-3000:],
            },
            4,
        )
    sid = m.group(1)
    record = {
        "session_id": sid,
        "url": f"https://claude.ai/code/{sid}",
        "name": a.name,
        "model": a.model or "default",
        "cwd": os.getcwd(),
        "repo": p["repo"],
        "branch": p["branch"],
        "started_from": p["head"],
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    os.makedirs(os.path.dirname(LEDGER), exist_ok=True)
    with open(LEDGER, "a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")
    notes = [l for l in screen.splitlines() if "not on GitHub" in l]
    out({"ok": True, **record, "notes": notes})


def cmd_send(a):
    msg = read_text(a.message, a.message_file, "message")
    r = subprocess.run(
        ["claude", "-p", msg, "--cloud", a.session_id, "--output-format", "json"],
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        env=child_env(),
        timeout=120,
    )
    try:
        res = json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        res = {"ok": False, "error": (r.stdout + r.stderr).strip()[-2000:]}
    out(res, 0 if res.get("ok") else 5)


def cmd_list(a):
    rows = []
    if os.path.exists(LEDGER):
        with open(LEDGER, encoding="utf-8") as f:
            for line in f:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    if not a.all:
        _, top = git("rev-parse", "--show-toplevel")
        rows = [r for r in rows if r.get("repo") == top]
    out({"ok": True, "sessions": rows[-20:]})


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check").set_defaults(fn=cmd_check)
    s = sub.add_parser("start")
    s.add_argument("--name", required=True)
    s.add_argument("--model")
    s.add_argument("--task")
    s.add_argument("--task-file")
    s.add_argument("--allow-stale", action="store_true")
    s.add_argument("--raw", action="store_true", help="send the task text only: no finish instructions, no global rules")
    s.add_argument("--global-rules", action="store_true", help="also send ~/.claude/CLAUDE.md in the task text")
    s.add_argument("--print-task", action="store_true", help="print the full task text and exit without starting")
    s.set_defaults(fn=cmd_start)
    m = sub.add_parser("send")
    m.add_argument("session_id")
    m.add_argument("--message")
    m.add_argument("--message-file")
    m.set_defaults(fn=cmd_send)
    l = sub.add_parser("list")
    l.add_argument("--all", action="store_true")
    l.set_defaults(fn=cmd_list)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
