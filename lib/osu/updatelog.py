"""Read what one `omarchy update` run wrote, without trusting its exit code alone.

Two logs are read, both read-only and both bounded:

- /tmp/omarchy-update.log, the transcript `omarchy update` records with
  `script`. `script` truncates it when the run starts, so the part this run
  wrote is the whole file unless it was appended to.
- /var/log/pacman.log. Its `[ALPM] upgraded ...` lines show whether
  packages actually changed, which decides whether "nothing was installed"
  is true when omarchy update exits non-zero.

Omarchy prints most of its messages through omarchy-i18n in the user's
language. Markers are built from the English catalog text pinned here, plus
the installed catalog of the user's language when it can be read, plus the
parts that are never translated (pacman's LC_ALL=C errors, hard-coded
English lines, and the command names Omarchy passes as arguments).
"""

from __future__ import annotations

import gettext
import json
import os
import re
import stat
from pathlib import Path
from typing import Any

OMARCHY_UPDATE_LOG = Path("/tmp/omarchy-update.log")
PACMAN_LOG = Path("/var/log/pacman.log")
MAX_SLICE_BYTES = 8 * 1024 * 1024
# A long run keeps its first and last parts: the snapshot result is printed
# at the start, the mise, AUR, and boot results at the end.
HEAD_SLICE_BYTES = MAX_SLICE_BYTES // 2
MAX_HEAD_BYTES = 4096
MAX_CATALOG_BYTES = 2 * 1024 * 1024
# A translated template needs this much fixed text and at most this many
# placeholders, so a malformed catalog can neither match every line nor make
# the lazy gaps between its parts backtrack without bound.
MIN_TEMPLATE_LITERAL = 8
MAX_TEMPLATE_PLACEHOLDERS = 3
# Lines are matched against markers only up to this length.
MAX_MATCH_CHARS = 4096
# Found only when the terminal, and the transcript if it has anything, show
# exactly the lock refusal (see analyze).
TERMINAL_ONLY = ("already_running",)
# Headings Omarchy prints on a line of their own: package, AUR, or hook output
# that merely contains the words never passes for them.
WHOLE_LINE = ("package_step", "snapshot_started")
# A whole-line heading can never match every line, so a short translation
# (zh-CN "更新系统软件包") still counts.
MIN_WHOLE_LINE_LITERAL = 2

# English catalog text from Omarchy's default/i18n/en/cli.json. The upstream
# assumption tests pin every value against the reference checkout.
ENGLISH = {
    "update.miseFailed": "Some mise tools could not be updated. Review the errors above and run %1 to retry.",
    "update.aurFailed": "Some AUR packages could not be updated. Review the errors above and run %1 to retry.",
    "update.aurUnavailable": "AUR is unavailable (so skipping updates)",
    "update.noSnapshot": "Continuing the update without a snapshot.",
    "update.bootUnverified": (
        "The update is not finished: its boot files did not pass verification (see above). "
        "Do not reboot until %1 completes."
    ),
    "update.needsFreeSpace": "You need at least %1 GiB free to safely update Omarchy.",
    "update.alreadyRunning": "An Omarchy update is already running.",
    "update.systemPackages": "Update system packages",
    "update.signingKeys": "Update signing keys",
    "snapshot.create": "Create system snapshot",
    "update.removingOrphans": "Removing orphan system packages",
    "update.bootImageRebuildFailed": "Error: Boot image rebuild failed. Review logs before restart.",
    "snapshot.noConfigs": "No Snapper configs found, so no snapshot was created.",
    "snapshot.bootEntryFailed": "The snapshot was taken but its boot entry could not be built.",
    "snapshot.bootSelectable": "Snapshots can be selected during boot.",
}

# Never translated: pacman runs with LC_ALL=C in omarchy-update-system-pkgs,
# the conflict handler and analyze-logs print fixed English, and the retry
# commands are passed to omarchy-i18n as arguments.
LITERAL = {
    "conflict": (
        "unresolvable package conflicts detected",
        "This upgrade needs an answer. Run omarchy update interactively to give it.",
        "A package conflict stopped this upgrade.",
    ),
    "mise_failed": ("'omarchy update mise'",),
    "aur_failed": ("'omarchy update aur pkgs'",),
    "boot_unverified": (
        "omarchy-boot-rebuild: pacman install hook failed",
        "omarchy-boot-sync-initcpio: pacman hook failed",
    ),
    # analyze-logs prints this without failing the update.
    "initramfs_warning": ("Error: Initramfs generation may have failed.",),
    # pacman when another transaction holds its lock: any change in pacman.log
    # then belongs to that other transaction, not this run. The English line
    # covers LC_ALL=C (omarchy-update-system-pkgs), the untranslated lock path
    # covers EEXIST in any locale, and _pacman_lock_templates adds the active
    # locale's pacman/libalpm gettext strings for non-C steps like keyring sync.
    "pacman_lock_refused": (
        "failed to init transaction (unable to lock database)",
        "/var/lib/pacman/db.lck",
    ),
}

