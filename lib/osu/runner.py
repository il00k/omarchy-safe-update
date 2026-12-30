"""Run programs as argument lists. Never uses a shell."""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from typing import Mapping, Sequence


SAFE_ENV_DROP = (
    "LD_PRELOAD",
    "LD_LIBRARY_PATH",
    "PYTHONPATH",
    "PYTHONHOME",
    "PERL5OPT",
    "BASH_ENV",
    "ENV",
    "CDPATH",
    "IFS",
)


@dataclass
class Result:
    argv: list[str]
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out


def which(name: str) -> str | None:
    if not name or "/" in name:
        return name if name and os.path.isfile(name) and os.access(name, os.X_OK) else None
    return shutil.which(name)


def scrubbed_env(extra: Mapping[str, str] | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in SAFE_ENV_DROP}
    env["LC_ALL"] = env.get("LC_ALL", "C.UTF-8")
    if extra:
        env.update(extra)
    return env


def run(
    argv: Sequence[str],
    *,
    timeout: float = 60,
    env: Mapping[str, str] | None = None,
    cwd: str | None = None,
    input_text: str | None = None,
    max_output: int = 4 * 1024 * 1024,
) -> Result:
    if not argv:
        raise ValueError("empty command")
    cmd = [str(part) for part in argv]
    try:
        completed = subprocess.run(
            cmd,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=dict(env) if env is not None else scrubbed_env(),
            cwd=cwd,
            input=input_text,
            start_new_session=True,
        )
    except subprocess.TimeoutExpired as exc:
        stdout = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
        stderr = (exc.stderr or "") if isinstance(exc.stderr, str) else ""
        return Result(cmd, 124, stdout[:max_output], stderr[:max_output], timed_out=True)
    except FileNotFoundError:
        return Result(cmd, 127, "", f"{cmd[0]}: not found")
    except OSError as exc:
        return Result(cmd, 126, "", str(exc))
    stdout = completed.stdout or ""
    stderr = completed.stderr or ""
    return Result(cmd, completed.returncode, stdout[:max_output], stderr[:max_output])


def run_passthrough(argv: Sequence[str], *, env: Mapping[str, str] | None = None) -> int:
    """Run a command attached to the current terminal so the user can type sudo."""
    if not argv:
        raise ValueError("empty command")
    cmd = [str(part) for part in argv]
    completed = subprocess.run(
        cmd,
        check=False,
        env=dict(env) if env is not None else scrubbed_env(),
    )
    return completed.returncode
