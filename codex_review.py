#!/usr/bin/env python3
"""Code review subprocess wrapper for codex review CLI."""

import subprocess
import sys


def _run_review(args: list[str], cwd: str) -> str:
    try:
        r = subprocess.run(
            ["codex", "review"] + args,
            capture_output=True, text=True, timeout=120, cwd=cwd,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        if r.returncode != 0 and r.stderr:
            return f"[Review Error]\n{r.stderr}"
        return r.stdout or "(no output)"
    except subprocess.TimeoutExpired:
        return "[Review Error] Timed out after 120 seconds"
    except FileNotFoundError:
        return "[Review Error] codex not found in PATH"
    except Exception as e:
        return f"[Review Error] {e}"


def review_uncommitted(cwd: str) -> str:
    return _run_review(["--uncommitted"], cwd)


def review_commit(cwd: str, sha: str) -> str:
    return _run_review(["--commit", sha], cwd)


def review_branch(cwd: str, base_branch: str) -> str:
    return _run_review(["--base", base_branch], cwd)


def review_custom(cwd: str, prompt: str) -> str:
    return _run_review([], cwd)
