"""Plain-language risk notes from package names. Local rules only."""

from __future__ import annotations

from typing import Any

KERNELS = frozenset({"linux", "linux-omarchy", "linux-lts", "linux-zen", "linux-hardened", "linux-rt"})

# (match, level, reason, reboot). First match wins. A match is an exact name,
# or a prefix when it ends with "*".
RULES: tuple[tuple[str, str, str, bool], ...] = (
    *((name, "high", "kernel", True) for name in sorted(KERNELS)),
    ("linux-firmware*", "high", "firmware", True),
    ("intel-ucode", "high", "CPU microcode", True),
    ("amd-ucode", "high", "CPU microcode", True),
    ("glibc", "high", "core C library", True),
    ("systemd*", "high", "init system", True),
    ("nvidia*", "high", "GPU driver", True),
    ("pacman", "high", "package manager", False),
    ("limine*", "high", "boot loader", False),
    ("grub", "high", "boot loader", False),
    ("snapper", "high", "snapshot tool", False),
    ("mesa", "medium", "graphics driver", False),
    ("lib32-mesa", "medium", "graphics driver", False),
    ("vulkan-*", "medium", "graphics driver", False),
    ("hyprland", "medium", "desktop compositor", False),
    ("pipewire*", "medium", "audio", False),
    ("wireplumber", "medium", "audio", False),
    ("networkmanager", "medium", "network", False),
    ("iwd", "medium", "network", False),
    ("quickshell", "medium", "desktop shell", False),
    ("xdg-desktop-portal*", "medium", "desktop portal", False),
    ("omarchy*", "medium", "Omarchy", False),
    ("linux-*", "medium", "kernel package", False),
)


def package_risk(name: str) -> tuple[str, str, bool]:
    """Return (level, reason, reboot_needed) for one package name."""
    lowered = name.lower()
    for match, level, reason, reboot in RULES:
        if lowered == match or (match.endswith("*") and lowered.startswith(match[:-1])):
            return level, reason, reboot
    return "low", "", False


def parse_pending(line: str, source: str) -> dict[str, Any]:
    """Parse one `name old -> new` line from checkupdates or an AUR helper."""
    parts = line.split()
    name = parts[0] if parts else ""
    old_version = new_version = ""
    if len(parts) >= 4 and parts[2] == "->":
        old_version, new_version = parts[1], parts[3]
    elif len(parts) >= 2:
        new_version = parts[-1]
    level, reason, reboot = package_risk(name)
    return {
        "name": name,
        "old_version": old_version,
        "new_version": new_version,
        "source": source,
        "risky": level != "low",
        "risk_level": level,
        "risk_reason": reason,
        "reboot_needed": reboot,
    }


def pending_items(lines_by_source: dict[str, list[str]]) -> list[dict[str, Any]]:
    return [
        parse_pending(line, source)
        for source, lines in lines_by_source.items()
        for line in lines
        if str(line).strip()
    ]


def needs_reboot(packages: list[str]) -> bool:
    return any(package_risk(line.split()[0])[2] for line in packages if line.strip())


def classify(packages: list[str]) -> tuple[str, str]:
    levels = {package_risk(pkg.split()[0])[0] for pkg in packages if pkg.strip()}
    if not levels:
        return "none", "Nothing to install."
    if "high" in levels:
        return (
            "high",
            "This update touches the kernel, boot path, or core system. Save your work; you will probably need to restart.",
        )
    if "medium" in levels:
        return (
            "medium",
            "The core system or desktop changes. Save your work; you may need to restart.",
        )
    return "low", "Ordinary app updates. No restart expected."
