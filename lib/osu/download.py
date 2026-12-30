"""Optional pre-download through the root helper. Never installs packages."""

from __future__ import annotations

import os
from typing import Callable

from osu.helper import download_with_helper, trusted_helper
from osu.runner import Result, run

Runner = Callable[..., Result]


def download_system(packages: list[str], runner: Runner = run, dry_run: bool = False) -> tuple[bool, str]:
    if not packages:
        return True, "nothing to download"
    if os.environ.get("OSU_DOWNLOAD"):
        if dry_run:
            return True, "dry-run: would run the mocked download command"
        result = runner([os.environ["OSU_DOWNLOAD"]], timeout=600)
        if result.ok:
            return True, "downloaded updates"
        return False, result.stderr.strip() or "download failed"
    if trusted_helper() is None:
        return False, (
            "pre-download is optional and needs the download helper. "
            "Checks still work. Install it later with: omarchy-safe-update helper install"
        )
    return download_with_helper(dry_run=dry_run, runner=runner)
