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


V11_FUNCTIONS = (
    "look",
    "toneColor",
    "toneTextColor",
    "iconState",
    "iconGlyph",
    "statusTitle",
    "canApprove",
    "isInitialLoading",
    "isLoadingActivity",
    "formatShortDate",
    "safeExternalLink",
    "archNewsItems",
    "blockingNewsItems",
    "acknowledgedNewsItems",
    "hasBlockingNews",
    "hasOfflineNews",
    "hasAcknowledgedNews",
    "acknowledgedNewsSummary",
    "archNewsWarningText",
    "preflightItems",
    "preflightFailingItems",
    "preflightPassingItems",
    "hasPreflight",
    "preflightHasBlocking",
    "preflightAllOk",
    "preflightLabel",
    "snapshotBadgeInfo",
    "snapshotTarget",
    "rollbackSnapshotInfo",
    "systemItems",
    "pluginItems",
    "themeItems",
    "hasThemeUpdates",
    "cardRows",
    "pendingItemsList",
    "rebootRequired",
    "riskTierRank",
    "pendingPackageRows",
    "pendingTotalCount",
    "riskBadgeLabel",
    "extraCategorySummary",
    "healthResults",
    "failedHealthResults",
    "passedHealthResults",
    "failedUnitsList",
    "pacnewFilesList",
    "hasHealthReport",
    "updateWarningsList",
    "hasUpdateWarnings",
    "isFinishedWithWarnings",
    "hasFailedHealth",
    "healthPassed",
    "showHealthCard",
    "showRollbackBox",
    "healthCheckLabel",
    "recoveryInfo",
    "hasRecovery",
    "recoverySteps",
    "pacmanLockStatusText",
    "pacmanLockStatusGlyph",
    "pacmanLockStatusTone",
    "hasErrorState",
    "errorStateTitle",
    "isCheckNeededEmpty",
    "isNotCheckedEmpty",
    "isUpToDateEmpty",
    "approveBlockedReason",
    "showHealthHeadline",
    "healthIsLatest",
    "isUnrelatedFailure",
    "healthFailureIsCurrent",
    "staleDuringCheck",
    "openExternal",
    "safeNewsId",
    "blockingNewsIds",
    "blockingNewsKey",
    "ackNewsCommand",
    "canAckNews",
    "ackNewsBlockedReason",
    "noteBlockingNewsChange",
    "preflightExplicitBlocking",
    "preflightRowBlocking",
    "preflightBlockingCount",
    "preflightWarningCount",
    "preflightHeaderBadges",
    "preflightPassingChips",
    "riskBadgeGlyph",
    "riskBadgeTone",
    "extraFailedUnits",
    "pacnewPreview",
    "pacnewSummary",
    "pacnewMoreText",
    "showErrorCard",
    "heroDetailText",
    "heroState",
    "heroGlyph",
    "statusColor",
    "iconColor",
    "foregroundColor",
)


def run_v11_scenario(steps: str) -> dict:
    """Run the widget's real v1.1 state functions under node with a stub root."""
    source = WIDGET.read_text(encoding="utf-8")
    functions = "\n".join(qml_function(source, name) for name in V11_FUNCTIONS)
    binds = "\n".join("root.%s = %s;" % (name, name) for name in V11_FUNCTIONS)
    script = """
const Commons = {
  Color: {
    accent: "#7aa2f7",
    warning: "#e0af68",
    urgent: "#f7768e",
    foreground: "#c0caf5",
  },
};
const Qt = {
  formatDate: function(d) {
    const months = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];
    return months[d.getUTCMonth()] + " " + d.getUTCDate() + ", " + d.getUTCFullYear();
  },
};
function setting(_key, fallback) { return fallback; }
const root = {
  statusData: null,
  checkRunning: false,
  colorblindBlue: "#56B4E9",
  colorblindOrange: "#E69F00",
  colorblindVermillion: "#D55E00",
  colorblindTeal: "#009E73",
  colorblindGray: "#949BA4",
  primaryTextColor: function() { return "#ffffff"; },
  secondaryTextColor: function() { return "#a9b1d6"; },
};
%s
%s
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
        self.assertIn('label: root.staleDuringCheck() ? "Checking…" : "Check"', source)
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
        self.assertIn("visible: root.confirming && root.canApprove() && !root.settingsOpen && !root.helpOpen", source)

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

    def test_accessibility_defaults_are_all_off_in_qml_and_manifest(self) -> None:
        source = WIDGET.read_text(encoding="utf-8")
        look_fn = qml_function(source, "look")
        self.assertIn('color_palette: "theme"', look_fn)
        self.assertIn("high_contrast: false", look_fn)
        self.assertIn("distinct_shapes: false", look_fn)
        self.assertIn("large_text: false", look_fn)
        self.assertIn("reduced_motion: false", look_fn)
        self.assertNotIn("distinct_shapes: true", look_fn)

        manifest = json.loads((ROOT / "plugin" / "manifest.json").read_text(encoding="utf-8"))
        defaults = manifest["barWidget"]["defaults"]
        self.assertEqual(defaults["colorPalette"], "theme")
        for key in ("statusTextLabels", "highContrast", "distinctShapes", "largeText", "reducedMotion"):
            self.assertFalse(defaults[key], key)
        for entry in manifest["barWidget"]["schema"]:
            if entry["key"] == "colorPalette":
                self.assertEqual(entry["defaultValue"], "theme")
            else:
                self.assertFalse(entry["defaultValue"], entry["key"])

    def test_v11_safety_gate_cards_and_view_isolation(self) -> None:
        source = WIDGET.read_text(encoding="utf-8")
        # All v1.1 cards exist and stay hidden on Settings and Help views.
        for card_id in (
            "recoveryCard",
            "errorStateCard",
            "archNewsBlockingCard",
            "archNewsOfflineCard",
            "archNewsAckRow",
            "preflightCard",
            "healthCard",
            "emptyStateCard",
            "pendingUpdatesCard",
        ):
            match = re.search(rf"id:\s*{card_id}\b.*?\n\s*height:", source, re.DOTALL)
            self.assertIsNotNone(match, card_id)
            assert match is not None
            self.assertIn("!root.settingsOpen && !root.helpOpen", match.group(0), card_id)

        # Arch news gate action invokes omarchy-safe-update ack-news.
        self.assertIn('"omarchy-safe-update", "ack-news", "--yes"', source)
        self.assertIn("Acknowledge news", source)
        self.assertIn("Arch news acknowledged", source)
        self.assertIn("Arch news unreachable", source)

        # Pre-flight, pending updates, reboot badge, health rollback, and recovery copy.
        self.assertIn("Pre-flight checks", source)
        self.assertIn("Reboot required", source)
        self.assertIn("Post-update health", source)
        self.assertIn("healthRollbackBox", source)
        self.assertIn("omarchy-safe-update rollback", source)
        self.assertIn("omarchy-safe-update recover", source)
        self.assertIn("never deletes /var/lib/pacman/db.lck automatically", source)
        self.assertIn("Safety gates and recovery", source)

        # Loading and progress animations respect reduced_motion.
        self.assertIn("!root.look().reduced_motion && root.isLoadingActivity()", source)
        self.assertIn("!root.look().reduced_motion && indeterminateTrack.visible", source)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_v11_ui_state_logic_matches_backend_payload(self) -> None:
        out = run_v11_scenario(r"""

// 1. Fresh/initial loading state & default-off accessibility
out.defaultLook = root.look();
out.initialLoading = {
  loading: root.isInitialLoading(),
  activity: root.isLoadingActivity(),
  title: root.statusTitle(),
  upToDate: root.isUpToDateEmpty(),
  themeOk: root.toneColor("ok"),
  themeDanger: root.toneColor("danger"),
};

