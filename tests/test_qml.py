from __future__ import annotations

import json
import re
import shutil
import subprocess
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


NOTE_FUNCTIONS = (
    "close",
    "currentView",
    "noteSettingsResult",
    "setActionNote",
    "clearActionNote",
    "noteResizeFailure",
    "markActionNoteSeen",
    "beginViewChange",
    "endViewChange",
    "leaveView",
    "shownNoteKind",
    "showActionNote",
    "shownNoteText",
    "finishSave",
)


def qml_function(source: str, name: str) -> str:
    start = source.index("  function %s(" % name)
    depth = 0
    for index in range(source.index("{", start), len(source)):
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
            if depth == 0:
                return source[start : index + 1]
    raise AssertionError("unterminated function " + name)


def click_handler(source: str, marker: str) -> str:
    """Body of the first onClicked block after the marker line of a button."""
    start = source.index(marker)
    open_brace = source.index("{", source.index("onClicked: {", start))
    depth = 0
    for index in range(open_brace, len(source)):
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
            if depth == 0:
                return source[open_brace + 1 : index]
    raise AssertionError("unterminated onClicked for " + label)


def run_queued_view_scenario(steps: str) -> dict:
    """Run the real view-switch code with Qt.callLater as a deduplicating queue.

    Qt.callLater runs on a later event-loop turn and merges repeated calls to
    the same function. Each pass() is one turn. Changing settingsOpen or
    helpOpen clamps the scroll to the top for a moment, where the note is in
    view, then fires the widget's change handlers as QML would.
    """
    source = WIDGET.read_text(encoding="utf-8")
    names = NOTE_FUNCTIONS + ("revealSettings",)
    functions = "\n".join(qml_function(source, name) for name in names)
    binds = "\n".join("root.%s = %s;" % (name, name) for name in names)
    clicks = {
        "clickSettings": click_handler(source, 'label: "Settings"'),
        "clickHelp": click_handler(source, 'label: "Help"'),
        "clickApprove": click_handler(source, 'label: "Update / Approve"'),
        "clickBack": click_handler(source, "id: helpBackBtn"),
    }
    handlers = "\n".join("function %s() {%s}" % item for item in clicks.items())
    script = """
let queue = [];
const Qt = { callLater: function(fn) { if (queue.indexOf(fn) < 0) queue.push(fn); } };
function pass() { const batch = queue; queue = []; batch.forEach(function(fn) { fn(); }); }
function settle() {
  for (let turn = 0; queue.length; turn++) {
    if (turn > 20) throw new Error("callLater queue never drained");
    pass();
  }
}
// The note sits at the top of the pane. Settings and Help scroll past it.
const scroller = { contentY: 0 };
const settingsBlock = { y: 400 }, helpBlock = { y: 400 };
const views = { settingsOpen: false, helpOpen: false };
const root = {
  popupOpen: true, confirming: false,
  actionNote: "", actionNoteKind: "", actionNoteView: "", actionNoteStamp: 0,
  settingsNote: "", settingsNoteFailed: false, settingsNoteSeen: true,
  settingsNoteStamp: 0, noteStamp: 0, viewChanging: false, viewChangeToken: 0,
  saveInFlight: false, saveQueue: [], draftSchedule: "",
  noteInViewport: function() { return scroller.contentY < 100; },
  canApprove: function() { return true; }, fitWindow: function() {},
  refresh: function() {}, pumpSave: function() {}, bumpFitSession: function() {},
};
["settingsOpen", "helpOpen"].forEach(function(name) {
  Object.defineProperty(root, name, {
    get: function() { return views[name]; },
    set: function(value) {
      if (views[name] === value)
        return;
      views[name] = value;
      scroller.contentY = 0;
      Qt.callLater(root.markActionNoteSeen);
      if (name === "settingsOpen" || root.popupOpen)
        root.revealSettings();
    },
  });
});
%s
%s
%s
function shown() { return root.showActionNote() ? root.shownNoteText() : ""; }
function unseenFailure() {
  root.saveInFlight = true;
  root.finishSave(1);
  settle();
}
const out = {};
%s
process.stdout.write(JSON.stringify(out));
""" % (functions, binds, handlers, steps)
    result = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
    return json.loads(result.stdout)


