import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Ui

BarWidget {
  id: root
  moduleName: "io.github.il00k.safe-update"

  readonly property string statePath: (Quickshell.env("XDG_STATE_HOME") || (Quickshell.env("HOME") + "/.local/state")) + "/omarchy-safe-update/status.json"
  readonly property color blue: "#2F80ED"
  readonly property color orange: "#E8833A"
  readonly property color gray: "#8A8F98"

  property var statusData: null

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  function refresh() {
    statusProcess.running = true
  }

  function statusColor() {
    if (!root.statusData) return root.gray
    if (root.statusData.color === "blue") return root.blue
    if (root.statusData.color === "orange") return root.orange
    return root.gray
  }

  Component.onCompleted: refresh()

  FileView {
    path: root.statePath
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
          root.statusData = { label: "Status unavailable", color: "orange", detail: "Could not read updater status." }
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

  WidgetButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: root.statusData && root.statusData.label ? root.statusData.label : "Not checked yet"
    tooltipText: root.statusData && root.statusData.detail ? root.statusData.detail : "Safe Update"
    active: true
    activeColor: root.statusColor()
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
}
