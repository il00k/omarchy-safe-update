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
  readonly property color colorblindBlue: "#56B4E9"
  readonly property color colorblindOrange: "#E69F00"
  readonly property color colorblindVermillion: "#D55E00"
  readonly property color colorblindTeal: "#009E73"
  readonly property color colorblindGray: "#949BA4"

  property var statusData: null
  property bool popupOpen: false
  property bool confirming: false
  property bool confirmingAckNews: false
  property bool ackNewsRunning: false
  property bool settingsOpen: false
  property bool helpOpen: false
  property string actionNote: ""
  property string actionNoteKind: ""
  property string actionNoteView: ""
  property int actionNoteStamp: 0
  property string settingsNote: ""
  property bool settingsNoteFailed: false
  property bool settingsNoteSeen: true
  property int settingsNoteStamp: 0
  property int noteStamp: 0
  property bool viewChanging: false
  property int viewChangeToken: 0

  function close() {
    if (root.settingsNoteSeen)
      root.clearActionNote("settings")
    root.popupOpen = false
    root.confirming = false
    root.confirmingAckNews = false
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
      root.noteResizeFailure("")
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
    if (root.isInitialLoading())
      return "Loading status…"
    if (root.hasRecovery())
      return "Recovery needed"
    var data = root.statusData || {}
    if (data.phase === "preparing")
      return "Preparing update…"
    if (data.phase === "installing")
      return "Installing updates…"
    if (data.phase === "health")
      return "Checking health…"
    var state = root.iconState()
    if (state === "error") {
      if (data.label === "Status unavailable")
        return "Status unavailable"
      if (data.label === "Check failed")
        return "Check failed"
      if (data.label === "Needs attention")
        return "Needs attention"
      if (data.label === "Stopped")
        return "Update stopped"
      return "Error"
    }
    if (data.phase === "paused")
      return "Paused"
    if (state === "retry")
      return "Retry pending"
    if (state === "updates") {
      var plugins = (data.categories && data.categories.plugins) ? data.categories.plugins : []
      var themes = (data.categories && data.categories.themes) ? data.categories.themes : []
      var installable = (data.package_count || 0) > 0 || data.phase === "ready" || data.phase === "installing" || data.phase === "health"
      if (!installable && plugins.length > 0 && themes.length === 0)
        return "Plugin updates available"
      if (!installable && themes.length > 0 && plugins.length === 0)
        return "Theme updates available"
      return "Updates available"
    }
    if (data.label === "Check needed")
      return "Check needed"
    if (data.label === "Not checked yet" || !data.checked)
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

  function titleSize() {
    return root.look().large_text ? 24 : 21
  }

  function sectionTitleSize() {
    return root.look().large_text ? 19 : 17
  }

  function bodySize() {
    var base = Math.max(Style.font.body, 15)
    return root.look().large_text ? Math.round(base * 1.15) : base
  }

  function smallSize() {
    return Math.max(13, root.bodySize() - 2)
  }

  function isLightSurface(c) {
    return (0.2126 * c.r + 0.7152 * c.g + 0.0722 * c.b) > 0.5
  }

  function primaryTextColor() {
    var text = Commons.Color.popups.text
    if (!root.look().high_contrast)
      return text
    if (root.isLightSurface(Commons.Color.popups.background))
      return Qt.darker(text, 1.35)
    return Qt.lighter(text, 1.18)
  }

  function currentView() {
    if (root.helpOpen)
      return "help"
    if (root.settingsOpen)
      return "settings"
    return "status"
  }

  // A settings result shows on every view and stays until it has been inside
  // the visible scroll area; a later success never hides an unseen failure.
  // Resize, check and approve notes show only on the view where they
  // happened. The newer note shows, except that an unseen settings result
  // always wins, and a settings result comes back when a newer note clears.
  function noteSettingsResult(saved) {
    if (saved && root.settingsNoteFailed && !root.settingsNoteSeen && root.settingsNote !== "")
      return
    root.noteStamp += 1
    root.settingsNote = saved ? "Settings saved." : "Settings were not saved."
    root.settingsNoteFailed = !saved
    root.settingsNoteSeen = false
    root.settingsNoteStamp = root.noteStamp
    Qt.callLater(root.markActionNoteSeen)
  }

  function setActionNote(text, kind) {
    root.noteStamp += 1
    root.actionNote = text
    root.actionNoteKind = kind
    root.actionNoteView = root.currentView()
    root.actionNoteStamp = root.noteStamp
  }

  function clearActionNote(kind) {
    if (kind === "settings") {
      root.settingsNote = ""
      root.settingsNoteFailed = false
      root.settingsNoteSeen = true
      return
    }
    if (root.actionNoteKind !== kind)
      return
    root.actionNote = ""
    root.actionNoteKind = ""
    Qt.callLater(root.markActionNoteSeen)
  }

  function noteResizeFailure(text) {
    if (text !== "") {
      root.setActionNote(text, "resize")
    } else if (root.actionNoteKind === "resize" && root.actionNote !== "") {
      root.setActionNote(root.actionNote, "resize")
    } else {
      root.setActionNote("Could not resize the Safe Update window.", "resize")
    }
  }

  function noteInViewport() {
    if (!actionNoteBox.visible || actionNoteBox.height <= 0 || scroller.height <= 0)
      return false
    var top = actionNoteBox.mapToItem(scroller, 0, 0).y
    return top >= -1 && top + Math.min(actionNoteBox.height, scroller.height) <= scroller.height + 1
  }

  function markActionNoteSeen() {
    if (root.viewChanging || !root.popupOpen || root.settingsNoteSeen || root.shownNoteKind() !== "settings")
      return
    if (!root.noteInViewport())
      return
    root.noteStamp += 1
    root.settingsNoteSeen = true
    root.settingsNoteStamp = root.noteStamp
  }

  // A view switch can clamp the scroll for a moment before revealSettings()
  // moves it, so nothing counts as seen until the switch has settled. Each
  // begin returns a token and only the newest one ends the hold, so an end
  // queued by an earlier switch or reveal cannot cut a newer one short.
  // Ends are queued as fresh closures because Qt.callLater merges repeated
  // calls to the same function.
  function beginViewChange() {
    root.viewChangeToken += 1
    root.viewChanging = true
    return root.viewChangeToken
  }

  function endViewChange(token) {
    if (token !== root.viewChangeToken)
      return
    root.viewChanging = false
    root.markActionNoteSeen()
  }

  function leaveView(token) {
    if (root.settingsNote !== "" && root.settingsNoteSeen)
      root.clearActionNote("settings")
    Qt.callLater(function() { root.endViewChange(token) })
  }

  function shownNoteKind() {
    var hasSettings = root.settingsNote !== ""
    var hasOther = root.actionNote !== "" && root.actionNoteView === root.currentView()
    if (hasSettings && (!root.settingsNoteSeen || !hasOther || root.settingsNoteStamp > root.actionNoteStamp))
      return "settings"
    if (hasOther)
      return root.actionNoteKind
    return ""
  }

  function showActionNote() {
    return root.shownNoteKind() !== ""
  }

  function shownNoteText() {
    var kind = root.shownNoteKind()
    if (kind === "settings")
      return root.settingsNote
    return kind === "" ? "" : root.actionNote
  }

  function secondaryTextColor() {
    var base = root.primaryTextColor()
    return Qt.rgba(base.r, base.g, base.b, root.look().high_contrast ? 0.92 : 0.78)
  }

  function accentColor() {
    if (root.look().color_palette === "colorblind-safe")
      return root.colorblindBlue
    return Commons.Color.accent
  }

  function toneColor(kind) {
    var cb = root.look().color_palette === "colorblind-safe"
    if (kind === "danger" || kind === "error")
      return cb ? root.colorblindVermillion : Commons.Color.urgent
    if (kind === "warning" || kind === "warn")
      return cb ? root.colorblindOrange : Commons.Color.warning
    if (kind === "ok" || kind === "pass")
      return cb ? root.colorblindTeal : Commons.Color.accent
    if (kind === "info" || kind === "accent")
      return cb ? root.colorblindBlue : Commons.Color.accent
    return cb ? root.colorblindGray : root.secondaryTextColor()
  }

  function toneTextColor(kind) {
    if (root.look().high_contrast)
      return root.primaryTextColor()
    return root.toneColor(kind)
  }

  function surfaceFill() {
    var fg = Commons.Color.foreground
    return Qt.rgba(fg.r, fg.g, fg.b, root.look().high_contrast ? 0.09 : 0.045)
  }

  function subtleSurfaceFill() {
    var fg = Commons.Color.foreground
    return Qt.rgba(fg.r, fg.g, fg.b, root.look().high_contrast ? 0.06 : 0.025)
  }

  function surfaceBorder() {
    var fg = Commons.Color.foreground
    return Qt.rgba(fg.r, fg.g, fg.b, root.look().high_contrast ? 0.48 : 0.14)
  }

  function dividerColor() {
    var fg = Commons.Color.foreground
    return Qt.rgba(fg.r, fg.g, fg.b, root.look().high_contrast ? 0.34 : 0.12)
  }

  function modeLabel() {
    var mode = root.statusData && root.statusData.mode ? String(root.statusData.mode) : "notify"
    if (mode === "approve") return "Approve"
    if (mode === "download") return "Download"
    return "Notify only"
  }

  function modeSummary() {
    var mode = root.statusData && root.statusData.mode ? String(root.statusData.mode) : "notify"
    if (mode === "approve") return "Downloads ahead of time when the helper is installed, then waits for your approval."
    if (mode === "download") return "Downloads packages ahead of time and still waits for your approval to install."
    return "Checks on schedule and notifies you without downloading or installing."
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
      return root.primaryTextColor()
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
    var token = root.beginViewChange()
    Qt.callLater(function() {
      if (root.popupOpen) {
        if (root.helpOpen)
          scroller.contentY = Math.max(0, helpBlock.y)
        else if (root.settingsOpen)
          scroller.contentY = Math.max(0, settingsBlock.y)
        else
          scroller.contentY = 0
      }
      Qt.callLater(function() { root.endViewChange(token) })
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
        title: "Safety gates and recovery",
        body: "Before downloading or installing, Safe Update runs safety checks:\n\nArch news gate: checks the Arch Linux news feed for recent posts requiring manual intervention. Blocking posts stop approval until you read them and choose Acknowledge news (or run omarchy-safe-update ack-news). If the feed cannot be reached, a warning banner is shown.\n\nPre-flight checks: checks AC/battery level, free disk space, pacman lock state, and keyring readiness.\n\nRisk flags and reboot badge: highlights kernel, GPU driver, init system, microcode, bootloader, and package-manager updates, and shows a Reboot required badge when a restart will be needed.\n\nSnapshots and post-update health: takes a verified Snapper snapshot (unless an active snap-pac PreTransaction hook already handles it), backs up ~/.config, and checks network, display, shell, audio, failed systemd units, and configured service, port, or URL checks after updating. If health checks fail, follow the rollback pointer or run omarchy-safe-update rollback.\n\nInterrupted-update recovery: if an update stopped mid-way or left a pacman lock behind, Safe Update reports whether the lock is live or stale and guides recovery with omarchy-safe-update recover. It never deletes /var/lib/pacman/db.lck automatically."
      },
      {
        title: "OmaKeel security check",
        body: "This version does not run an OmaKeel security check. The hook is kept for a later version. Leftover OmaKeel settings are ignored, and there is no switch that turns the check on."
      },
      {
        title: "Accessibility",
        body: "Every accessibility option starts off on a fresh install, so the default look follows your Omarchy theme. Status always shows both a shape and text labels, so it never relies on color alone.\n\nSettings can turn on colorblind-safe accents, high contrast, reduced motion, larger text, and distinct shapes. Larger text makes the window text bigger. High contrast uses stronger text color, stronger borders, and a bolder bar icon. Reduced motion stops checking pulses and animations. Distinct shapes switches Waybar text to larger, bolder shapes.\n\nThe config file can also keep plain notification sentences. The bar icon itself stays a shape."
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
          root.noteResizeFailure(text.trim())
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
        root.clearActionNote("resize")
        if (root.fittingMode === "help-start" || root.fittingMode === "help")
          root.helpAnchorSaved = true
        if (root.fittingMode === "restore")
          root.restoreHelpAnchor = false
        if (root.settingsOpen || root.helpOpen)
          root.revealSettings()
      } else {
        root.fittedHeight = 0
        root.noteResizeFailure("")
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
      root.markActionNoteSeen()
    }
  }

  onSettingsOpenChanged: {
    if (root.settingsOpen)
      root.confirmingAckNews = false
    root.revealSettings()
  }
  onHelpOpenChanged: {
    if (root.helpOpen)
      root.confirmingAckNews = false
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
      distinct_shapes: false,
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

  function progressRows() {
    var info = root.progressInfo()
    var items = info.items || []
    var rows = []
    for (var i = 0; i < items.length; i++) {
      var item = items[i]
      var checking = info.activity === "checking"
      var stateLabel = checking ? ((item.state === "queued" || item.state === "downloading") ? "pending" : String(item.state || "pending")) : String(item.state || "queued")
      var meta = ""
      if (!checking) {
        var size = item.size ? String(item.size) : "size unknown"
        if (item.percent !== null && item.percent !== undefined && stateLabel !== "done")
          meta = size + " · " + item.percent + "%"
        else
          meta = size
      }
      rows.push({
        name: checking ? ("Checking " + String(item.name).toLowerCase()) : String(item.name),
        meta: meta,
        state: stateLabel
      })
    }
    return rows
  }

  function progressStateGlyph(stateLabel) {
    if (stateLabel === "done") return "✓"
    if (stateLabel === "failed") return "■"
    if (stateLabel === "downloading" || stateLabel === "installing") return "▲"
    return "◆"
  }

  function progressStateColor(stateLabel) {
    var cb = root.look().color_palette === "colorblind-safe"
    if (stateLabel === "failed")
      return cb ? root.colorblindVermillion : Commons.Color.urgent
    if (stateLabel === "downloading" || stateLabel === "installing")
      return cb ? root.colorblindBlue : Commons.Color.accent
    if (stateLabel === "done")
      return cb ? root.colorblindTeal : Commons.Color.accent
    return cb ? root.colorblindOrange : Commons.Color.warning
  }

  function legendEntries() {
    var cb = root.look().color_palette === "colorblind-safe"
    return [
      { glyph: "●", label: "Up to date", tint: cb ? root.colorblindGray : root.foregroundColor() },
      { glyph: "▲", label: "Updates", tint: cb ? root.colorblindBlue : Commons.Color.accent },
      { glyph: "◆", label: "Retry", tint: cb ? root.colorblindOrange : Commons.Color.warning },
      { glyph: "■", label: "Error", tint: cb ? root.colorblindVermillion : Commons.Color.urgent }
    ]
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
    if (phase === "failed" || label === "Check failed" || label === "Failed" || label === "Stopped" || label === "Needs attention" || label === "Status unavailable" || label === "Interrupted" || (data.recovery && data.recovery.detected))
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
    if (state === "retry") return root.colorblindOrange
    if (state === "error") return root.colorblindVermillion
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

  function systemItems() {
    var data = root.statusData || {}
    var phase = data.phase || ""
    var packages = data.packages || []
    if (packages.length === 0 && (phase === "ready" || phase === "waiting" || phase === "failed" || phase === "installing" || phase === "health"))
      packages = (data.categories && data.categories.system) ? data.categories.system : []
    return packages || []
  }

  function pluginItems() {
    var data = root.statusData || {}
    return (data.categories && data.categories.plugins) ? data.categories.plugins : []
  }

  function themeItems() {
    var data = root.statusData || {}
    return (data.categories && data.categories.themes) ? data.categories.themes : []
  }

  function cardRows(items) {
    if (!items || items.length === 0)
      return []
    var rows = []
    var limit = Math.min(items.length, 12)
    for (var i = 0; i < limit; i++) {
      var raw = String(items[i])
      var splitAt = raw.indexOf(" ")
      if (splitAt > 0 && raw.indexOf("->") > splitAt)
        rows.push({ name: raw.substring(0, splitAt), detail: raw.substring(splitAt + 1), more: false })
      else
        rows.push({ name: raw, detail: "", more: false })
    }
    if (items.length > limit)
      rows.push({ name: "… and " + (items.length - limit) + " more", detail: "", more: true })
    return rows
  }

  function systemLines() {
    return root.listed(root.systemItems(), "No system updates are listed.")
  }

  function pluginLines() {
    return root.listed(root.pluginItems(), "No plugin updates are listed.")
  }

  function themeLines() {
    return root.listed(root.themeItems(), "No theme updates are listed.")
  }

  function hasThemeUpdates() {
    var data = root.statusData || {}
    var themes = (data.categories && data.categories.themes) ? data.categories.themes : []
    return themes.length > 0
  }

  function canApprove() {
    var data = root.statusData || {}
    var phase = data.phase ? data.phase : ""
    if (root.hasRecovery() || root.hasBlockingNews())
      return false
    if (data.label === "Status unavailable" || data.label === "Check failed")
      return false
    return phase === "ready" || phase === "waiting" || phase === "failed"
  }

  function startCheck() {
    root.setActionNote("Checking…", "check")
    root.checkRunning = true
    root.checkAwaitingStatus = false
    checkProcess.running = true
  }

  function isInitialLoading() {
    return root.statusData === null
  }

  function isLoadingActivity() {
    if (root.isInitialLoading() || root.checkRunning)
      return true
    var phase = root.statusData && root.statusData.phase ? root.statusData.phase : ""
    return phase === "checking" || phase === "preparing" || phase === "health"
  }

  function formatShortDate(raw) {
    var text = raw ? String(raw) : ""
    if (!text)
      return ""
    var parsed = new Date(text)
    if (!isNaN(parsed.getTime()))
      return Qt.formatDate(parsed, "MMM d, yyyy")
    return text.length >= 10 ? text.substring(0, 10) : text
  }

  function safeExternalLink(raw) {
    var link = raw ? String(raw).trim() : ""
    if (link.indexOf("https://") === 0 && link.length <= 300)
      return link
    return ""
  }

  // --- Arch news gate ---
  function archNewsItems() {
    var data = root.statusData || {}
    return (data.arch_news_items && data.arch_news_items.length) ? data.arch_news_items : []
  }

  function blockingNewsItems() {
    var items = root.archNewsItems()
    var out = []
    for (var i = 0; i < items.length; i++) {
      if (items[i] && items[i].blocking)
        out.push(items[i])
    }
    return out
  }

  function acknowledgedNewsItems() {
    var items = root.archNewsItems()
    var out = []
    for (var i = 0; i < items.length; i++) {
      if (items[i] && items[i].acknowledged && !items[i].blocking)
        out.push(items[i])
    }
    return out
  }

  function hasBlockingNews() {
    var data = root.statusData || {}
    return Boolean(data.arch_news_blocking) || root.blockingNewsItems().length > 0
  }

  function hasOfflineNews() {
    var data = root.statusData || {}
    return Boolean(data.arch_news_offline) || Boolean(data.arch_news_warning && String(data.arch_news_warning).trim() !== "")
  }

  function hasAcknowledgedNews() {
    if (root.hasBlockingNews() || root.hasOfflineNews())
      return false
    if (root.acknowledgedNewsItems().length > 0)
      return true
    var data = root.statusData || {}
    var ids = data.arch_news_acknowledged_ids || []
    return ids.length > 0
  }

  function acknowledgedNewsSummary() {
    var acked = root.acknowledgedNewsItems()
    if (acked.length === 1 && acked[0].title)
      return "Acknowledged: " + String(acked[0].title)
    if (acked.length > 1)
      return acked.length + " manual-intervention posts acknowledged"
    var ids = (root.statusData && root.statusData.arch_news_acknowledged_ids) ? root.statusData.arch_news_acknowledged_ids : []
    if (ids.length === 1)
      return "1 Arch news post acknowledged"
    if (ids.length > 1)
      return ids.length + " Arch news posts acknowledged"
    return "Arch news acknowledged"
  }

  function archNewsWarningText() {
    var data = root.statusData || {}
    if (data.arch_news_warning && String(data.arch_news_warning).trim() !== "")
      return String(data.arch_news_warning)
    return "Arch news could not be fetched while offline or unreachable. Review https://archlinux.org/news/ before updating."
  }

  // --- Pre-flight checks ---
  function preflightItems() {
    var data = root.statusData || {}
    return (data.preflight && data.preflight.length) ? data.preflight : []
  }

  function preflightFailingItems() {
    var items = root.preflightItems()
    var out = []
    for (var i = 0; i < items.length; i++) {
      if (items[i] && (!items[i].ok || items[i].blocking))
        out.push(items[i])
    }
    return out
  }

  function preflightPassingItems() {
    var items = root.preflightItems()
    var out = []
    for (var i = 0; i < items.length; i++) {
      if (items[i] && items[i].ok && !items[i].blocking)
        out.push(items[i])
    }
    return out
  }

  function hasPreflight() {
    return root.preflightItems().length > 0
  }

  function preflightHasBlocking() {
    var items = root.preflightItems()
    for (var i = 0; i < items.length; i++) {
      if (items[i] && items[i].blocking)
        return true
    }
    return Boolean(root.statusData && root.statusData.preflight_ok === false)
  }

  function preflightAllOk() {
    if (!root.hasPreflight())
      return false
    return !root.preflightHasBlocking() && root.preflightFailingItems().length === 0
  }

  function preflightLabel(name) {
    var key = String(name || "")
    if (key === "power") return "Power"
    if (key === "disk") return "Disk space"
    if (key === "pacman_lock") return "Pacman lock"
    if (key === "keyring") return "Keyring"
    return key ? key.replace(/_/g, " ") : "Check"
  }

  function snapshotBadgeInfo() {
    var data = root.statusData || {}
    var strategy = data.snapshot_strategy ? String(data.snapshot_strategy) : ""
    if (strategy === "pacman-hook")
      return { visible: true, glyph: "✓", label: "Snapshot: snap-pac hook", tone: "ok" }
    if (strategy === "osu-managed")
      return { visible: true, glyph: "✓", label: "Snapshot: ready", tone: "ok" }
    if (strategy === "unavailable")
      return { visible: true, glyph: "■", label: "Snapshot: unavailable", tone: "danger" }
    if (strategy === "skipped")
      return { visible: true, glyph: "◆", label: "Snapshot: off", tone: "warning" }
    return { visible: false, glyph: "", label: "", tone: "info" }
  }

  // --- Pending updates, risk flags & reboot badge ---
  function pendingItemsList() {
    var data = root.statusData || {}
    return (data.pending_items && data.pending_items.length) ? data.pending_items : []
  }

  function rebootRequired() {
    var data = root.statusData || {}
    if (data.reboot_needed)
      return true
    var items = root.pendingItemsList()
    for (var i = 0; i < items.length; i++) {
      if (items[i] && items[i].reboot_needed)
        return true
    }
    return false
  }

  function riskTierRank(level) {
    if (level === "high") return 0
    if (level === "medium") return 1
    return 2
  }

  function pendingPackageRows() {
    var items = root.pendingItemsList()
    var limit = 12
    var rows = []
    if (items.length > 0) {
      var ordered = []
      for (var i = 0; i < items.length; i++)
        ordered.push({ idx: i, item: items[i] })
      ordered.sort(function(a, b) {
        var diff = root.riskTierRank(a.item.risk_level) - root.riskTierRank(b.item.risk_level)
        return diff !== 0 ? diff : (a.idx - b.idx)
      })
      var shown = Math.min(ordered.length, limit)
      for (var j = 0; j < shown; j++) {
        var it = ordered[j].item
        var oldV = it.old_version ? String(it.old_version) : ""
        var newV = it.new_version ? String(it.new_version) : ""
        var ver = (oldV && newV) ? (oldV + " → " + newV) : (newV || oldV)
        var lvl = it.risk_level ? String(it.risk_level) : "low"
        rows.push({
          name: String(it.name || ""),
          versionText: ver,
          source: it.source ? String(it.source) : "system",
          risky: Boolean(it.risky) || lvl === "high" || lvl === "medium",
          risk_level: lvl,
          risk_reason: it.risk_reason ? String(it.risk_reason) : "",
          reboot_needed: Boolean(it.reboot_needed),
          more: false
        })
      }
      if (ordered.length > limit) {
        rows.push({
          name: "… and " + (ordered.length - limit) + " more",
          versionText: "",
          source: "",
          risky: false,
          risk_level: "low",
          risk_reason: "",
          reboot_needed: false,
          more: true
        })
      }
      return rows
    }
    var fallback = root.cardRows(root.systemItems())
    for (var k = 0; k < fallback.length; k++) {
      var row = fallback[k]
      rows.push({
        name: row.name,
        versionText: row.detail ? row.detail.replace("->", "→") : "",
        source: "system",
        risky: false,
        risk_level: "low",
        risk_reason: "",
        reboot_needed: false,
        more: row.more
      })
    }
    return rows
  }

  function pendingTotalCount() {
    var structured = root.pendingItemsList().length
    if (structured > 0)
      return structured
    return root.systemItems().length
  }

  function riskBadgeLabel(item) {
    var lvl = item.risk_level === "high" ? "High" : "Medium"
    if (item.risk_reason)
      return lvl + " · " + item.risk_reason
    return lvl + " risk"
  }

  function extraCategorySummary() {
    var cats = (root.statusData && root.statusData.categories) ? root.statusData.categories : {}
    var bits = []
    if (cats.mise && cats.mise.length) bits.push(cats.mise.length + " dev tool")
    if (cats.flatpak && cats.flatpak.length) bits.push(cats.flatpak.length + " Flatpak")
    if (cats.snap && cats.snap.length) bits.push(cats.snap.length + " Snap")
    if (cats.firmware && cats.firmware.length) bits.push(cats.firmware.length + " firmware (separate)")
    return bits.length ? ("Also pending: " + bits.join(", ")) : ""
  }

  // --- Post-update health check ---
  function healthResults() {
    var data = root.statusData || {}
    return (data.health_results && data.health_results.length) ? data.health_results : []
  }

  function failedHealthResults() {
    var items = root.healthResults()
    var out = []
    for (var i = 0; i < items.length; i++) {
      if (items[i] && !items[i].ok && !items[i].skipped)
        out.push(items[i])
    }
    return out
  }

  function passedHealthResults() {
    var items = root.healthResults()
    var out = []
    for (var i = 0; i < items.length; i++) {
      if (items[i] && (items[i].ok || items[i].skipped))
        out.push(items[i])
    }
    return out
  }

  function failedUnitsList() {
    var data = root.statusData || {}
    return (data.failed_units && data.failed_units.length) ? data.failed_units : []
  }

  function pacnewFilesList() {
    var data = root.statusData || {}
    return (data.pacnew_files && data.pacnew_files.length) ? data.pacnew_files : []
  }

  function hasHealthReport() {
    return root.healthResults().length > 0 || root.failedUnitsList().length > 0
  }

  function hasFailedHealth() {
    if (!root.hasHealthReport())
      return false
    return root.failedHealthResults().length > 0 || Boolean(root.statusData && root.statusData.label === "Needs attention")
  }

  function healthPassed() {
    return root.hasHealthReport() && !root.hasFailedHealth()
  }

  function healthCheckLabel(name) {
    var key = String(name || "")
    if (key === "network") return "Network"
    if (key === "display") return "Display"
    if (key === "shell") return "Omarchy shell"
    if (key === "audio") return "Audio"
    if (key === "failed_units") return "Systemd units"
    return key ? key.replace(/_/g, " ") : "Check"
  }

  // --- Interrupted-update recovery ---
  function recoveryInfo() {
    var data = root.statusData || {}
    var rec = data.recovery || {}
    return {
      detected: Boolean(rec.detected),
      stuck_phase: rec.stuck_phase ? String(rec.stuck_phase) : "",
      lock_present: Boolean(rec.lock_present),
      pacman_running: Boolean(rec.pacman_running),
      stale_lock: Boolean(rec.stale_lock),
      summary: rec.summary ? String(rec.summary) : "",
      steps: (rec.steps && rec.steps.length) ? rec.steps : []
    }
  }

  function hasRecovery() {
    var data = root.statusData || {}
    return root.recoveryInfo().detected || data.label === "Interrupted"
  }

  function recoverySteps() {
    var steps = root.recoveryInfo().steps
    if (steps.length > 0)
      return steps
    return [
      "Wait for any active pacman process to finish before touching /var/lib/pacman/db.lck",
      "Finish the full upgrade with omarchy update, then verify packages with pacman -Dk",
      "Reset updater state with: omarchy-safe-update recover"
    ]
  }

  function pacmanLockStatusText() {
    var info = root.recoveryInfo()
    if (info.pacman_running)
      return "Pacman lock: live (pacman is running)"
    if (info.stale_lock)
      return "Pacman lock: stale (no pacman running)"
    if (info.lock_present)
      return "Pacman lock: present"
    return "Pacman lock: clear"
  }

  function pacmanLockStatusGlyph() {
    var info = root.recoveryInfo()
    if (info.pacman_running) return "◆"
    if (info.stale_lock) return "▲"
    if (info.lock_present) return "◆"
    return "✓"
  }

  function pacmanLockStatusTone() {
    var info = root.recoveryInfo()
    if (info.pacman_running) return "warning"
    if (info.stale_lock) return "danger"
    if (info.lock_present) return "warning"
    return "ok"
  }

  // --- Empty and error states ---
  function hasErrorState() {
    var data = root.statusData || {}
    var phase = data.phase || ""
    var label = data.label || ""
    return phase === "failed" || label === "Check failed" || label === "Failed" || label === "Stopped" || label === "Status unavailable"
  }

  function errorStateTitle() {
    var data = root.statusData || {}
    var label = data.label ? String(data.label) : ""
    if (label === "Status unavailable") return "Status unavailable"
    if (label === "Check failed") return "Update check failed"
    if (label === "Stopped") return "Update stopped"
    return "Update error"
  }

  function isCheckNeededEmpty() {
    if (root.isInitialLoading() || root.checkRunning || root.hasRecovery() || root.hasBlockingNews() || root.hasErrorState())
      return false
    var data = root.statusData || {}
    return (data.phase || "idle") === "idle" && data.label === "Check needed"
  }

  function isNotCheckedEmpty() {
    if (root.isInitialLoading() || root.checkRunning || root.hasRecovery() || root.hasBlockingNews() || root.hasErrorState() || root.isCheckNeededEmpty())
      return false
    var data = root.statusData || {}
    return (data.phase || "idle") === "idle" && !data.checked
  }

  function isUpToDateEmpty() {
    if (root.isInitialLoading() || root.checkRunning || root.hasRecovery() || root.hasBlockingNews() || root.hasErrorState() || root.isCheckNeededEmpty())
      return false
    var data = root.statusData || {}
    return (data.phase || "idle") === "idle" && Boolean(data.checked) && root.pendingTotalCount() === 0 && root.pluginItems().length === 0 && !root.hasThemeUpdates()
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
    root.noteSettingsResult(exitCode === 0)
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
      root.setActionNote("Check finished.", "check")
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
        root.setActionNote("A terminal opened for the update. Type your password there if Omarchy asks.", "approve")
      else
        root.setActionNote("Could not open a terminal for the update. Run: omarchy-safe-update approve", "approve")
    }
  }

  Process {
    id: ackNewsProcess
    command: ["omarchy-safe-update", "ack-news", "--yes"]
    onExited: function(exitCode) {
      if (!root.ackNewsRunning)
        return
      root.ackNewsRunning = false
      if (exitCode === 0)
        root.setActionNote("Arch news acknowledged.", "news")
      else
        root.setActionNote("Could not acknowledge Arch news. Run: omarchy-safe-update ack-news", "news")
      root.refresh()
    }
    onRunningChanged: {
      if (ackNewsProcess.running)
        return
      Qt.callLater(function() {
        if (ackNewsProcess.running)
          return
        if (root.ackNewsRunning) {
          root.ackNewsRunning = false
          root.setActionNote("Could not acknowledge Arch news. Run: omarchy-safe-update ack-news", "news")
          root.refresh()
        }
      })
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
    running: !root.look().reduced_motion && (root.checkRunning || (root.statusData && root.statusData.phase === "checking"))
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
    property bool alignLeft: false
    property bool showCheck: false
    signal clicked()
    readonly property color accentTone: root.accentColor()
    readonly property bool highContrast: root.look().high_contrast
    readonly property real leftInset: action.alignLeft ? (action.chosen ? 14 : 12) : 12
    readonly property real rightInset: 12
    readonly property real checkExtra: checkGlyph.visible ? (Math.ceil(checkGlyph.implicitWidth) + labelRow.spacing) : 0
    readonly property real maxLabelWidth: Math.max(0, action.width - action.leftInset - action.rightInset - action.checkExtra)
    implicitWidth: Math.max(88, Math.ceil(labelText.implicitWidth) + action.checkExtra + action.leftInset + action.rightInset + 4)
    implicitHeight: Math.max(36, labelText.implicitHeight + 16)
    clip: true
    radius: 8
    opacity: actionEnabled ? 1 : 0.42
    scale: actionMouse.pressed && action.actionEnabled && !root.look().reduced_motion ? 0.985 : 1
    color: {
      if (action.quiet)
        return actionMouse.containsMouse && actionEnabled ? Qt.rgba(Commons.Color.foreground.r, Commons.Color.foreground.g, Commons.Color.foreground.b, 0.12) : "transparent"
      if (action.primary && actionEnabled)
        return Qt.rgba(action.accentTone.r, action.accentTone.g, action.accentTone.b, actionMouse.pressed ? 0.42 : (actionMouse.containsMouse ? 0.34 : (highContrast ? 0.30 : 0.22)))
      if (action.chosen)
        return Qt.rgba(action.accentTone.r, action.accentTone.g, action.accentTone.b, actionMouse.containsMouse && actionEnabled ? 0.28 : (highContrast ? 0.26 : 0.18))
      return actionMouse.containsMouse && actionEnabled
        ? Qt.rgba(Commons.Color.foreground.r, Commons.Color.foreground.g, Commons.Color.foreground.b, highContrast ? 0.18 : 0.11)
        : Qt.rgba(Commons.Color.foreground.r, Commons.Color.foreground.g, Commons.Color.foreground.b, highContrast ? 0.09 : 0.045)
    }
    border.width: action.quiet ? 0 : ((action.primary && actionEnabled) || action.chosen ? (highContrast ? 2 : 1) : 1)
    border.color: {
      if ((action.primary && actionEnabled) || action.chosen)
        return action.accentTone
      if (actionMouse.containsMouse && actionEnabled)
        return Qt.rgba(Commons.Color.foreground.r, Commons.Color.foreground.g, Commons.Color.foreground.b, highContrast ? 0.65 : 0.32)
      return root.surfaceBorder()
    }
    Behavior on color { ColorAnimation { duration: root.look().reduced_motion ? 0 : Style.duration(120) } }
    Behavior on scale { NumberAnimation { duration: root.look().reduced_motion ? 0 : Style.duration(100) } }
    Rectangle {
      visible: action.alignLeft && action.chosen && !action.quiet
      anchors.left: parent.left
      anchors.leftMargin: 4
      anchors.verticalCenter: parent.verticalCenter
      width: 3
      height: parent.height - 14
      radius: 2
      color: action.accentTone
    }
    Row {
      id: labelRow
      anchors.verticalCenter: parent.verticalCenter
      anchors.left: action.alignLeft ? parent.left : undefined
      anchors.leftMargin: action.alignLeft ? action.leftInset : 0
      anchors.horizontalCenter: action.alignLeft ? undefined : parent.horizontalCenter
      spacing: 6
      Text {
        id: checkGlyph
        visible: action.showCheck && action.chosen
        textFormat: Text.PlainText
        text: "✓"
        color: action.highContrast ? root.primaryTextColor() : action.accentTone
        font.family: Style.font.family
        font.pixelSize: root.smallSize()
        font.bold: true
        anchors.verticalCenter: parent.verticalCenter
      }
      Text {
        id: labelText
        width: Math.min(Math.ceil(implicitWidth), action.maxLabelWidth)
        text: action.label
        textFormat: Text.PlainText
        color: action.quiet ? root.secondaryTextColor() : root.primaryTextColor()
        font.family: Style.font.family
        font.pixelSize: root.bodySize()
        font.bold: (action.primary && action.actionEnabled) || action.chosen
        font.underline: action.quiet && actionMouse.containsMouse && action.actionEnabled
        elide: Text.ElideRight
        anchors.verticalCenter: parent.verticalCenter
      }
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

  component StatusBadge: Rectangle {
    id: badge
    property string glyph: ""
    property string label: ""
    property string tone: "info"
    property real maxWidth: 0
    readonly property color tint: root.toneColor(badge.tone)
    readonly property bool highContrast: root.look().high_contrast
    radius: 999
    clip: true
    readonly property real naturalWidth: Math.ceil((badgeGlyph.visible ? badgeGlyph.implicitWidth + 5 : 0) + badgeLabel.implicitWidth) + 16
    implicitWidth: badge.maxWidth > 0 ? Math.min(naturalWidth, badge.maxWidth) : naturalWidth
    implicitHeight: Math.max(badgeGlyph.visible ? badgeGlyph.implicitHeight : 0, badgeLabel.implicitHeight) + 6
    width: implicitWidth
    height: implicitHeight
    color: Qt.rgba(tint.r, tint.g, tint.b, highContrast ? 0.26 : 0.14)
    border.width: highContrast ? 1.5 : 1
    border.color: Qt.rgba(tint.r, tint.g, tint.b, highContrast ? 0.90 : 0.55)
    Text {
      id: badgeGlyph
      visible: badge.glyph !== ""
      anchors.left: parent.left
      anchors.leftMargin: 8
      anchors.verticalCenter: parent.verticalCenter
      textFormat: Text.PlainText
      text: badge.glyph
      color: badge.highContrast ? root.primaryTextColor() : badge.tint
      font.family: Style.font.family
      font.pixelSize: root.smallSize()
      font.bold: true
    }
    Text {
      id: badgeLabel
      anchors.left: badgeGlyph.visible ? badgeGlyph.right : parent.left
      anchors.leftMargin: badgeGlyph.visible ? 5 : 8
      anchors.right: parent.right
      anchors.rightMargin: 8
      anchors.verticalCenter: parent.verticalCenter
      textFormat: Text.PlainText
      text: badge.label
      color: root.primaryTextColor()
      font.family: Style.font.family
      font.pixelSize: root.smallSize()
      font.bold: true
      elide: Text.ElideRight
    }
  }

  component UpdateCard: Rectangle {
    id: card
    property string heading: ""
    property var items: []
    property string emptyText: ""
    readonly property var rows: root.cardRows(card.items)
    readonly property bool hasItems: card.items && card.items.length > 0
    width: parent.width
    radius: 10
    color: root.surfaceFill()
    border.width: root.look().high_contrast ? 1.5 : 1
    border.color: root.surfaceBorder()
    implicitHeight: cardColumn.implicitHeight + 22
    height: visible ? implicitHeight : 0
    Column {
      id: cardColumn
      anchors.left: parent.left
      anchors.right: parent.right
      anchors.top: parent.top
      anchors.leftMargin: 14
      anchors.rightMargin: 14
      anchors.topMargin: 11
      spacing: 8
      Item {
        width: parent.width
        implicitHeight: Math.max(cardTitle.implicitHeight, countBadge.implicitHeight)
        height: implicitHeight
        Text {
          id: cardTitle
          anchors.left: parent.left
          anchors.right: countBadge.left
          anchors.rightMargin: 10
          anchors.verticalCenter: parent.verticalCenter
          textFormat: Text.PlainText
          text: card.heading
          color: root.primaryTextColor()
          font.family: Style.font.family
          font.pixelSize: root.bodySize()
          font.bold: true
          elide: Text.ElideRight
        }
        Rectangle {
          id: countBadge
          anchors.right: parent.right
          anchors.verticalCenter: parent.verticalCenter
          radius: 999
          implicitWidth: countText.implicitWidth + 14
          implicitHeight: countText.implicitHeight + 6
          width: implicitWidth
          height: implicitHeight
          color: card.hasItems
            ? Qt.rgba(root.accentColor().r, root.accentColor().g, root.accentColor().b, root.look().high_contrast ? 0.28 : 0.16)
            : Qt.rgba(Commons.Color.foreground.r, Commons.Color.foreground.g, Commons.Color.foreground.b, root.look().high_contrast ? 0.14 : 0.07)
          border.width: 1
          border.color: card.hasItems ? root.accentColor() : root.surfaceBorder()
          Text {
            id: countText
            anchors.centerIn: parent
            textFormat: Text.PlainText
            text: card.hasItems ? (card.items.length + " waiting") : "None"
            color: card.hasItems ? (root.look().high_contrast ? root.primaryTextColor() : root.accentColor()) : root.secondaryTextColor()
            font.family: Style.font.family
            font.pixelSize: root.smallSize()
            font.bold: card.hasItems
          }
        }
      }
      Rectangle {
        visible: card.hasItems
        width: parent.width
        height: 1
        color: root.dividerColor()
      }
      Text {
        visible: !card.hasItems
        textFormat: Text.PlainText
        text: card.emptyText
        color: root.secondaryTextColor()
        font.family: Style.font.family
        font.pixelSize: root.bodySize()
        width: parent.width
        wrapMode: Text.Wrap
      }
      Column {
        visible: card.hasItems
        width: parent.width
        spacing: 5
        Repeater {
          model: card.rows
          Column {
            id: pkgRow
            width: parent.width
            spacing: 2
            TextMetrics {
              id: nameMeasure
              font.family: Style.font.family
              font.pixelSize: root.bodySize()
              font.bold: !modelData.more && modelData.detail !== ""
              text: modelData.name
            }
            TextMetrics {
              id: detailMeasure
              font.family: Style.font.family
              font.pixelSize: root.smallSize()
              text: modelData.detail
            }
            readonly property bool stacked: modelData.detail !== "" && (nameMeasure.advanceWidth + detailMeasure.advanceWidth + 20 > pkgRow.width)
            Item {
              width: parent.width
              implicitHeight: Math.max(pkgName.implicitHeight, pkgDetailInline.visible ? pkgDetailInline.implicitHeight : 0)
              height: implicitHeight
              Text {
                id: pkgName
                anchors.left: parent.left
                anchors.right: pkgDetailInline.visible ? pkgDetailInline.left : parent.right
                anchors.rightMargin: pkgDetailInline.visible ? 12 : 0
                anchors.top: parent.top
                textFormat: Text.PlainText
                text: modelData.name
                color: modelData.more ? root.secondaryTextColor() : root.primaryTextColor()
                font.family: Style.font.family
                font.pixelSize: root.bodySize()
                font.bold: !modelData.more && modelData.detail !== ""
                wrapMode: Text.Wrap
              }
              Text {
                id: pkgDetailInline
                visible: modelData.detail !== "" && !pkgRow.stacked
                anchors.right: parent.right
                anchors.verticalCenter: pkgName.verticalCenter
                textFormat: Text.PlainText
                text: modelData.detail
                color: root.secondaryTextColor()
                font.family: Style.font.family
                font.pixelSize: root.smallSize()
              }
            }
            Text {
              visible: modelData.detail !== "" && pkgRow.stacked
              width: parent.width
              textFormat: Text.PlainText
              text: modelData.detail
              color: root.secondaryTextColor()
              font.family: Style.font.family
              font.pixelSize: root.smallSize()
              wrapMode: Text.Wrap
            }
          }
        }
      }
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
        implicitHeight: 58
        height: implicitHeight

        Rectangle {
          anchors.fill: parent
          color: root.subtleSurfaceFill()
        }

        Row {
          anchors.left: parent.left
          anchors.leftMargin: 18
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
            color: root.primaryTextColor()
            font.family: Style.font.family
            font.pixelSize: root.titleSize()
            font.bold: true
            anchors.verticalCenter: parent.verticalCenter
          }
        }

        Rectangle {
          anchors.right: parent.right
          anchors.rightMargin: 18
          anchors.verticalCenter: parent.verticalCenter
          radius: 999
          implicitWidth: modeBadgeRow.implicitWidth + 18
          implicitHeight: modeBadgeRow.implicitHeight + 8
          width: implicitWidth
          height: implicitHeight
          color: root.surfaceFill()
          border.width: 1
          border.color: root.surfaceBorder()
          Row {
            id: modeBadgeRow
            anchors.centerIn: parent
            spacing: 6
            Text {
              textFormat: Text.PlainText
              text: "Mode:"
              color: root.secondaryTextColor()
              font.family: Style.font.family
              font.pixelSize: root.smallSize()
            }
            Text {
              textFormat: Text.PlainText
              text: root.modeLabel()
              color: root.primaryTextColor()
              font.family: Style.font.family
              font.pixelSize: root.smallSize()
              font.bold: true
            }
          }
        }

        Rectangle {
          anchors.left: parent.left
          anchors.right: parent.right
          anchors.bottom: parent.bottom
          height: 1
          color: root.dividerColor()
        }

        MouseArea {
          anchors.fill: parent
          cursorShape: Qt.SizeAllCursor
          onPressed: statusWindow.startSystemMove()
        }
      }

      Rectangle {
        id: sidebarBackdrop
        anchors.left: parent.left
        anchors.right: paneDivider.left
        anchors.top: headerBar.bottom
        anchors.bottom: parent.bottom
        color: root.subtleSurfaceFill()
      }

      Column {
        id: buttonColumn
        anchors.left: parent.left
        anchors.top: headerBar.bottom
        anchors.bottom: parent.bottom
        anchors.leftMargin: 16
        anchors.topMargin: 14
        anchors.bottomMargin: 16
        width: 196
        spacing: 8
        ActionButton {
          width: parent.width
          alignLeft: true
          label: "Check"
          onClicked: root.startCheck()
        }
        ActionButton {
          width: parent.width
          alignLeft: true
          label: "Update / Approve"
          primary: true
          actionEnabled: root.canApprove()
          onClicked: {
            var token = root.beginViewChange()
            root.settingsOpen = false
            root.helpOpen = false
            root.confirming = true
            root.leaveView(token)
          }
        }
        Rectangle {
          width: parent.width
          height: 1
          color: root.dividerColor()
        }
        ActionButton {
          width: parent.width
          alignLeft: true
          label: "Settings"
          chosen: root.settingsOpen
          onClicked: {
            var token = root.beginViewChange()
            root.confirming = false
            root.helpOpen = false
            root.settingsOpen = !root.settingsOpen
            root.leaveView(token)
          }
        }
        ActionButton {
          width: parent.width
          alignLeft: true
          label: "Help"
          chosen: root.helpOpen
          onClicked: {
            var token = root.beginViewChange()
            root.confirming = false
            root.settingsOpen = false
            root.helpOpen = !root.helpOpen
            root.leaveView(token)
          }
        }
        Rectangle {
          width: parent.width
          height: 1
          color: root.dividerColor()
        }
        ActionButton {
          width: parent.width
          alignLeft: true
          label: "Close"
          onClicked: root.close()
        }
        ActionButton {
          width: parent.width
          alignLeft: true
          label: "Quit"
          quiet: true
          onClicked: root.close()
        }
      }

      Rectangle {
        id: paneDivider
        anchors.left: buttonColumn.right
        anchors.leftMargin: 14
        anchors.top: headerBar.bottom
        anchors.bottom: parent.bottom
        width: 1
        color: root.dividerColor()
      }

      Flickable {
        id: scroller
        anchors.left: paneDivider.right
        anchors.right: parent.right
        anchors.top: headerBar.bottom
        anchors.bottom: parent.bottom
        anchors.leftMargin: 18
        anchors.rightMargin: 20
        anchors.topMargin: 12
        contentWidth: width
        contentHeight: column.implicitHeight + 24
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        function clampScroll() {
          var maxY = Math.max(0, contentHeight - height)
          if (contentY > maxY)
            contentY = maxY
          else if (contentY < 0)
            contentY = 0
        }
        onContentHeightChanged: clampScroll()
        onHeightChanged: clampScroll()
        onContentYChanged: root.markActionNoteSeen()
        Connections {
          target: scroller
          function onHeightChanged() { Qt.callLater(root.markActionNoteSeen) }
        }

        Column {
          id: column
          width: scroller.width
          spacing: 10

          Rectangle {
            id: statusHero
            visible: !root.settingsOpen && !root.helpOpen
            width: parent.width
            radius: 10
            color: root.surfaceFill()
            border.width: root.look().high_contrast ? 1.5 : 1
            border.color: root.look().high_contrast ? root.surfaceBorder() : Qt.rgba(root.statusColor().r, root.statusColor().g, root.statusColor().b, 0.34)
            implicitHeight: heroColumn.implicitHeight + 20
            height: visible ? implicitHeight : 0

            Rectangle {
              anchors.left: parent.left
              anchors.leftMargin: 5
              anchors.top: parent.top
              anchors.topMargin: 10
              anchors.bottom: parent.bottom
              anchors.bottomMargin: 10
              width: 3
              radius: 2
              color: root.statusColor()
            }

            Column {
              id: heroColumn
              anchors.left: parent.left
              anchors.right: parent.right
              anchors.top: parent.top
              anchors.leftMargin: 18
              anchors.rightMargin: 14
              anchors.topMargin: 10
              spacing: 5

              Row {
                width: parent.width
                spacing: 10
                Text {
                  id: heroGlyph
                  textFormat: Text.PlainText
                  text: root.iconGlyph()
                  color: root.statusColor()
                  font.family: Style.font.family
                  font.pixelSize: root.titleSize()
                  font.bold: true
                  anchors.verticalCenter: parent.verticalCenter
                  SequentialAnimation on opacity {
                    running: !root.look().reduced_motion && root.isLoadingActivity()
                    loops: Animation.Infinite
                    NumberAnimation { from: 1.0; to: 0.35; duration: 650 }
                    NumberAnimation { from: 0.35; to: 1.0; duration: 650 }
                    onStopped: heroGlyph.opacity = 1.0
                  }
                }
                Text {
                  textFormat: Text.PlainText
                  text: root.statusTitle()
                  color: root.headlineColor()
                  font.family: Style.font.family
                  font.pixelSize: root.titleSize()
                  font.bold: true
                  width: parent.width - 36
                  wrapMode: Text.Wrap
                  anchors.verticalCenter: parent.verticalCenter
                }
              }

              Flow {
                visible: root.rebootRequired() || root.isLoadingActivity()
                width: parent.width
                spacing: 6
                StatusBadge {
                  id: heroRebootBadge
                  visible: root.rebootRequired()
                  glyph: "↻"
                  label: "Reboot required"
                  tone: "warning"
                  maxWidth: parent.width
                }
                StatusBadge {
                  id: heroLoadingBadge
                  visible: root.isLoadingActivity()
                  glyph: "●"
                  label: root.isInitialLoading() ? "Loading" : "Working"
                  tone: "info"
                  maxWidth: parent.width
                }
              }

              Text {
                textFormat: Text.PlainText
                text: root.lastCheckedText()
                color: root.secondaryTextColor()
                font.family: Style.font.family
                font.pixelSize: root.smallSize()
                width: parent.width
                wrapMode: Text.Wrap
              }

              Text {
                visible: Boolean(root.statusData && root.statusData.detail)
                textFormat: Text.PlainText
                text: root.statusData && root.statusData.detail ? root.statusData.detail : ""
                color: root.primaryTextColor()
                font.family: Style.font.family
                font.pixelSize: root.bodySize()
                lineHeight: 1.3
                width: parent.width
                wrapMode: Text.Wrap
              }
            }
          }

          Rectangle {
            visible: root.confirming && !root.settingsOpen && !root.helpOpen
            width: parent.width
            radius: 10
            color: Qt.rgba(root.accentColor().r, root.accentColor().g, root.accentColor().b, root.look().high_contrast ? 0.16 : 0.09)
            border.width: root.look().high_contrast ? 2 : 1
            border.color: root.accentColor()
            implicitHeight: confirmColumn.implicitHeight + 24
            height: visible ? implicitHeight : 0
            Column {
              id: confirmColumn
              anchors.left: parent.left
              anchors.right: parent.right
              anchors.top: parent.top
              anchors.margins: 12
              spacing: 10
              Text {
                textFormat: Text.PlainText
                text: "Approve these updates? Omarchy will ask for your password in its own window."
                color: root.primaryTextColor()
                font.family: Style.font.family
                font.pixelSize: root.bodySize()
                font.bold: true
                lineHeight: 1.3
                width: parent.width
                wrapMode: Text.Wrap
              }
              Text {
                visible: root.rebootRequired()
                textFormat: Text.PlainText
                text: "↻ A restart will be needed after this update finishes."
                color: root.toneTextColor("warning")
                font.family: Style.font.family
                font.pixelSize: root.smallSize()
                font.bold: true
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
          }

          // --- Interrupted-update recovery card ---
          Rectangle {
            id: recoveryCard
            visible: root.hasRecovery() && !root.settingsOpen && !root.helpOpen
            width: parent.width
            radius: 10
            readonly property color cardTone: root.toneColor("danger")
            color: Qt.rgba(cardTone.r, cardTone.g, cardTone.b, root.look().high_contrast ? 0.16 : 0.08)
            border.width: root.look().high_contrast ? 2 : 1
            border.color: Qt.rgba(cardTone.r, cardTone.g, cardTone.b, root.look().high_contrast ? 0.90 : 0.55)
            implicitHeight: recoveryColumn.implicitHeight + 22
            height: visible ? implicitHeight : 0

            Rectangle {
              anchors.left: parent.left
              anchors.leftMargin: 5
              anchors.top: parent.top
              anchors.topMargin: 10
              anchors.bottom: parent.bottom
              anchors.bottomMargin: 10
              width: 3
              radius: 2
              color: recoveryCard.cardTone
            }

            Column {
              id: recoveryColumn
              anchors.left: parent.left
              anchors.right: parent.right
              anchors.top: parent.top
              anchors.leftMargin: 18
              anchors.rightMargin: 14
              anchors.topMargin: 11
              spacing: 8

              Flow {
                width: parent.width
                spacing: 8
                Text {
                  textFormat: Text.PlainText
                  text: "■ Interrupted update — recovery needed"
                  color: root.toneTextColor("danger")
                  font.family: Style.font.family
                  font.pixelSize: root.bodySize()
                  font.bold: true
                  width: Math.min(Math.ceil(implicitWidth), parent.width)
                  wrapMode: Text.Wrap
                }
                StatusBadge {
                  visible: root.recoveryInfo().stuck_phase !== ""
                  glyph: "!"
                  label: "Stopped in " + root.recoveryInfo().stuck_phase
                  tone: "danger"
                  maxWidth: parent.width
                }
              }

              Flow {
                width: parent.width
                spacing: 6
                StatusBadge {
                  id: pacmanLockBadge
                  glyph: root.pacmanLockStatusGlyph()
                  label: root.pacmanLockStatusText()
                  tone: root.pacmanLockStatusTone()
                  maxWidth: parent.width
                }
              }

              Text {
                visible: root.recoveryInfo().summary !== ""
                textFormat: Text.PlainText
                text: root.recoveryInfo().summary
                color: root.primaryTextColor()
                font.family: Style.font.family
                font.pixelSize: root.bodySize()
                lineHeight: 1.3
                width: parent.width
                wrapMode: Text.Wrap
              }

              Rectangle {
                width: parent.width
                height: 1
                color: root.dividerColor()
              }

              Column {
                width: parent.width
                spacing: 5
                Text {
                  textFormat: Text.PlainText
                  text: "Safe recovery steps"
                  color: root.secondaryTextColor()
                  font.family: Style.font.family
                  font.pixelSize: root.smallSize()
                  font.bold: true
                  width: parent.width
                }
                Repeater {
                  model: root.recoverySteps()
                  Text {
                    textFormat: Text.PlainText
                    text: (index + 1) + ". " + String(modelData)
                    color: root.primaryTextColor()
                    font.family: Style.font.family
                    font.pixelSize: root.smallSize()
                    lineHeight: 1.32
                    width: parent.width
                    wrapMode: Text.Wrap
                  }
                }
              }

              Rectangle {
                width: parent.width
                radius: 8
                color: root.subtleSurfaceFill()
                border.width: 1
                border.color: root.surfaceBorder()
                implicitHeight: recoveryGuardText.implicitHeight + 14
                height: implicitHeight
                Text {
                  id: recoveryGuardText
                  anchors.left: parent.left
                  anchors.right: parent.right
                  anchors.verticalCenter: parent.verticalCenter
                  anchors.leftMargin: 10
                  anchors.rightMargin: 10
                  textFormat: Text.PlainText
                  text: "Safe Update never deletes /var/lib/pacman/db.lck automatically. Check whether pacman is running first, then run omarchy-safe-update recover in a terminal."
                  color: root.secondaryTextColor()
                  font.family: Style.font.family
                  font.pixelSize: root.smallSize()
                  lineHeight: 1.28
                  wrapMode: Text.Wrap
                }
              }
            }
          }

          // --- Check / status error state card ---
          Rectangle {
            id: errorStateCard
            visible: root.hasErrorState() && !root.hasRecovery() && !root.hasFailedHealth() && !root.settingsOpen && !root.helpOpen
            width: parent.width
            radius: 10
            readonly property color cardTone: root.toneColor("danger")
            color: Qt.rgba(cardTone.r, cardTone.g, cardTone.b, root.look().high_contrast ? 0.14 : 0.07)
            border.width: root.look().high_contrast ? 2 : 1
            border.color: Qt.rgba(cardTone.r, cardTone.g, cardTone.b, root.look().high_contrast ? 0.85 : 0.50)
            implicitHeight: errorStateCol.implicitHeight + 22
            height: visible ? implicitHeight : 0

            Rectangle {
              anchors.left: parent.left
              anchors.leftMargin: 5
              anchors.top: parent.top
              anchors.topMargin: 10
              anchors.bottom: parent.bottom
              anchors.bottomMargin: 10
              width: 3
              radius: 2
              color: errorStateCard.cardTone
            }

            Column {
              id: errorStateCol
              anchors.left: parent.left
              anchors.right: parent.right
              anchors.top: parent.top
              anchors.leftMargin: 18
              anchors.rightMargin: 14
              anchors.topMargin: 11
              spacing: 8

              Flow {
                width: parent.width
                spacing: 8
                StatusBadge {
                  glyph: "■"
                  label: root.errorStateTitle()
                  tone: "danger"
                  maxWidth: parent.width
                }
              }

              Text {
                textFormat: Text.PlainText
                text: (root.statusData && root.statusData.detail) ? String(root.statusData.detail) : "The updater reported an error."
                color: root.primaryTextColor()
                font.family: Style.font.family
                font.pixelSize: root.bodySize()
                lineHeight: 1.3
                width: parent.width
                wrapMode: Text.Wrap
              }

              Flow {
                width: parent.width
                spacing: 8
                ActionButton {
                  label: "Retry check"
                  primary: true
                  actionEnabled: !root.checkRunning
                  onClicked: root.startCheck()
                }
              }
            }
          }

          // --- Arch news gate: blocking manual-intervention posts ---
          Rectangle {
            id: archNewsBlockingCard
            visible: root.hasBlockingNews() && !root.settingsOpen && !root.helpOpen
            width: parent.width
            radius: 10
            readonly property color cardTone: root.toneColor("danger")
            color: Qt.rgba(cardTone.r, cardTone.g, cardTone.b, root.look().high_contrast ? 0.16 : 0.08)
            border.width: root.look().high_contrast ? 2 : 1
            border.color: Qt.rgba(cardTone.r, cardTone.g, cardTone.b, root.look().high_contrast ? 0.90 : 0.55)
            implicitHeight: archNewsBlockCol.implicitHeight + 22
            height: visible ? implicitHeight : 0

            Rectangle {
              anchors.left: parent.left
              anchors.leftMargin: 5
              anchors.top: parent.top
              anchors.topMargin: 10
              anchors.bottom: parent.bottom
              anchors.bottomMargin: 10
              width: 3
              radius: 2
              color: archNewsBlockingCard.cardTone
            }

            Column {
              id: archNewsBlockCol
              anchors.left: parent.left
              anchors.right: parent.right
              anchors.top: parent.top
              anchors.leftMargin: 18
              anchors.rightMargin: 14
              anchors.topMargin: 11
              spacing: 8

              Flow {
                width: parent.width
                spacing: 8
                Text {
                  textFormat: Text.PlainText
                  text: "■ Arch news gate"
                  color: root.toneTextColor("danger")
                  font.family: Style.font.family
                  font.pixelSize: root.bodySize()
                  font.bold: true
                  width: Math.min(Math.ceil(implicitWidth), parent.width)
                  wrapMode: Text.Wrap
                }
                StatusBadge {
                  glyph: "!"
                  label: Math.max(1, root.blockingNewsItems().length) + " manual intervention"
                  tone: "danger"
                  maxWidth: parent.width
                }
              }

              Text {
                textFormat: Text.PlainText
                text: "Approval is paused until you read these Arch Linux news posts and acknowledge them."
                color: root.secondaryTextColor()
                font.family: Style.font.family
                font.pixelSize: root.smallSize()
                lineHeight: 1.28
                width: parent.width
                wrapMode: Text.Wrap
              }

              Repeater {
                model: root.blockingNewsItems()
                Rectangle {
                  width: archNewsBlockCol.width
                  radius: 8
                  color: root.subtleSurfaceFill()
                  border.width: 1
                  border.color: root.surfaceBorder()
                  implicitHeight: newsItemCol.implicitHeight + 16
                  height: implicitHeight
                  Column {
                    id: newsItemCol
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.leftMargin: 11
                    anchors.rightMargin: 11
                    anchors.topMargin: 8
                    spacing: 4
                    Text {
                      textFormat: Text.PlainText
                      text: String(modelData.title || "Arch news post")
                      color: root.primaryTextColor()
                      font.family: Style.font.family
                      font.pixelSize: root.bodySize()
                      font.bold: true
                      width: parent.width
                      wrapMode: Text.Wrap
                    }
                    Text {
                      visible: root.formatShortDate(modelData.published) !== ""
                      textFormat: Text.PlainText
                      text: "Published: " + root.formatShortDate(modelData.published)
                      color: root.secondaryTextColor()
                      font.family: Style.font.family
                      font.pixelSize: root.smallSize()
                      width: parent.width
                      wrapMode: Text.Wrap
                    }
                    Text {
                      visible: Boolean(modelData.summary)
                      textFormat: Text.PlainText
                      text: String(modelData.summary || "")
                      color: root.primaryTextColor()
                      font.family: Style.font.family
                      font.pixelSize: root.smallSize()
                      lineHeight: 1.3
                      width: parent.width
                      wrapMode: Text.Wrap
                      maximumLineCount: 4
                      elide: Text.ElideRight
                    }
                    ActionButton {
                      visible: root.safeExternalLink(modelData.link) !== ""
                      width: Math.min(implicitWidth, parent.width)
                      quiet: true
                      label: "Read full post ↗"
                      onClicked: {
                        var safeUrl = root.safeExternalLink(modelData.link)
                        if (safeUrl)
                          Qt.openUrlExternally(safeUrl)
                      }
                    }
                  }
                }
              }

              Flow {
                visible: !root.confirmingAckNews
                width: parent.width
                spacing: 8
                ActionButton {
                  id: ackNewsBtn
                  width: Math.min(implicitWidth, parent.width)
                  label: root.ackNewsRunning ? "Acknowledging…" : "Acknowledge news"
                  primary: true
                  actionEnabled: !root.ackNewsRunning
                  onClicked: root.confirmingAckNews = true
                }
              }

              Column {
                visible: root.confirmingAckNews
                width: parent.width
                spacing: 8
                Text {
                  textFormat: Text.PlainText
                  text: "Confirm you have read the Arch news post(s) and completed any required manual steps?"
                  color: root.primaryTextColor()
                  font.family: Style.font.family
                  font.pixelSize: root.smallSize()
                  font.bold: true
                  width: parent.width
                  wrapMode: Text.Wrap
                }
                Flow {
                  width: parent.width
                  spacing: 8
                  ActionButton {
                    id: confirmAckNewsBtn
                    width: Math.min(implicitWidth, parent.width)
                    label: "Confirm acknowledge"
                    primary: true
                    actionEnabled: !root.ackNewsRunning
                    onClicked: {
                      root.confirmingAckNews = false
                      root.ackNewsRunning = true
                      ackNewsProcess.running = true
                    }
                  }
                  ActionButton {
                    label: "Cancel"
                    onClicked: root.confirmingAckNews = false
                  }
                }
              }
            }
          }

          // --- Arch news gate: offline / unreachable warning banner ---
          Rectangle {
            id: archNewsOfflineCard
            visible: root.hasOfflineNews() && !root.settingsOpen && !root.helpOpen
            width: parent.width
            radius: 10
            readonly property color cardTone: root.toneColor("warning")
            color: Qt.rgba(cardTone.r, cardTone.g, cardTone.b, root.look().high_contrast ? 0.16 : 0.08)
            border.width: root.look().high_contrast ? 2 : 1
            border.color: Qt.rgba(cardTone.r, cardTone.g, cardTone.b, root.look().high_contrast ? 0.88 : 0.52)
            implicitHeight: archNewsOfflineCol.implicitHeight + 20
            height: visible ? implicitHeight : 0

            Rectangle {
              anchors.left: parent.left
              anchors.leftMargin: 5
              anchors.top: parent.top
              anchors.topMargin: 9
              anchors.bottom: parent.bottom
              anchors.bottomMargin: 9
              width: 3
              radius: 2
              color: archNewsOfflineCard.cardTone
            }

            Column {
              id: archNewsOfflineCol
              anchors.left: parent.left
              anchors.right: parent.right
              anchors.top: parent.top
              anchors.leftMargin: 18
              anchors.rightMargin: 14
              anchors.topMargin: 10
              spacing: 7

              Flow {
                width: parent.width
                spacing: 8
                StatusBadge {
                  glyph: "◆"
                  label: "Arch news unreachable"
                  tone: "warning"
                  maxWidth: parent.width
                }
              }

              Text {
                textFormat: Text.PlainText
                text: root.archNewsWarningText()
                color: root.primaryTextColor()
                font.family: Style.font.family
                font.pixelSize: root.smallSize()
                lineHeight: 1.3
                width: parent.width
                wrapMode: Text.Wrap
              }

              ActionButton {
                width: Math.min(implicitWidth, parent.width)
                quiet: true
                label: "Open archlinux.org/news ↗"
                onClicked: Qt.openUrlExternally("https://archlinux.org/news/")
              }
            }
          }

          // --- Arch news gate: subtle acknowledged confirmation row ---
          Rectangle {
            id: archNewsAckRow
            visible: root.hasAcknowledgedNews() && !root.settingsOpen && !root.helpOpen
            width: parent.width
            radius: 10
            color: root.subtleSurfaceFill()
            border.width: root.look().high_contrast ? 1.5 : 1
            border.color: root.surfaceBorder()
            implicitHeight: archNewsAckFlow.implicitHeight + 16
            height: visible ? implicitHeight : 0

            Flow {
              id: archNewsAckFlow
              anchors.left: parent.left
              anchors.right: parent.right
              anchors.verticalCenter: parent.verticalCenter
              anchors.leftMargin: 12
              anchors.rightMargin: 12
              spacing: 8
              StatusBadge {
                glyph: "✓"
                label: "Arch news acknowledged"
                tone: "ok"
                maxWidth: parent.width
              }
              Text {
                textFormat: Text.PlainText
                text: root.acknowledgedNewsSummary()
                color: root.secondaryTextColor()
                font.family: Style.font.family
                font.pixelSize: root.smallSize()
                topPadding: 3
                width: Math.min(Math.ceil(implicitWidth), parent.width)
                wrapMode: Text.Wrap
              }
            }
          }

          // --- Pre-flight checks card ---
          Rectangle {
            id: preflightCard
            visible: root.hasPreflight() && !root.settingsOpen && !root.helpOpen
            width: parent.width
            radius: 10
            readonly property color failTone: root.toneColor(root.preflightHasBlocking() ? "danger" : "warning")
            color: root.preflightAllOk()
              ? root.surfaceFill()
              : Qt.rgba(failTone.r, failTone.g, failTone.b, root.look().high_contrast ? 0.14 : 0.07)
            border.width: root.look().high_contrast ? 1.5 : 1
            border.color: root.preflightAllOk()
              ? root.surfaceBorder()
              : Qt.rgba(failTone.r, failTone.g, failTone.b, root.look().high_contrast ? 0.88 : 0.50)
            implicitHeight: preflightCol.implicitHeight + 22
            height: visible ? implicitHeight : 0

            Rectangle {
              visible: !root.preflightAllOk()
              anchors.left: parent.left
              anchors.leftMargin: 5
              anchors.top: parent.top
              anchors.topMargin: 10
              anchors.bottom: parent.bottom
              anchors.bottomMargin: 10
              width: 3
              radius: 2
              color: preflightCard.failTone
            }

            Column {
              id: preflightCol
              anchors.left: parent.left
              anchors.right: parent.right
              anchors.top: parent.top
              anchors.leftMargin: root.preflightAllOk() ? 14 : 18
              anchors.rightMargin: 14
              anchors.topMargin: 11
              spacing: 8

              Flow {
                width: parent.width
                spacing: 8
                Text {
                  textFormat: Text.PlainText
                  text: "Pre-flight checks"
                  color: root.primaryTextColor()
                  font.family: Style.font.family
                  font.pixelSize: root.bodySize()
                  font.bold: true
                  width: Math.min(Math.ceil(implicitWidth), parent.width)
                  wrapMode: Text.Wrap
                }
                StatusBadge {
                  glyph: root.preflightAllOk() ? "✓" : (root.preflightHasBlocking() ? "■" : "◆")
                  label: root.preflightAllOk()
                    ? "All passed"
                    : (root.preflightFailingItems().length + (root.preflightHasBlocking() ? " blocked" : " warning"))
                  tone: root.preflightAllOk() ? "ok" : (root.preflightHasBlocking() ? "danger" : "warning")
                  maxWidth: parent.width
                }
                StatusBadge {
                  visible: root.snapshotBadgeInfo().visible
                  glyph: root.snapshotBadgeInfo().glyph
                  label: root.snapshotBadgeInfo().label
                  tone: root.snapshotBadgeInfo().tone
                  maxWidth: parent.width
                }
              }

              // Failing / blocked pre-flight checks with icon + label + actionable reason
              Column {
                visible: root.preflightFailingItems().length > 0
                width: parent.width
                spacing: 6
                Repeater {
                  model: root.preflightFailingItems()
                  Rectangle {
                    width: preflightCol.width
                    radius: 8
                    color: root.subtleSurfaceFill()
                    border.width: 1
                    border.color: root.surfaceBorder()
                    implicitHeight: pfFailRowCol.implicitHeight + 14
                    height: implicitHeight
                    Column {
                      id: pfFailRowCol
                      anchors.left: parent.left
                      anchors.right: parent.right
                      anchors.top: parent.top
                      anchors.leftMargin: 10
                      anchors.rightMargin: 10
                      anchors.topMargin: 7
                      spacing: 4
                      Flow {
                        width: parent.width
                        spacing: 6
                        StatusBadge {
                          glyph: modelData.blocking ? "■" : "◆"
                          label: root.preflightLabel(modelData.name) + (modelData.blocking ? " · Blocked" : " · Warning")
                          tone: modelData.blocking ? "danger" : "warning"
                          maxWidth: parent.width
                        }
                      }
                      Text {
                        textFormat: Text.PlainText
                        text: String(modelData.detail || "Check did not pass")
                        color: root.primaryTextColor()
                        font.family: Style.font.family
                        font.pixelSize: root.smallSize()
                        lineHeight: 1.28
                        width: parent.width
                        wrapMode: Text.Wrap
                      }
                    }
                  }
                }
              }

              // Compact passing pre-flight chips (always icon + text)
              Flow {
                visible: root.preflightPassingItems().length > 0
                width: parent.width
                spacing: 6
                Repeater {
                  model: root.preflightPassingItems()
                  StatusBadge {
                    glyph: "✓"
                    label: root.preflightLabel(modelData.name) + " OK"
                    tone: "ok"
                    maxWidth: preflightCol.width
                  }
                }
              }
            }
          }

          // --- Post-update health check card ---
          Rectangle {
            id: healthCard
            visible: root.hasHealthReport() && !root.settingsOpen && !root.helpOpen
            width: parent.width
            radius: 10
            readonly property color failTone: root.toneColor("danger")
            color: root.healthPassed()
              ? root.surfaceFill()
              : Qt.rgba(failTone.r, failTone.g, failTone.b, root.look().high_contrast ? 0.16 : 0.08)
            border.width: root.look().high_contrast ? 1.5 : 1
            border.color: root.healthPassed()
              ? root.surfaceBorder()
              : Qt.rgba(failTone.r, failTone.g, failTone.b, root.look().high_contrast ? 0.90 : 0.55)
            implicitHeight: healthCol.implicitHeight + 22
            height: visible ? implicitHeight : 0

            Rectangle {
              visible: !root.healthPassed()
              anchors.left: parent.left
              anchors.leftMargin: 5
              anchors.top: parent.top
              anchors.topMargin: 10
              anchors.bottom: parent.bottom
              anchors.bottomMargin: 10
              width: 3
              radius: 2
              color: healthCard.failTone
            }

            Column {
              id: healthCol
              anchors.left: parent.left
              anchors.right: parent.right
              anchors.top: parent.top
              anchors.leftMargin: root.healthPassed() ? 14 : 18
              anchors.rightMargin: 14
              anchors.topMargin: 11
              spacing: 8

              Flow {
                width: parent.width
                spacing: 8
                Text {
                  textFormat: Text.PlainText
                  text: "Post-update health"
                  color: root.primaryTextColor()
                  font.family: Style.font.family
                  font.pixelSize: root.bodySize()
                  font.bold: true
                  width: Math.min(Math.ceil(implicitWidth), parent.width)
                  wrapMode: Text.Wrap
                }
                StatusBadge {
                  glyph: root.healthPassed() ? "✓" : "■"
                  label: root.healthPassed()
                    ? (root.passedHealthResults().length + " passed")
                    : (Math.max(1, root.failedHealthResults().length) + " failed")
                  tone: root.healthPassed() ? "ok" : "danger"
                  maxWidth: parent.width
                }
              }

              // Failing health checks (systemd units, URL, port, service, audio, display, network, shell)
              Column {
                visible: root.failedHealthResults().length > 0
                width: parent.width
                spacing: 6
                Repeater {
                  model: root.failedHealthResults()
                  Rectangle {
                    width: healthCol.width
                    radius: 8
                    color: root.subtleSurfaceFill()
                    border.width: 1
                    border.color: root.surfaceBorder()
                    implicitHeight: healthFailRowCol.implicitHeight + 14
                    height: implicitHeight
                    Column {
                      id: healthFailRowCol
                      anchors.left: parent.left
                      anchors.right: parent.right
                      anchors.top: parent.top
                      anchors.leftMargin: 10
                      anchors.rightMargin: 10
                      anchors.topMargin: 7
                      spacing: 4
                      StatusBadge {
                        glyph: "■"
                        label: root.healthCheckLabel(modelData.name) + " · Failed"
                        tone: "danger"
                        maxWidth: parent.width
                      }
                      Text {
                        textFormat: Text.PlainText
                        text: String(modelData.detail || "Health check failed")
                        color: root.primaryTextColor()
                        font.family: Style.font.family
                        font.pixelSize: root.smallSize()
                        lineHeight: 1.28
                        width: parent.width
                        wrapMode: Text.Wrap
                      }
                    }
                  }
                }
              }

              // Explicit failed systemd units list when present
              Column {
                visible: !root.healthPassed() && root.failedUnitsList().length > 0
                width: parent.width
                spacing: 4
                Text {
                  textFormat: Text.PlainText
                  text: "Failed systemd units (" + root.failedUnitsList().length + ")"
                  color: root.secondaryTextColor()
                  font.family: Style.font.family
                  font.pixelSize: root.smallSize()
                  font.bold: true
                  width: parent.width
                }
                Flow {
                  width: parent.width
                  spacing: 6
                  Repeater {
                    model: root.failedUnitsList().slice(0, 6)
                    StatusBadge {
                      glyph: "■"
                      label: String(modelData)
                      tone: "danger"
                      maxWidth: healthCol.width
                    }
                  }
                }
              }

              // Passing health check chips
              Flow {
                visible: root.passedHealthResults().length > 0
                width: parent.width
                spacing: 6
                Repeater {
                  model: root.passedHealthResults()
                  StatusBadge {
                    glyph: modelData.skipped ? "◆" : "✓"
                    label: root.healthCheckLabel(modelData.name) + (modelData.skipped ? " (skipped)" : " OK")
                    tone: modelData.skipped ? "neutral" : "ok"
                    maxWidth: healthCol.width
                  }
                }
              }

              // .pacnew / .pacsave notice when present
              Text {
                visible: root.pacnewFilesList().length > 0
                textFormat: Text.PlainText
                text: "◆ " + root.pacnewFilesList().length + " .pacnew or .pacsave file(s) in /etc to review"
                color: root.toneTextColor("warning")
                font.family: Style.font.family
                font.pixelSize: root.smallSize()
                width: parent.width
                wrapMode: Text.Wrap
              }

              // Clear rollback pointer when health checks fail
              Rectangle {
                id: healthRollbackBox
                visible: !root.healthPassed()
                width: parent.width
                radius: 8
                color: root.subtleSurfaceFill()
                border.width: root.look().high_contrast ? 1.5 : 1
                border.color: root.surfaceBorder()
                implicitHeight: rollbackBoxCol.implicitHeight + 16
                height: visible ? implicitHeight : 0
                Column {
                  id: rollbackBoxCol
                  anchors.left: parent.left
                  anchors.right: parent.right
                  anchors.top: parent.top
                  anchors.leftMargin: 11
                  anchors.rightMargin: 11
                  anchors.topMargin: 8
                  spacing: 4
                  Text {
                    textFormat: Text.PlainText
                    text: "↺ Rollback & recovery guidance"
                    color: root.primaryTextColor()
                    font.family: Style.font.family
                    font.pixelSize: root.smallSize()
                    font.bold: true
                    width: parent.width
                    wrapMode: Text.Wrap
                  }
                  Text {
                    textFormat: Text.PlainText
                    text: "Reboot into a pre-update Snapper snapshot from the Limine boot menu (or Super+Space → System > Snapshots), then run omarchy snapshot restore. For full instructions run: omarchy-safe-update rollback (or omarchy-safe-update recover if interrupted)."
                    color: root.secondaryTextColor()
                    font.family: Style.font.family
                    font.pixelSize: root.smallSize()
                    lineHeight: 1.3
                    width: parent.width
                    wrapMode: Text.Wrap
                  }
                }
              }
            }
          }

          Rectangle {
            visible: !root.settingsOpen && !root.helpOpen
            width: parent.width
            radius: 10
            color: root.surfaceFill()
            border.width: root.look().high_contrast ? 1.5 : 1
            border.color: root.progressRunning() ? root.accentColor() : root.surfaceBorder()
            implicitHeight: progressCard.implicitHeight + 20
            height: visible ? implicitHeight : 0

            Column {
              id: progressCard
              anchors.left: parent.left
              anchors.right: parent.right
              anchors.top: parent.top
              anchors.leftMargin: 14
              anchors.rightMargin: 14
              anchors.topMargin: 10
              spacing: 7

              Item {
                width: parent.width
                implicitHeight: Math.max(progressHeading.implicitHeight, progressPill.visible ? progressPill.implicitHeight : 0)
                height: implicitHeight
                Text {
                  id: progressHeading
                  anchors.left: parent.left
                  anchors.right: progressPill.visible ? progressPill.left : parent.right
                  anchors.rightMargin: progressPill.visible ? 10 : 0
                  anchors.verticalCenter: parent.verticalCenter
                  textFormat: Text.PlainText
                  text: root.progressInfo().label || "Idle"
                  color: root.progressRunning() ? (root.look().high_contrast ? root.primaryTextColor() : root.accentColor()) : root.primaryTextColor()
                  font.family: Style.font.family
                  font.pixelSize: root.bodySize()
                  font.bold: true
                  wrapMode: Text.Wrap
                }
                Rectangle {
                  id: progressPill
                  visible: root.progressRunning()
                  anchors.right: parent.right
                  anchors.verticalCenter: parent.verticalCenter
                  radius: 999
                  implicitWidth: progressPillText.implicitWidth + 14
                  implicitHeight: progressPillText.implicitHeight + 6
                  width: implicitWidth
                  height: implicitHeight
                  color: Qt.rgba(root.accentColor().r, root.accentColor().g, root.accentColor().b, root.look().high_contrast ? 0.28 : 0.16)
                  border.width: 1
                  border.color: root.accentColor()
                  Text {
                    id: progressPillText
                    anchors.centerIn: parent
                    textFormat: Text.PlainText
                    text: root.progressInfo().progress_known ? (root.progressInfo().completed + " / " + root.progressInfo().total) : "Running"
                    color: root.primaryTextColor()
                    font.family: Style.font.family
                    font.pixelSize: root.smallSize()
                    font.bold: true
                  }
                }
              }

              Text {
                visible: Boolean(root.progressInfo().detail)
                textFormat: Text.PlainText
                text: root.progressInfo().detail || ""
                color: root.secondaryTextColor()
                font.family: Style.font.family
                font.pixelSize: root.smallSize()
                lineHeight: 1.3
                width: parent.width
                wrapMode: Text.Wrap
              }

              Rectangle {
                visible: root.progressInfo().progress_known
                width: parent.width
                height: 10
                radius: 5
                color: Qt.rgba(Commons.Color.foreground.r, Commons.Color.foreground.g, Commons.Color.foreground.b, root.look().high_contrast ? 0.18 : 0.10)
                border.width: 1
                border.color: root.surfaceBorder()
                Rectangle {
                  width: Math.max(0, (parent.width - 2) * root.progressFraction())
                  height: parent.height - 2
                  anchors.left: parent.left
                  anchors.leftMargin: 1
                  anchors.verticalCenter: parent.verticalCenter
                  radius: 4
                  color: root.accentColor()
                  Behavior on width { NumberAnimation { duration: root.look().reduced_motion ? 0 : Style.duration(180) } }
                }
              }

              Rectangle {
                id: indeterminateTrack
                visible: root.progressRunning() && !root.progressInfo().progress_known
                width: parent.width
                height: 6
                radius: 3
                clip: true
                color: Qt.rgba(Commons.Color.foreground.r, Commons.Color.foreground.g, Commons.Color.foreground.b, root.look().high_contrast ? 0.18 : 0.10)
                Rectangle {
                  id: indeterminateBar
                  width: Math.max(48, parent.width * 0.32)
                  height: parent.height
                  radius: 3
                  color: root.accentColor()
                  x: root.look().reduced_motion ? Math.round((parent.width - width) / 2) : 0
                  SequentialAnimation on x {
                    running: !root.look().reduced_motion && indeterminateTrack.visible
                    loops: Animation.Infinite
                    NumberAnimation { from: 0; to: Math.max(0, indeterminateTrack.width - indeterminateBar.width); duration: 950 }
                    NumberAnimation { from: Math.max(0, indeterminateTrack.width - indeterminateBar.width); to: 0; duration: 950 }
                    onStopped: indeterminateBar.x = Math.round((indeterminateTrack.width - indeterminateBar.width) / 2)
                  }
                }
              }

              Text {
                visible: root.progressRunning()
                textFormat: Text.PlainText
                text: root.progressInfo().progress_known ? (root.progressInfo().completed + " of " + root.progressInfo().total + " finished") : "Progress amount is not known yet."
                color: root.primaryTextColor()
                font.family: Style.font.family
                font.pixelSize: root.smallSize()
                width: parent.width
                wrapMode: Text.Wrap
              }

              Rectangle {
                visible: root.progressRunning() && root.progressRows().length > 0
                width: parent.width
                height: 1
                color: root.dividerColor()
              }

              Column {
                visible: root.progressRunning() && root.progressRows().length > 0
                width: parent.width
                spacing: 6
                Repeater {
                  model: root.progressRows()
                  Item {
                    id: progressRow
                    width: parent.width
                    readonly property real metaNaturalWidth: itemMetaText.visible ? (Math.ceil(itemMetaText.implicitWidth) + 8) : 0
                    readonly property real rightNaturalWidth: metaNaturalWidth + itemStatePill.implicitWidth
                    readonly property bool stacked: Math.min(Math.ceil(itemLeftText.implicitWidth), 120) + rightNaturalWidth + 10 > width
                    readonly property real secondRowHeight: Math.max(itemMetaText.visible ? itemMetaText.implicitHeight : 0, itemStatePill.implicitHeight)
                    implicitHeight: stacked
                      ? (itemLeftText.implicitHeight + 4 + secondRowHeight)
                      : Math.max(itemLeftText.implicitHeight, secondRowHeight)
                    height: implicitHeight
                    Text {
                      id: itemLeftText
                      x: 0
                      y: progressRow.stacked ? 0 : Math.round((progressRow.height - implicitHeight) / 2)
                      width: progressRow.stacked
                        ? progressRow.width
                        : Math.max(0, progressRow.width - progressRow.rightNaturalWidth - 10)
                      textFormat: Text.PlainText
                      text: modelData.name
                      color: root.primaryTextColor()
                      font.family: Style.font.family
                      font.pixelSize: root.bodySize()
                      elide: Text.ElideRight
                    }
                    Text {
                      id: itemMetaText
                      visible: modelData.meta !== ""
                      x: progressRow.stacked
                        ? 0
                        : Math.max(0, itemStatePill.x - width - 8)
                      y: progressRow.stacked
                        ? (itemLeftText.implicitHeight + 4 + Math.round((progressRow.secondRowHeight - implicitHeight) / 2))
                        : Math.round((progressRow.height - implicitHeight) / 2)
                      width: progressRow.stacked
                        ? Math.max(0, itemStatePill.x - 8)
                        : Math.min(Math.ceil(implicitWidth), Math.max(0, itemStatePill.x - 8))
                      textFormat: Text.PlainText
                      text: modelData.meta
                      color: root.secondaryTextColor()
                      font.family: Style.font.family
                      font.pixelSize: root.smallSize()
                      elide: Text.ElideRight
                    }
                    Rectangle {
                      id: itemStatePill
                      radius: 999
                      clip: true
                      implicitWidth: Math.ceil(stateGlyphText.implicitWidth + stateLabelText.implicitWidth) + 19
                      implicitHeight: Math.max(stateGlyphText.implicitHeight, stateLabelText.implicitHeight) + 4
                      width: Math.min(implicitWidth, progressRow.width)
                      height: implicitHeight
                      x: Math.max(0, progressRow.width - width)
                      y: progressRow.stacked
                        ? (itemLeftText.implicitHeight + 4 + Math.round((progressRow.secondRowHeight - implicitHeight) / 2))
                        : Math.round((progressRow.height - implicitHeight) / 2)
                      readonly property color pillTone: root.progressStateColor(modelData.state)
                      color: Qt.rgba(pillTone.r, pillTone.g, pillTone.b, root.look().high_contrast ? 0.24 : 0.14)
                      border.width: 1
                      border.color: Qt.rgba(pillTone.r, pillTone.g, pillTone.b, root.look().high_contrast ? 0.85 : 0.55)
                      Text {
                        id: stateGlyphText
                        anchors.left: parent.left
                        anchors.leftMargin: 7
                        anchors.verticalCenter: parent.verticalCenter
                        textFormat: Text.PlainText
                        text: root.progressStateGlyph(modelData.state)
                        color: itemStatePill.pillTone
                        font.family: Style.font.family
                        font.pixelSize: root.smallSize()
                        font.bold: true
                      }
                      Text {
                        id: stateLabelText
                        anchors.left: stateGlyphText.right
                        anchors.leftMargin: 5
                        anchors.right: parent.right
                        anchors.rightMargin: 7
                        anchors.verticalCenter: parent.verticalCenter
                        textFormat: Text.PlainText
                        text: modelData.state
                        color: root.primaryTextColor()
                        font.family: Style.font.family
                        font.pixelSize: root.smallSize()
                        font.bold: true
                        elide: Text.ElideRight
                      }
                    }
                  }
                }
              }

              Text {
                visible: root.progressRunning() && root.progressRows().length === 0
                textFormat: Text.PlainText
                text: root.progressLines()
                color: root.secondaryTextColor()
                font.family: Style.font.family
                font.pixelSize: root.bodySize()
                width: parent.width
                wrapMode: Text.Wrap
              }
            }
          }

          // --- Empty / up-to-date / initial loading state card ---
          Rectangle {
            id: emptyStateCard
            visible: (root.isUpToDateEmpty() || root.isNotCheckedEmpty() || root.isCheckNeededEmpty() || root.isInitialLoading()) && !root.settingsOpen && !root.helpOpen
            width: parent.width
            radius: 10
            color: root.surfaceFill()
            border.width: root.look().high_contrast ? 1.5 : 1
            border.color: root.surfaceBorder()
            implicitHeight: emptyStateCol.implicitHeight + 26
            height: visible ? implicitHeight : 0

            Column {
              id: emptyStateCol
              anchors.left: parent.left
              anchors.right: parent.right
              anchors.top: parent.top
              anchors.leftMargin: 16
              anchors.rightMargin: 16
              anchors.topMargin: 13
              spacing: 8

              Flow {
                width: parent.width
                spacing: 8
                StatusBadge {
                  glyph: root.isUpToDateEmpty() ? "✓" : (root.isCheckNeededEmpty() ? "◆" : "●")
                  label: root.isInitialLoading()
                    ? "Loading status"
                    : (root.isCheckNeededEmpty()
                        ? "Check needed"
                        : (root.isUpToDateEmpty() ? "Up to date" : "Not checked yet"))
                  tone: root.isUpToDateEmpty() ? "ok" : (root.isCheckNeededEmpty() ? "warning" : "info")
                  maxWidth: parent.width
                }
              }

              Text {
                textFormat: Text.PlainText
                text: root.isInitialLoading()
                  ? "Reading current updater status…"
                  : (root.isCheckNeededEmpty()
                      ? "Recovered from an interrupted update. Choose Check to refresh available updates."
                      : (root.isUpToDateEmpty()
                          ? "Everything is up to date. No system, plugin, or theme updates are waiting."
                          : "No update check has run yet. Choose Check to inspect available updates."))
                color: root.primaryTextColor()
                font.family: Style.font.family
                font.pixelSize: root.bodySize()
                lineHeight: 1.32
                width: parent.width
                wrapMode: Text.Wrap
              }
            }
          }

          // --- Pending updates list with versions, risk flags, and Reboot required badge ---
          Rectangle {
            id: pendingUpdatesCard
            visible: !root.settingsOpen && !root.helpOpen && !root.isUpToDateEmpty() && !root.isNotCheckedEmpty() && !root.isCheckNeededEmpty() && !root.isInitialLoading()
            width: parent.width
            radius: 10
            color: root.surfaceFill()
            border.width: root.look().high_contrast ? 1.5 : 1
            border.color: root.surfaceBorder()
            implicitHeight: pendingUpdatesCol.implicitHeight + 22
            height: visible ? implicitHeight : 0

            Column {
              id: pendingUpdatesCol
              anchors.left: parent.left
              anchors.right: parent.right
              anchors.top: parent.top
              anchors.leftMargin: 14
              anchors.rightMargin: 14
              anchors.topMargin: 11
              spacing: 8

              Flow {
                width: parent.width
                spacing: 8
                Text {
                  textFormat: Text.PlainText
                  text: "System updates"
                  color: root.primaryTextColor()
                  font.family: Style.font.family
                  font.pixelSize: root.bodySize()
                  font.bold: true
                  width: Math.min(Math.ceil(implicitWidth), parent.width)
                  wrapMode: Text.Wrap
                }
                StatusBadge {
                  glyph: root.pendingTotalCount() > 0 ? "▲" : "●"
                  label: root.pendingTotalCount() > 0 ? (root.pendingTotalCount() + " waiting") : "None"
                  tone: root.pendingTotalCount() > 0 ? "info" : "neutral"
                  maxWidth: parent.width
                }
                StatusBadge {
                  id: pendingRebootBadge
                  visible: root.rebootRequired()
                  glyph: "↻"
                  label: "Reboot required"
                  tone: "warning"
                  maxWidth: parent.width
                }
              }

              Rectangle {
                visible: root.pendingPackageRows().length > 0
                width: parent.width
                height: 1
                color: root.dividerColor()
              }

              Text {
                visible: root.pendingPackageRows().length === 0
                textFormat: Text.PlainText
                text: "No system updates are listed."
                color: root.secondaryTextColor()
                font.family: Style.font.family
                font.pixelSize: root.bodySize()
                width: parent.width
                wrapMode: Text.Wrap
              }

              Column {
                visible: root.pendingPackageRows().length > 0
                width: parent.width
                spacing: 7
                Repeater {
                  model: root.pendingPackageRows()
                  Column {
                    id: pendingPkgRow
                    width: parent.width
                    spacing: 3
                    TextMetrics {
                      id: pendingNameMeasure
                      font.family: Style.font.family
                      font.pixelSize: root.bodySize()
                      font.bold: !modelData.more
                      text: modelData.name
                    }
                    TextMetrics {
                      id: pendingVerMeasure
                      font.family: Style.font.family
                      font.pixelSize: root.smallSize()
                      text: modelData.versionText
                    }
                    readonly property bool stacked: modelData.versionText !== "" && (pendingNameMeasure.advanceWidth + pendingVerMeasure.advanceWidth + 20 > pendingPkgRow.width)
                    Item {
                      width: parent.width
                      implicitHeight: Math.max(pendingPkgName.implicitHeight, pendingPkgVerInline.visible ? pendingPkgVerInline.implicitHeight : 0)
                      height: implicitHeight
                      Text {
                        id: pendingPkgName
                        anchors.left: parent.left
                        anchors.right: pendingPkgVerInline.visible ? pendingPkgVerInline.left : parent.right
                        anchors.rightMargin: pendingPkgVerInline.visible ? 12 : 0
                        anchors.top: parent.top
                        textFormat: Text.PlainText
                        text: modelData.name
                        color: modelData.more ? root.secondaryTextColor() : root.primaryTextColor()
                        font.family: Style.font.family
                        font.pixelSize: root.bodySize()
                        font.bold: !modelData.more
                        wrapMode: Text.Wrap
                      }
                      Text {
                        id: pendingPkgVerInline
                        visible: modelData.versionText !== "" && !pendingPkgRow.stacked
                        anchors.right: parent.right
                        anchors.verticalCenter: pendingPkgName.verticalCenter
                        textFormat: Text.PlainText
                        text: modelData.versionText
                        color: root.secondaryTextColor()
                        font.family: Style.font.family
                        font.pixelSize: root.smallSize()
                      }
                    }
                    Text {
                      visible: modelData.versionText !== "" && pendingPkgRow.stacked
                      width: parent.width
                      textFormat: Text.PlainText
                      text: modelData.versionText
                      color: root.secondaryTextColor()
                      font.family: Style.font.family
                      font.pixelSize: root.smallSize()
                      wrapMode: Text.Wrap
                    }
                    Flow {
                      visible: !modelData.more && (modelData.risky || modelData.reboot_needed || modelData.source === "aur")
                      width: parent.width
                      spacing: 6
                      StatusBadge {
                        visible: modelData.risky
                        glyph: modelData.risk_level === "high" ? "▲" : "◆"
                        label: root.riskBadgeLabel(modelData)
                        tone: modelData.risk_level === "high" ? "danger" : "warning"
                        maxWidth: parent.width
                      }
                      StatusBadge {
                        visible: modelData.reboot_needed
                        glyph: "↻"
                        label: "Reboot"
                        tone: "warning"
                        maxWidth: parent.width
                      }
                      StatusBadge {
                        visible: modelData.source === "aur"
                        glyph: "●"
                        label: "AUR"
                        tone: "info"
                        maxWidth: parent.width
                      }
                    }
                  }
                }
              }

              Text {
                visible: root.extraCategorySummary() !== ""
                textFormat: Text.PlainText
                text: root.extraCategorySummary()
                color: root.secondaryTextColor()
                font.family: Style.font.family
                font.pixelSize: root.smallSize()
                width: parent.width
                wrapMode: Text.Wrap
              }
            }
          }

          UpdateCard {
            visible: !root.settingsOpen && !root.helpOpen && (!root.isUpToDateEmpty() && !root.isNotCheckedEmpty() && !root.isCheckNeededEmpty() && !root.isInitialLoading() || root.pluginItems().length > 0)
            heading: "Plugin updates"
            items: root.pluginItems()
            emptyText: "No plugin updates are listed."
          }

          UpdateCard {
            visible: root.hasThemeUpdates() && !root.settingsOpen && !root.helpOpen
            heading: "Theme updates"
            items: root.themeItems()
            emptyText: "No theme updates are listed."
          }

          Column {
            id: settingsBlock
            visible: root.settingsOpen
            width: parent.width
            spacing: 10

            Text {
              textFormat: Text.PlainText
              text: "Settings"
              color: root.look().high_contrast ? root.primaryTextColor() : root.accentColor()
              font.family: Style.font.family
              font.pixelSize: root.sectionTitleSize()
              font.bold: true
            }

            Rectangle {
              width: parent.width
              radius: 10
              color: root.surfaceFill()
              border.width: root.look().high_contrast ? 1.5 : 1
              border.color: root.surfaceBorder()
              implicitHeight: modeCardCol.implicitHeight + 20
              height: implicitHeight
              Column {
                id: modeCardCol
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.leftMargin: 14
                anchors.rightMargin: 14
                anchors.topMargin: 10
                spacing: 7
                Text {
                  textFormat: Text.PlainText
                  text: "Mode"
                  color: root.primaryTextColor()
                  font.family: Style.font.family
                  font.pixelSize: root.bodySize()
                  font.bold: true
                  width: parent.width
                }
                Text {
                  textFormat: Text.PlainText
                  text: root.modeSummary()
                  color: root.secondaryTextColor()
                  font.family: Style.font.family
                  font.pixelSize: root.smallSize()
                  lineHeight: 1.28
                  width: parent.width
                  wrapMode: Text.Wrap
                }
                Flow {
                  width: parent.width
                  spacing: 8
                  ActionButton {
                    label: "Notify only"
                    showCheck: true
                    chosen: root.statusData && root.statusData.mode === "notify"
                    onClicked: root.saveSetting("mode", "notify")
                  }
                  ActionButton {
                    label: "Approve"
                    showCheck: true
                    chosen: root.statusData && root.statusData.mode === "approve"
                    onClicked: root.saveSetting("mode", "approve")
                  }
                  ActionButton {
                    label: "Download"
                    showCheck: true
                    chosen: root.statusData && root.statusData.mode === "download"
                    onClicked: root.saveSetting("mode", "download")
                  }
                }
              }
            }

            Rectangle {
              width: parent.width
              radius: 10
              color: root.surfaceFill()
              border.width: root.look().high_contrast ? 1.5 : 1
              border.color: root.surfaceBorder()
              implicitHeight: scheduleCardCol.implicitHeight + 20
              height: implicitHeight
              Column {
                id: scheduleCardCol
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.leftMargin: 14
                anchors.rightMargin: 14
                anchors.topMargin: 10
                spacing: 8
                Item {
                  id: scheduleHeader
                  width: parent.width
                  readonly property string prefixLabel: root.scheduleParts().prefix === "*-*-*" ? "Daily" : root.scheduleParts().prefix
                  readonly property string timeLabel: " · " + root.scheduleText()
                  readonly property bool stacked: Math.ceil(scheduleHeading.implicitWidth) + scheduleBadge.implicitWidth + 10 > width
                  implicitHeight: stacked
                    ? (scheduleHeading.implicitHeight + 6 + scheduleBadge.implicitHeight)
                    : Math.max(scheduleHeading.implicitHeight, scheduleBadge.implicitHeight)
                  height: implicitHeight
                  Text {
                    id: scheduleHeading
                    x: 0
                    y: scheduleHeader.stacked ? 0 : Math.round((scheduleHeader.height - implicitHeight) / 2)
                    width: scheduleHeader.stacked ? scheduleHeader.width : Math.max(0, scheduleBadge.x - 10)
                    textFormat: Text.PlainText
                    text: "Schedule"
                    color: root.primaryTextColor()
                    font.family: Style.font.family
                    font.pixelSize: root.bodySize()
                    font.bold: true
                    elide: Text.ElideRight
                  }
                  Rectangle {
                    id: scheduleBadge
                    radius: 999
                    clip: true
                    implicitWidth: Math.ceil(schedulePrefixLabel.implicitWidth + scheduleTimeLabel.implicitWidth) + 16
                    implicitHeight: Math.max(schedulePrefixLabel.implicitHeight, scheduleTimeLabel.implicitHeight) + 6
                    width: Math.min(implicitWidth, scheduleHeader.width)
                    height: implicitHeight
                    x: scheduleHeader.stacked ? 0 : Math.max(0, scheduleHeader.width - width)
                    y: scheduleHeader.stacked
                      ? (scheduleHeading.implicitHeight + 6)
                      : Math.round((scheduleHeader.height - implicitHeight) / 2)
                    color: Qt.rgba(root.accentColor().r, root.accentColor().g, root.accentColor().b, root.look().high_contrast ? 0.24 : 0.14)
                    border.width: 1
                    border.color: root.accentColor()
                    Text {
                      id: schedulePrefixLabel
                      anchors.left: parent.left
                      anchors.leftMargin: 8
                      anchors.right: scheduleTimeLabel.left
                      anchors.verticalCenter: parent.verticalCenter
                      textFormat: Text.PlainText
                      text: scheduleHeader.prefixLabel
                      color: root.primaryTextColor()
                      font.family: Style.font.family
                      font.pixelSize: root.smallSize()
                      font.bold: true
                      elide: Text.ElideRight
                    }
                    Text {
                      id: scheduleTimeLabel
                      anchors.right: parent.right
                      anchors.rightMargin: 8
                      anchors.verticalCenter: parent.verticalCenter
                      textFormat: Text.PlainText
                      text: scheduleHeader.timeLabel
                      color: root.primaryTextColor()
                      font.family: Style.font.family
                      font.pixelSize: root.smallSize()
                      font.bold: true
                    }
                  }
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
              }
            }

            Rectangle {
              width: parent.width
              radius: 10
              color: root.surfaceFill()
              border.width: root.look().high_contrast ? 1.5 : 1
              border.color: root.surfaceBorder()
              implicitHeight: a11yCardCol.implicitHeight + 20
              height: implicitHeight
              Column {
                id: a11yCardCol
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.leftMargin: 14
                anchors.rightMargin: 14
                anchors.topMargin: 10
                spacing: 8
                Text {
                  textFormat: Text.PlainText
                  text: "Accessibility"
                  color: root.primaryTextColor()
                  font.family: Style.font.family
                  font.pixelSize: root.bodySize()
                  font.bold: true
                }
                Grid {
                  width: parent.width
                  columns: 2
                  columnSpacing: 8
                  rowSpacing: 8
                  ActionButton {
                    width: (parent.width - 8) / 2
                    showCheck: true
                    chosen: root.look().color_palette === "colorblind-safe"
                    label: root.look().color_palette === "colorblind-safe" ? "Colorblind-safe: on" : "Colorblind-safe: off"
                    onClicked: {
                      var next = root.look().color_palette === "colorblind-safe" ? "theme" : "colorblind-safe"
                      root.saveSetting("accessibility.color_palette", next)
                    }
                  }
                  ActionButton {
                    width: (parent.width - 8) / 2
                    showCheck: true
                    chosen: root.look().high_contrast
                    label: root.look().high_contrast ? "High contrast: on" : "High contrast: off"
                    onClicked: root.saveSetting("accessibility.high_contrast", root.look().high_contrast ? "false" : "true")
                  }
                  ActionButton {
                    width: (parent.width - 8) / 2
                    showCheck: true
                    chosen: root.look().reduced_motion
                    label: root.look().reduced_motion ? "Reduced motion: on" : "Reduced motion: off"
                    onClicked: root.saveSetting("accessibility.reduced_motion", root.look().reduced_motion ? "false" : "true")
                  }
                  ActionButton {
                    width: (parent.width - 8) / 2
                    showCheck: true
                    chosen: root.look().large_text
                    label: root.look().large_text ? "Larger text: on" : "Larger text: off"
                    onClicked: root.saveSetting("accessibility.large_text", root.look().large_text ? "false" : "true")
                  }
                  ActionButton {
                    width: (parent.width - 8) / 2
                    showCheck: true
                    chosen: root.look().distinct_shapes
                    label: root.look().distinct_shapes ? "Distinct shapes: on" : "Distinct shapes: off"
                    onClicked: root.saveSetting("accessibility.distinct_shapes", root.look().distinct_shapes ? "false" : "true")
                  }
                }
              }
            }
          }

          Column {
            id: helpBlock
            visible: root.helpOpen
            width: parent.width
            spacing: 10

            Item {
              width: parent.width
              implicitHeight: Math.max(helpHeaderCol.implicitHeight, helpBackBtn.implicitHeight)
              height: implicitHeight
              Column {
                id: helpHeaderCol
                anchors.left: parent.left
                anchors.right: helpBackBtn.left
                anchors.rightMargin: 12
                anchors.verticalCenter: parent.verticalCenter
                spacing: 2
                Text {
                  textFormat: Text.PlainText
                  text: "Help"
                  color: root.look().high_contrast ? root.primaryTextColor() : root.accentColor()
                  font.family: Style.font.family
                  font.pixelSize: root.sectionTitleSize()
                  font.bold: true
                }
                Text {
                  textFormat: Text.PlainText
                  text: "Guide to modes, bar shapes, approval, and uninstall."
                  color: root.secondaryTextColor()
                  font.family: Style.font.family
                  font.pixelSize: root.smallSize()
                  width: parent.width
                  wrapMode: Text.Wrap
                }
              }
              ActionButton {
                id: helpBackBtn
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                label: "Back"
                onClicked: {
                  var token = root.beginViewChange()
                  root.helpOpen = false
                  root.leaveView(token)
                }
              }
            }

            Rectangle {
              width: parent.width
              radius: 10
              color: root.surfaceFill()
              border.width: root.look().high_contrast ? 1.5 : 1
              border.color: root.surfaceBorder()
              implicitHeight: legendCol.implicitHeight + 22
              height: implicitHeight
              Column {
                id: legendCol
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.leftMargin: 14
                anchors.rightMargin: 14
                anchors.topMargin: 10
                spacing: 8
                Text {
                  textFormat: Text.PlainText
                  text: "Bar icon states"
                  color: root.secondaryTextColor()
                  font.family: Style.font.family
                  font.pixelSize: root.smallSize()
                  font.bold: true
                }
                Flow {
                  width: parent.width
                  spacing: 8
                  Repeater {
                    model: root.legendEntries()
                    Rectangle {
                      radius: 999
                      implicitWidth: legendChipRow.implicitWidth + 16
                      implicitHeight: legendChipRow.implicitHeight + 8
                      width: implicitWidth
                      height: implicitHeight
                      color: Qt.rgba(modelData.tint.r, modelData.tint.g, modelData.tint.b, root.look().high_contrast ? 0.22 : 0.12)
                      border.width: 1
                      border.color: Qt.rgba(modelData.tint.r, modelData.tint.g, modelData.tint.b, root.look().high_contrast ? 0.72 : 0.42)
                      Row {
                        id: legendChipRow
                        anchors.centerIn: parent
                        spacing: 6
                        Text {
                          textFormat: Text.PlainText
                          text: modelData.glyph
                          color: modelData.tint
                          font.family: Style.font.family
                          font.pixelSize: root.smallSize()
                          font.bold: true
                        }
                        Text {
                          textFormat: Text.PlainText
                          text: modelData.label
                          color: root.primaryTextColor()
                          font.family: Style.font.family
                          font.pixelSize: root.smallSize()
                        }
                      }
                    }
                  }
                }
              }
            }

            Repeater {
              model: root.helpSections()
              Rectangle {
                width: helpBlock.width
                radius: 10
                color: root.surfaceFill()
                border.width: root.look().high_contrast ? 1.5 : 1
                border.color: root.surfaceBorder()
                implicitHeight: helpSectionCol.implicitHeight + 26
                height: implicitHeight
                Column {
                  id: helpSectionCol
                  anchors.left: parent.left
                  anchors.right: parent.right
                  anchors.top: parent.top
                  anchors.leftMargin: 14
                  anchors.rightMargin: 14
                  anchors.topMargin: 12
                  spacing: 8
                  Text {
                    textFormat: Text.PlainText
                    text: modelData.title
                    color: root.look().high_contrast ? root.primaryTextColor() : root.accentColor()
                    font.family: Style.font.family
                    font.pixelSize: root.bodySize()
                    font.bold: true
                    width: parent.width
                    wrapMode: Text.Wrap
                  }
                  Text {
                    textFormat: Text.PlainText
                    text: modelData.body
                    color: root.primaryTextColor()
                    font.family: Style.font.family
                    font.pixelSize: root.bodySize()
                    lineHeight: 1.38
                    width: parent.width
                    wrapMode: Text.Wrap
                  }
                }
              }
            }

            Row {
              spacing: 8
              ActionButton {
                label: "Open README"
                onClicked: Qt.openUrlExternally("https://github.com/il00k/omarchy-safe-update")
              }
              ActionButton {
                label: "Back"
                onClicked: {
                  var token = root.beginViewChange()
                  root.helpOpen = false
                  root.leaveView(token)
                }
              }
            }
          }

          Rectangle {
            id: actionNoteBox
            visible: root.showActionNote()
            width: parent.width
            radius: 8
            color: root.surfaceFill()
            border.width: 1
            border.color: root.surfaceBorder()
            implicitHeight: actionNoteText.implicitHeight + 16
            height: visible ? implicitHeight : 0
            onYChanged: Qt.callLater(root.markActionNoteSeen)
            onHeightChanged: Qt.callLater(root.markActionNoteSeen)
            onVisibleChanged: Qt.callLater(root.markActionNoteSeen)
            Rectangle {
              anchors.left: parent.left
              anchors.leftMargin: 5
              anchors.top: parent.top
              anchors.topMargin: 6
              anchors.bottom: parent.bottom
              anchors.bottomMargin: 6
              width: 3
              radius: 2
              color: root.accentColor()
            }
            Text {
              id: actionNoteText
              anchors.left: parent.left
              anchors.right: parent.right
              anchors.verticalCenter: parent.verticalCenter
              anchors.leftMargin: 16
              anchors.rightMargin: 12
              textFormat: Text.PlainText
              text: root.shownNoteText()
              color: root.primaryTextColor()
              font.family: Style.font.family
              font.pixelSize: root.smallSize()
              wrapMode: Text.Wrap
            }
          }
        }
      }
    }
  }
}
