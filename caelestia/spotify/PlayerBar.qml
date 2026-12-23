pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import Quickshell.Services.Mpris
import Caelestia.Config
import Caelestia.I18n
import qs.components
import qs.components.controls
import qs.services

StyledRect {
    id: root

    property var backend
    property var selectedTarget: null

    signal clearTargetRequested()

    readonly property var active: Players.active
    readonly property bool hasActive: root.active !== null && root.active !== undefined
    readonly property bool activePlaying: root.hasActive && root.active.isPlaying
    readonly property bool hasUnknownLength: (root.active?.length ?? 0) > 2147483647
    readonly property string artUrl: root.hasActive ? Players.getArtUrl(root.active) : ""
    readonly property string artSource: root.backend ? root.backend.artFor(root.artUrl) : ""

    readonly property string activeTrackId: {
        if (!root.hasActive || !root.backend)
            return "";
        // Read metadata in the binding so it re-evaluates on track changes.
        const metadata = root.active.metadata || {};
        return root.backend.trackIdFromMetadata(metadata);
    }

    readonly property bool targetIsSelected: !!(root.selectedTarget && root.selectedTarget.id)
    readonly property string targetId: root.targetIsSelected ? root.selectedTarget.id : root.activeTrackId
    readonly property bool hasTarget: root.targetIsSelected || root.activeTrackId.length > 0
    readonly property string targetTitle: root.targetIsSelected
        ? (root.selectedTarget.name || root.targetId)
        : (root.active?.trackTitle || Tr.tr("Nothing playing"))
    readonly property string targetArtist: root.targetIsSelected
        ? (root.selectedTarget.artists || []).join(", ")
        : (root.active?.trackArtist || "")
    readonly property var ratingEntry: {
        const idx = root.backend ? root.backend.ratingIndex : {};
        return root.targetId ? idx[root.targetId] : undefined;
    }
    readonly property bool hasRating: root.ratingEntry !== undefined
    readonly property real rating: root.hasRating ? root.ratingEntry.rating : 0
    readonly property int ratingCount: root.hasRating ? (root.ratingEntry.count || 0) : 0
    readonly property string ratingText: root.hasRating
        ? (root.ratingEntry.rating_text || String(root.ratingEntry.rating))
        : ""
    readonly property bool ratingBusy: !root.hasTarget || (root.backend ? root.backend.ratingInFlight : false)
    readonly property string shuffleMode: root.backend ? (root.backend.shuffleMode || "off") : "off"

    readonly property list<MenuItem> shuffleMenuItems: [
        MenuItem {
            text: Tr.tr("Shuffle off")
            icon: "shuffle"
            value: "off"
        },
        MenuItem {
            text: Tr.tr("Shuffle")
            icon: "shuffle"
            value: "shuffle"
        },
        MenuItem {
            text: Tr.tr("Smart shuffle")
            icon: "auto_awesome"
            value: "smart"
        },
        MenuItem {
            text: Tr.tr("Smart shuffle + recommendations")
            icon: "recommend"
            value: "smart_recs"
        }
    ]

    function shuffleIcon() {
        if (root.shuffleMode === "smart")
            return "auto_awesome";
        if (root.shuffleMode === "smart_recs")
            return "recommend";
        return "shuffle";
    }

    implicitHeight: 148
    color: Colours.tPalette.m3surfaceContainer
    radius: Tokens.rounding.large

    function submitRating(score) {
        if (!root.hasTarget || !root.backend)
            return;
        if (root.targetIsSelected)
            root.backend.rateTrack(root.selectedTarget, score);
        else
            root.backend.rateCurrent(score);
    }

    function lengthStr(length) {
        if (length < 0)
            return "-:--";
        const hours = Math.floor(length / 3600);
        const mins = Math.floor((length % 3600) / 60);
        const secs = Math.floor(length % 60).toString().padStart(2, "0");
        if (hours > 0)
            return `${hours}:${mins.toString().padStart(2, "0")}:${secs}`;
        return `${mins}:${secs}`;
    }

    Timer {
        running: root.activePlaying
        interval: GlobalConfig.dashboard.mediaUpdateInterval
        triggeredOnStart: true
        repeat: true
        onTriggered: Players.active?.positionChanged()
    }

    RowLayout {
        anchors.fill: parent
        anchors.margins: Tokens.padding.medium
        spacing: Tokens.spacing.large

        // ── Now playing + transport ──────────────────────────────────────
        RowLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            spacing: Tokens.spacing.medium

            StyledClippingRect {
                Layout.preferredWidth: 68
                Layout.preferredHeight: 68
                Layout.alignment: Qt.AlignVCenter
                radius: Tokens.rounding.medium
                color: Colours.palette.m3surfaceContainerHighest

                MaterialIcon {
                    anchors.centerIn: parent
                    text: "music_note"
                    color: Colours.palette.m3onSurfaceVariant
                    fontStyle: Tokens.font.icon.large
                    visible: root.artSource === ""
                }

                Image {
                    anchors.fill: parent
                    asynchronous: true
                    fillMode: Image.PreserveAspectCrop
                    source: root.artSource
                    visible: source !== "" && status === Image.Ready
                }
            }

            ColumnLayout {
                Layout.fillWidth: true
                Layout.fillHeight: true
                spacing: Tokens.spacing.extraSmall

                StyledText {
                    Layout.fillWidth: true
                    text: root.hasActive ? (root.active.trackTitle || Tr.tr("Unknown title")) : Tr.tr("Nothing playing")
                    font: Tokens.font.title.medium
                    elide: Text.ElideRight
                    animate: true
                }

                StyledText {
                    Layout.fillWidth: true
                    text: root.hasActive ? (root.active.trackArtist || Tr.tr("Unknown artist")) : Tr.tr("Pick a track to start listening")
                    color: Colours.palette.m3onSurfaceVariant
                    font: Tokens.font.label.small
                    elide: Text.ElideRight
                    animate: true
                }

                RowLayout {
                    Layout.fillWidth: true
                    Layout.topMargin: Tokens.spacing.extraSmall
                    spacing: Tokens.spacing.extraSmall

                    IconButton {
                        id: shuffleButton
                        type: root.shuffleMode !== "off" ? IconButton.Tonal : IconButton.Text
                        icon: root.shuffleIcon()
                        isRound: true
                        font: Tokens.font.icon.small
                        disabled: !root.backend || root.backend.shuffleInFlight
                        onClicked: shuffleMenu.expanded = !shuffleMenu.expanded
                    }

                    IconButton {
                        type: IconButton.Tonal
                        icon: "skip_previous"
                        isRound: true
                        font: Tokens.font.icon.small
                        disabled: !(root.active?.canGoPrevious ?? false)
                        onClicked: root.active?.previous()
                    }

                    IconButton {
                        icon: root.activePlaying ? "pause" : "play_arrow"
                        isRound: true
                        font: Tokens.font.icon.small
                        disabled: !(root.active?.canTogglePlaying ?? false)
                        onClicked: root.active?.togglePlaying()
                    }

                    IconButton {
                        type: IconButton.Tonal
                        icon: "skip_next"
                        isRound: true
                        font: Tokens.font.icon.small
                        disabled: !(root.active?.canGoNext ?? false)
                        onClicked: root.active?.next()
                    }

                    StyledText {
                        Layout.preferredWidth: 34
                        horizontalAlignment: Text.AlignHCenter
                        text: root.lengthStr(root.active?.position ?? -1)
                        color: Colours.palette.m3onSurfaceVariant
                        font: Tokens.font.label.small
                    }

                    StyledSlider {
                        Layout.fillWidth: true
                        value: root.active ? root.active.position / (root.active.length || 1) : 0
                        enabled: (root.active?.canSeek ?? false) && !root.hasUnknownLength
                        wavy: true
                        animateWave: root.activePlaying
                        waveFrequency: 5
                        waveDuration: 2000
                        interactionOnMove: false
                        onInteraction: value => {
                            const active = root.active;
                            if (active?.canSeek && active?.positionSupported)
                                active.position = value * active.length;
                        }
                    }

                    StyledText {
                        Layout.preferredWidth: 34
                        horizontalAlignment: Text.AlignHCenter
                        text: root.hasUnknownLength ? "--:--" : root.lengthStr(root.active?.length ?? -1)
                        color: Colours.palette.m3onSurfaceVariant
                        font: Tokens.font.label.small
                    }
                }

                SoundBar {
                    Layout.fillWidth: true
                    Layout.topMargin: Tokens.spacing.extraSmall
                    backend: root.backend
                    active: root.active
                }
            }
        }

        StyledRect {
            Layout.fillHeight: true
            Layout.topMargin: Tokens.spacing.small
            Layout.bottomMargin: Tokens.spacing.small
            implicitWidth: 1
            color: Colours.palette.m3outlineVariant
        }

        // ── Integrated rater ─────────────────────────────────────────────
        ColumnLayout {
            Layout.preferredWidth: 380
            Layout.fillHeight: true
            spacing: Tokens.spacing.extraSmall

            RowLayout {
                Layout.fillWidth: true
                spacing: Tokens.spacing.small

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 0

                    StyledText {
                        Layout.fillWidth: true
                        text: root.targetIsSelected
                            ? Tr.tr("RATE SELECTED TRACK")
                            : Tr.tr("RATE NOW PLAYING")
                        color: Colours.palette.m3primary
                        font: Tokens.font.label.small
                    }

                    StyledText {
                        Layout.fillWidth: true
                        text: root.targetArtist.length > 0
                            ? `${root.targetTitle} · ${root.targetArtist}`
                            : root.targetTitle
                        font: Tokens.font.label.medium
                        elide: Text.ElideRight
                    }
                }

                IconButton {
                    type: IconButton.Text
                    icon: "close"
                    isRound: true
                    font: Tokens.font.icon.small
                    visible: root.targetIsSelected
                    onClicked: root.clearTargetRequested()
                }

                IconButton {
                    type: IconButton.Text
                    icon: "delete"
                    isRound: true
                    font: Tokens.font.icon.small
                    visible: root.hasRating
                    disabled: root.ratingBusy
                    onClicked: root.backend?.removeRating(root.targetId)
                }
            }

            StyledText {
                Layout.fillWidth: true
                text: root.hasRating
                    ? `${Tr.tr("Average")}: ${root.ratingText}/10 · ${root.ratingCount} ${root.ratingCount === 1 ? Tr.tr("rating") : Tr.tr("ratings")}`
                    : Tr.tr("Not rated yet")
                color: Colours.palette.m3onSurfaceVariant
                font: Tokens.font.label.small
                elide: Text.ElideRight
            }

            Item {
                Layout.fillHeight: true
            }

            RatingBar {
                Layout.fillWidth: true
                rating: root.rating
                hasRating: root.hasRating
                busy: root.ratingBusy
                onRateRequested: score => root.submitRating(score)
            }
        }
    }

    Menu {
        id: shuffleMenu
        attachTo: shuffleButton
        attachSideX: Menu.Right
        thisSideX: Menu.Left
        attachSideY: Menu.Top
        thisSideY: Menu.Bottom
        marginX: Tokens.spacing.small
        marginY: Tokens.spacing.small
        items: root.shuffleMenuItems
        active: root.shuffleMenuItems.find(item => item.value === root.shuffleMode) ?? null
        onItemSelected: item => {
            if (root.backend && item.value)
                root.backend.setShuffleMode(item.value);
        }
    }
}