// 2. Colorblind-safe & high-contrast theme helpers
root.statusData = {
  phase: "idle",
  checked: true,
  label: "No updates",
  accessibility: {
    color_palette: "colorblind-safe",
    high_contrast: true,
    distinct_shapes: false,
    large_text: true,
    reduced_motion: true,
  },
};
out.a11y = {
  cbOk: root.toneColor("ok"),
  cbDanger: root.toneColor("danger"),
  cbWarn: root.toneColor("warning"),
  hcText: root.toneTextColor("danger"),
  upToDate: root.isUpToDateEmpty(),
  title: root.statusTitle(),
};

// 3. Blocking Arch news + preflight fail + risky pending packages + reboot required
root.statusData = {
  phase: "ready",
  checked: true,
  label: "Updates ready",
  package_count: 3,
  packages: ["ripgrep 14.1.0-1 -> 14.1.1-1", "linux 6.12.1-1 -> 6.12.2-1", "mesa 24.1-1 -> 24.2-1"],
  pending_items: [
    { name: "ripgrep", old_version: "14.1.0-1", new_version: "14.1.1-1", source: "aur", risky: false, risk_level: "low", risk_reason: "", reboot_needed: false },
    { name: "mesa", old_version: "24.1-1", new_version: "24.2-1", source: "system", risky: true, risk_level: "medium", risk_reason: "graphics driver", reboot_needed: false },
    { name: "linux", old_version: "6.12.1-1", new_version: "6.12.2-1", source: "system", risky: true, risk_level: "high", risk_reason: "kernel", reboot_needed: true },
  ],
  reboot_needed: true,
  arch_news_blocking: true,
  arch_news_offline: false,
  arch_news_warning: "",
  arch_news_items: [
    { id: "n1", title: "grub requires manual intervention", link: "https://archlinux.org/news/grub/", published: "2026-12-28T10:00:00+00:00", summary: "Run grub-install.", blocking: true, acknowledged: false },
    { id: "n2", title: "evil link test", link: "javascript:alert(1)", published: "", summary: "", blocking: false, acknowledged: false },
  ],
  preflight_ok: false,
  preflight: [
    { name: "power", ok: false, blocking: true, detail: "on battery at 18%; plug in or charge to 30%" },
    { name: "disk", ok: true, blocking: false, detail: "45.0 GB free (needs 10 GB)" },
    { name: "omarchy_update_lock", ok: true, blocking: false, detail: "no other Omarchy update is running" },
    { name: "pacman_lock", ok: true, blocking: false, detail: "pacman is not locked" },
    { name: "snapshot", ok: true, blocking: false, detail: "Omarchy will snapshot first." },
  ],
  snapshot_strategy: "omarchy",
  snapshot_configured: true,
  categories: { mise: ["node"], firmware: ["BIOS"] },
};
out.readyBlocked = {
  blockingNews: root.hasBlockingNews(),
  ackNews: root.hasAcknowledgedNews(),
  offlineNews: root.hasOfflineNews(),
  canApprove: root.canApprove(),
  safeHttps: root.safeExternalLink("https://archlinux.org/news/grub/"),
  safeJs: root.safeExternalLink("javascript:alert(1)"),
  safeHttp: root.safeExternalLink("http://archlinux.org/news/grub/"),
  shortDate: root.formatShortDate("2026-12-28T10:00:00+00:00"),
  preflightAllOk: root.preflightAllOk(),
  preflightFailing: root.preflightFailingItems().map(function(i) { return root.preflightLabel(i.name); }),
  preflightPassingCount: root.preflightPassingItems().length,
  snapshotBadge: root.snapshotBadgeInfo(),
  reboot: root.rebootRequired(),
  rowNames: root.pendingPackageRows().map(function(r) { return r.name; }),
  firstRowVersion: root.pendingPackageRows()[0].versionText,
  firstRowRisk: root.riskBadgeLabel(root.pendingPackageRows()[0]),
  extraSummary: root.extraCategorySummary(),
};

// 4. Acknowledged news + passing preflight
root.statusData.arch_news_blocking = false;
root.statusData.arch_news_items[0].blocking = false;
root.statusData.arch_news_items[0].acknowledged = true;
root.statusData.arch_news_acknowledged_ids = ["n1"];
root.statusData.preflight_ok = true;
root.statusData.preflight[0] = { name: "power", ok: true, blocking: false, detail: "on AC power" };
out.acked = {
  blockingNews: root.hasBlockingNews(),
  ackNews: root.hasAcknowledgedNews(),
  ackSummary: root.acknowledgedNewsSummary(),
  canApprove: root.canApprove(),
  preflightAllOk: root.preflightAllOk(),
};

// 5. Offline Arch news warning
root.statusData.arch_news_items = [];
root.statusData.arch_news_offline = true;
root.statusData.arch_news_warning = "Arch news could not be checked: no network.";
out.offline = {
  offlineNews: root.hasOfflineNews(),
  blockingNews: root.hasBlockingNews(),
  ackNews: root.hasAcknowledgedNews(),
  canApprove: root.canApprove(),
  warning: root.archNewsWarningText(),
};

// 6. Post-update health pass vs fail
root.statusData = {
  phase: "idle",
  checked: true,
  label: "No updates",
  health_results: [
    { name: "network", ok: true, detail: "network lookup works" },
    { name: "failed_units", ok: true, detail: "1 unit(s) were already failed before the update", units: ["old.service"] },
  ],
  failed_units: ["old.service"],
  pacnew_files: ["/etc/pacman.conf.pacnew"],
};
out.healthPass = {
  hasReport: root.hasHealthReport(),
  passed: root.healthPassed(),
  failed: root.hasFailedHealth(),
  pacnewCount: root.pacnewFilesList().length,
};

root.statusData = {
  phase: "failed",
  checked: true,
  label: "Needs attention",
  health_results: [
    { name: "network", ok: true, detail: "network lookup works" },
    { name: "failed_units", ok: false, detail: "1 unit(s) failed: pipewire.service", units: ["pipewire.service"] },
    { name: "local-app", ok: false, detail: "http://127.0.0.1:8080 did not respond" },
    { name: "local-db", ok: false, detail: "port 5432 is closed" },
  ],
  failed_units: ["pipewire.service"],
};
out.healthFail = {
  passed: root.healthPassed(),
  failed: root.hasFailedHealth(),
  failedNames: root.failedHealthResults().map(function(i) { return i.name; }),
  units: root.failedUnitsList(),
  title: root.statusTitle(),
};

// 7. Interrupted-update recovery: stale lock vs live lock
root.statusData = {
  phase: "failed",
  checked: true,
  label: "Interrupted",
  recovery: {
    detected: true,
    stuck_phase: "installing",
    lock_present: true,
    pacman_running: false,
    stale_lock: true,
    summary: "The last update stopped while it was installing.",
    steps: ["Run omarchy update again.", "Reset with omarchy-safe-update recover."],
  },
};
out.recoveryStale = {
  hasRecovery: root.hasRecovery(),
  canApprove: root.canApprove(),
  icon: root.iconState(),
  title: root.statusTitle(),
  lockText: root.pacmanLockStatusText(),
  lockTone: root.pacmanLockStatusTone(),
  stepsCount: root.recoverySteps().length,
};

root.statusData.recovery.pacman_running = true;
root.statusData.recovery.stale_lock = false;
out.recoveryLive = {
  lockText: root.pacmanLockStatusText(),
  lockTone: root.pacmanLockStatusTone(),
};

// 8. Post-recovery Check needed + Check failed error state
root.statusData = { phase: "idle", checked: true, label: "Check needed" };
out.checkNeeded = {
  title: root.statusTitle(),
  checkNeeded: root.isCheckNeededEmpty(),
  upToDate: root.isUpToDateEmpty(),
};

root.statusData = { phase: "failed", checked: true, label: "Check failed", detail: "checkupdates failed" };
out.checkFailed = {
  errorState: root.hasErrorState(),
  errorTitle: root.errorStateTitle(),
  canApprove: root.canApprove(),
};

