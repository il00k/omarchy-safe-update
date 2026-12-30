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
  readonly property string configPath: (Quickshell.env("XDG_CONFIG_HOME") || (Quickshell.env("HOME") + "/.config")) + "/omarchy-safe-update/config.toml"
  readonly property color colorblindBlue: "#2F80ED"
  readonly property color colorblindOrange: "#E8833A"
  readonly property color colorblindGray: "#8A8F98"

  property var statusData: null
  property bool popupOpen: false
  property bool confirming: false
  property bool settingsOpen: false
  property string actionNote: ""

  function close() {
    root.popupOpen = false
    root.confirming = false
    root.settingsOpen = false
    root.fittedHeight = 0
    root.fitPending = false
    root.fitAttempts = 0
  }

  function takePopupFocus() {
    Qt.callLater(function() {
      if (!root.popupOpen)
        return
      statusKeys.forceActiveFocus()
    })
  }

  function statusTitle() {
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
  property int fitAttempts: 0
  property bool fitPending: false

  function fitWindow() {
    if (!root.popupOpen)
      return
    var wanted = Math.round(statusWindow.implicitHeight)
    if (fitProcess.running) {
      root.fitPending = true
      root.pendingHeight = wanted
      return
    }
    if (wanted === root.fittedHeight && !root.fitPending)
      return
    root.pendingHeight = wanted
    var width = Math.round(statusWindow.width > 0 ? statusWindow.width : statusWindow.implicitWidth)
    fitProcess.command = ["python3", "-c", root.fitScript(width, wanted)]
    fitProcess.running = true
  }

  function fitScript(width, height) {
    return "import json,subprocess,sys\n"
      + "title='Omarchy Safe Update'\n"
      + "def dispatch(lua, legacy):\n"
      + "    result=subprocess.run(['hyprctl','dispatch',lua],capture_output=True,text=True)\n"
      + "    if result.returncode==0 and result.stdout.strip()=='ok':\n"
      + "        return True\n"
      + "    fallback=subprocess.run(['hyprctl','dispatch',*legacy],capture_output=True,text=True)\n"
      + "    if fallback.returncode==0 and fallback.stdout.strip() in {'ok',''}:\n"
      + "        return True\n"
      + "    sys.stderr.write('Could not resize the Safe Update window. Lua dispatch: %s %s Legacy dispatch: %s %s\\n' % (result.stdout.strip(), result.stderr.strip(), fallback.stdout.strip(), fallback.stderr.strip()))\n"
      + "    return False\n"
      + "clients=json.loads(subprocess.check_output(['hyprctl','clients','-j']))\n"
      + "win=next((c for c in clients if c.get('title')==title),None)\n"
      + "if not win:\n"
      + "    sys.stderr.write('Could not find the Safe Update window to resize it.\\n')\n"
      + "    raise SystemExit(1)\n"
      + "address=win.get('address') or ''\n"
      + "window='address:'+address\n"
      + "if not dispatch('hl.dsp.window.resize({ window = \"%s\", x = %d, y = %d })' % (window, " + width + ", " + height + "), ['resizewindowpixel','exact " + width + " " + height + ",address:'+address]):\n"
      + "    raise SystemExit(1)\n"
      + "clients=json.loads(subprocess.check_output(['hyprctl','clients','-j']))\n"
      + "monitors=json.loads(subprocess.check_output(['hyprctl','monitors','-j']))\n"
      + "win=next((c for c in clients if c.get('title')==title),None)\n"
      + "if not win:\n raise SystemExit(0)\n"
      + "mon=next((m for m in monitors if m.get('id')==win.get('monitor')),None)\n"
      + "if not mon:\n raise SystemExit(0)\n"
      + "x,y=win['at']\n"
      + "w,h=win['size']\n"
      + "scale=float(mon.get('scale') or 1)\n"
      + "rotated=int(mon.get('transform') or 0)%2==1\n"
      + "logical_w=int((mon['height'] if rotated else mon['width'])/scale)\n"
      + "logical_h=int((mon['width'] if rotated else mon['height'])/scale)\n"
      + "max_x=mon['x']+max(0, logical_w-w)\n"
      + "max_y=mon['y']+max(0, logical_h-h)\n"
      + "nx=min(max(x, mon['x']), max_x)\n"
      + "ny=min(max(y, mon['y']), max_y)\n"
      + "if (nx,ny)!=(x,y) and not dispatch('hl.dsp.window.move({ window = \"%s\", x = %d, y = %d })' % (window, nx, ny), ['movewindowpixel','exact %d %d,address:%s'%(nx,ny,address)]):\n"
      + "    raise SystemExit(1)\n"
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
      if (exitCode === 0) {
        root.fittedHeight = root.pendingHeight
        root.fitAttempts = 0
        if (root.actionNote.indexOf("Could not resize") === 0 || root.actionNote.indexOf("Could not find the Safe Update") === 0)
          root.actionNote = ""
      } else {
        root.fittedHeight = 0
        if (root.actionNote === "")
          root.actionNote = "Could not resize the Safe Update window."
        if (root.popupOpen && root.fitAttempts < 4) {
          root.fitAttempts += 1
          Qt.callLater(root.fitWindow)
          return
        }
      }
      if (root.fitPending) {
        root.fitPending = false
        Qt.callLater(root.fitWindow)
      }
    }
  }

  onPopupOpenChanged: {
    if (root.popupOpen)
      root.takePopupFocus()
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

  function refresh() {
    statusProcess.running = true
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
        if (!text.trim()) return
        try {
          root.statusData = JSON.parse(text)
        } catch (err) {
          root.statusData = { label: "Status unavailable", phase: "failed", color: "orange", detail: "Could not read updater status.", packages: [], categories: {}, package_count: 0 }
        }
      }
    }
  }

  Process {
    id: checkProcess
    command: ["omarchy-safe-update", "check"]
    onExited: {
      root.actionNote = "Check finished."
      root.refresh()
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
    implicitWidth: 580
    implicitHeight: Math.min(root.maxWindowHeight(), Math.max(360, headerBar.implicitHeight + column.implicitHeight + footerBar.implicitHeight + 44))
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

      Rectangle {
        id: footerBar
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        implicitHeight: footerRow.implicitHeight + 24
        height: implicitHeight
        color: Commons.Color.popups.background
        Rectangle {
          anchors.left: parent.left
          anchors.right: parent.right
          anchors.top: parent.top
          height: 1
          color: Commons.Color.popups.border
        }
        Column {
          id: footerRow
          anchors.left: parent.left
          anchors.right: parent.right
          anchors.verticalCenter: parent.verticalCenter
          anchors.leftMargin: 16
          anchors.rightMargin: 16
          spacing: 8
          Row {
            spacing: 8
            ActionButton {
              label: "Check"
              onClicked: {
                root.actionNote = "Checking…"
                checkProcess.running = true
              }
            }
            ActionButton {
              label: "Update / Approve"
              primary: true
              actionEnabled: root.canApprove()
              onClicked: {
                root.settingsOpen = false
                root.confirming = true
              }
            }
            ActionButton {
              label: "Settings"
              chosen: root.settingsOpen
              onClicked: {
                root.confirming = false
                root.settingsOpen = !root.settingsOpen
              }
            }
          }
          Row {
            spacing: 8
            ActionButton {
              label: "Quit"
              quiet: true
              onClicked: root.close()
            }
            ActionButton {
              label: "Close"
              onClicked: root.close()
            }
          }
        }
      }

      Flickable {
        id: scroller
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: headerBar.bottom
        anchors.bottom: footerBar.top
        anchors.leftMargin: 20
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

          Rectangle {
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
            width: parent.width
            radius: 10
            color: Qt.rgba(Commons.Color.foreground.r, Commons.Color.foreground.g, Commons.Color.foreground.b, 0.05)
            border.width: 1
            border.color: Commons.Color.popups.border
            implicitHeight: pluginCard.implicitHeight + 24
            height: implicitHeight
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
            visible: root.hasThemeUpdates()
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
        }
      }
    }
  }
}