def run_note_scenario(steps: str) -> dict:
    """Run the widget's real note functions under node with a stub root."""
    source = WIDGET.read_text(encoding="utf-8")
    functions = "\n".join(qml_function(source, name) for name in NOTE_FUNCTIONS)
    binds = "\n".join("root.%s = %s;" % (name, name) for name in NOTE_FUNCTIONS)
    script = """
const Qt = { callLater: function(fn) { fn(); } };
const root = {
  popupOpen: true, settingsOpen: false, helpOpen: false, confirming: false,
  actionNote: "", actionNoteKind: "", actionNoteView: "", actionNoteStamp: 0,
  settingsNote: "", settingsNoteFailed: false, settingsNoteSeen: true,
  settingsNoteStamp: 0, noteStamp: 0, viewChanging: false, viewChangeToken: 0,
  saveInFlight: false, saveQueue: [], draftSchedule: "",
  inView: true, noteInViewport: function() { return root.inView; },
  refresh: function() {}, pumpSave: function() {}, bumpFitSession: function() {},
};
%s
%s
function go(view, clampInView) {
  const token = root.beginViewChange();
  root.settingsOpen = view === "settings";
  root.helpOpen = view === "help";
  if (clampInView !== undefined) {
    // A layout clamp scrolls mid-switch; the reset then lands elsewhere.
    const settled = root.inView;
    root.inView = clampInView;
    root.markActionNoteSeen();
    root.inView = settled;
  }
  root.leaveView(token);
}
function shown() { return root.showActionNote() ? root.shownNoteText() : ""; }
function save(code) { root.saveInFlight = true; root.finishSave(code); }
const out = {};
%s
process.stdout.write(JSON.stringify(out));
""" % (functions, binds, steps)
    result = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
    return json.loads(result.stdout)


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

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_settings_result_finished_after_leaving_settings_stays_until_seen(self) -> None:
        out = run_note_scenario("""
go("settings");
root.saveInFlight = true;
go("status");
root.finishSave(1);
out.status = shown();
go("help");
out.helpAfterSeen = shown();

go("settings");
root.saveInFlight = true;
root.popupOpen = false;
root.settingsOpen = false;
root.finishSave(1);
root.setActionNote("Check finished.", "check");
out.keptOverCheck = root.shownNoteText();
go("help");
out.keptBeforeSeen = root.shownNoteText();
root.helpOpen = false;
root.popupOpen = true;
root.markActionNoteSeen();
out.reopened = shown();
go("settings");
out.afterSeenNav = shown();
""")
        self.assertEqual(out["status"], "Settings were not saved.")
        self.assertEqual(out["helpAfterSeen"], "")
        self.assertEqual(out["keptOverCheck"], "Settings were not saved.")
        self.assertEqual(out["keptBeforeSeen"], "Settings were not saved.")
        self.assertEqual(out["reopened"], "Settings were not saved.")
        self.assertEqual(out["afterSeenNav"], "")

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_seen_settings_result_does_not_come_back_after_reopen(self) -> None:
        out = run_note_scenario("""
go("settings");
save(0);
out.shown = shown();
root.close();
root.popupOpen = true;
root.markActionNoteSeen();
out.reopened = shown();

root.close();
save(1);
root.popupOpen = true;
root.markActionNoteSeen();
out.finishedWhileClosed = shown();

root.inView = false;
go("settings");
save(1);
root.close();
root.inView = true;
root.popupOpen = true;
root.markActionNoteSeen();
out.offscreenAtClose = shown();
""")
        self.assertEqual(out["shown"], "Settings saved.")
        self.assertEqual(out["reopened"], "")
        self.assertEqual(out["finishedWhileClosed"], "Settings were not saved.")
        self.assertEqual(out["offscreenAtClose"], "Settings were not saved.")

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_offscreen_settings_result_is_not_marked_seen(self) -> None:
        out = run_note_scenario("""
root.inView = false;
go("settings");
save(1);
out.seenOffscreen = root.settingsNoteSeen;
go("help");
out.helpAfterOffscreen = shown();
go("status");
out.statusAfterOffscreen = shown();
root.inView = true;
root.markActionNoteSeen();
out.seenInView = root.settingsNoteSeen;
go("help");
out.afterSeen = shown();

root.inView = false;
go("settings");
save(1);
save(0);
out.successOverUnseenFailure = shown();
root.inView = true;
root.markActionNoteSeen();
save(0);
out.successAfterSeenFailure = shown();
""")
        self.assertFalse(out["seenOffscreen"])
        self.assertEqual(out["helpAfterOffscreen"], "Settings were not saved.")
        self.assertEqual(out["statusAfterOffscreen"], "Settings were not saved.")
        self.assertTrue(out["seenInView"])
        self.assertEqual(out["afterSeen"], "")
        self.assertEqual(out["successOverUnseenFailure"], "Settings were not saved.")
        self.assertEqual(out["successAfterSeenFailure"], "Settings saved.")

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_resize_recovery_restores_the_settings_result(self) -> None:
        out = run_note_scenario("""
go("settings");
save(0);
root.noteResizeFailure("");
out.resizeOverSeen = shown();
root.clearActionNote("resize");
out.restored = shown();

save(1);
root.noteResizeFailure("Could not find the Safe Update window to resize it.");
root.clearActionNote("resize");
out.restoredFailure = shown();

go("help");
root.noteResizeFailure("");
root.clearActionNote("resize");
out.dismissed = shown();

root.inView = false;
go("settings");
save(1);
root.noteResizeFailure("");
out.unseenWinsOverResize = shown();
root.inView = true;
root.markActionNoteSeen();
out.stillShownOnceSeen = shown();
root.clearActionNote("resize");
out.afterRecovery = shown();
""")
        self.assertEqual(out["resizeOverSeen"], "Could not resize the Safe Update window.")
        self.assertEqual(out["restored"], "Settings saved.")
        self.assertEqual(out["restoredFailure"], "Settings were not saved.")
        self.assertEqual(out["dismissed"], "")
        self.assertEqual(out["unseenWinsOverResize"], "Settings were not saved.")
        self.assertEqual(out["stillShownOnceSeen"], "Settings were not saved.")
        self.assertEqual(out["afterRecovery"], "Settings were not saved.")

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_resize_errors_and_check_feedback_show_on_their_view(self) -> None:
        out = run_note_scenario("""
go("settings");
root.noteResizeFailure("");
out.settingsResize = shown();
root.clearActionNote("resize");

go("help");
root.noteResizeFailure("Could not find the Safe Update window to resize it.");
root.noteResizeFailure("");
out.helpResize = shown();

go("status");
root.noteResizeFailure("");
out.statusKeepsHelperText = root.actionNote;
go("settings");
root.noteResizeFailure("");
out.retagged = shown();
root.clearActionNote("resize");

root.setActionNote("Checking\u2026", "check");
out.checking = shown();
go("help");
out.checkingOnOtherView = shown();
root.setActionNote("Check finished.", "check");
out.finished = shown();

go("status");
root.setActionNote("A terminal opened for the update. Type your password there if Omarchy asks.", "approve");
go("settings");
out.approveOnSettings = shown();
""")
        self.assertEqual(out["settingsResize"], "Could not resize the Safe Update window.")
        self.assertEqual(out["helpResize"], "Could not find the Safe Update window to resize it.")
        self.assertEqual(out["statusKeepsHelperText"], "Could not find the Safe Update window to resize it.")
        self.assertEqual(out["retagged"], "Could not find the Safe Update window to resize it.")
        self.assertEqual(out["checking"], "Checking\u2026")
        self.assertEqual(out["checkingOnOtherView"], "")
        self.assertEqual(out["finished"], "Check finished.")
        self.assertEqual(out["approveOnSettings"], "")

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_repeated_generic_resize_failure_shows_over_a_seen_settings_result(self) -> None:
        out = run_note_scenario("""
go("settings");
root.noteResizeFailure("");
save(0);
out.settingsNewer = shown();
root.noteResizeFailure("");
out.freshGeneric = shown();
root.clearActionNote("resize");

root.noteResizeFailure("Could not find the Safe Update window to resize it.");
save(0);
root.noteResizeFailure("");
out.freshHelperText = shown();
""")
        self.assertEqual(out["settingsNewer"], "Settings saved.")
        self.assertEqual(out["freshGeneric"], "Could not resize the Safe Update window.")
        self.assertEqual(out["freshHelperText"], "Could not find the Safe Update window to resize it.")

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_view_switch_clamp_does_not_mark_an_offscreen_failure_seen(self) -> None:
        out = run_note_scenario("""
root.inView = false;
go("settings");
save(1);
go("help", true);
out.seenAfterHelpClamp = root.settingsNoteSeen;
out.help = shown();
go("settings", true);
out.seenAfterSettingsClamp = root.settingsNoteSeen;
out.settings = shown();
go("status", true);
out.status = shown();
root.inView = true;
go("help");
out.seenOnceSettled = root.settingsNoteSeen;
go("status");
out.afterSeen = shown();
""")
        self.assertFalse(out["seenAfterHelpClamp"])
        self.assertEqual(out["help"], "Settings were not saved.")
        self.assertFalse(out["seenAfterSettingsClamp"])
        self.assertEqual(out["settings"], "Settings were not saved.")
        self.assertEqual(out["status"], "Settings were not saved.")
        self.assertTrue(out["seenOnceSettled"])
        self.assertEqual(out["afterSeen"], "")

    def test_view_switches_hold_seen_marks_until_the_scroll_settles(self) -> None:
        source = WIDGET.read_text(encoding="utf-8")
        handlers = re.findall(r"onClicked: \{([^{}]*root\.leaveView\(token\)[^{}]*)\}", source)
        self.assertEqual(len(handlers), 5)
        for body in handlers:
            self.assertEqual(body.strip().splitlines()[0].strip(), "var token = root.beginViewChange()")
        self.assertNotIn("onClicked: root.helpOpen = false", source)
        self.assertNotIn("Qt.callLater(root.endViewChange)", source)
        reveal = qml_function(source, "revealSettings")
        self.assertIn("var token = root.beginViewChange()", reveal)
        self.assertIn("root.endViewChange(token)", reveal)
        self.assertIn("root.viewChanging ||", qml_function(source, "markActionNoteSeen"))

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_queued_end_from_an_earlier_switch_does_not_end_a_newer_hold(self) -> None:
        out = run_queued_view_scenario("""
// A resize finishes on Settings and its reveal leaves an end queued.
clickSettings();
settle();
unseenFailure();
out.hiddenOnSettings = root.settingsNoteSeen;
root.revealSettings();
pass();
clickHelp();
settle();
out.seenAfterRevealEnd = root.settingsNoteSeen;
out.onHelp = shown();
out.heldAfterHelp = root.viewChanging;

// A switch whose own end is still queued, then another switch.
clickSettings();
pass();
clickHelp();
settle();
out.seenAfterSwitchEnd = root.settingsNoteSeen;
out.stillOnHelp = shown();

// Leaving for Status lands with the note in view, so it counts as seen.
clickBack();
settle();
out.seenOnStatus = root.settingsNoteSeen;
out.heldOnStatus = root.viewChanging;
clickSettings();
settle();
out.afterSeen = shown();

// A switch that reveals nothing still ends its own hold.
clickApprove();
settle();
clickApprove();
out.heldDuringApprove = root.viewChanging;
settle();
out.heldAfterApprove = root.viewChanging;
""")
        self.assertFalse(out["hiddenOnSettings"])
        self.assertFalse(out["seenAfterRevealEnd"])
        self.assertEqual(out["onHelp"], "Settings were not saved.")
        self.assertFalse(out["heldAfterHelp"])
        self.assertFalse(out["seenAfterSwitchEnd"])
        self.assertEqual(out["stillOnHelp"], "Settings were not saved.")
        self.assertTrue(out["seenOnStatus"])
        self.assertFalse(out["heldOnStatus"])
        self.assertEqual(out["afterSeen"], "")
        self.assertTrue(out["heldDuringApprove"])
        self.assertFalse(out["heldAfterApprove"])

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
