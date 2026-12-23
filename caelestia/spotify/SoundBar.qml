pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import Caelestia.Config
import Caelestia.I18n
import qs.components
import qs.components.controls
import qs.services

RowLayout {
    id: root

    property var backend
    property var active

    readonly property bool available: root.backend !== null && root.backend !== undefined
    readonly property bool canControl: root.available
        && root.active !== null && root.active !== undefined
        && root.active.volumeSupported !== false
    readonly property real remoteVolume: root.canControl
        ? Math.max(0, Math.min(1, Number(root.active.volume ?? 0) || 0))
        : 0
    property bool pending: false
    property real pendingVolume: 0
    readonly property real shownVolume: root.pending ? root.pendingVolume : root.remoteVolume

    spacing: Tokens.spacing.small

    function volumeIcon(level) {
        if (level <= 0.001)
            return "volume_off";
        if (level < 0.34)
            return "volume_mute";
        if (level < 0.67)
            return "volume_down";
        return "volume_up";
    }

    function requestVolume(value) {
        if (!root.canControl)
            return;
        const level = Math.max(0, Math.min(1, Number(value) || 0));
        root.pendingVolume = level;
        root.pending = true;
        root.volumeSettle.restart();
        root.backend.setVolume(level);
    }

    Connections {
        target: root.active
        enabled: root.active !== null && root.active !== undefined
        function onVolumeChanged() {
            if (root.pending && Math.abs(root.remoteVolume - root.pendingVolume) < 0.02)
                root.pending = false;
        }
    }

    Timer {
        id: volumeSettle
        interval: 8000
        repeat: false
        onTriggered: root.pending = false
    }

    MaterialIcon {
        Layout.alignment: Qt.AlignVCenter
        text: root.volumeIcon(root.shownVolume)
        color: root.canControl
            ? Colours.palette.m3onSurfaceVariant
            : Qt.alpha(Colours.palette.m3onSurfaceVariant, 0.38)
        fontStyle: Tokens.font.icon.small
    }

    StyledSlider {
        Layout.fillWidth: true
        Layout.alignment: Qt.AlignVCenter
        value: root.shownVolume
        enabled: root.canControl
        interactionOnMove: false
        onInteraction: value => root.requestVolume(value)
    }

    StyledText {
        Layout.preferredWidth: 36
        Layout.alignment: Qt.AlignVCenter
        horizontalAlignment: Text.AlignRight
        text: `${Math.round(root.shownVolume * 100)}%`
        color: root.canControl
            ? Colours.palette.m3onSurfaceVariant
            : Qt.alpha(Colours.palette.m3onSurfaceVariant, 0.38)
        font: Tokens.font.label.small
    }
}
