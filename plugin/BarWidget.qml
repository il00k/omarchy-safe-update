import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui

BarWidget {
  id: root
  moduleName: "io.github.il00k.safe-update"

  readonly property string statePath: (Quickshell.env("XDG_STATE_HOME") || (Quickshell.env("HOME") + "/.local/state")) + "/omarchy-safe-update/status.json"
  readonly property string progressPath: (Quickshell.env("XDG_STATE_HOME") || (Quickshell.env("HOME") + "/.local/state")) + "/omarchy-safe-update/progress.json"
  readonly property string configPath: (Quickshell.env("XDG_CONFIG_HOME") || (Quickshell.env("HOME") + "/.config")) + "/omarchy-safe-update/config.toml"
  readonly property color colorblindBlue: "#2F80ED"
  readonly property color colorblindOrange: "#E8833A"
  readonly property color colorblindGray: "#8A8F98"

  property var statusData: null
  property bool popupOpen: false
  property bool confirming: false
  property bool settingsOpen: false
  property bool helpOpen: false
  property string actionNote: ""

  function close() {
    root.popupOpen = false
    root.confirming = false
    root.settingsOpen = false
    root.helpOpen = false
    root.restoreHelpAnchor = false
    root.helpAnchorSaved = false
    root.fittedHeight = 0
    root.fitPending = false
    root.fitAttempts = 0
    root.bumpFitSession()
  }

  function bumpFitSession() {
    root.fitSession += 1
    root.sessionAttempts = 0
    root.sessionWriteToken += 1
    root.sessionPending = true
    if (sessionProcess.running) {
      root.sessionQueued = true
      return
    }
    root.writeFitSession()
  }

  function writeFitSession() {
    if (!root.sessionPending)
      return
    if (sessionProcess.running) {
      root.sessionQueued = true
      return
    }
    root.sessionInFlight = true
    sessionProcess.command = ["python3", root.fitHelperPath(), "session", String(root.fitSession)]
    sessionProcess.running = true
  }

  function retryFitSession(token) {
    if (token !== root.sessionWriteToken)
      return
    if (!root.sessionPending)
      return
    root.writeFitSession()
  }

  function finishSessionWrite(exitCode) {
    if (!root.sessionInFlight)
      return
    root.sessionInFlight = false
    if (root.sessionQueued) {
      root.sessionQueued = false
      root.writeFitSession()
      return
    }
    if (exitCode !== 0) {
      if (root.sessionAttempts < 4) {
        root.sessionAttempts += 1
        var token = root.sessionWriteToken
        Qt.callLater(function() {
          root.retryFitSession(token)
        })
        return
      }
      root.sessionPending = false
      if (root.actionNote === "")
        root.actionNote = "Could not resize the Safe Update window."
      return
    }
    root.sessionAttempts = 0
    root.sessionPending = false
    if (root.popupOpen)
      Qt.callLater(root.fitWindow)
  }

  function takePopupFocus() {
    Qt.callLater(function() {
      if (!root.popupOpen)
        return
      statusKeys.forceActiveFocus()
    })
  }

  function statusTitle() {
    if (root.checkRunning || (root.statusData && root.statusData.phase === "checking"))
      return "Checking…"
    var state = root.iconState()
    if (state === "error")
      return "Error"
    if (state === "retry")
      return "Retry pending"
    if (state === "updates") {
      var data = root.statusData || {}
      var plugins = (data.categories && data.categories.plugins) ? data.categories.plugins : []
      var themes = (data.categories && data.categories.themes) ? data.categories.themes : []
      var installable = (data.package_count || 0) > 0 || data.phase === "ready" || data.phase === "installing" || data.phase === "health"
      if (!installable && plugins.length > 0 && themes.length === 0)
        return "Plugin updates available"
      if (!installable && themes.length > 0 && plugins.length === 0)
        return "Theme updates available"
      return "Updates available"
    }
    if (root.statusData && root.statusData.label === "Not checked yet")
      return "Not checked yet"
    return "Up to date"
  }

  function lastCheckedText() {
    var raw = root.statusData && root.statusData.last_check ? String(root.statusData.last_check) : ""
    if (!raw)
      return "Last checked: not yet"
    var when = new Date(raw)
    if (isNaN(when.getTime()))
      return "Last checked: " + raw
    var now = new Date()
    var clock = Qt.formatTime(when, "h:mm AP")
    var sameDay = when.getFullYear() === now.getFullYear() && when.getMonth() === now.getMonth() && when.getDate() === now.getDate()
    if (sameDay)
      return "Last checked: Today " + clock
    var yesterday = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1)
    if (when.getFullYear() === yesterday.getFullYear() && when.getMonth() === yesterday.getMonth() && when.getDate() === yesterday.getDate())
      return "Last checked: Yesterday " + clock
    return "Last checked: " + Qt.formatDate(when, "MMM d") + " " + clock
  }

  function bodySize() {
    var base = Math.max(Style.font.body, 15)
    return root.look().large_text ? Math.round(base * 1.15) : base
  }

  function statusColor() {
    if (root.look().color_palette === "colorblind-safe")
      return root.iconColor()
    var state = root.iconState()
    if (state === "error")
      return Commons.Color.urgent
    if (state === "retry")
      return Commons.Color.warning
    return Commons.Color.accent
  }

  function headlineColor() {
    if (root.look().high_contrast)
      return Commons.Color.popups.text
    return root.statusColor()
  }

  function maxWindowHeight() {
    if (statusWindow.screen && statusWindow.screen.height > 0)
      return Math.round(statusWindow.screen.height * 0.85)
    return 760
  }

  property int fittedHeight: 0
  property int pendingHeight: 0
  property int fittingHeight: 0
  property int fitAttempts: 0
  property bool fitPending: false
  property bool restoreHelpAnchor: false
  property string fittingMode: "grow"
  property bool helpAnchorSaved: false
  property bool checkRunning: false
  property bool checkAwaitingStatus: false
  property int fitSession: 0
  property int fittingSession: 0
  property bool sessionPending: false
  property bool sessionQueued: false
  property bool sessionInFlight: false
  property int sessionAttempts: 0
  property int sessionWriteToken: 0

  function fitWindow() {
    if (!root.popupOpen)
      return
    if (root.sessionPending || sessionProcess.running) {
      root.fitPending = true
      return
    }
    var wanted = Math.round(statusWindow.implicitHeight)
    if (fitProcess.running) {
      root.fitPending = true
      root.pendingHeight = wanted
      return
    }
    if (wanted === root.fittedHeight && !root.fitPending && !root.restoreHelpAnchor)
      return
    if (wanted !== root.fittingHeight)
      root.fitAttempts = 0
    root.pendingHeight = wanted
    root.fittingHeight = wanted
    var width = Math.round(statusWindow.width > 0 ? statusWindow.width : statusWindow.implicitWidth)
    var mode = "grow"
    if (root.helpOpen)
      mode = (root.helpAnchorSaved || root.restoreHelpAnchor) ? "help" : "help-start"
    else if (root.restoreHelpAnchor)
      mode = "restore"
    root.fittingMode = mode
    root.fittingSession = root.fitSession
    if (mode === "help-start")
      root.helpAnchorSaved = true
    fitProcess.command = ["python3", root.fitHelperPath(), String(width), String(wanted), mode, String(root.fitSession)]
    fitProcess.running = true
  }

  function fitHelperPath() {
    var url = Qt.resolvedUrl("fit-window.py").toString()
    if (url.indexOf("file://") === 0)
      return decodeURIComponent(url.substring(7))
    return url
  }

  function revealSettings() {
    Qt.callLater(function() {
      if (!root.popupOpen)
        return
      if (root.helpOpen)
        scroller.contentY = Math.max(0, helpBlock.y)
      else if (root.settingsOpen)
        scroller.contentY = Math.max(0, settingsBlock.y)
      else
        scroller.contentY = 0
    })
  }

  function stateFolder() {
    var path = root.statePath
    var cut = path.lastIndexOf("/")
    return cut > 0 ? path.substring(0, cut) : path
  }

  function helpSections() {
    return [
      {
        title: "What Safe Update does",
        body: "Safe Update watches this computer for updates and tells you what is waiting. It starts in Notify only, so it does not install anything until you approve. A check looks at system packages, Omarchy, AUR packages, mise tools, Flatpak, Snap, firmware, plugins, and themes."
      },
      {
        title: "The three modes",
        body: "Notify only checks and tells you. It does not download or install.\n\nApprove also tries to download packages ahead of time, then waits for you to approve the install.\n\nDownload tries to download packages ahead of time and still waits for you to approve. Neither Approve nor Download installs by itself.\n\nAhead-of-time download needs the optional helper. If that helper is missing, the check still finishes and tells you the download was skipped."
      },
      {
        title: "Checks and the schedule",
        body: "Check looks now and does not install anything. The timer also checks on the schedule. The default is every day at 09:00, with up to 15 minutes of random delay. Settings can move that time by one hour or 15 minutes.\n\nA scheduled check waits if the computer is on battery, on a metered network, short on disk space, or busy in another way you configured. It tries again later. Quiet hours hold routine notices. Failures still notify."
      },
      {
        title: "Bar icon shapes and colors",
        body: "The bar shows a shape, not a sentence. Hover the icon to read the state in words.\n\n● means up to date, paused, checking, notices only, or not checked yet.\n▲ means updates are available, including plugin or theme notices.\n◆ means a check or install is waiting and will be tried again.\n■ means a check failed, an install failed, or health checks need attention.\n\nBy default the icon uses the same foreground color as the other bar icons. Turn on Colorblind-safe accents in Settings if you also want blue for updates, orange for retry or error, and gray for up to date. The shapes stay the same either way."
      },
      {
        title: "When you approve an update",
        body: "Choose Update / Approve, then choose the Confirm button. A terminal opens and runs the approval, which calls omarchy update. Type your password there if Omarchy asks. This app never stores your password.\n\nBefore the install, Safe Update backs up your config and checks that an Omarchy snapshot is available. After Omarchy finishes, it can update Flatpak and Snap, and plugins or themes if you turned those categories on. Then health checks run.\n\nFirmware is never installed by this app. If firmware is waiting, run omarchy update firmware yourself. You can cancel only before installation starts."
      },
      {
        title: "OmaKeel security check",
        body: "This version does not run an OmaKeel security check. The hook is kept for a later version. Leftover OmaKeel settings are ignored, and there is no switch that turns the check on."
      },
      {
        title: "Accessibility",
        body: "Settings can turn on colorblind-safe accents, high contrast, reduced motion, larger text, and distinct shapes. Larger text makes the window text bigger. High contrast uses stronger text color and a bolder bar label. Reduced motion stops the checking pulse. Distinct shapes are on by default, so the state does not depend on color alone.\n\nThe config file can also keep plain notification sentences. The bar icon itself stays a shape."
      },
      {
        title: "Config and logs",
        body: "Settings are saved in " + root.configPath + ".\n\nThe current status is " + root.statePath + ".\nThe history log is " + root.stateFolder() + "/history.jsonl.\nConfig backups are in " + root.stateFolder() + "/backups.\n\nIf XDG_CONFIG_HOME or XDG_STATE_HOME is set, those folders follow that setting."
      },
      {
        title: "Pause or uninstall",
        body: "Pause from a terminal: omarchy-safe-update pause 1d, pause 1w, or pause with no duration until you run omarchy-safe-update resume. A manual check does not clear a pause.\n\nTo uninstall, run ./uninstall.sh from the cloned repository. That removes the program, timers, bar plugin, app menu entry, app icon, and Hyprland rules when they belong to this app. It deletes ~/.local/share/omarchy-safe-update. Config backups stay in ~/.local/state/omarchy-safe-update/backups, and your config, history, and cache stay unless you delete them.\n\nIf the optional download helper is installed, uninstall tries to remove /usr/local/libexec/omarchy-safe-update-download and /etc/sudoers.d/omarchy-safe-update-download. If it cannot, remove them yourself:\n  sudo rm -f /usr/local/libexec/omarchy-safe-update-download\n  sudo rm -f /etc/sudoers.d/omarchy-safe-update-download"
      },
      {
        title: "More help",
        body: "The README and the docs are at https://github.com/il00k/omarchy-safe-update. The wiki mirrors the same guides at https://github.com/il00k/omarchy-safe-update/wiki."
      }
    ]
  }

  Process {
    id: fitProcess
    stderr: StdioCollector {
      onStreamFinished: {
        if (text.trim())
          root.actionNote = text.trim()
      }
    }
    onExited: function(exitCode) {
      if (root.fittingSession !== root.fitSession) {
        root.fittedHeight = 0
        root.fitPending = false
        root.fitAttempts = 0
        if (root.popupOpen)
          Qt.callLater(root.fitWindow)
        return
      }
      if (!root.popupOpen) {
        root.fittedHeight = 0
        root.fitPending = false
        root.fitAttempts = 0
        return
      }
      if (exitCode === 3) {
        root.fittedHeight = 0
        if (root.fittingSession === root.fitSession) {
          root.sessionPending = true
          if (sessionProcess.running)
            root.sessionQueued = true
          else
            root.writeFitSession()
        } else if (root.popupOpen) {
          Qt.callLater(root.fitWindow)
        }
        return
      }
      if (exitCode === 0) {
        root.fittedHeight = root.fittingHeight
        root.fitAttempts = 0
        if (root.actionNote.indexOf("Could not resize") === 0 || root.actionNote.indexOf("Could not find the Safe Update") === 0)
          root.actionNote = ""
        if (root.fittingMode === "help-start" || root.fittingMode === "help")
          root.helpAnchorSaved = true
        if (root.fittingMode === "restore")
          root.restoreHelpAnchor = false
        if (root.settingsOpen || root.helpOpen)
          root.revealSettings()
      } else {
        root.fittedHeight = 0
        if (root.actionNote === "")
          root.actionNote = "Could not resize the Safe Update window."
        if (root.fitAttempts < 4) {
          root.fitAttempts += 1
          Qt.callLater(root.fitWindow)
          return
        }
        if (root.fitPending && root.pendingHeight !== root.fittingHeight) {
          root.fitPending = false
          root.fitAttempts = 0
          Qt.callLater(root.fitWindow)
        } else {
          root.fitPending = false
        }
        return
      }
      if (root.fitPending || Math.round(statusWindow.implicitHeight) !== root.fittedHeight) {
        root.fitPending = false
        Qt.callLater(root.fitWindow)
      }
    }
  }

  onPopupOpenChanged: {
    if (root.popupOpen) {
      root.restoreHelpAnchor = false
      root.helpAnchorSaved = false
      root.bumpFitSession()
      root.takePopupFocus()
    }
  }

  onSettingsOpenChanged: root.revealSettings()
  onHelpOpenChanged: {
    if (!root.popupOpen) {
      root.restoreHelpAnchor = false
      root.helpAnchorSaved = false
      return
    }
    if (!root.helpOpen) {
      root.restoreHelpAnchor = true
      root.helpAnchorSaved = false
    } else if (root.restoreHelpAnchor) {
      root.restoreHelpAnchor = false
      root.helpAnchorSaved = true
    }
    root.revealSettings()
    root.fitWindow()
  }

  focus: root.popupOpen
  Keys.onEscapePressed: {
    if (root.popupOpen)
      root.close()
  }

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  function look() {
    var fromStatus = (root.statusData && root.statusData.accessibility) ? root.statusData.accessibility : {
      color_palette: "theme",
      high_contrast: false,
      distinct_shapes: true,
      large_text: false,
      reduced_motion: false
    }
    return {
      color_palette: setting("colorPalette", fromStatus.color_palette),
      high_contrast: setting("highContrast", fromStatus.high_contrast),
      distinct_shapes: setting("distinctShapes", fromStatus.distinct_shapes),
      large_text: setting("largeText", fromStatus.large_text),
      reduced_motion: setting("reducedMotion", fromStatus.reduced_motion)
    }
  }

  property bool refreshPending: false

  function refresh() {
    if (statusProcess.running) {
      root.refreshPending = true
      return
    }
    statusProcess.running = true
  }

  function finishCheckStatus() {
    if (checkProcess.running)
      return
    if (root.checkAwaitingStatus && root.refreshPending)
      return
    root.checkAwaitingStatus = false
    if (!root.statusData || root.statusData.phase !== "checking")
      root.checkRunning = false
  }

  function progressInfo() {
    if (root.checkRunning && !(root.statusData && root.statusData.progress && root.statusData.progress.activity === "checking"))
      return {
        activity: "checking",
        label: "Checking…",
        detail: "Looking for updates.",
        progress_known: false,
        completed: 0,
        total: 0,
        items: []
      }
    if (root.statusData && root.statusData.progress)
      return root.statusData.progress
    var mode = root.statusData && root.statusData.mode ? root.statusData.mode : "notify"
    return {
      activity: mode === "notify" ? "not_downloading" : "idle",
      label: mode === "notify" ? "Not downloading" : "Idle",
      detail: mode === "notify" ? "Notify only does not download packages." : "Nothing is running.",
      progress_known: false,
      completed: 0,
      total: 0,
      items: []
    }
  }

  function progressRunning() {
    var activity = root.progressInfo().activity || ""
    return activity === "checking" || activity === "downloading" || activity === "installing"
  }

  function progressFraction() {
    var info = root.progressInfo()
    if (!info.progress_known || !info.total)
      return 0
    return Math.max(0, Math.min(1, info.completed / info.total))
  }

  function progressLines() {
    var items = root.progressInfo().items || []
    if (!items.length)
      return root.progressInfo().detail || "Nothing is running."
    var lines = []
    for (var i = 0; i < items.length; i++) {
      var item = items[i]
      if (root.progressInfo().activity === "checking") {
        var stepState = item.state === "queued" || item.state === "downloading" ? "pending" : item.state
        lines.push("Checking " + String(item.name).toLowerCase() + "  " + stepState)
      } else {
        var size = item.size ? item.size : "size unknown"
        lines.push(item.name + "  " + size + "  " + item.state)
      }
    }
    return lines.join("\n")
  }

  function foregroundColor() {
    if (root.bar && root.bar.barForeground)
      return root.bar.barForeground
    return Commons.Color.foreground
  }

  function iconState() {
    var data = root.statusData || {}
    var phase = data.phase || "idle"
    var label = data.label || ""
    if (phase === "failed" || label === "Check failed" || label === "Failed" || label === "Stopped" || label === "Needs attention" || label === "Status unavailable")
      return "error"
    if (phase === "paused" || phase === "checking" || phase === "cancelled")
      return "current"
    if (data.retry_needed || phase === "waiting")
      return "retry"
    var categories = data.categories || {}
    var notices = (categories.plugins || []).length + (categories.themes || []).length
    if (phase === "ready" || phase === "installing" || phase === "health" || (data.package_count || 0) > 0 || notices > 0)
      return "updates"
    return "current"
  }

  function iconGlyph() {
    var state = root.iconState()
    if (state === "updates") return "▲"
    if (state === "retry") return "◆"
    if (state === "error") return "■"
    return "●"
  }

  function iconColor() {
    if (root.look().color_palette !== "colorblind-safe")
      return root.foregroundColor()
    var state = root.iconState()
    if (state === "updates") return root.colorblindBlue
    if (state === "retry" || state === "error") return root.colorblindOrange
    return root.colorblindGray
  }

  function stateWords() {
    var label = root.statusData && root.statusData.label ? root.statusData.label : "Not checked yet"
    var detail = root.statusData && root.statusData.detail ? root.statusData.detail : ""
    if (detail && detail !== label)
      return label + ". " + detail
    return label
  }

  function listed(items, emptyText) {
    if (!items || items.length === 0)
      return emptyText
    var lines = []
    var limit = Math.min(items.length, 12)
    for (var i = 0; i < limit; i++)
      lines.push(String(items[i]))
    if (items.length > limit)
      lines.push("… and " + (items.length - limit) + " more")
    return lines.join("\n")
  }

  function systemLines() {
    var data = root.statusData || {}
    var phase = data.phase || ""
    var packages = data.packages || []
    if (packages.length === 0 && (phase === "ready" || phase === "waiting" || phase === "failed" || phase === "installing" || phase === "health"))
      packages = (data.categories && data.categories.system) ? data.categories.system : []
    return root.listed(packages, "No system updates are listed.")
  }

  function pluginLines() {
    var data = root.statusData || {}
    var plugins = (data.categories && data.categories.plugins) ? data.categories.plugins : []
    return root.listed(plugins, "No plugin updates are listed.")
  }

  function themeLines() {
    var data = root.statusData || {}
    var themes = (data.categories && data.categories.themes) ? data.categories.themes : []
    return root.listed(themes, "No theme updates are listed.")
  }

  function hasThemeUpdates() {
    var data = root.statusData || {}
    var themes = (data.categories && data.categories.themes) ? data.categories.themes : []
    return themes.length > 0
  }

  function canApprove() {
    var phase = root.statusData && root.statusData.phase ? root.statusData.phase : ""
    return phase === "ready" || phase === "waiting" || phase === "failed"
  }

  property string draftSchedule: ""

  function currentSchedule() {
    if (root.draftSchedule)
      return root.draftSchedule
    return root.statusData && root.statusData.schedule ? String(root.statusData.schedule) : "*-*-* 09:00:00"
  }

  function scheduleParts() {
    var raw = root.currentSchedule()
    var bits = raw.split(/\s+/)
    var clockIndex = -1
    for (var i = 0; i < bits.length; i++) {
      if (/^\d{1,2}:\d{2}(:\d{2})?$/.test(bits[i])) {
        clockIndex = i
        break
      }
    }
    var clock = clockIndex >= 0 ? bits[clockIndex] : "09:00:00"
    var parts = clock.split(":")
    var prefix = clockIndex > 0 ? bits.slice(0, clockIndex).join(" ") : "*-*-*"
    var suffix = clockIndex >= 0 && clockIndex < bits.length - 1 ? bits.slice(clockIndex + 1).join(" ") : ""
    return {
      hour: parseInt(parts[0], 10) || 0,
      minute: parseInt(parts[1], 10) || 0,
      prefix: prefix,
      suffix: suffix
    }
  }

  function scheduleText() {
    var parts = root.scheduleParts()
    var hour = parts.hour < 10 ? "0" + parts.hour : String(parts.hour)
    var minute = parts.minute < 10 ? "0" + parts.minute : String(parts.minute)
    return hour + ":" + minute
  }

  property var saveQueue: []
  property bool saveInFlight: false

  function saveSetting(key, value) {
    root.saveQueue = root.saveQueue.concat([["omarchy-safe-update", "config", "set", key, value]])
    root.pumpSave()
  }

  function pumpSave() {
    if (root.saveInFlight || saveProcess.running || root.saveQueue.length === 0)
      return
    var next = root.saveQueue[0]
    root.saveQueue = root.saveQueue.slice(1)
    root.saveInFlight = true
    saveProcess.pending = next
    saveProcess.exec(next)
  }

  function finishSave(exitCode) {
    if (!root.saveInFlight)
      return
    root.saveInFlight = false
    root.actionNote = exitCode === 0 ? "Settings saved." : "Settings were not saved."
    if (exitCode !== 0 || root.saveQueue.length === 0)
      root.draftSchedule = ""
    root.refresh()
    Qt.callLater(root.pumpSave)
  }

  function shiftSchedule(hourDelta, minuteDelta) {
    var parts = root.scheduleParts()
    var total = parts.hour * 60 + parts.minute + hourDelta * 60 + minuteDelta
    total = (total + 24 * 60) % (24 * 60)
    var hour = Math.floor(total / 60)
    var minute = total % 60
    var hourText = hour < 10 ? "0" + hour : String(hour)
    var minuteText = minute < 10 ? "0" + minute : String(minute)
    root.draftSchedule = parts.prefix + " " + hourText + ":" + minuteText + ":00"
    if (parts.suffix)
      root.draftSchedule = root.draftSchedule + " " + parts.suffix
    root.saveSetting("schedule.on_calendar", root.draftSchedule)
  }

  IpcHandler {
    target: "io.github.il00k.safe-update"
    function open(): string {
      root.popupOpen = true
      root.refresh()
      root.takePopupFocus()
      return "ok"
    }
    function close(): string {
      root.close()
      return "ok"
    }
    function toggle(): string {
      root.popupOpen = !root.popupOpen
      if (root.popupOpen) {
        root.refresh()
        root.takePopupFocus()
      } else {
        root.close()
      }
      return "ok"
    }
  }

  Component.onCompleted: refresh()

  FileView {
    path: root.statePath
    watchChanges: true
    printErrors: false
    onFileChanged: root.refresh()
  }

  FileView {
    path: root.progressPath
    watchChanges: true
    printErrors: false
    onFileChanged: root.refresh()
  }

  FileView {
    path: root.configPath
    watchChanges: true
    printErrors: false
    onFileChanged: root.refresh()
  }

  Process {
    id: statusProcess
    command: ["omarchy-safe-update", "status", "--json"]
    stdout: StdioCollector {
      onStreamFinished: {
        if (!text.trim()) {
          root.finishCheckStatus()
          return
        }
        try {
          root.statusData = JSON.parse(text)
          root.finishCheckStatus()
        } catch (err) {
          root.statusData = { label: "Status unavailable", phase: "failed", color: "orange", detail: "Could not read updater status.", packages: [], categories: {}, package_count: 0 }
          root.finishCheckStatus()
        }
      }
    }
    onRunningChanged: {
      if (statusProcess.running || !root.refreshPending)
        return
      root.refreshPending = false
      Qt.callLater(root.refresh)
    }
  }

  Process {
    id: checkProcess
    command: ["omarchy-safe-update", "check"]
    onExited: {
      root.actionNote = "Check finished."
      root.checkAwaitingStatus = true
      root.refresh()
    }
  }

  Process {
    id: sessionProcess
    onExited: function(exitCode) {
      root.finishSessionWrite(exitCode)
    }
    onRunningChanged: {
      if (sessionProcess.running)
        return
      Qt.callLater(function() {
        if (sessionProcess.running)
          return
        if (root.sessionInFlight)
          root.finishSessionWrite(1)
      })
    }
  }

  Process {
    id: approveProcess
    command: ["omarchy-safe-update", "approve-terminal"]
    onExited: function(exitCode) {
      if (exitCode === 0)
        root.actionNote = "A terminal opened for the update. Type your password there if Omarchy asks."
      else
        root.actionNote = "Could not open a terminal for the update. Run: omarchy-safe-update approve"
    }
  }

  Process {
    id: saveProcess
    property var pending: []
    command: pending.length ? pending : ["omarchy-safe-update", "status"]
    onExited: function(exitCode) {
      root.finishSave(exitCode)
    }
    onRunningChanged: {
      if (saveProcess.running)
        return
      Qt.callLater(function() {
        if (saveProcess.running)
          return
        if (root.saveInFlight)
          root.finishSave(1)
        else
          root.pumpSave()
      })
    }
  }

  SequentialAnimation {
    id: pulse
    running: !root.look().reduced_motion && root.statusData && root.statusData.phase === "checking"
    loops: Animation.Infinite
    NumberAnimation { target: root; property: "opacity"; from: 1; to: 0.55; duration: 700 }
    NumberAnimation { target: root; property: "opacity"; from: 0.55; to: 1; duration: 700 }
    onStopped: root.opacity = 1
  }

  WidgetButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: root.iconGlyph()
    tooltipText: root.stateWords()
    active: false
    foreground: root.iconColor()
    fontSize: (root.look().large_text || root.look().high_contrast) ? Math.round(Style.font.body * 1.25) : Style.font.body
    Accessible.name: root.statusData && root.statusData.label ? root.statusData.label : "Safe Update"
    Accessible.description: root.stateWords()
    onPressed: function(mouseButton) {
      if (mouseButton === Qt.RightButton) {
        Quickshell.execDetached(["omarchy-safe-update", "cancel"])
      } else if (mouseButton === Qt.MiddleButton) {
        checkProcess.running = true
      } else {
        root.popupOpen = !root.popupOpen
        if (root.popupOpen) {
          root.refresh()
          root.takePopupFocus()
        } else {
          root.close()
        }
      }
    }
  }

  component ActionButton: Rectangle {
    id: action
    property string label: ""
    property bool primary: false
    property bool quiet: false
    property bool chosen: false
    property bool actionEnabled: true
    signal clicked()
    implicitWidth: Math.max(88, labelText.implicitWidth + 24)
    implicitHeight: 36
    radius: 8
    opacity: actionEnabled ? 1 : 0.45
    color: {
      if (action.quiet)
        return actionMouse.containsMouse && actionEnabled ? Qt.rgba(Commons.Color.foreground.r, Commons.Color.foreground.g, Commons.Color.foreground.b, 0.16) : "transparent"
      if (action.primary)
        return Qt.rgba(Commons.Color.accent.r, Commons.Color.accent.g, Commons.Color.accent.b, actionMouse.containsMouse && actionEnabled ? 0.42 : 0.28)
      if (action.chosen)
        return Qt.rgba(Commons.Color.accent.r, Commons.Color.accent.g, Commons.Color.accent.b, 0.22)
      return actionMouse.containsMouse && actionEnabled ? Qt.rgba(Commons.Color.foreground.r, Commons.Color.foreground.g, Commons.Color.foreground.b, 0.12) : Qt.rgba(Commons.Color.foreground.r, Commons.Color.foreground.g, Commons.Color.foreground.b, 0.06)
    }
    border.width: action.quiet ? 0 : 1
    border.color: action.primary || action.chosen ? Commons.Color.accent : Commons.Color.popups.border
    Text {
      id: labelText
      anchors.centerIn: parent
      text: action.label
      textFormat: Text.PlainText
      color: Commons.Color.popups.text
      font.family: Style.font.family
      font.pixelSize: root.bodySize()
      font.bold: action.primary || action.chosen
      font.underline: action.quiet && actionMouse.containsMouse && action.actionEnabled
    }
    MouseArea {
      id: actionMouse
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: action.actionEnabled ? Qt.PointingHandCursor : Qt.ArrowCursor
      enabled: action.actionEnabled
      onClicked: action.clicked()
    }
  }

  FloatingWindow {
    id: statusWindow
    visible: root.popupOpen
    title: "Omarchy Safe Update"
    color: Commons.Color.popups.background
    implicitWidth: 920
    implicitHeight: Math.min(root.maxWindowHeight(), Math.max(420, headerBar.implicitHeight + Math.max(buttonColumn.implicitHeight, column.implicitHeight) + 36))
    onImplicitHeightChanged: root.fitWindow()
    minimumSize: Qt.size(520, 320)
    onVisibleChanged: {
      if (visible)
        root.takePopupFocus()
    }
    onClosed: root.close()

    FocusScope {
      id: statusKeys
      anchors.fill: parent
      focus: root.popupOpen
      Keys.onEscapePressed: root.close()

      Item {
        id: headerBar
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        implicitHeight: 64
        height: implicitHeight

        Row {
          anchors.left: parent.left
          anchors.leftMargin: 20
          anchors.verticalCenter: parent.verticalCenter
          spacing: 12
          Image {
            source: Qt.resolvedUrl("omarchy-safe-update.svg")
            width: 32
            height: 32
            anchors.verticalCenter: parent.verticalCenter
            sourceSize.width: 32
            sourceSize.height: 32
          }
          Text {
            textFormat: Text.PlainText
            text: "Safe Update"
            color: Commons.Color.popups.text
            font.family: Style.font.family
            font.pixelSize: root.look().large_text ? 26 : 22
            font.bold: true
            anchors.verticalCenter: parent.verticalCenter
          }
        }
        MouseArea {
          anchors.fill: parent
          cursorShape: Qt.SizeAllCursor
          onPressed: statusWindow.startSystemMove()
        }
      }

      Column {
        id: buttonColumn
        anchors.left: parent.left
        anchors.top: headerBar.bottom
        anchors.bottom: parent.bottom
        anchors.leftMargin: 16
        anchors.topMargin: 8
        anchors.bottomMargin: 16
        width: 188
        spacing: 8
        ActionButton {
          width: parent.width
          label: "Check"
          onClicked: {
            root.actionNote = "Checking…"
            root.checkRunning = true
            root.checkAwaitingStatus = false
            checkProcess.running = true
          }
        }
        ActionButton {
          width: parent.width
          label: "Update / Approve"
          primary: true
          actionEnabled: root.canApprove()
          onClicked: {
            root.settingsOpen = false
            root.helpOpen = false
            root.confirming = true
          }
        }
        ActionButton {
          width: parent.width
          label: "Settings"
          chosen: root.settingsOpen
          onClicked: {
            root.confirming = false
            root.helpOpen = false
            root.settingsOpen = !root.settingsOpen
          }
        }
        ActionButton {
          width: parent.width
          label: "Help"
          chosen: root.helpOpen
          onClicked: {
            root.confirming = false
            root.settingsOpen = false
            root.helpOpen = !root.helpOpen
          }
        }
        ActionButton {
          width: parent.width
          label: "Close"
          onClicked: root.close()
        }
        ActionButton {
          width: parent.width
          label: "Quit"
          quiet: true
          onClicked: root.close()
        }
      }

      Flickable {
        id: scroller
        anchors.left: buttonColumn.right
        anchors.right: parent.right
        anchors.top: headerBar.bottom
        anchors.bottom: parent.bottom
        anchors.leftMargin: 16
        anchors.rightMargin: 20
        contentWidth: width
        contentHeight: column.implicitHeight + 24
        clip: true
        boundsBehavior: Flickable.StopAtBounds

        Column {
          id: column
          width: scroller.width
          spacing: 14

          Row {
            width: parent.width
            spacing: 10
            Text {
              textFormat: Text.PlainText
              text: root.iconGlyph()
              color: root.statusColor()
              font.family: Style.font.family
              font.pixelSize: root.look().large_text ? 24 : 22
              font.bold: true
            }
            Text {
              textFormat: Text.PlainText
              text: root.statusTitle()
              color: root.headlineColor()
              font.family: Style.font.family
              font.pixelSize: root.look().large_text ? 22 : 20
              font.bold: true
              width: parent.width - 36
              wrapMode: Text.Wrap
            }
          }
          Text {
            textFormat: Text.PlainText
            text: root.lastCheckedText()
            color: Commons.Color.popups.text
            font.family: Style.font.family
            font.pixelSize: root.bodySize()
            width: parent.width
            wrapMode: Text.Wrap
          }
          Text {
            textFormat: Text.PlainText
            text: root.statusData && root.statusData.detail ? root.statusData.detail : ""
            color: Commons.Color.popups.text
            font.family: Style.font.family
            font.pixelSize: root.bodySize()
            width: parent.width
            wrapMode: Text.Wrap
          }

          Column {
            visible: !root.settingsOpen && !root.helpOpen
            width: parent.width
            spacing: 8
            Text {
              textFormat: Text.PlainText
              text: root.progressInfo().label || "Idle"
              color: root.look().high_contrast ? Commons.Color.popups.text : root.headlineColor()
              font.family: Style.font.family
              font.pixelSize: root.bodySize()
              font.bold: true
              width: parent.width
              wrapMode: Text.Wrap
            }
            Text {
              textFormat: Text.PlainText
              text: root.progressInfo().detail || ""
              color: Commons.Color.popups.text
              font.family: Style.font.family
              font.pixelSize: root.bodySize()
              width: parent.width
              wrapMode: Text.Wrap
            }
            Rectangle {
              visible: root.progressInfo().progress_known
              width: parent.width
              height: 10
              radius: 5
              color: Qt.rgba(Commons.Color.foreground.r, Commons.Color.foreground.g, Commons.Color.foreground.b, 0.12)
              Rectangle {
                width: parent.width * root.progressFraction()
                height: parent.height
                radius: 5
                color: root.look().color_palette === "colorblind-safe" ? root.colorblindBlue : Commons.Color.accent
              }
            }
            Text {
              visible: root.progressRunning()
              textFormat: Text.PlainText
              text: root.progressInfo().progress_known ? (root.progressInfo().completed + " of " + root.progressInfo().total + " finished") : "Progress amount is not known yet."
              color: Commons.Color.popups.text
              font.family: Style.font.family
              font.pixelSize: root.bodySize()
              width: parent.width
              wrapMode: Text.Wrap
            }
            Text {
              visible: root.progressRunning()
              textFormat: Text.PlainText
              text: root.progressLines()
              color: Commons.Color.popups.text
              font.family: Style.font.family
              font.pixelSize: root.bodySize()
              width: parent.width
              wrapMode: Text.Wrap
            }
          }

          Rectangle {
            visible: !root.settingsOpen && !root.helpOpen
            width: parent.width
            radius: 10
            color: Qt.rgba(Commons.Color.foreground.r, Commons.Color.foreground.g, Commons.Color.foreground.b, 0.05)
            border.width: 1
            border.color: Commons.Color.popups.border
            implicitHeight: systemCard.implicitHeight + 24
            height: implicitHeight
            Column {
              id: systemCard
              anchors.left: parent.left
              anchors.right: parent.right
              anchors.top: parent.top
              anchors.margins: 12
              spacing: 6
              Text {
                textFormat: Text.PlainText
                text: "System updates"
                color: Commons.Color.popups.text
                font.family: Style.font.family
                font.pixelSize: root.bodySize()
                font.bold: true
                width: parent.width
              }
              Text {
                textFormat: Text.PlainText
                text: root.systemLines()
                color: Commons.Color.popups.text
                font.family: Style.font.family
                font.pixelSize: root.bodySize()
                width: parent.width
                wrapMode: Text.Wrap
              }
            }
          }

          Rectangle {
            visible: !root.settingsOpen && !root.helpOpen
            width: parent.width
            radius: 10
            color: Qt.rgba(Commons.Color.foreground.r, Commons.Color.foreground.g, Commons.Color.foreground.b, 0.05)
            border.width: 1
            border.color: Commons.Color.popups.border
            implicitHeight: pluginCard.implicitHeight + 24
            height: visible ? implicitHeight : 0
            Column {
              id: pluginCard
              anchors.left: parent.left
              anchors.right: parent.right
              anchors.top: parent.top
              anchors.margins: 12
              spacing: 6
              Text {
                textFormat: Text.PlainText
                text: "Plugin updates"
                color: Commons.Color.popups.text
                font.family: Style.font.family
                font.pixelSize: root.bodySize()
                font.bold: true
                width: parent.width
              }
              Text {
                textFormat: Text.PlainText
                text: root.pluginLines()
                color: Commons.Color.popups.text
                font.family: Style.font.family
                font.pixelSize: root.bodySize()
                width: parent.width
                wrapMode: Text.Wrap
              }
            }
          }

          Rectangle {
            visible: root.hasThemeUpdates() && !root.settingsOpen && !root.helpOpen
            width: parent.width
            radius: 10
            color: Qt.rgba(Commons.Color.foreground.r, Commons.Color.foreground.g, Commons.Color.foreground.b, 0.05)
            border.width: 1
            border.color: Commons.Color.popups.border
            implicitHeight: themeCard.implicitHeight + 24
            height: visible ? implicitHeight : 0
            Column {
              id: themeCard
              anchors.left: parent.left
              anchors.right: parent.right
              anchors.top: parent.top
              anchors.margins: 12
              spacing: 6
              Text {
                textFormat: Text.PlainText
                text: "Theme updates"
                color: Commons.Color.popups.text
                font.family: Style.font.family
                font.pixelSize: root.bodySize()
                font.bold: true
                width: parent.width
              }
              Text {
                textFormat: Text.PlainText
                text: root.themeLines()
                color: Commons.Color.popups.text
                font.family: Style.font.family
                font.pixelSize: root.bodySize()
                width: parent.width
                wrapMode: Text.Wrap
              }
            }
          }

          Text {
            visible: root.actionNote !== ""
            textFormat: Text.PlainText
            text: root.actionNote
            color: Commons.Color.popups.text
            font.family: Style.font.family
            font.pixelSize: root.bodySize()
            width: parent.width
            wrapMode: Text.Wrap
          }

          Column {
            visible: root.confirming
            width: parent.width
            spacing: 8
            Text {
              textFormat: Text.PlainText
              text: "Approve these updates? Omarchy will ask for your password in its own window."
              color: Commons.Color.popups.text
              font.family: Style.font.family
              font.pixelSize: root.bodySize()
              width: parent.width
              wrapMode: Text.Wrap
            }
            Row {
              spacing: 8
              ActionButton {
                label: "Confirm"
                primary: true
                onClicked: {
                  root.confirming = false
                  approveProcess.running = true
                }
              }
              ActionButton {
                label: "Back"
                onClicked: root.confirming = false
              }
            }
          }

          Column {
            id: settingsBlock
            visible: root.settingsOpen
            width: parent.width
            spacing: 8
            Text {
              textFormat: Text.PlainText
              text: "Settings"
              color: Commons.Color.popups.text
              font.family: Style.font.family
              font.pixelSize: root.bodySize()
              font.bold: true
            }
            Text {
              textFormat: Text.PlainText
              text: "Mode"
              color: Commons.Color.popups.text
              font.family: Style.font.family
              font.pixelSize: root.bodySize()
              width: parent.width
            }
            Flow {
              width: parent.width
              spacing: 8
              ActionButton {
                label: "Notify only"
                chosen: root.statusData && root.statusData.mode === "notify"
                onClicked: root.saveSetting("mode", "notify")
              }
              ActionButton {
                label: "Approve"
                chosen: root.statusData && root.statusData.mode === "approve"
                onClicked: root.saveSetting("mode", "approve")
              }
              ActionButton {
                label: "Download"
                chosen: root.statusData && root.statusData.mode === "download"
                onClicked: root.saveSetting("mode", "download")
              }
            }
            Text {
              textFormat: Text.PlainText
              text: "Schedule " + root.scheduleText()
              color: Commons.Color.popups.text
              font.family: Style.font.family
              font.pixelSize: root.bodySize()
              width: parent.width
            }
            Flow {
              width: parent.width
              spacing: 8
              ActionButton {
                label: "Hour -"
                onClicked: root.shiftSchedule(-1, 0)
              }
              ActionButton {
                label: "Hour +"
                onClicked: root.shiftSchedule(1, 0)
              }
              ActionButton {
                label: "Min -"
                onClicked: root.shiftSchedule(0, -15)
              }
              ActionButton {
                label: "Min +"
                onClicked: root.shiftSchedule(0, 15)
              }
            }
            Grid {
              width: parent.width
              columns: 2
              columnSpacing: 8
              rowSpacing: 8
              ActionButton {
                width: (parent.width - 8) / 2
                label: root.look().color_palette === "colorblind-safe" ? "Colorblind-safe: on" : "Colorblind-safe: off"
                onClicked: {
                  var next = root.look().color_palette === "colorblind-safe" ? "theme" : "colorblind-safe"
                  root.saveSetting("accessibility.color_palette", next)
                }
              }
              ActionButton {
                width: (parent.width - 8) / 2
                label: root.look().high_contrast ? "High contrast: on" : "High contrast: off"
                onClicked: root.saveSetting("accessibility.high_contrast", root.look().high_contrast ? "false" : "true")
              }
              ActionButton {
                width: (parent.width - 8) / 2
                label: root.look().reduced_motion ? "Reduced motion: on" : "Reduced motion: off"
                onClicked: root.saveSetting("accessibility.reduced_motion", root.look().reduced_motion ? "false" : "true")
              }
              ActionButton {
                width: (parent.width - 8) / 2
                label: root.look().large_text ? "Larger text: on" : "Larger text: off"
                onClicked: root.saveSetting("accessibility.large_text", root.look().large_text ? "false" : "true")
              }
              ActionButton {
                width: (parent.width - 8) / 2
                label: root.look().distinct_shapes ? "Distinct shapes: on" : "Distinct shapes: off"
                onClicked: root.saveSetting("accessibility.distinct_shapes", root.look().distinct_shapes ? "false" : "true")
              }
            }
          }

          Column {
            id: helpBlock
            visible: root.helpOpen
            width: parent.width
            spacing: 12
            Text {
              textFormat: Text.PlainText
              text: "Help"
              color: root.look().high_contrast ? Commons.Color.popups.text : root.headlineColor()
              font.family: Style.font.family
              font.pixelSize: root.look().large_text ? 22 : 20
              font.bold: true
            }
            ActionButton {
              label: "Back"
              onClicked: root.helpOpen = false
            }
            Repeater {
              model: root.helpSections()
              Column {
                width: helpBlock.width
                spacing: 4
                Text {
                  textFormat: Text.PlainText
                  text: modelData.title
                  color: Commons.Color.popups.text
                  font.family: Style.font.family
                  font.pixelSize: root.bodySize()
                  font.bold: true
                  width: parent.width
                  wrapMode: Text.Wrap
                }
                Text {
                  textFormat: Text.PlainText
                  text: modelData.body
                  color: Commons.Color.popups.text
                  font.family: Style.font.family
                  font.pixelSize: root.bodySize()
                  width: parent.width
                  wrapMode: Text.Wrap
                }
              }
            }
            ActionButton {
              label: "Open README"
              onClicked: Qt.openUrlExternally("https://github.com/il00k/omarchy-safe-update")
            }
          }
        }
      }
    }
  }
}