""")

        self.assertEqual(
            out["defaultLook"],
            {
                "color_palette": "theme",
                "high_contrast": False,
                "distinct_shapes": False,
                "large_text": False,
                "reduced_motion": False,
            },
        )
        self.assertTrue(out["initialLoading"]["loading"])
        self.assertTrue(out["initialLoading"]["activity"])
        self.assertEqual(out["initialLoading"]["title"], "Loading status…")
        self.assertFalse(out["initialLoading"]["upToDate"])
        self.assertEqual(out["initialLoading"]["themeOk"], "#7aa2f7")
        self.assertEqual(out["initialLoading"]["themeDanger"], "#f7768e")

        self.assertEqual(out["a11y"]["cbOk"], "#009E73")
        self.assertEqual(out["a11y"]["cbDanger"], "#D55E00")
        self.assertEqual(out["a11y"]["cbWarn"], "#E69F00")
        self.assertEqual(out["a11y"]["hcText"], "#ffffff")
        self.assertTrue(out["a11y"]["upToDate"])
        self.assertEqual(out["a11y"]["title"], "Up to date")

        rb = out["readyBlocked"]
        self.assertTrue(rb["blockingNews"])
        self.assertFalse(rb["ackNews"])
        self.assertFalse(rb["offlineNews"])
        self.assertFalse(rb["canApprove"])
        self.assertEqual(rb["safeHttps"], "https://archlinux.org/news/grub/")
        self.assertEqual(rb["safeJs"], "")
        self.assertEqual(rb["safeHttp"], "")
        self.assertEqual(rb["shortDate"], "Dec 28, 2026")
        self.assertFalse(rb["preflightAllOk"])
        self.assertEqual(rb["preflightFailing"], ["Power"])
        self.assertEqual(rb["preflightPassingCount"], 4)
        self.assertEqual(rb["snapshotBadge"]["label"], "Omarchy will snapshot first")
        self.assertTrue(rb["reboot"])
        self.assertEqual(rb["rowNames"], ["linux", "mesa", "ripgrep"])
        self.assertEqual(rb["firstRowVersion"], "6.12.1-1 → 6.12.2-1")
        self.assertEqual(rb["firstRowRisk"], "High · kernel")
        self.assertIn("1 dev tool", rb["extraSummary"])
        self.assertIn("1 firmware", rb["extraSummary"])

        self.assertFalse(out["acked"]["blockingNews"])
        self.assertTrue(out["acked"]["ackNews"])
        self.assertIn("grub requires manual intervention", out["acked"]["ackSummary"])
        self.assertTrue(out["acked"]["canApprove"])
        self.assertTrue(out["acked"]["preflightAllOk"])

        self.assertTrue(out["offline"]["offlineNews"])
        self.assertFalse(out["offline"]["blockingNews"])
        self.assertFalse(out["offline"]["ackNews"])
        self.assertTrue(out["offline"]["canApprove"])
        self.assertIn("no network", out["offline"]["warning"])

        self.assertTrue(out["healthPass"]["hasReport"])
        self.assertTrue(out["healthPass"]["passed"])
        self.assertFalse(out["healthPass"]["failed"])
        self.assertEqual(out["healthPass"]["pacnewCount"], 1)

        self.assertFalse(out["healthFail"]["passed"])
        self.assertTrue(out["healthFail"]["failed"])
        self.assertEqual(out["healthFail"]["failedNames"], ["failed_units", "local-app", "local-db"])
        self.assertEqual(out["healthFail"]["units"], ["pipewire.service"])
        self.assertEqual(out["healthFail"]["title"], "Post-update health failed")

        self.assertTrue(out["recoveryStale"]["hasRecovery"])
        self.assertFalse(out["recoveryStale"]["canApprove"])
        self.assertEqual(out["recoveryStale"]["icon"], "error")
        self.assertEqual(out["recoveryStale"]["title"], "Recovery needed")
        self.assertIn("stale", out["recoveryStale"]["lockText"])
        self.assertEqual(out["recoveryStale"]["lockTone"], "danger")
        self.assertEqual(out["recoveryStale"]["stepsCount"], 2)

        self.assertIn("live", out["recoveryLive"]["lockText"])
        self.assertEqual(out["recoveryLive"]["lockTone"], "warning")

        self.assertEqual(out["checkNeeded"]["title"], "Check needed")
        self.assertTrue(out["checkNeeded"]["checkNeeded"])
        self.assertFalse(out["checkNeeded"]["upToDate"])

        self.assertTrue(out["checkFailed"]["errorState"])
        self.assertEqual(out["checkFailed"]["errorTitle"], "Update check failed")
        self.assertFalse(out["checkFailed"]["canApprove"])


    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_ack_news_is_scoped_to_the_posts_shown(self) -> None:
        out = run_v11_scenario(r"""
root.confirmingAckNews = false;
root.ackNewsRunning = false;
root.lastBlockingNewsKey = "";
function post(id, extra) {
  return Object.assign({ id: id, title: "t " + id, link: "https://archlinux.org/news/" + id + "/", blocking: true, acknowledged: false }, extra || {});
}
root.statusData = { phase: "ready", arch_news_blocking: true, arch_news_items: [post("https://archlinux.org/news/a/"), post("b"), post("old", { blocking: false, acknowledged: true })] };
root.noteBlockingNewsChange();
out.ids = root.blockingNewsIds();
out.command = root.ackNewsCommand(root.blockingNewsIds());
out.canAck = root.canAckNews();

// The user starts confirming, then a reload brings a new blocking post.
root.confirmingAckNews = true;
root.noteBlockingNewsChange();
out.keptOnSameReload = root.confirmingAckNews;
root.statusData = Object.assign({}, root.statusData, { arch_news_items: root.statusData.arch_news_items.concat([post("c")]) });
root.noteBlockingNewsChange();
out.resetOnNewPost = root.confirmingAckNews;
out.idsAfter = root.blockingNewsIds();

// An id that could read as an option, or carries control characters, is
// never passed: the whole acknowledge is refused instead.
root.statusData = { phase: "ready", arch_news_blocking: true, arch_news_items: [post("ok"), post("--yes")] };
out.optionIds = root.blockingNewsIds();
out.optionCanAck = root.canAckNews();
out.optionReason = root.ackNewsBlockedReason();
root.statusData = { phase: "ready", arch_news_blocking: true, arch_news_items: [post("a\nb")] };
out.controlIds = root.blockingNewsIds();
root.statusData = { phase: "ready", arch_news_blocking: true, arch_news_items: [post(undefined)] };
out.missingIds = root.blockingNewsIds();

// Blocking flag with no post details: no fake count, no acknowledge.
root.statusData = { phase: "ready", arch_news_blocking: true, arch_news_items: [] };
out.emptyHasBlocking = root.hasBlockingNews();
out.emptyCanAck = root.canAckNews();
out.emptyReason = root.ackNewsBlockedReason();
out.emptyCanApprove = root.canApprove();
out.emptyTitle = root.statusTitle();
""")
        self.assertEqual(out["ids"], ["https://archlinux.org/news/a/", "b"])
        self.assertEqual(
            out["command"],
            ["omarchy-safe-update", "ack-news", "--yes", "--id", "https://archlinux.org/news/a/", "--id", "b"],
        )
        self.assertTrue(out["canAck"])
        self.assertTrue(out["keptOnSameReload"])
        self.assertFalse(out["resetOnNewPost"])
        self.assertEqual(out["idsAfter"], ["https://archlinux.org/news/a/", "b", "c"])
        self.assertEqual(out["optionIds"], [])
        self.assertFalse(out["optionCanAck"])
        self.assertIn("omarchy-safe-update ack-news", out["optionReason"])
        self.assertEqual(out["controlIds"], [])
        self.assertEqual(out["missingIds"], [])
        self.assertTrue(out["emptyHasBlocking"])
        self.assertFalse(out["emptyCanAck"])
        self.assertIn("did not load", out["emptyReason"])
        self.assertFalse(out["emptyCanApprove"])
        self.assertEqual(out["emptyTitle"], "Action needed")

        source = WIDGET.read_text(encoding="utf-8")
        # The process command is built from the shown ids at confirm time, and
        # the old unscoped command is gone.
        self.assertNotIn('command: ["omarchy-safe-update", "ack-news", "--yes"]', source)
        start_ack = qml_function(source, "startAckNews")
        self.assertIn("ackNewsProcess.command = root.ackNewsCommand(ids)", start_ack)
        self.assertIn("root.noteBlockingNewsChange()", source)
        self.assertIn("newsFallbackRow", source)
        self.assertNotIn("Math.max(1, root.blockingNewsItems().length)", source)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_external_links_only_open_archlinux_org(self) -> None:
        out = run_v11_scenario(r"""