KEYS = {
    "mise_failed": ("update.miseFailed",),
    "aur_failed": ("update.aurFailed",),
    "aur_unavailable": ("update.aurUnavailable",),
    "snapshot_failed": ("update.noSnapshot", "snapshot.noConfigs"),
    # The snapshot exists; only its systemd-boot entry is missing.
    "snapshot_boot_entry_failed": ("snapshot.bootEntryFailed",),
    "snapshot_ok": ("snapshot.bootSelectable",),
    "boot_unverified": ("update.bootUnverified", "update.bootImageRebuildFailed"),
    "free_space": ("update.needsFreeSpace",),
    "already_running": ("update.alreadyRunning",),
    # The keyring, system package, and orphan steps print these headings
    # before their pacman transactions: this run reached its own package step.
    "package_step": ("update.signingKeys", "update.systemPackages", "update.removingOrphans"),
    # omarchy-snapshot prints this right before it creates the snapshot.
    "snapshot_started": ("snapshot.create",),
}

# Parameter bytes (0x30-0x3f) and intermediate bytes (0x20-0x2f) are kept
# disjoint, so a long run of either after ESC [ cannot backtrack quadratically.
ANSI = re.compile(r"\x1b\[[0-9;?<>=]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]")
ALPM_CHANGE = re.compile(r"\[ALPM\] (upgraded|installed|removed|downgraded|reinstalled) (\S+)")


def mark(path: Path) -> dict[str, Any]:
    """Where a log stands before the run: inode, size, and its first bytes.

    One descriptor gives all of them, so the head always belongs to the file
    whose inode and size are recorded.
    """
    fd = _open(path)
    if fd is None:
        return {"exists": False}
    try:
        st = os.fstat(fd)
        if not _regular(st):
            return {"exists": False}
        head = os.read(fd, MAX_HEAD_BYTES)
    except OSError:
        return {"exists": False}
    finally:
        os.close(fd)
    return {"exists": True, "ino": st.st_ino, "size": st.st_size, "mtime_ns": st.st_mtime_ns, "head": head}


def _regular(st: os.stat_result) -> bool:
    return stat.S_ISREG(st.st_mode)


def _open(path: Path) -> int | None:
    try:
        return os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except OSError:
        return None


def _read_regular(path: Path, limit: int) -> bytes | None:
    """Up to limit + 1 bytes of a regular file, never through a symlink or a FIFO."""
    fd = _open(path)
    if fd is None:
        return None
    try:
        if not _regular(os.fstat(fd)):
            return None
        chunks, size = [], 0
        while size <= limit:
            chunk = os.read(fd, limit + 1 - size)
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
        return b"".join(chunks)
    except OSError:
        return None
    finally:
        os.close(fd)


def read_since(
    path: Path,
    before: dict[str, Any],
    *,
    owner: int | None = None,
    truncated: bool = False,
) -> str | None:
    """Text written to path since before was taken.

    Returns "" when the file did not change, and None when it cannot be read
    (missing, a symlink, not a regular file, or owned by someone else).
    """
    fd = _open(path)
    if fd is None:
        return None
    try:
        st = os.fstat(fd)
        if not _regular(st) or (owner is not None and st.st_uid != owner):
            return None
        unchanged = (
            before.get("exists")
            and before.get("ino") == st.st_ino
            and before.get("size") == st.st_size
            and before.get("mtime_ns") == st.st_mtime_ns
        )
        if unchanged:
            return ""
        start = 0
        # A transcript `script` truncates on every run is read from the start,
        # even when the new run printed the same bytes as the last one.
        if (
            not truncated
            and before.get("exists")
            and before.get("ino") == st.st_ino
            and st.st_size >= int(before.get("size") or 0)
        ):
            head = before.get("head") or b""
            current = os.pread(fd, len(head), 0) if head else b""
            if current == head:
                # Appended to: only the new tail belongs to this run.
                start = int(before.get("size") or 0)
        length = st.st_size - start
        if length <= MAX_SLICE_BYTES:
            data = os.pread(fd, length, start) if length > 0 else b""
        else:
            tail = MAX_SLICE_BYTES - HEAD_SLICE_BYTES
            data = os.pread(fd, HEAD_SLICE_BYTES, start) + b"\n" + os.pread(fd, tail, st.st_size - tail)
    except OSError:
        return None
    finally:
        os.close(fd)
    return data.decode("utf-8", "replace")


