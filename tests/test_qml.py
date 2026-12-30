from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WIDGET = ROOT / "plugin" / "BarWidget.qml"

# Properties and signals on current Omarchy shell/Ui/WidgetButton.qml.
# WidgetButton is an Item, so it has no font group.
WIDGET_BUTTON_API = {
    "bar",
    "text",
    "fontFamily",
    "fontSize",
    "foreground",
    "activeColor",
    "active",
    "horizontalMargin",
    "verticalPadding",
    "fixedWidth",
    "fixedHeight",
    "textRotation",
    "keepSpace",
    "dimmed",
    "concealed",
    "interactive",
    "pressable",
    "useActiveColor",
    "maintainIndicatorReveal",
    "labelVisible",
    "centerFigures",
    "hasVisualContent",
    "revealHost",
    "tooltipText",
    "registeredBar",
    "heldButtons",
    "pressFeedbackButtons",
    "pressScale",
    "vertical",
    "barSize",
    "scaledHorizontalMargin",
    "scaledVerticalPadding",
    "tooltipHovered",
    "labelWidth",
    "iconLabel",
    "iconPaintedWidth",
    "iconPaintedHeight",
    "iconCenterErrorX",
    "iconCenterErrorY",
    "iconFontFamily",
    "pressed",
    "wheelMoved",
}

ITEM_API = {
    "id",
    "anchors",
    "opacity",
    "visible",
    "enabled",
    "z",
    "x",
    "y",
    "width",
    "height",
    "implicitWidth",
    "implicitHeight",
    "scale",
    "rotation",
    "clip",
    "focus",
    "Accessible",
}


def widget_button_block(source: str) -> str:
    match = re.search(r"WidgetButton\s*\{", source)
    if not match:
        raise AssertionError("BarWidget.qml does not use WidgetButton")
    start = match.end() - 1
    depth = 0
    for index, char in enumerate(source[start:], start):
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return source[start : index + 1]
    raise AssertionError("WidgetButton block is not closed")


def assigned_properties(block: str) -> list[str]:
    names = []
    for raw in block.splitlines():
        line = raw.split("//", 1)[0].strip()
        match = re.match(r"(?:readonly\s+)?(?:property\s+\w+\s+)?([A-Za-z_][\w.]*)\s*:", line)
        if not match:
            continue
        names.append(match.group(1))
    return names


def imported_namespaces(source: str) -> set[str]:
    names = {
        "Qt",
        "Quickshell",
        "Animation",
        "Text",
        "Style",
        "Util",
        "Border",
        "JSON",
        "Math",
        "Component",
        "Accessible",
        "Flickable",
        "Keys",
    }
    for match in re.finditer(r"(?m)^import\s+\S+(?:\s+\d+(?:\.\d+)?)?\s+as\s+([A-Za-z_]\w*)", source):
        names.add(match.group(1))
    return names


def undefined_namespaced_references(source: str) -> list[str]:
    imported = imported_namespaces(source)
    missing = []
    for match in re.finditer(r"(?<![\w.])([A-Z][A-Za-z0-9_]*)\.", source):
        name = match.group(1)
        if name not in imported and name not in missing:
            missing.append(name)
    return missing


def unknown_widget_button_properties(source: str) -> list[str]:
    unknown = []
    for name in assigned_properties(widget_button_block(source)):
        root = name.split(".", 1)[0]
        if root.startswith("on") and root[2:3].isupper():
            signal = root[2].lower() + root[3:]
            if signal not in WIDGET_BUTTON_API:
                unknown.append(name)
            continue
        if root not in WIDGET_BUTTON_API and root not in ITEM_API:
            unknown.append(name)
    return unknown


