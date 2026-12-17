#!/usr/bin/env python3
"""Whether an Antigravity (`agy`) run is headless.

Nothing in the environment or in the Stop input marks a headless run. What
marks it is the nearest ancestor whose program name is `agy`: its arguments
hold `-p`, `--print`, `--prompt`, `--print=...` or `--prompt=...` in a
headless run, while `-i` and `--prompt-interactive` are interactive. No `agy`
ancestor (the Antigravity App) counts as interactive, and a chain that cannot
be read counts as headless, so a broken check never sends a reminder.

Stdlib only and no work at import time: the Stop adapter and the session
note writer both import this on every run.
"""
from __future__ import annotations

import os
import shlex
import subprocess

PROGRAM = "agy"
HEADLESS_FLAGS = ("-p", "--print", "--prompt")
HEADLESS_PREFIXES = ("--print=", "--prompt=")


def headless_argv(argv) -> bool:
    """Whether an `agy` argument vector asks for a headless run."""
    return any(isinstance(arg, str)
               and (arg in HEADLESS_FLAGS or arg.startswith(HEADLESS_PREFIXES))
               for arg in argv[1:])


def _read_proc(pid: int, root: str = "/proc"):
    """(ppid, argv) for `pid` from procfs, or None if it cannot be read."""
    try:
        with open(os.path.join(root, str(pid), "cmdline"), "rb") as fh:
            raw = fh.read()
        with open(os.path.join(root, str(pid), "status"), encoding="utf-8",
                  errors="replace") as fh:
            status = fh.read()
    except OSError:
        return None
    argv = raw.decode("utf-8", "surrogateescape").split("\0")
    if argv and argv[-1] == "":
        argv.pop()
    if not argv or not argv[0]:
        return None
    ppid = None
    for line in status.splitlines():
        if line.startswith("PPid:"):
            parts = line.split()
            if len(parts) == 2:
                try:
                    ppid = int(parts[1])
                except ValueError:
                    ppid = None
            break
    if ppid is None:
        return None
    return ppid, argv


def _read_ps(pid: int, run=subprocess.run):
    """(ppid, argv) for `pid` from `ps`, or None if it cannot be read.

    `ps` prints `args` unquoted, so a program path with a space would split
    into several tokens; the program name comes from `ucomm` and the flags
    from the arguments after the executable token.
    """
    try:
        done = run(["ps", "-o", "ppid=,ucomm=,args=", "-p", str(pid)],
                   capture_output=True, text=True, timeout=2)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    parts = done.stdout.strip().split(None, 2)
    if len(parts) < 2:
        return None
    try:
        ppid = int(parts[0])
        program = parts[1]
        argv = shlex.split(parts[2])[1:] if len(parts) == 3 else []
    except ValueError:
        return None
    if not program:
        return None
    return ppid, [program, *argv]


def process_info(pid: int):
    """(ppid, argv) for `pid`, from procfs where mounted, else from `ps`."""
    if os.path.isdir("/proc"):
        return _read_proc(pid)
    return _read_ps(pid)


def is_headless(pid: int | None = None, table=None) -> bool:
    """Whether the nearest `agy` ancestor of `pid` runs headless.

    `table` maps a pid to `(ppid, argv)` or to None for an unreadable
    process; by default the real process table is read. A missing entry,
    an unreadable process or a broken chain counts as headless. `pid`
    defaults to this process.
    """
    if table is None:
        lookup = process_info
    elif callable(table):
        lookup = table
    else:
        lookup = table.get
    current = os.getpid() if pid is None else pid
    seen: set[int] = set()
    while isinstance(current, int) and current > 0:
        if current in seen:
            return True
        seen.add(current)
        try:
            info = lookup(current)
        except Exception:
            return True
        if info is None:
            return True
        try:
            ppid, argv = info
        except (TypeError, ValueError):
            return True
        if not isinstance(ppid, int) or not isinstance(argv, (list, tuple)):
            return True
        if argv and os.path.basename(str(argv[0])) == PROGRAM:
            return headless_argv(argv)
        current = ppid
    return False