def clean_lines(text: str) -> list[str]:
    """Transcript lines with terminal escapes and carriage-return redraws removed."""
    text = ANSI.sub("", text)
    lines = []
    for raw in text.replace("\r\n", "\n").split("\n"):
        # A progress bar redraws with \r; keep only what was left on screen.
        lines.append(raw.split("\r")[-1].strip())
    return [line for line in lines if line]


def package_changes(pacman_text: str | None) -> list[str] | None:
    """`upgraded foo` style changes in a pacman.log slice, or None when unreadable."""
    if pacman_text is None:
        return None
    return [f"{match.group(1)} {match.group(2)}" for match in ALPM_CHANGE.finditer(pacman_text)]


def _omarchy_paths() -> list[Path]:
    paths = []
    env = os.environ.get("OMARCHY_PATH")
    if env and env.startswith("/"):
        paths.append(Path(env))
    paths.append(Path.home() / ".local" / "share" / "omarchy")
    paths.append(Path("/usr/share/omarchy"))
    return paths


def _language() -> str:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    raw = _read_regular(Path(base) / "omarchy" / "language", 64)
    if raw is None:
        return "en"
    word = raw.decode("utf-8", "replace").split("\n", 1)[0].strip()
    return word if re.fullmatch(r"[a-z]{2,3}(-[A-Za-z]{2})?", word) else "en"


def _catalog(language: str) -> dict[str, Any]:
    for root in _omarchy_paths():
        path = root / "default" / "i18n" / language / "cli.json"
        raw = _read_regular(path, MAX_CATALOG_BYTES)
        if raw is None or len(raw) > MAX_CATALOG_BYTES:
            continue
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            continue
        if isinstance(data, dict):
            return data
    return {}


class Template:
    """Fixed text parts that must appear in order, with anything between them.

    Matched with str.find and str.startswith, never a regex, so the work is
    linear in the line length whatever a catalog contains. Taking the
    earliest hit of each part in turn finds a match whenever one exists.
    """

    def __init__(self, parts: tuple[str, ...], *, open_start: bool = False, open_end: bool = False) -> None:
        self.parts = parts
        self.open_start = open_start
        self.open_end = open_end
        # Compared to drop duplicates across catalogs.
        self.pattern = (parts, open_start, open_end)

    def _ordered(self, line: str, start: int, end: int, parts: tuple[str, ...]) -> bool:
        at = start
        for part in parts:
            hit = line.find(part, at, end)
            if hit < 0:
                return False
            at = hit + len(part)
        return True

    def search(self, line: str) -> bool:
        return self._ordered(line, 0, len(line), self.parts)

    def fullmatch(self, line: str) -> bool:
        """The whole line, with text only where the template has a placeholder."""
        parts, start, end = self.parts, 0, len(line)
        if not self.open_start:
            if not line.startswith(parts[0]):
                return False
            start, parts = len(parts[0]), parts[1:]
        if parts and not self.open_end:
            if end - start < len(parts[-1]) or not line.endswith(parts[-1]):
                return False
            end, parts = end - len(parts[-1]), parts[:-1]
        elif not parts and not self.open_end:
            return start == end
        if not parts:
            # Only a placeholder is left between the anchored ends.
            return True
        return self._ordered(line, start, end, parts)


def _template(text: str, min_literal: int = MIN_TEMPLATE_LITERAL) -> Template | None:
    pieces = re.split(r"%\d", text.strip())
    if len(pieces) - 1 > MAX_TEMPLATE_PLACEHOLDERS:
        return None
    literals = tuple(piece.strip() for piece in pieces if piece.strip())
    if sum(len(part) for part in literals) < min_literal:
        return None
    return Template(literals, open_start=not pieces[0].strip(), open_end=not pieces[-1].strip())


# Territory may be lowercase (LANGUAGE=zh_cn) or a UN M.49 region (es_419);
# gettext normalizes the case itself.
LOCALE_RE = re.compile(r"[A-Za-z]{2,3}(?:_(?:[A-Za-z]{2}|[0-9]{3}))?(?:\.[A-Za-z0-9-]+)?(?:@[A-Za-z0-9-]+)?")


def _is_c_locale(value: str) -> bool:
    return value.split(".", 1)[0] in {"C", "POSIX"}