class QmlApiTests(unittest.TestCase):
    def test_bar_widget_uses_only_widget_button_properties(self) -> None:
        source = WIDGET.read_text(encoding="utf-8")
        self.assertEqual(unknown_widget_button_properties(source), [])
        self.assertNotRegex(widget_button_block(source), r"(?m)^\s*font\.")
        self.assertIn("fontSize:", source)
        self.assertIn("import qs.Commons as Commons", source)
        self.assertEqual(undefined_namespaced_references(source), [])
        self.assertNotIn("Commons.Color.muted", source)
        self.assertIn("Commons.Color.foreground", source)
        self.assertIn("barForeground", source)

    def test_bar_shows_an_icon_and_opens_a_popup(self) -> None:
        source = WIDGET.read_text(encoding="utf-8")
        self.assertIn("text: root.iconGlyph()", source)
        self.assertIn("tooltipText: root.stateWords()", source)
        self.assertNotIn('omarchy-safe-update", "window"', source)
        self.assertIn("root.popupOpen = !root.popupOpen", source)
        self.assertIn("Keys.onEscapePressed: root.close()", source)
        self.assertIn("FloatingWindow", source)
        self.assertIn("startSystemMove", source)
        self.assertIn('title: "Omarchy Safe Update"', source)
        self.assertNotIn("PopupCard", source)
        self.assertIn('label: "Download"', source)
        self.assertIn('root.statusData.mode === "download"', source)
        self.assertIn('root.saveSetting("mode", "notify")', source)
        self.assertIn('root.saveSetting("mode", "approve")', source)
        self.assertIn('root.saveSetting("mode", "download")', source)
        self.assertNotIn("Download mode:", source)
        self.assertIn("Flow {", source)
        self.assertIn("Hour +", source)
        self.assertNotIn("ShellIpc", source)
        self.assertIn("IpcHandler", source)
        self.assertIn('return "ok"', source)
        self.assertIn("parts.prefix", source)
        self.assertIn("draftSchedule", source)
        self.assertIn("saveQueue", source)
        self.assertIn("onRunningChanged", source)
        self.assertIn("saveProcess.exec", source)
        self.assertIn("Qt.callLater", source)
        self.assertIn("takePopupFocus", source)
        self.assertIn('label: "Check"', source)
        self.assertIn('label: "Update / Approve"', source)
        self.assertIn('label: "Settings"', source)
        self.assertIn('label: "Help"', source)
        self.assertIn("Not downloading", source)
        self.assertIn("progressFraction", source)
        self.assertIn("size unknown", source)
        self.assertIn("buttonColumn", source)
        self.assertIn("refreshPending", source)
        self.assertIn("helpOpen", source)
        self.assertIn("helpSections", source)
        self.assertIn("What Safe Update does", source)
        self.assertIn("Notify only checks and tells you", source)
        self.assertIn("omarchy update", source)
        self.assertIn("does not run an OmaKeel security check", source)
        self.assertIn("history.jsonl", source)
        self.assertIn("omarchy-safe-update pause", source)
        self.assertIn("./uninstall.sh", source)
        self.assertIn("Hyprland rules", source)
        self.assertIn("app icon", source)
        self.assertIn("cache", source)
        self.assertIn("Checking…", source)
        self.assertIn("restoreHelpAnchor", source)
        self.assertIn("checkAwaitingStatus", source)
        self.assertIn("fittingMode === \"restore\"", source)
        self.assertIn("bumpFitSession", source)
        self.assertIn("sessionPending", source)
        self.assertIn("sessionAttempts = 0", source)
        self.assertIn("sessionWriteToken", source)
        self.assertIn("finishSessionWrite", source)
        self.assertIn("exitCode === 3", source)
        self.assertIn("fittingSession !== root.fitSession", source)
        self.assertIn("help-start", source)
        self.assertIn("if (!root.popupOpen)", source)
        self.assertIn("https://github.com/il00k/omarchy-safe-update", source)
        self.assertIn('label: "Back"', source)
        self.assertIn("Qt.openUrlExternally", source)
        self.assertIn('label: "Quit"', source)
        self.assertIn('label: "Close"', source)
        self.assertIn("lastCheckedText", source)
        self.assertIn("Today", source)
        self.assertIn("statusTitle", source)
        self.assertIn("Plugin updates available", source)
        self.assertIn("Theme updates available", source)
        self.assertIn("themeLines", source)
        self.assertIn('label: "Confirm"', source)
        self.assertIn("buttonColumn", source)
        self.assertNotIn("footerBar", source)
        self.assertIn("omarchy-safe-update.svg", source)
        self.assertIn("headlineColor", source)
        self.assertIn("color: root.headlineColor()", source)
        self.assertIn("0.85", source)
        self.assertIn("contentHeight: column.implicitHeight + 24", source)
        self.assertIn("columns: 2", source)
        self.assertIn("statusWindow.width", source)
        helper = (ROOT / "plugin" / "fit-window.py").read_text(encoding="utf-8")
        self.assertIn("fit-window.py", source)
        self.assertIn("hl.dsp.window.resize", helper)
        self.assertIn("hl.dsp.window.move", helper)
        self.assertIn("resizewindowpixel", helper)
        self.assertIn("movewindowpixel", helper)
        self.assertIn("Could not resize the Safe Update window", helper)
        self.assertIn("fittedHeight = 0", source)
        self.assertIn("fittingHeight", source)
        self.assertIn("fittedHeight = root.fittingHeight", source)
        self.assertIn("if (!root.popupOpen)", source)
        self.assertIn("fitPending", source)
        self.assertIn("logical_h", helper)
        self.assertIn("keep_y", helper)
        self.assertIn("work_top", helper)
        self.assertIn("reserved", helper)
        self.assertIn("settingsBlock.y", source)
        self.assertIn("fitAttempts", source)
        self.assertIn("pendingHeight !== root.fittingHeight", source)
        self.assertNotIn("centerwindow", source)
        self.assertNotIn("focuswindow", source)
        self.assertNotIn("exact 580", source)
        self.assertNotIn("status_text_labels", source)
        for glyph in ("●", "▲", "◆", "■"):
            self.assertIn(glyph, source)

    def test_right_pane_view_isolation_and_narrow_layouts(self) -> None:
        source = WIDGET.read_text(encoding="utf-8")

        # Status hero and confirm card stay hidden on Settings and Help views.
        hero_match = re.search(r"id:\s*statusHero\b.*?\n\s*height:", source, re.DOTALL)
        self.assertIsNotNone(hero_match)
        assert hero_match is not None
        self.assertIn("visible: !root.settingsOpen && !root.helpOpen", hero_match.group(0))
        self.assertIn("visible: root.confirming && !root.settingsOpen && !root.helpOpen", source)

        # Action note renders after settingsBlock and helpBlock and is scoped to its view.
        self.assertIn("function showActionNote()", source)
        self.assertIn("visible: root.showActionNote()", source)
        self.assertGreater(source.index("visible: root.showActionNote()"), source.index("id: settingsBlock"))
        self.assertGreater(source.index("visible: root.showActionNote()"), source.index("id: helpBlock"))

        # Scroll position stays clamped when content shrinks or resizes.
        self.assertIn("function clampScroll()", source)
        self.assertIn("onContentHeightChanged: clampScroll()", source)
        self.assertIn("onHeightChanged: clampScroll()", source)

        # High contrast darkens light themes and lightens dark themes.
        self.assertIn("function isLightSurface(", source)
        self.assertIn("Qt.darker(text,", source)
        self.assertIn("Qt.lighter(text,", source)

        # Schedule badge stacks or elides prefix without hiding the time or overlapping heading.
        self.assertIn("id: scheduleHeader", source)
        self.assertIn("id: schedulePrefixLabel", source)
        self.assertIn("scheduleHeader.stacked", source)
        self.assertIn("Math.min(implicitWidth, scheduleHeader.width)", source)

        # ActionButton constrains labelText width so fixed-width buttons elide instead of overflowing.
        self.assertIn("readonly property real maxLabelWidth:", source)
        self.assertIn("width: Math.min(Math.ceil(implicitWidth), action.maxLabelWidth)", source)
        self.assertIn("id: checkGlyph", source)

        # Progress rows stack when narrow and constrain both meta text and state pill.
        self.assertIn("id: progressRow", source)
        self.assertIn("progressRow.stacked", source)
        self.assertIn("width: Math.min(implicitWidth, progressRow.width)", source)
        self.assertIn("id: stateLabelText", source)

    def test_lint_rejects_commons_without_namespace_import(self) -> None:
        broken = """
import qs.Commons
Item {
  color: Commons.Color.accent
}
"""
        self.assertIn("Commons", undefined_namespaced_references(broken))

    def test_lint_rejects_font_group_on_widget_button(self) -> None:
        broken = """
WidgetButton {
  text: "Safe Update"
  font.bold: true
  font.pixelSize: 16
}
"""
        unknown = unknown_widget_button_properties(broken)
        self.assertIn("font.bold", unknown)
        self.assertIn("font.pixelSize", unknown)


if __name__ == "__main__":
    unittest.main()
