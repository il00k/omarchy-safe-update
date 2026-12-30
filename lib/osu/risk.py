"""Plain-language risk notes from package names. Local rules only."""

from __future__ import annotations

HIGH_MARKERS = (
    "linux-omarchy",
    "linux-firmware",
    "systemd",
    "limine",
    "snapper",
    "grub",
    "intel-ucode",
    "amd-ucode",
)
MEDIUM_MARKERS = (
    "linux",
    "hyprland",
    "mesa",
    "nvidia",
    "vulkan",
    "pipewire",
    "networkmanager",
    "iwd",
    "omarchy",
    "quickshell",
    "xdg-desktop-portal",
)


def classify(packages: list[str]) -> tuple[str, str]:
    names = [pkg.split()[0].lower() for pkg in packages if pkg.strip()]
    if not names:
        return "none", "Nothing to install."
    high = [name for name in names if any(marker == name or name.startswith(marker + "-") or marker in name for marker in HIGH_MARKERS)]
    medium = [name for name in names if any(marker in name for marker in MEDIUM_MARKERS)]
    if high:
        return (
            "high",
            "This update touches the kernel, boot path, or core system. Save your work; you will probably need to restart.",
        )
    if medium:
        return (
            "medium",
            "The core system or desktop changes. Save your work; you may need to restart.",
        )
    return "low", "Ordinary app updates. No restart expected."