const opened = [];
Qt.openUrlExternally = function(url) { opened.push(url); };
const cases = [
  "https://archlinux.org/news/grub/",
  "https://www.archlinux.org/news/",
  "https://archlinux.org/",
  "http://archlinux.org/news/",
  "https://archlinux.org.evil.example/news/",
  "https://evil.example/https://archlinux.org/",
  "https://archlinux.org@evil.example/",
  "https://archlinux.org",
  "https://archlinux.org/news/ grub",
  "https://archlinux.org/news/\u0007",
  " https://archlinux.org/news/",
  "javascript:alert(1)",
  "file:///etc/passwd",
  "https://archlinux.org/" + "a".repeat(300),
  "",
];
out.allowed = cases.filter(function(c) { return root.safeExternalLink(c) !== ""; });
cases.forEach(function(c) { root.openExternal(c); });
out.opened = opened;
""")
        expected = ["https://archlinux.org/news/grub/", "https://www.archlinux.org/news/", "https://archlinux.org/"]
        self.assertEqual(out["allowed"], expected)
        self.assertEqual(out["opened"], expected)
        source = WIDGET.read_text(encoding="utf-8")
        # Every external open in the status view goes through the allowlist.
        self.assertEqual(source.count("Qt.openUrlExternally("), 2)
        self.assertIn('Qt.openUrlExternally("https://github.com/il00k/omarchy-safe-update")', source)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_approve_is_off_with_a_reason_on_every_blocked_state(self) -> None:
        out = run_v11_scenario(r"""
const ready = function(extra) {
  return Object.assign({ phase: "ready", checked: true, label: "Updates ready", package_count: 1, packages: ["a 1 -> 2"] }, extra || {});
};
const cases = {
  ready: ready(),
  loading: null,
  recovery: ready({ recovery: { detected: true } }),
  news: ready({ arch_news_blocking: true, arch_news_items: [{ id: "n", blocking: true }] }),
  preflight: ready({ preflight_ok: false, preflight: [{ name: "power", ok: false, blocking: true, detail: "battery" }] }),
  preflightFlagOnly: ready({ preflight_ok: false, preflight: [{ name: "disk", ok: false, blocking: false, detail: "low" }] }),
  preflightWarning: ready({ preflight_ok: true, preflight: [{ name: "power", ok: false, blocking: false, detail: "unknown" }] }),
  health: ready({ phase: "failed", label: "Needs attention", health_results: [{ name: "audio", ok: false, detail: "no sink" }] }),
  healthStaleAfterCheck: ready({ last_update_at: "2026-12-01T10:00:00Z", last_check: "2026-12-02T10:00:00Z", health_results: [{ name: "audio", ok: false, detail: "no sink" }] }),
  checkFailed: ready({ phase: "failed", label: "Check failed" }),
  unavailable: ready({ phase: "failed", label: "Status unavailable" }),
  idle: { phase: "idle", checked: true, label: "No updates" },
};
out.cases = {};
Object.keys(cases).forEach(function(name) {
  root.statusData = cases[name];
  out.cases[name] = { can: root.canApprove(), reason: root.approveBlockedReason(), title: root.statusTitle() };
});
root.statusData = cases.ready;
root.checkRunning = true;
out.checking = { can: root.canApprove(), reason: root.approveBlockedReason(), stale: root.staleDuringCheck() };
root.checkRunning = false;
""")
        cases = out["cases"]
        self.assertTrue(cases["ready"]["can"])
        self.assertEqual(cases["ready"]["reason"], "")
        self.assertTrue(cases["preflightWarning"]["can"])
        self.assertTrue(cases["healthStaleAfterCheck"]["can"])
        for name in ("loading", "recovery", "news", "preflight", "preflightFlagOnly", "health", "checkFailed", "unavailable", "idle"):
            self.assertFalse(cases[name]["can"], name)
            self.assertNotEqual(cases[name]["reason"], "", name)
        self.assertIn("pre-flight", cases["preflight"]["reason"])
        self.assertIn("pre-flight", cases["preflightFlagOnly"]["reason"])
        self.assertIn("Health checks failed", cases["health"]["reason"])
        self.assertIn("Arch news", cases["news"]["reason"])
        self.assertFalse(out["checking"]["can"])
        self.assertTrue(out["checking"]["stale"])

        source = WIDGET.read_text(encoding="utf-8")
        self.assertIn("id: approveReasonText", source)
        self.assertIn("text: root.approveBlockedReason()", source)
        self.assertIn("actionEnabled: !root.staleDuringCheck()", source)
        self.assertIn("opacity: root.staleDuringCheck() ? 0.55 : 1", source)
        confirm = click_handler(source, 'label: "Confirm"')
        self.assertIn("if (!root.canApprove())", confirm)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_headline_puts_blockers_and_health_before_routine_states(self) -> None:
        out = run_v11_scenario(r"""
const plugins = { plugins: ["foo 1 -> 2"] };
const titles = {};
function title(name, data, running) {
  root.statusData = data;
  root.checkRunning = Boolean(running);
  titles[name] = { title: root.statusTitle(), glyph: root.heroGlyph(), state: root.heroState() };
  root.checkRunning = false;
}
title("recoveryOverNews", { phase: "failed", label: "Interrupted", recovery: { detected: true }, arch_news_blocking: true, categories: plugins });
title("newsOverPlugins", { phase: "idle", checked: true, label: "Notices", arch_news_blocking: true, categories: plugins });
title("preflightOverRetry", { phase: "waiting", retry_needed: true, label: "Waiting", preflight_ok: false, preflight: [{ name: "power", ok: false, blocking: true }] });
title("healthFailOverPlugins", { phase: "failed", label: "Needs attention", health_results: [{ name: "audio", ok: false }], categories: plugins });
title("healthPass", { phase: "idle", checked: true, label: "Notices", last_update_at: "2026-12-02T10:00:00Z", last_check: "2026-12-01T10:00:00Z", health_results: [{ name: "audio", ok: true }], categories: plugins });
title("healthPassOld", { phase: "idle", checked: true, label: "No updates", last_update_at: "2026-12-01T10:00:00Z", last_check: "2026-12-02T10:00:00Z", health_results: [{ name: "audio", ok: true }] });
title("checkFailedOverChecking", { phase: "failed", label: "Check failed" }, true);
title("checking", { phase: "idle", checked: true, label: "No updates" }, true);
title("updates", { phase: "ready", checked: true, label: "Updates ready", package_count: 2 });
title("pluginsOnly", { phase: "idle", checked: true, label: "Notices", categories: plugins });
title("upToDate", { phase: "idle", checked: true, label: "No updates" });
out.titles = titles;
""")
        t = out["titles"]
        self.assertEqual(t["recoveryOverNews"]["title"], "Recovery needed")
        self.assertEqual(t["newsOverPlugins"]["title"], "Action needed")
        self.assertEqual(t["newsOverPlugins"]["glyph"], "■")
        self.assertEqual(t["preflightOverRetry"]["title"], "Action needed")
        self.assertEqual(t["healthFailOverPlugins"]["title"], "Post-update health failed")
        self.assertEqual(t["healthPass"]["title"], "Health passed")
        self.assertEqual(t["healthPass"]["glyph"], "✓")
        self.assertEqual(t["healthPassOld"]["title"], "Up to date")
        self.assertEqual(t["checkFailedOverChecking"]["title"], "Check failed")
        self.assertEqual(t["checking"]["title"], "Checking…")
        self.assertEqual(t["updates"]["title"], "Updates available")
        self.assertEqual(t["pluginsOnly"]["title"], "Plugin updates available")
        self.assertEqual(t["upToDate"]["title"], "Up to date")

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_preflight_header_counts_match_the_rows(self) -> None:
        out = run_v11_scenario(r"""
