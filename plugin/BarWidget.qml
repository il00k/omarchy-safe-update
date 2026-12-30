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
    if (phase === "ready" || phase === "installing" || phase === "health" || (data.package_count || 0) > 0)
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

  function canApprove() {
    var phase = root.statusData && root.statusData.phase ? root.statusData.phase : ""
    return phase === "ready" || phase === "waiting" || phase === "failed"
  }

  function scheduleParts() {
    var raw = root.statusData && root.statusData.schedule ? String(root.statusData.schedule) : "*-*-* 09:00:00"
    var bits = raw.split(" ")
    var clock = bits.length > 1 ? bits[1] : "09:00:00"
    var parts = clock.split(":")
    return { hour: parseInt(parts[0], 10) || 0, minute: parseInt(parts[1], 10) || 0 }
  }

  function scheduleText() {
    var parts = root.scheduleParts()
    var hour = parts.hour < 10 ? "0" + parts.hour : String(parts.hour)
    var minute = parts.minute < 10 ? "0" + parts.minute : String(parts.minute)
    return hour + ":" + minute
  }

  function saveSetting(key, value) {
    saveProcess.pending = ["omarchy-safe-update", "config", "set", key, value]
    saveProcess.running = true
  }

  function shiftSchedule(hourDelta, minuteDelta) {
    var parts = root.scheduleParts()
    var total = parts.hour * 60 + parts.minute + hourDelta * 60 + minuteDelta
    total = (total + 24 * 60) % (24 * 60)
    var hour = Math.floor(total / 60)
    var minute = total % 60
    var hourText = hour < 10 ? "0" + hour : String(hour)
    var minuteText = minute < 10 ? "0" + minute : String(minute)
    root.saveSetting("schedule.on_calendar", "*-*-* " + hourText + ":" + minuteText + ":00")
  }

  ShellIpc {
    target: "io.github.il00k.safe-update"
    function open(): void {
      root.popupOpen = true
      root.refresh()
    }
    function close(): void { root.close() }
    function toggle(): void {
      root.popupOpen = !root.popupOpen
      if (root.popupOpen) root.refresh()
      else root.close()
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
      root.actionNote = exitCode === 0 ? "Settings saved." : "Settings were not saved."
      root.refresh()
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
          popupKeys.forceActiveFocus()
        } else {
          root.close()
        }
      }
    }
  }

  PopupCard {
    id: popup
    anchorItem: root
    bar: root.bar
    owner: root
    open: root.popupOpen
    contentWidth: popup.fittedContentWidth(Style.space(360))
    contentHeight: popup.fittedContentHeight(column.implicitHeight, Style.space(560))

    FocusScope {
      id: popupKeys
      anchors.fill: parent
      focus: root.popupOpen
      Keys.onEscapePressed: root.close()

    Flickable {
      id: scroller
      anchors.fill: parent
      contentWidth: width
      contentHeight: column.implicitHeight
      clip: true
      boundsBehavior: Flickable.StopAtBounds

      Column {
        id: column
        width: scroller.width
        spacing: Style.space(8)

        Text {
          textFormat: Text.PlainText
          text: "Safe Update"
          color: Commons.Color.popups.text
          font.family: Style.font.family
          font.pixelSize: Style.font.subtitle
          font.bold: true
          width: parent.width
        }
        Text {
          textFormat: Text.PlainText
          text: root.iconGlyph() + "  " + (root.statusData && root.statusData.label ? root.statusData.label : "Not checked yet")
          color: Commons.Color.popups.text
          font.family: Style.font.family
          font.pixelSize: Style.font.body
          width: parent.width
          wrapMode: Text.Wrap
        }
        Text {
          textFormat: Text.PlainText
          text: root.statusData && root.statusData.detail ? root.statusData.detail : ""
          color: Commons.Color.popups.text
          font.family: Style.font.family
          font.pixelSize: Style.font.bodySmall
          width: parent.width
          wrapMode: Text.Wrap
        }
        Text {
          textFormat: Text.PlainText
          text: "System updates"
          color: Commons.Color.popups.text
          font.family: Style.font.family
          font.pixelSize: Style.font.body
          font.bold: true
          width: parent.width
        }
        Text {
          textFormat: Text.PlainText
          text: root.systemLines()
          color: Commons.Color.popups.text
          font.family: Style.font.family
          font.pixelSize: Style.font.bodySmall
          width: parent.width
          wrapMode: Text.Wrap
        }
        Text {
          textFormat: Text.PlainText
          text: "Plugin updates"
          color: Commons.Color.popups.text
          font.family: Style.font.family
          font.pixelSize: Style.font.body
          font.bold: true
          width: parent.width
        }
        Text {
          textFormat: Text.PlainText
          text: root.pluginLines()
          color: Commons.Color.popups.text
          font.family: Style.font.family
          font.pixelSize: Style.font.bodySmall
          width: parent.width
          wrapMode: Text.Wrap
        }
        Text {
          visible: root.actionNote !== ""
          textFormat: Text.PlainText
          text: root.actionNote
          color: Commons.Color.popups.text
          font.family: Style.font.family
          font.pixelSize: Style.font.bodySmall
          width: parent.width
          wrapMode: Text.Wrap
        }

        Column {
          visible: root.confirming
          width: parent.width
          spacing: Style.space(6)
          Text {
            textFormat: Text.PlainText
            text: "Approve these updates? Omarchy will ask for your password in its own window."
            color: Commons.Color.popups.text
            font.family: Style.font.family
            font.pixelSize: Style.font.body
            width: parent.width
            wrapMode: Text.Wrap
          }
          Row {
            spacing: Style.space(6)
            Button {
              text: "Confirm"
              foreground: Commons.Color.popups.text
              onClicked: {
                root.confirming = false
                approveProcess.running = true
              }
            }
            Button {
              text: "Back"
              foreground: Commons.Color.popups.text
              onClicked: root.confirming = false
            }
          }
        }

        Column {
          visible: root.settingsOpen
          width: parent.width
          spacing: Style.space(6)
          Text {
            textFormat: Text.PlainText
            text: "Settings"
            color: Commons.Color.popups.text
            font.family: Style.font.family
            font.pixelSize: Style.font.body
            font.bold: true
          }
          Button {
            text: root.statusData && root.statusData.mode === "notify" ? "Notify only: on" : "Notify only: off"
            foreground: Commons.Color.popups.text
            onClicked: {
              var next = (root.statusData && root.statusData.mode === "notify") ? "approve" : "notify"
              saveProcess.pending = ["omarchy-safe-update", "config", "set", "mode", next]
              saveProcess.running = true
            }
          }
          Button {
            text: root.statusData && root.statusData.mode === "download" ? "Download mode: on" : "Download mode: off"
            foreground: Commons.Color.popups.text
            onClicked: root.saveSetting("mode", root.statusData && root.statusData.mode === "download" ? "approve" : "download")
          }
          Text {
            textFormat: Text.PlainText
            text: "Schedule " + root.scheduleText()
            color: Commons.Color.popups.text
            font.family: Style.font.family
            font.pixelSize: Style.font.body
            width: parent.width
          }
          Row {
            spacing: Style.space(6)
            Button {
              text: "Hour -"
              foreground: Commons.Color.popups.text
              onClicked: root.shiftSchedule(-1, 0)
            }
            Button {
              text: "Hour +"
              foreground: Commons.Color.popups.text
              onClicked: root.shiftSchedule(1, 0)
            }
            Button {
              text: "Min -"
              foreground: Commons.Color.popups.text
              onClicked: root.shiftSchedule(0, -15)
            }
            Button {
              text: "Min +"
              foreground: Commons.Color.popups.text
              onClicked: root.shiftSchedule(0, 15)
            }
          }
          Button {
            text: root.look().color_palette === "colorblind-safe" ? "Colorblind-safe accents: on" : "Colorblind-safe accents: off"
            foreground: Commons.Color.popups.text
            onClicked: {
              var next = root.look().color_palette === "colorblind-safe" ? "theme" : "colorblind-safe"
              saveProcess.pending = ["omarchy-safe-update", "config", "set", "accessibility.color_palette", next]
              saveProcess.running = true
            }
          }
          Button {
            text: root.look().high_contrast ? "High contrast: on" : "High contrast: off"
            foreground: Commons.Color.popups.text
            onClicked: {
              saveProcess.pending = ["omarchy-safe-update", "config", "set", "accessibility.high_contrast", root.look().high_contrast ? "false" : "true"]
              saveProcess.running = true
            }
          }
          Button {
            text: root.look().reduced_motion ? "Reduced motion: on" : "Reduced motion: off"
            foreground: Commons.Color.popups.text
            onClicked: root.saveSetting("accessibility.reduced_motion", root.look().reduced_motion ? "false" : "true")
          }
          Button {
            text: root.look().large_text ? "Larger text: on" : "Larger text: off"
            foreground: Commons.Color.popups.text
            onClicked: root.saveSetting("accessibility.large_text", root.look().large_text ? "false" : "true")
          }
          Button {
            text: root.look().distinct_shapes ? "Distinct shapes: on" : "Distinct shapes: off"
            foreground: Commons.Color.popups.text
            onClicked: root.saveSetting("accessibility.distinct_shapes", root.look().distinct_shapes ? "false" : "true")
          }
        }

        Row {
          spacing: Style.space(6)
          Button {
            text: "Check now"
            foreground: Commons.Color.popups.text
            onClicked: {
              root.actionNote = "Checking…"
              checkProcess.running = true
            }
          }
          Button {
            text: "Update / Approve"
            foreground: Commons.Color.popups.text
            enabled: root.canApprove()
            opacity: enabled ? 1 : 0.5
            onClicked: {
              root.settingsOpen = false
              root.confirming = true
            }
          }
          Button {
            text: "Settings"
            foreground: Commons.Color.popups.text
            onClicked: {
              root.confirming = false
              root.settingsOpen = !root.settingsOpen
            }
          }
          Button {
            text: "Close"
            foreground: Commons.Color.popups.text
            onClicked: root.close()
          }
        }
      }
    }
    }
  }
}
