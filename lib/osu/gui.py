"""Status window. Stays open until Close. Uses the theme foreground for text."""

from __future__ import annotations

import subprocess
import sys
import threading
from typing import Any

from osu.accessibility import icon_glyph, icon_state
from osu.config import load
from osu.launch import installed_command, terminal_argv
from osu.state import load_state, public_status
from osu.theme import load_theme

COLORBLIND = {
    "current": "#8A8F98",
    "updates": "#2F80ED",
    "retry": "#E8833A",
    "error": "#E8833A",
}


def _status() -> dict[str, Any]:
    status = public_status(load_state())
    try:
        cfg = load()
    except Exception:
        from osu.config import DEFAULTS

        cfg = DEFAULTS
    status["icon"] = icon_state(status)
    status["glyph"] = icon_glyph(status)
    status["mode"] = cfg.get("mode", "notify")
    status["schedule"] = cfg.get("schedule", {}).get("on_calendar", "")
    status["accessibility"] = cfg.get("accessibility", {})
    return status


def _lines(items: list[Any], empty: str) -> str:
    cleaned = [str(item).strip() for item in items if str(item).strip()]
    if not cleaned:
        return empty
    shown = cleaned[:40]
    extra = len(cleaned) - len(shown)
    text = "\n".join(shown)
    if extra > 0:
        text += f"\n… and {extra} more"
    return text