function run(items, ok, snapshot) {
  root.statusData = { phase: "ready", preflight: items, preflight_ok: ok, snapshot_strategy: snapshot || "" };
  return {
    badges: root.preflightHeaderBadges(),
    rows: root.preflightFailingItems().map(function(i) { return root.preflightRowBlocking(i); }),
    blocking: root.preflightHasBlocking(),
    chips: root.preflightPassingChips().map(function(i) { return i.name; }),
  };
}
out.mixed = run([
  { name: "power", ok: false, blocking: true },
  { name: "disk", ok: false, blocking: false },
  { name: "pacman_lock", ok: false, blocking: false },
  { name: "omarchy_update_lock", ok: true, blocking: false },
], false);
out.warningsOnly = run([
  { name: "power", ok: false, blocking: false },
  { name: "disk", ok: false, blocking: false },
], true);
out.flagOnly = run([
  { name: "power", ok: false, blocking: false },
  { name: "disk", ok: true, blocking: false },
], false);
out.flagNoRows = run([{ name: "disk", ok: true, blocking: false }], false);
out.pass = run([
  { name: "power", ok: true, blocking: false },
  { name: "snapshot", ok: true, blocking: false },
], true, "omarchy");
""")
        self.assertEqual(
            out["mixed"]["badges"],
            [
                {"glyph": "■", "label": "1 blocked", "tone": "danger"},
                {"glyph": "◆", "label": "2 warnings", "tone": "warning"},
            ],
        )
        self.assertEqual(out["mixed"]["rows"], [True, False, False])
        self.assertEqual(out["warningsOnly"]["badges"], [{"glyph": "◆", "label": "2 warnings", "tone": "warning"}])
        self.assertEqual(out["warningsOnly"]["rows"], [False, False])
        self.assertFalse(out["warningsOnly"]["blocking"])
        # preflight_ok false with no flagged row: the failing row is blocking
        # in the header and in the row alike.
        self.assertEqual(out["flagOnly"]["badges"], [{"glyph": "■", "label": "1 blocked", "tone": "danger"}])
        self.assertEqual(out["flagOnly"]["rows"], [True])
        self.assertEqual(out["flagNoRows"]["badges"], [{"glyph": "■", "label": "Blocked", "tone": "danger"}])
        self.assertEqual(out["pass"]["badges"], [{"glyph": "✓", "label": "All passed", "tone": "ok"}])
        self.assertEqual(out["pass"]["chips"], ["power"])

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_health_and_pending_cards_polish(self) -> None:
        out = run_v11_scenario(r"""
root.statusData = {
  phase: "failed", label: "Needs attention",
  health_results: [
    { name: "failed_units", ok: false, detail: "1 unit(s) failed: bluetooth.service", units: ["bluetooth.service"] },
    { name: "audio", ok: false, detail: "no sink" },
  ],
  failed_units: ["bluetooth.service", "cups.service"],
  pacnew_files: ["/etc/a.pacnew", "/etc/b.pacnew", "/etc/c.pacsave", "/etc/d.pacnew"],
};
out.extraUnits = root.extraFailedUnits();
out.pacnewPreview = root.pacnewPreview();
out.pacnewSummary = root.pacnewSummary();
out.pacnewMore = root.pacnewMoreText();
root.statusData.pacnew_files = ["/etc/a.pacnew"];
out.pacnewOne = root.pacnewSummary();
out.pacnewOneMore = root.pacnewMoreText();

root.statusData = {
  phase: "ready", package_count: 3,
  pending_items: [
    { name: "ripgrep", old_version: "1", new_version: "2", risk_level: "low", risk_reason: "" },
    { name: "systemd", old_version: "1", new_version: "2", risk_level: "high", risk_reason: "init system", reboot_needed: true },
    { name: "mesa", old_version: "1", new_version: "2", risk_level: "medium", risk_reason: "graphics driver" },
  ],
};
out.chips = root.pendingPackageRows().map(function(r) {
  return [root.riskBadgeGlyph(r), root.riskBadgeLabel(r), root.riskBadgeTone(r)];
});

root.statusData = { phase: "failed", label: "Check failed", detail: "checkupdates failed with a very long message" };
out.errorHero = root.heroDetailText();
out.errorCard = root.showErrorCard();
root.statusData = { phase: "ready", label: "Updates ready", detail: "2 updates are ready." };
out.readyHero = root.heroDetailText();
""")
        self.assertEqual(out["extraUnits"], ["cups.service"])
        self.assertEqual(out["pacnewPreview"], ["/etc/a.pacnew", "/etc/b.pacnew", "/etc/c.pacsave"])
        self.assertEqual(out["pacnewSummary"], "4 .pacnew or .pacsave files in /etc to review")
        self.assertEqual(out["pacnewMore"], "… and 1 more")
        self.assertEqual(out["pacnewOne"], "1 .pacnew or .pacsave file in /etc to review")
        self.assertEqual(out["pacnewOneMore"], "")
        self.assertEqual(
            out["chips"],
            [
                ["▲", "High · init system", "danger"],
                ["◆", "Medium · graphics driver", "warning"],
                ["●", "Low", "neutral"],
            ],
        )
        self.assertTrue(out["errorCard"])
        self.assertNotIn("checkupdates failed", out["errorHero"])
        self.assertEqual(out["readyHero"], "2 updates are ready.")

        source = WIDGET.read_text(encoding="utf-8")
        # Rollback guidance is numbered steps covering Limine and systemd-boot,
        # each command on its own non-wrapping monospace line.
        box_start = source.index("id: healthRollbackBox")
        box = source[box_start : source.index("Rectangle {", box_start + 1)]
        for command in (
            'command: "omarchy snapshot restore"',
            'command: "omarchy snapshot list"',
            'command: "omarchy snapshot boot " + root.snapshotTarget()',
            'command: "omarchy snapshot restore " + root.snapshotTarget()',
            'command: "omarchy-safe-update rollback"',
            'command: "omarchy-safe-update recover"',
            'command: "omarchy-safe-update restore-config"',
        ):
            self.assertIn(command, box)
        self.assertIn("Limine:", box)
        self.assertIn("systemd-boot:", box)
        self.assertIn("knownSnapshot", box)
        self.assertIn("bootEntryMissing", box)
        self.assertIn("showBootCommands", box)
        self.assertIn("root.rollbackSnapshotInfo()", box)
        self.assertIn("boot entry could not be built", box)
        step = source[source.index("component CommandStep") : source.index("component UpdateCard")]
        self.assertIn('font.family: "monospace"', step)
        self.assertIn("wrapMode: Text.NoWrap", step)
        self.assertIn("pacdiff", source)
        self.assertIn("elide: Text.ElideMiddle", source)

    def test_every_glyph_is_one_the_font_has(self) -> None:
        source = WIDGET.read_text(encoding="utf-8")
        for broken in ("↻", "↺", "↗", "⟳", "⟲"):
            self.assertNotIn(broken, source)
        # Every non-ASCII character in the widget is a shape, mark or
        # punctuation known to render in the Omarchy fonts.
        allowed = set("●▲◆■✓→…·—")
        unknown = sorted({ch for ch in source if ord(ch) > 127 and ch not in allowed})
        self.assertEqual(unknown, [])

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_accessibility_on_keeps_shapes_labels_and_okabe_ito_colors(self) -> None:
        out = run_v11_scenario(r"""