def _gettext_locales() -> list[str]:
    """Safe locale names pacman may use, from the environment and Omarchy's language file.

    GNU gettext reads the LANGUAGE priority list (`zh_CN:zh`) first, but
    ignores it when the message locale (LC_ALL, then LC_MESSAGES, then LANG)
    is C/POSIX or unset.
    """
    found: list[str] = []
    message_locale = next(
        (value for key in ("LC_ALL", "LC_MESSAGES", "LANG") if (value := (os.environ.get(key) or "").strip())),
        "",
    )
    candidates: list[str] = []
    if message_locale and not _is_c_locale(message_locale):
        candidates.extend((os.environ.get("LANGUAGE") or "").split(":"))
    candidates.extend(os.environ.get(key) or "" for key in ("LC_ALL", "LC_MESSAGES", "LANG"))
    for value in candidates:
        value = value.strip()
        if value and not _is_c_locale(value) and LOCALE_RE.fullmatch(value):
            found.append(value)
    language = _language()
    if language != "en":
        candidate = language.replace("-", "_")
        if LOCALE_RE.fullmatch(candidate):
            found.append(candidate)
    return list(dict.fromkeys(found))


def _pacman_lock_templates() -> list[Template]:
    """Localized `failed to init transaction (unable to lock database)` lines from pacman/libalpm."""
    out: list[Template] = []
    seen: set[tuple[Any, ...]] = set()
    for locale in _gettext_locales():
        formats = ["failed to init transaction (%s)"]
        reasons = ["unable to lock database"]
        try:
            trans = gettext.translation("pacman", languages=[locale])
            translated = trans.gettext("failed to init transaction (%s)\n").strip()
            if "%s" in translated and translated not in formats:
                formats.append(translated)
        except OSError:
            pass
        try:
            trans = gettext.translation("libalpm", languages=[locale])
            translated = trans.gettext("unable to lock database").strip()
            if translated and translated not in reasons:
                reasons.append(translated)
        except OSError:
            pass
        for fmt in formats:
            for reason in reasons:
                text = fmt.replace("%s", reason, 1)
                if len(text) >= MIN_TEMPLATE_LITERAL:
                    tmpl = Template((text,))
                    if tmpl.pattern not in seen:
                        seen.add(tmpl.pattern)
                        out.append(tmpl)
    return out


def markers() -> dict[str, list[Template]]:
    """Markers per finding, from pinned English, the user's catalog, and literals."""
    catalogs = [ENGLISH, _catalog("en")]
    language = _language()
    if language != "en":
        catalogs.append(_catalog(language))
    found: dict[str, list[Template]] = {}
    for name, keys in KEYS.items():
        patterns: list[Template] = []
        for catalog in catalogs:
            for key in keys:
                value = catalog.get(key)
                if isinstance(value, str):
                    compiled = _template(value, MIN_WHOLE_LINE_LITERAL if name in WHOLE_LINE else MIN_TEMPLATE_LITERAL)
                    if compiled is not None and all(p.pattern != compiled.pattern for p in patterns):
                        patterns.append(compiled)
        found[name] = patterns
    for name, texts in LITERAL.items():
        found.setdefault(name, []).extend(Template((text,)) for text in texts)
    for tmpl in _pacman_lock_templates():
        if all(p.pattern != tmpl.pattern for p in found["pacman_lock_refused"]):
            found["pacman_lock_refused"].append(tmpl)
    return found


class TerminalTail:
    """The last lines omarchy update printed to its terminal, bounded in size.

    omarchy-update-lock says "already running" before `script` opens the
    transcript, so that line only ever reaches the terminal.
    """

    def __init__(self, limit: int = 256 * 1024) -> None:
        self.limit = limit
        self.lines: list[str] = []
        self.size = 0
        # True once a line was dropped: the tail no longer shows the whole run.
        self.truncated = False

    def feed(self, line: str) -> None:
        self.lines.append(line)
        self.size += len(line)
        while self.size > self.limit and self.lines:
            self.size -= len(self.lines.pop(0))
            self.truncated = True

    def text(self) -> str:
        return "".join(self.lines)


LOCK_OWNER = re.compile(r"Update lock acquired by PID [0-9]+\.")


# `script` writes a header and a footer around the command's output. Their
# words are translated with the user's locale; these bracketed fields are not.
SCRIPT_HEADER = re.compile(r".*\[COMMAND=.*\]")
SCRIPT_FOOTER = re.compile(r".*\[COMMAND_EXIT_CODE=\S*\]")