def run_window() -> int:
    try:
        import tkinter as tk
        from tkinter import ttk
    except ImportError:
        print("The status window needs Tk. Open a terminal and run: omarchy-safe-update menu")
        return 1

    theme = load_theme()
    bg = theme["background"]
    fg = theme["foreground"]
    accent = theme["accent"]

    root = tk.Tk()
    root.title("Safe Update")
    root.configure(bg=bg)
    root.minsize(560, 720)
    root.geometry("700x860")

    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass
    style.configure(".", background=bg, foreground=fg, fieldbackground=bg)
    style.configure("TLabel", background=bg, foreground=fg)
    style.configure("TButton", background=bg, foreground=fg)
    style.configure("TCheckbutton", background=bg, foreground=fg)
    style.configure("TEntry", fieldbackground=bg, foreground=fg)
    style.configure("TFrame", background=bg)
    style.configure("TLabelframe", background=bg, foreground=fg)
    style.configure("TLabelframe.Label", background=bg, foreground=fg)

    body = tk.Frame(root, bg=bg, padx=16, pady=16)
    body.pack(fill="both", expand=True)

    heading = tk.Label(body, text="Safe Update", bg=bg, fg=fg, font=("Sans", 16, "bold"), anchor="w")
    heading.pack(fill="x")
    state_line = tk.Label(body, text="", bg=bg, fg=fg, font=("Sans", 13), anchor="w", justify="left")
    state_line.pack(fill="x", pady=(8, 4))
    detail = tk.Label(body, text="", bg=bg, fg=fg, font=("Sans", 11), anchor="w", justify="left", wraplength=580)
    detail.pack(fill="x")

    actions = tk.Frame(body, bg=bg)
    actions.pack(side="bottom", fill="x", pady=(8, 0))
    confirm = tk.Frame(body, bg=bg)
    settings = tk.Frame(body, bg=bg)
    message = tk.Label(body, text="", bg=bg, fg=fg, anchor="w", justify="left", wraplength=580)
    message.pack(side="bottom", fill="x")

    lists = tk.Frame(body, bg=bg)
    lists.pack(fill="both", expand=True, pady=12)
    system_label = tk.Label(lists, text="System updates", bg=bg, fg=fg, font=("Sans", 11, "bold"), anchor="w")
    system_label.pack(fill="x")
    system_box = tk.Text(lists, height=5, bg=bg, fg=fg, insertbackground=fg, relief="solid", borderwidth=1, wrap="none")
    system_box.pack(fill="both", expand=True, pady=(2, 8))
    plugin_label = tk.Label(lists, text="Plugin updates", bg=bg, fg=fg, font=("Sans", 11, "bold"), anchor="w")
    plugin_label.pack(fill="x")
    plugin_box = tk.Text(lists, height=3, bg=bg, fg=fg, insertbackground=fg, relief="solid", borderwidth=1, wrap="none")
    plugin_box.pack(fill="both", expand=True, pady=(2, 8))

    busy = {"value": False}

    def set_text(widget: tk.Text, text: str) -> None:
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", text)
        widget.configure(state="disabled")

    def refresh() -> None:
        status = _status()
        glyph = status["glyph"]
        palette = (status.get("accessibility") or {}).get("color_palette")
        color = COLORBLIND.get(status["icon"], fg) if palette == "colorblind-safe" else fg
        state_line.configure(text=f"{glyph}  {status.get('label') or 'Safe Update'}", fg=color if palette == "colorblind-safe" else fg)
        detail.configure(text=status.get("detail") or "")
        categories = status.get("categories") or {}
        phase = status.get("phase") or ""
        system = list(status.get("packages") or [])
        if not system and phase in {"ready", "waiting", "failed", "installing", "health"}:
            system = list(categories.get("system") or [])
        plugins = list(categories.get("plugins") or [])
        set_text(system_box, _lines(system, "No system updates are listed."))
        set_text(plugin_box, _lines(plugins, "No plugin updates are listed."))
        approve_btn.configure(state="normal" if status.get("phase") in {"ready", "waiting", "failed"} else "disabled")

    def run_cli(args: list[str], done: str) -> None:
        if busy["value"]:
            return
        busy["value"] = True
        message.configure(text="Working…")

        def work() -> None:
            command = [installed_command(), *args]
            try:
                completed = subprocess.run(command, capture_output=True, text=True, check=False)
                output = (completed.stdout or completed.stderr or done).strip()
            except OSError as exc:
                output = str(exc)
            def finish() -> None:
                busy["value"] = False
                message.configure(text=output.splitlines()[-1] if output else done)
                refresh()
            root.after(0, finish)

        threading.Thread(target=work, daemon=True).start()

    def show_confirm() -> None:
        settings.pack_forget()
        confirm.pack(side="bottom", fill="x", pady=(8, 0))
        message.configure(text="Approve these updates? Omarchy will ask for your password in its own window.")

    def hide_confirm() -> None:
        confirm.pack_forget()
        message.configure(text="")

    def approve() -> None:
        hide_confirm()
        command = [installed_command(), "approve", "--yes"]
        launcher = terminal_argv(command)
        if not launcher:
            message.configure(text="Open a terminal and run: omarchy-safe-update approve")
            return
        subprocess.Popen(launcher, start_new_session=True)
        message.configure(text="A terminal opened for the update. Type your password there if Omarchy asks.")

    def show_settings() -> None:
        hide_confirm()
        settings.pack(side="bottom", fill="x", pady=(8, 0))
        cfg = load()
        mode_before["value"] = cfg.get("mode") or "notify"
        notify_var.set(cfg.get("mode") == "notify")
        schedule_var.set(cfg["schedule"]["on_calendar"])
        access = cfg["accessibility"]
        palette_var.set(access.get("color_palette") == "colorblind-safe")
        contrast_var.set(bool(access.get("high_contrast")))
        shapes_var.set(bool(access.get("distinct_shapes")))
        large_var.set(bool(access.get("large_text")))
        motion_var.set(bool(access.get("reduced_motion")))
        plain_var.set(bool(access.get("plain_notifications")))

    def save_settings() -> None:
        from osu.config import save_values

        previous = mode_before.get("value") or "notify"
        if notify_var.get():
            mode = "notify"
        elif previous == "notify":
            mode = "approve"
        else:
            mode = previous
        try:
            save_values(
                {
                    "mode": mode,
                    "schedule.on_calendar": schedule_var.get().strip(),
                    "accessibility.color_palette": "colorblind-safe" if palette_var.get() else "theme",
                    "accessibility.high_contrast": "true" if contrast_var.get() else "false",
                    "accessibility.distinct_shapes": "true" if shapes_var.get() else "false",
                    "accessibility.large_text": "true" if large_var.get() else "false",
                    "accessibility.reduced_motion": "true" if motion_var.get() else "false",
                    "accessibility.plain_notifications": "true" if plain_var.get() else "false",
                }
            )
        except Exception as exc:
            message.configure(text=str(exc))
            return
        settings.pack_forget()
        message.configure(text="Settings saved.")
        refresh()

    mode_before = {"value": "notify"}
    notify_var = tk.BooleanVar(value=True)
    schedule_var = tk.StringVar(value="")
    palette_var = tk.BooleanVar(value=False)
    contrast_var = tk.BooleanVar(value=False)
    shapes_var = tk.BooleanVar(value=True)
    large_var = tk.BooleanVar(value=False)
    motion_var = tk.BooleanVar(value=False)
    plain_var = tk.BooleanVar(value=True)

    tk.Label(confirm, text="Confirm approval", bg=bg, fg=fg, font=("Sans", 11, "bold"), anchor="w").pack(fill="x")
    confirm_row = tk.Frame(confirm, bg=bg)
    confirm_row.pack(fill="x", pady=4)
    tk.Button(confirm_row, text="Confirm", command=approve, bg=accent, fg=bg, activebackground=accent, activeforeground=bg).pack(side="left", padx=(0, 8))
    tk.Button(confirm_row, text="Back", command=hide_confirm, bg=bg, fg=fg, activebackground=bg, activeforeground=fg).pack(side="left")

    tk.Checkbutton(settings, text="Notify only", variable=notify_var, bg=bg, fg=fg, selectcolor=bg, activebackground=bg, activeforeground=fg, anchor="w").pack(fill="x")
    tk.Label(settings, text="Schedule", bg=bg, fg=fg, anchor="w").pack(fill="x")
    tk.Entry(settings, textvariable=schedule_var, bg=bg, fg=fg, insertbackground=fg).pack(fill="x", pady=(0, 6))
    tk.Checkbutton(settings, text="Colorblind-safe accents", variable=palette_var, bg=bg, fg=fg, selectcolor=bg, activebackground=bg, activeforeground=fg, anchor="w").pack(fill="x")
    tk.Checkbutton(settings, text="High contrast", variable=contrast_var, bg=bg, fg=fg, selectcolor=bg, activebackground=bg, activeforeground=fg, anchor="w").pack(fill="x")
    tk.Checkbutton(settings, text="Distinct shapes", variable=shapes_var, bg=bg, fg=fg, selectcolor=bg, activebackground=bg, activeforeground=fg, anchor="w").pack(fill="x")
    tk.Checkbutton(settings, text="Larger text", variable=large_var, bg=bg, fg=fg, selectcolor=bg, activebackground=bg, activeforeground=fg, anchor="w").pack(fill="x")
    tk.Checkbutton(settings, text="Reduced motion", variable=motion_var, bg=bg, fg=fg, selectcolor=bg, activebackground=bg, activeforeground=fg, anchor="w").pack(fill="x")
    tk.Checkbutton(settings, text="Plain notifications", variable=plain_var, bg=bg, fg=fg, selectcolor=bg, activebackground=bg, activeforeground=fg, anchor="w").pack(fill="x")
    tk.Button(settings, text="Save settings", command=save_settings, bg=bg, fg=fg, activebackground=bg, activeforeground=fg).pack(anchor="w", pady=6)

    check_btn = tk.Button(actions, text="Check now", command=lambda: run_cli(["check"], "Check finished."), bg=bg, fg=fg, activebackground=bg, activeforeground=fg)
    check_btn.pack(side="left", padx=(0, 8))
    approve_btn = tk.Button(actions, text="Update / Approve", command=show_confirm, bg=bg, fg=fg, activebackground=bg, activeforeground=fg)
    approve_btn.pack(side="left", padx=(0, 8))
    tk.Button(actions, text="Settings", command=show_settings, bg=bg, fg=fg, activebackground=bg, activeforeground=fg).pack(side="left", padx=(0, 8))
    tk.Button(actions, text="Close", command=root.destroy, bg=bg, fg=fg, activebackground=bg, activeforeground=fg).pack(side="right")

    seen = {"stamp": ""}

    def watch() -> None:
        from osu.paths import config_file, status_file

        stamps = []
        for path in (status_file(), config_file()):
            try:
                stamps.append(str(path.stat().st_mtime_ns))
            except OSError:
                stamps.append("")
        stamp = "|".join(stamps)
        if stamp != seen["stamp"]:
            seen["stamp"] = stamp
            refresh()
        root.after(1500, watch)

    refresh()
    watch()
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(run_window())
