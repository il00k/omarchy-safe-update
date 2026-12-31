"""Optional pre-download through the root helper. Never installs packages."""

from __future__ import annotations

from typing import Callable

from osu import helper
from osu.runner import Result, run

Runner = Callable[..., Result]


def download_system(packages: list[str], runner: Runner = run, dry_run: bool = False) -> tuple[bool, str]:
    if not packages:
        return True, "nothing to download"
    if helper.trusted_helper() is None:
        return False, (
            "pre-download is optional and needs the download helper. "
            "Checks still work. Install it later with: omarchy-safe-update helper install"
        )
    return helper.download_with_helper(dry_run=dry_run, runner=runner)