const cb = { color_palette: "colorblind-safe", high_contrast: true, distinct_shapes: true, large_text: true, reduced_motion: true };
root.statusData = { phase: "idle", checked: true, label: "No updates", accessibility: cb, preflight: [{ name: "power", ok: true, blocking: false }], preflight_ok: true };
out.on = {
  ok: root.toneColor("ok"), pass: root.toneColor("pass"),
  badges: root.preflightHeaderBadges(),
  heroGlyph: root.heroGlyph(),
};
root.statusData = { phase: "idle", checked: true, label: "No updates", preflight: [{ name: "power", ok: true, blocking: false }], preflight_ok: true };
out.off = { look: root.look(), badges: root.preflightHeaderBadges(), heroGlyph: root.heroGlyph() };
""")
        self.assertEqual(out["on"]["ok"], "#009E73")
        self.assertEqual(out["on"]["pass"], "#009E73")
        # The same shape and words show with accessibility on and off.
        self.assertEqual(out["on"]["badges"], out["off"]["badges"])
        self.assertEqual(out["on"]["heroGlyph"], out["off"]["heroGlyph"])
        self.assertEqual(
            out["off"]["look"],
            {"color_palette": "theme", "high_contrast": False, "distinct_shapes": False, "large_text": False, "reduced_motion": False},
        )
        source = WIDGET.read_text(encoding="utf-8")
        self.assertIn("id: logoTile", source)
        self.assertNotIn("border.color: root.look().high_contrast ? root.surfaceBorder() : Qt.rgba(root.statusColor()", source)
        self.assertIn("Math.max(196, Math.ceil(approveLabelMeasure.advanceWidth) + 44)", source)
        self.assertIn("function cardPadY()", source)
        self.assertGreaterEqual(source.count("flushLeft: true"), 3)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_v11_omarchy_pipeline_states_badges_and_warnings(self) -> None:
        out = run_v11_scenario(r"""
// 1. Snapshot badge strategies (omarchy, unavailable, skipped, dead strategies)
function badgeFor(data) {
  root.statusData = data;
  return root.snapshotBadgeInfo();
}
out.snapOmarchyOk = badgeFor({ snapshot_strategy: "omarchy", snapshot_configured: true });
out.snapUnavailable = badgeFor({ snapshot_strategy: "unavailable", snapshot_configured: false });
out.snapSkipped = badgeFor({ snapshot_strategy: "skipped", snapshot_configured: false });
out.snapDeadHook = badgeFor({ snapshot_strategy: "pacman-hook" });
out.snapDeadOsu = badgeFor({ snapshot_strategy: "osu-managed" });
out.snapEmpty = badgeFor({ snapshot_strategy: "" });

// 2. Snapshot target & rollbackSnapshotInfo (matches _print_rollback() + boot entry missing)
root.statusData = { snapshot_number: 42 };
out.targetNum = root.snapshotTarget();
root.statusData = { snapshot_number: null };
out.targetNone = root.snapshotTarget();
root.statusData = { snapshot_number: 0 };
out.targetZero = root.snapshotTarget();
root.statusData = { snapshot_number: "bad;rm" };
out.targetBad = root.snapshotTarget();

function rbInfo(data) {
  root.statusData = data;
  return root.rollbackSnapshotInfo();
}
out.rbTaken = rbInfo({ snapshot_taken: true, snapshot_status: "taken", snapshot_boot_entry_missing: false });
out.rbBootMissing = rbInfo({ snapshot_taken: true, snapshot_status: "taken", snapshot_boot_entry_missing: true });
out.rbUnknown = rbInfo({ snapshot_taken: false, snapshot_status: "unknown", snapshot_boot_entry_missing: false });
out.rbNotTaken = rbInfo({ snapshot_taken: false, snapshot_status: "not_taken" });
out.rbEmptyStatus = rbInfo({ snapshot_taken: false, snapshot_status: "" });
out.rbMissingFields = rbInfo({});
out.rbEmptyWithStaleBootFlag = rbInfo({ snapshot_taken: false, snapshot_status: "", snapshot_boot_entry_missing: true });

// 3. New preflight labels & removed keyring label
out.pfLabels = {
  lock: root.preflightLabel("omarchy_update_lock"),
  snapshot: root.preflightLabel("snapshot"),
  power: root.preflightLabel("power"),
  disk: root.preflightLabel("disk"),
  pacmanLock: root.preflightLabel("pacman_lock"),
  fallbackKeyring: root.preflightLabel("keyring"),
};

// 4. Package conflict (error icon, clear detail, approval blocked, error card shown)
root.statusData = {
  phase: "failed",
  checked: true,
  label: "Package conflict",
  detail: "Package conflict — pacman could not resolve it non-interactively. Run omarchy update in a terminal so pacman can ask which package to keep. Nothing was installed.",
  packages_changed: false,
};
out.conflict = {
  iconState: root.iconState(),
  iconGlyph: root.iconGlyph(),
  heroState: root.heroState(),
  heroGlyph: root.heroGlyph(),
  title: root.statusTitle(),
  errorState: root.hasErrorState(),
  errorCard: root.showErrorCard(),
  errorTitle: root.errorStateTitle(),
  heroDetail: root.heroDetailText(),
  canApprove: root.canApprove(),
  approveReason: root.approveBlockedReason(),
};

// 5. Interrupted without explicit recovery object still maps to error + recovery
root.statusData = {
  phase: "failed",
  checked: true,
  label: "Interrupted",
  detail: "The last update stopped while it was installing.",
};
out.interrupted = {
  iconState: root.iconState(),
  iconGlyph: root.iconGlyph(),
  heroState: root.heroState(),
  heroGlyph: root.heroGlyph(),
  hasRecovery: root.hasRecovery(),
  title: root.statusTitle(),
  canApprove: root.canApprove(),
  steps: root.recoverySteps(),
};

// 6. Finished with warnings (warning ◆ icon, distinct from clean Health passed ●)
root.statusData = {
  phase: "idle",
  checked: true,
  label: "Finished with warnings",
  detail: "The last update finished with warnings. Health checks passed.",
  last_update_at: "2026-12-31T01:05:00Z",
  last_check: "2026-12-31T01:00:00Z",
  health_results: [{ name: "network", ok: true, detail: "network lookup works" }],
  update_warnings: [
    "mise failed to update node.",
    "This app could not confirm whether Omarchy took a snapshot. Check the boot menu's snapshot list.",
  ],
};
out.warnWithHealth = {
  iconState: root.iconState(),
  iconGlyph: root.iconGlyph(),
  heroState: root.heroState(),
  heroGlyph: root.heroGlyph(),
  title: root.statusTitle(),
  hasWarnings: root.hasUpdateWarnings(),
  warnings: root.updateWarningsList(),
  isFinishedWarn: root.isFinishedWithWarnings(),
  upToDateEmpty: root.isUpToDateEmpty(),
  showRollback: root.showRollbackBox(),
};

// Finished with warnings even when no health_results exist and plugin notices remain
root.statusData = {
  phase: "idle",
  checked: true,
  label: "Finished with warnings",
  categories: { plugins: ["demo 1 -> 2"] },
  update_warnings: ["AUR update reported an error."],
};
out.warnNoHealth = {
  iconState: root.iconState(),
  iconGlyph: root.iconGlyph(),
  heroState: root.heroState(),
  heroGlyph: root.heroGlyph(),
  title: root.statusTitle(),
  hasWarnings: root.hasUpdateWarnings(),
  upToDateEmpty: root.isUpToDateEmpty(),
};

// Clean Health passed comparison (● bar icon, ✓ hero glyph, no warnings)
root.statusData = {
  phase: "idle",
  checked: true,
  label: "No updates",
  last_update_at: "2026-12-31T01:05:00Z",
  last_check: "2026-12-31T01:00:00Z",
  health_results: [{ name: "network", ok: true, detail: "network lookup works" }],
  update_warnings: [],
};
out.cleanHealth = {
  iconState: root.iconState(),
  iconGlyph: root.iconGlyph(),
  heroState: root.heroState(),
  heroGlyph: root.heroGlyph(),
  title: root.statusTitle(),
  hasWarnings: root.hasUpdateWarnings(),
  showRollback: root.showRollbackBox(),
};

