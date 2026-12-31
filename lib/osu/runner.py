"""Run programs as argument lists. Never uses a shell."""

from __future__ import annotations

import os
import pty
import select
import selectors
import shutil
import signal
import subprocess
import sys
import termios
import time
import tty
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
    "SNAP_PAC_SKIP",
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


def run_streaming(
    argv: Sequence[str],
    on_line,
    *,
    timeout: float = 60,
    env: Mapping[str, str] | None = None,
    max_output: int = 4 * 1024 * 1024,
) -> Result:
    """Run a command and pass each output line to on_line as it arrives."""
    if not argv:
        raise ValueError("empty command")
    cmd = [str(part) for part in argv]
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            env=dict(env) if env is not None else scrubbed_env(),
            start_new_session=True,
        )
    except FileNotFoundError:
        return Result(cmd, 127, "", f"{cmd[0]}: not found")
    except OSError as exc:
        return Result(cmd, 126, "", str(exc))
    chunks: list[str] = []
    timed_out = False
    returncode = 1
    deadline = time.monotonic() + timeout
    assert proc.stdout is not None
    selector = selectors.DefaultSelector()
    selector.register(proc.stdout, selectors.EVENT_READ)
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                timed_out = True
                break
            if not selector.select(remaining):
                timed_out = True
                break
            line = proc.stdout.readline()
            if line == "":
                break
            chunks.append(line)
            on_line(line)
        if timed_out:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                proc.kill()
            proc.wait()
            returncode = 124
        else:
            returncode = proc.wait(timeout=1)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
        timed_out = True
        returncode = 124
    finally:
        selector.close()
        proc.stdout.close()
    output = "".join(chunks)[:max_output]
    return Result(cmd, returncode, output, "", timed_out=timed_out)


def run_passthrough(
    argv: Sequence[str],
    *,
    env: Mapping[str, str] | None = None,
    on_line=None,
) -> int:
    """Run a command attached to the current terminal so the user can type sudo."""
    if not argv:
        raise ValueError("empty command")
    cmd = [str(part) for part in argv]
    if on_line is None:
        completed = subprocess.run(
            cmd,
            check=False,
            env=dict(env) if env is not None else scrubbed_env(),
        )
        return completed.returncode
    child_env = dict(env) if env is not None else scrubbed_env()
    pid, fd = pty.fork()
    if pid == 0:
        try:
            os.execvpe(cmd[0], cmd, child_env)
        except OSError:
            os._exit(127)
    pending = ""
    stdin_fd = None
    term_fd = None
    old_term = None
    old_handler = signal.getsignal(signal.SIGINT)

    def _forward_interrupt(_signum, _frame) -> None:
        try:
            os.write(fd, b"\x03")
        except OSError:
            pass

    try:
        stdin_fd = sys.stdin.fileno()
        term_fd = stdin_fd
        if sys.stdin.isatty():
            old_term = termios.tcgetattr(term_fd)
            tty.setraw(term_fd)
    except (OSError, termios.error, ValueError):
        stdin_fd = None
    signal.signal(signal.SIGINT, _forward_interrupt)
    try:
        while True:
            watch = [fd]
            if stdin_fd is not None:
                watch.append(stdin_fd)
            try:
                ready, _, _ = select.select(watch, [], [])
            except InterruptedError:
                continue
            if stdin_fd is not None and stdin_fd in ready:
                try:
                    typed = os.read(stdin_fd, 1024)
                except OSError:
                    typed = b""
                if typed:
                    os.write(fd, typed)
                else:
                    stdin_fd = None
            if fd not in ready:
                continue
            try:
                chunk = os.read(fd, 1024)
            except OSError:
                break
            if not chunk:
                break
            text = chunk.decode("utf-8", "replace")
            sys.stdout.write(text)
            sys.stdout.flush()
            pending += text.replace("\r\n", "\n").replace("\r", "\n")
            while "\n" in pending:
                line, pending = pending.split("\n", 1)
                on_line(line + "\n")
        if pending:
            on_line(pending)
    finally:
        signal.signal(signal.SIGINT, old_handler)
        if old_term is not None and term_fd is not None:
            termios.tcsetattr(term_fd, termios.TCSADRAIN, old_term)
        os.close(fd)
    _pid, status = os.waitpid(pid, 0)
    return os.waitstatus_to_exitcode(status)
