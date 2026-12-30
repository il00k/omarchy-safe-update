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

  implicitWidth: Math.max(button.implicitWidth, root.look().high_contrast ? contrastLabel.implicitWidth + 18 : 0)
  implicitHeight: button.implicitHeight

  function look() {
    var fromStatus = (root.statusData && root.statusData.accessibility) ? root.statusData.accessibility : {
      color_palette: "theme",
      status_text_labels: true,
      high_contrast: false,
      distinct_shapes: true,
      large_text: false,
      reduced_motion: false
    }
    return {
      color_palette: setting("colorPalette", fromStatus.color_palette),
      status_text_labels: setting("statusTextLabels", fromStatus.status_text_labels),
      high_contrast: setting("highContrast", fromStatus.high_contrast),
      distinct_shapes: setting("distinctShapes", fromStatus.distinct_shapes),
      large_text: setting("largeText", fromStatus.large_text),
      reduced_motion: setting("reducedMotion", fromStatus.reduced_motion)
    }
  }

  function refresh() {
    statusProcess.running = true
  }

  function statusColor() {
    var colorName = root.statusData && root.statusData.color ? root.statusData.color : "gray"
    var palette = root.look().color_palette
    if (palette === "colorblind-safe") {
      if (colorName === "blue") return root.colorblindBlue
      if (colorName === "orange") return root.colorblindOrange
      return root.colorblindGray
    }
    if (colorName === "blue") return Commons.Color.accent
    if (colorName === "orange") return Commons.Color.warning
    return Commons.Color.muted
  }

  function shapeFor(colorName) {
    if (colorName === "blue") return "▲"
    if (colorName === "orange") return "■"
    return "●"
  }

  function barText() {
    var label = root.statusData && root.statusData.label ? root.statusData.label : "Not checked yet"
    var colorName = root.statusData && root.statusData.color ? root.statusData.color : "gray"
    var look = root.look()
    var parts = []
    if (look.distinct_shapes) parts.push(root.shapeFor(colorName))
    if (look.status_text_labels) parts.push(label)
    if (parts.length === 0) parts.push(label)
    return parts.join(" ")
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
          root.statusData = { label: "Status unavailable", color: "orange", detail: "Could not read updater status.", bar_text: "Status unavailable" }
        }
      }
    }
  }

  Process {
    id: openProcess
    command: ["omarchy-safe-update", "open"]
  }

  Process {
    id: cancelProcess
    command: ["omarchy-safe-update", "cancel"]
    onExited: root.refresh()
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
    text: root.barText()
    tooltipText: root.statusData && root.statusData.detail ? root.statusData.detail : "Safe Update"
    active: true
    activeColor: root.statusColor()
    // Current Omarchy WidgetButton exposes fontSize, not a font group.
    fontSize: root.look().large_text ? Math.round(Style.font.body * 1.25) : Style.font.body
    // Bold is not a WidgetButton property. High contrast draws its own label.
    labelVisible: !root.look().high_contrast
    Accessible.name: root.statusData && root.statusData.label ? root.statusData.label : "Safe Update"
    Accessible.description: root.statusData && root.statusData.detail ? root.statusData.detail : "Safe Update status"
    onPressed: function(mouseButton) {
      if (mouseButton === Qt.RightButton) {
        cancelProcess.running = true
      } else if (mouseButton === Qt.MiddleButton) {
        Quickshell.execDetached(["omarchy-safe-update", "check"])
      } else {
        openProcess.running = true
      }
    }
  }

  Text {
    id: contrastLabel
    visible: root.look().high_contrast
    anchors.centerIn: parent
    text: root.barText()
    color: root.statusColor()
    font.family: button.fontFamily
    font.pixelSize: button.fontSize
    font.bold: true
    textFormat: Text.PlainText
  }
}