// Stale health & snapshot on unrelated failures must NOT show rollback box or health card
root.statusData = {
  phase: "failed",
  checked: true,
  label: "Check failed",
  detail: "network down",
  snapshot_number: 42,
  last_update_at: "2026-12-30T10:00:00Z",
  last_check: "2026-12-30T09:00:00Z",
  health_results: [{ name: "network", ok: true, detail: "ok" }],
};
out.staleCheckFailed = {
  rollback: root.showRollbackBox(),
  healthCard: root.showHealthCard(),
  title: root.statusTitle(),
};

root.statusData = {
  phase: "failed",
  checked: true,
  label: "Package conflict",
  packages_changed: false,
  snapshot_number: 42,
  last_update_at: "2026-12-30T10:00:00Z",
  last_check: "2026-12-30T09:00:00Z",
  health_results: [{ name: "audio", ok: false, detail: "old failure" }],
};
out.earlyStopConflictWithOldHealth = {
  rollback: root.showRollbackBox(),
  healthCard: root.showHealthCard(),
  healthCurrent: root.healthFailureIsCurrent(),
  errorCard: root.showErrorCard(),
  title: root.statusTitle(),
};

root.statusData = {
  phase: "failed",
  checked: true,
  label: "Stopped",
  packages_changed: false,
  snapshot_number: 42,
  health_results: [{ name: "network", ok: true, detail: "ok" }],
};
out.stoppedWithOldHealth = {
  rollback: root.showRollbackBox(),
  healthCard: root.showHealthCard(),
};

// Interrupted update after an older failed health report must not show stale health/rollback
root.statusData = {
  phase: "failed",
  checked: true,
  label: "Interrupted",
  snapshot_number: 41,
  last_update_at: "2026-12-29T10:00:00Z",
  last_check: "2026-12-30T10:00:00Z",
  recovery: { detected: true, stuck_phase: "installing", lock_present: true, pacman_running: false, stale_lock: true },
  health_results: [{ name: "audio", ok: false, detail: "old failure from previous update" }],
  failed_units: ["pipewire.service"],
};
out.interruptedWithOldHealth = {
  rollback: root.showRollbackBox(),
  healthCard: root.showHealthCard(),
  healthCurrent: root.healthFailureIsCurrent(),
  hasRecovery: root.hasRecovery(),
  title: root.statusTitle(),
};

// Failed installs where packages changed (or unknown) show rollback box regardless of label,
// while category-only failures (exit code 0, passing health) keep rollback box hidden.
root.statusData = {
  phase: "failed",
  checked: true,
  label: "Package conflict",
  update_exit_code: 1,
  packages_changed: true,
  snapshot_number: 43,
  last_update_at: "2026-12-31T01:05:00Z",
  last_check: "2026-12-31T01:00:00Z",
  health_results: [{ name: "network", ok: true, detail: "ok" }],
};
out.changedConflictRollback = {
  rollback: root.showRollbackBox(),
  healthCard: root.showHealthCard(),
};

root.statusData = {
  phase: "failed",
  checked: true,
  label: "Needs attention",
  update_exit_code: 1,
  packages_changed: true,
  snapshot_taken: true,
  snapshot_status: "taken",
  snapshot_number: 44,
  last_update_at: "2026-12-31T01:05:00Z",
  last_check: "2026-12-31T01:00:00Z",
  health_results: [{ name: "network", ok: true, detail: "ok" }],
};
out.halfUpdatedNeedsAttention = {
  rollback: root.showRollbackBox(),
  healthCard: root.showHealthCard(),
};

root.statusData = {
  phase: "failed",
  checked: true,
  label: "Needs attention",
  update_exit_code: 1,
  packages_changed: null,
  snapshot_taken: true,
  snapshot_status: "taken",
  last_update_at: "2026-12-31T01:05:00Z",
  last_check: "2026-12-31T01:00:00Z",
  health_results: [{ name: "network", ok: true, detail: "ok" }],
};
out.unknownChangedNeedsAttention = {
  rollback: root.showRollbackBox(),
  healthCard: root.showHealthCard(),
};

root.statusData = {
  phase: "failed",
  checked: true,
  label: "Needs attention",
  update_exit_code: 1,
  packages_changed: true,
  snapshot_taken: true,
  snapshot_status: "taken",
  last_update_at: "2026-12-31T01:05:00Z",
  last_check: "2026-12-31T01:00:00Z",
  health_results: [],
};
out.halfUpdatedNoHealthChecks = {
  rollback: root.showRollbackBox(),
  healthCard: root.showHealthCard(),
};

root.statusData = {
  phase: "failed",
  checked: true,
  label: "Needs attention",
  update_exit_code: 0,
  packages_changed: true,
  snapshot_taken: true,
  snapshot_status: "taken",
  last_update_at: "2026-12-31T01:05:00Z",
  last_check: "2026-12-31T01:00:00Z",
  health_results: [{ name: "network", ok: true, detail: "ok" }],
};
out.categoryOnlyFailure = {
  rollback: root.showRollbackBox(),
  healthCard: root.showHealthCard(),
};