def _script_body(lines: list[str]) -> list[str]:
    """Transcript lines without the header and footer `script` adds."""
    if lines and SCRIPT_HEADER.fullmatch(lines[0]):
        lines = lines[1:]
    if lines and SCRIPT_FOOTER.fullmatch(lines[-1]):
        lines = lines[:-1]
    return lines


def _refused_lock(lines: list[str], patterns: list[Template]) -> bool:
    """Exactly what omarchy-update-lock prints when it refuses the lock, and nothing else.

    It prints the sentence, then at most the holder's PID, and exits. Any
    other line means this run went further than the lock.
    """
    if not lines or not any(pattern.fullmatch(lines[0]) for pattern in patterns):
        return False
    return all(LOCK_OWNER.fullmatch(line) for line in lines[1:])


def analyze(
    transcript: str | None,
    pacman_text: str | None,
    terminal: str = "",
    *,
    terminal_truncated: bool = False,
) -> dict[str, Any]:
    """Findings for one run. Booleans are False when neither the transcript nor the terminal says so.

    terminal_truncated says the terminal tail lost its first lines, so it can
    no longer show that the run printed only the lock refusal.
    """
    terminal_lines = [line[:MAX_MATCH_CHARS] for line in clean_lines(terminal)] if terminal else []
    transcript_lines = [line[:MAX_MATCH_CHARS] for line in clean_lines(transcript)] if transcript else []
    lines = transcript_lines + terminal_lines
    found = {name: False for name in (*KEYS, *LITERAL)}
    if lines:
        for name, patterns in markers().items():
            if name in TERMINAL_ONLY:
                # A refused lock prints its sentence and exits, so the terminal
                # shows that and nothing else. Newer Omarchy takes the lock
                # before `script` starts and leaves the transcript untouched;
                # 4.6.x starts `script` first, so the transcript holds the
                # same refusal inside script's header and footer. Any other
                # output means this run went further than the lock, and
                # package, AUR, or hook output that merely contains the
                # sentence never passes for it.
                body = _script_body(transcript_lines)
                found[name] = (
                    not terminal_truncated
                    and _refused_lock(terminal_lines, patterns)
                    and (not body or _refused_lock(body, patterns))
                )
            elif name in WHOLE_LINE:
                found[name] = any(pattern.fullmatch(line) for line in lines for pattern in patterns)
            else:
                found[name] = any(pattern.search(line) for line in lines for pattern in patterns)
    changes = package_changes(pacman_text)
    found["transcript_read"] = transcript is not None
    found["transcript_has_output"] = bool(_script_body(transcript_lines))
    found["terminal_truncated"] = terminal_truncated
    # pacman.log is shared by every pacman on the system. Its changes count as
    # this run's only when this run's own output shows its package step, and
    # pacman did not refuse that step for a lock another transaction held.
    # Otherwise they cannot be attributed: never "changed", never "nothing".
    attributed = bool(found.get("package_step")) and not found.get("pacman_lock_refused")
    found["changes_unattributed"] = bool(changes) and not attributed
    if changes is None or found["changes_unattributed"]:
        found["packages_changed"] = None
    else:
        found["packages_changed"] = bool(changes)
    # Shown and stored: bounded. The names list is complete, so a restart
    # check never misses a kernel or firmware change past the first 200.
    found["package_changes"] = (changes or [])[:200]
    found["changed_names"] = list(dict.fromkeys(change.split(" ", 1)[1] for change in changes or []))
    found["change_count"] = 0 if changes is None else len(changes)
    found["warnings"] = warnings(found)
    return found


def warnings(found: dict[str, Any]) -> list[str]:
    """Plain sentences for what an exit status of 0 can still hide."""
    out = []
    if found.get("mise_failed"):
        out.append("Some mise tools could not be updated. Retry with: omarchy update mise")
    if found.get("aur_failed"):
        out.append("Some AUR packages could not be updated. Retry with: omarchy update aur pkgs")
    elif found.get("aur_unavailable"):
        out.append("The AUR could not be reached, so AUR packages were not updated.")
    if found.get("snapshot_boot_entry_failed"):
        out.append(
            "Omarchy took a snapshot, but its boot menu entry could not be built; "
            "it may not show in the boot menu."
        )
    elif found.get("snapshot_failed"):
        out.append("Omarchy continued the update without a snapshot.")
    if found.get("boot_unverified"):
        out.append("Omarchy could not verify the boot files. Do not reboot until omarchy update completes.")
    elif found.get("initramfs_warning"):
        out.append("Omarchy reports the initramfs may not have been generated. Check the update log before you reboot.")
    return out