root.statusData = {
  phase: "failed",
  checked: true,
  label: "Needs attention",
  update_exit_code: 0,
  packages_changed: true,
  snapshot_taken: true,
  snapshot_status: "taken",
  last_update_at: "2026-12-31T01:05:00Z",
  last_check: "2026-12-31T01:00:00Z",
  health_results: [{ name: "audio", ok: false, detail: "no sink" }],
};
out.failedHealthExitZero = {
  rollback: root.showRollbackBox(),
  healthCard: root.showHealthCard(),
};
""")

        self.assertEqual(
            out["snapOmarchyOk"],
            {"visible": True, "glyph": "✓", "label": "Omarchy will snapshot first", "tone": "ok"},
        )
        self.assertEqual(
            out["snapUnavailable"],
            {"visible": True, "glyph": "■", "label": "Snapper not configured", "tone": "danger"},
        )
        self.assertEqual(
            out["snapSkipped"],
            {"visible": True, "glyph": "◆", "label": "Snapshot off · not set up", "tone": "warning"},
        )
        self.assertFalse(out["snapDeadHook"]["visible"])
        self.assertFalse(out["snapDeadOsu"]["visible"])
        self.assertFalse(out["snapEmpty"]["visible"])
        snap_fn = qml_function(WIDGET.read_text(encoding="utf-8"), "snapshotBadgeInfo")
        self.assertNotIn('if (strategy === "omarchy") {', snap_fn)

        self.assertEqual(out["targetNum"], "42")
        self.assertEqual(out["targetNone"], "<N>")
        self.assertEqual(out["targetZero"], "<N>")
        self.assertEqual(out["targetBad"], "<N>")

        self.assertEqual(out["rbTaken"], {"status": "taken", "boot_entry_missing": False})
        self.assertEqual(out["rbBootMissing"], {"status": "taken", "boot_entry_missing": True})
        self.assertEqual(out["rbUnknown"], {"status": "unknown", "boot_entry_missing": False})
        self.assertEqual(out["rbNotTaken"], {"status": "not_taken", "boot_entry_missing": False})
        self.assertEqual(out["rbEmptyStatus"], {"status": "not_taken", "boot_entry_missing": False})
        self.assertEqual(out["rbMissingFields"], {"status": "not_taken", "boot_entry_missing": False})
        self.assertEqual(out["rbEmptyWithStaleBootFlag"], {"status": "not_taken", "boot_entry_missing": False})

        self.assertEqual(out["pfLabels"]["lock"], "Omarchy update lock")
        self.assertEqual(out["pfLabels"]["snapshot"], "System snapshot (Snapper)")
        self.assertEqual(out["pfLabels"]["power"], "Power")
        self.assertEqual(out["pfLabels"]["disk"], "Disk space")
        self.assertEqual(out["pfLabels"]["pacmanLock"], "Pacman lock")
        self.assertEqual(out["pfLabels"]["fallbackKeyring"], "keyring")

        self.assertEqual(out["conflict"]["iconState"], "error")
        self.assertEqual(out["conflict"]["iconGlyph"], "■")
        self.assertEqual(out["conflict"]["heroState"], "error")
        self.assertEqual(out["conflict"]["heroGlyph"], "■")
        self.assertEqual(out["conflict"]["title"], "Package conflict")
        self.assertTrue(out["conflict"]["errorState"])
        self.assertTrue(out["conflict"]["errorCard"])
        self.assertEqual(out["conflict"]["errorTitle"], "Package conflict")
        self.assertIn("omarchy update", out["conflict"]["heroDetail"])
        self.assertFalse(out["conflict"]["canApprove"])
        self.assertIn("omarchy update", out["conflict"]["approveReason"])
        self.assertIn("Check again", out["conflict"]["approveReason"])

        self.assertEqual(out["interrupted"]["iconState"], "error")
        self.assertEqual(out["interrupted"]["iconGlyph"], "■")
        self.assertEqual(out["interrupted"]["heroState"], "error")
        self.assertEqual(out["interrupted"]["heroGlyph"], "■")
        self.assertTrue(out["interrupted"]["hasRecovery"])
        self.assertEqual(out["interrupted"]["title"], "Recovery needed")
        self.assertFalse(out["interrupted"]["canApprove"])
        self.assertTrue(
            any(
                "systemd-boot" in step
                and "Limine" in step
                and "omarchy snapshot restore" in step
                and "omarchy snapshot boot <N>" in step
                and "omarchy snapshot restore <N>" in step
                for step in out["interrupted"]["steps"]
            )
        )

        self.assertEqual(out["warnWithHealth"]["iconState"], "retry")
        self.assertEqual(out["warnWithHealth"]["iconGlyph"], "◆")
        self.assertEqual(out["warnWithHealth"]["heroState"], "retry")
        self.assertEqual(out["warnWithHealth"]["heroGlyph"], "◆")
        self.assertEqual(out["warnWithHealth"]["title"], "Finished with warnings")
        self.assertTrue(out["warnWithHealth"]["hasWarnings"])
        self.assertEqual(len(out["warnWithHealth"]["warnings"]), 2)
        self.assertTrue(out["warnWithHealth"]["isFinishedWarn"])
        self.assertFalse(out["warnWithHealth"]["upToDateEmpty"])
        self.assertFalse(out["warnWithHealth"]["showRollback"])

        self.assertEqual(out["warnNoHealth"]["iconState"], "retry")
        self.assertEqual(out["warnNoHealth"]["iconGlyph"], "◆")
        self.assertEqual(out["warnNoHealth"]["heroGlyph"], "◆")
        self.assertEqual(out["warnNoHealth"]["title"], "Finished with warnings")
        self.assertTrue(out["warnNoHealth"]["hasWarnings"])
        self.assertFalse(out["warnNoHealth"]["upToDateEmpty"])

        self.assertEqual(out["cleanHealth"]["iconState"], "current")
        self.assertEqual(out["cleanHealth"]["iconGlyph"], "●")
        self.assertEqual(out["cleanHealth"]["heroState"], "pass")
        self.assertEqual(out["cleanHealth"]["heroGlyph"], "✓")
        self.assertEqual(out["cleanHealth"]["title"], "Health passed")
        self.assertFalse(out["cleanHealth"]["hasWarnings"])
        self.assertFalse(out["cleanHealth"]["showRollback"])

        self.assertFalse(out["staleCheckFailed"]["rollback"])
        self.assertFalse(out["staleCheckFailed"]["healthCard"])
        self.assertEqual(out["staleCheckFailed"]["title"], "Check failed")

        self.assertFalse(out["earlyStopConflictWithOldHealth"]["rollback"])
        self.assertFalse(out["earlyStopConflictWithOldHealth"]["healthCard"])
        self.assertFalse(out["earlyStopConflictWithOldHealth"]["healthCurrent"])
        self.assertTrue(out["earlyStopConflictWithOldHealth"]["errorCard"])
        self.assertEqual(out["earlyStopConflictWithOldHealth"]["title"], "Package conflict")

        self.assertFalse(out["stoppedWithOldHealth"]["rollback"])
        self.assertFalse(out["stoppedWithOldHealth"]["healthCard"])

        self.assertFalse(out["interruptedWithOldHealth"]["rollback"])
        self.assertFalse(out["interruptedWithOldHealth"]["healthCard"])
        self.assertFalse(out["interruptedWithOldHealth"]["healthCurrent"])
        self.assertTrue(out["interruptedWithOldHealth"]["hasRecovery"])
        self.assertEqual(out["interruptedWithOldHealth"]["title"], "Recovery needed")

        self.assertTrue(out["changedConflictRollback"]["rollback"])
        self.assertTrue(out["changedConflictRollback"]["healthCard"])

        self.assertTrue(out["halfUpdatedNeedsAttention"]["rollback"])
        self.assertTrue(out["halfUpdatedNeedsAttention"]["healthCard"])
        self.assertTrue(out["unknownChangedNeedsAttention"]["rollback"])
        self.assertTrue(out["unknownChangedNeedsAttention"]["healthCard"])
        self.assertTrue(out["halfUpdatedNoHealthChecks"]["rollback"])
        self.assertTrue(out["halfUpdatedNoHealthChecks"]["healthCard"])
        self.assertFalse(out["categoryOnlyFailure"]["rollback"])
        self.assertTrue(out["categoryOnlyFailure"]["healthCard"])
        self.assertTrue(out["failedHealthExitZero"]["rollback"])
        self.assertTrue(out["failedHealthExitZero"]["healthCard"])

        # Backend public_status exposes snapshot_boot_entry_missing so QML can read it.
        import sys

        sys.path.insert(0, str(ROOT / "lib"))
        from osu.state import default_state, public_status

        pub = public_status({**default_state(), "snapshot_boot_entry_missing": True})
        self.assertTrue(pub["snapshot_boot_entry_missing"])

    def test_help_and_bar_icon_docs_match_omarchy_v11_pipeline(self) -> None:
        qml = WIDGET.read_text(encoding="utf-8")
        doc = (ROOT / "docs" / "bar-icon.md").read_text(encoding="utf-8")

        for required in (
            "omarchy update -y",
            "omarchy-update-firmware",
            "Omarchy will snapshot first",
            "Omarchy update lock",
            "System snapshot (Snapper)",
            "Finished with warnings",
            "Package conflict",
            "updateWarningsBlock",
            "Limine",
            "systemd-boot",
            "omarchy snapshot boot",
            "omarchy snapshot restore",
        ):
            self.assertIn(required, qml, required)

        for removed in (
            "pacman-hook",
            "snap-pac",
            "osu-managed",
            "omarchy update firmware",
            'if (key === "keyring") return "Keyring"',
            "keyring readiness",
            "Distinct shapes switches Waybar text",
        ):
            self.assertNotIn(removed, qml, removed)

        for required in (
            "omarchy update -y",
            "omarchy-update-firmware",
            "Omarchy will snapshot first",
            "Omarchy update lock",
            "Finished with warnings",
            "Package conflict",
            "Limine",
            "systemd-boot",
            "omarchy snapshot boot <N>",
            "omarchy snapshot restore <N>",
        ):
            self.assertIn(required, doc, required)

        for removed in (
            "snap-pac",
            "pacman-hook",
            "omarchy update firmware",
            "## Waybar",
            "waybar/module.jsonc",
            "omarchy-safe-update status --waybar",
            "keyring readiness",
        ):
            self.assertNotIn(removed, doc, removed)

        # No v1.2 packaging changes introduced.
        self.assertFalse((ROOT / "manifest.json").exists())


if __name__ == "__main__":
    unittest.main()
