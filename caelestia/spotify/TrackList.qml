pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import Caelestia.Config
import Caelestia.I18n
import qs.components
import qs.components.containers
import qs.components.controls
import qs.services

Item {
    id: root

    property var backend
    property var tracks: []
    property string currentTrackId: ""
    property string ratingTargetId: ""
    property string emptyText: Tr.tr("Select a playlist or search for songs")

    signal playRequested(var track, int index)
    signal rateTargetRequested(var track)

    StyledListView {
        id: list

        anchors.fill: parent
        clip: true
        spacing: 2
        model: root.tracks

        StyledScrollBar.vertical: StyledScrollBar {
            flickable: list
        }

        delegate: Item {
            id: track

            required property var modelData
            required property int index

            readonly property bool current: !!root.currentTrackId && modelData.id === root.currentTrackId
            readonly property bool isRatingTarget: !!root.ratingTargetId && modelData.id === root.ratingTargetId
            readonly property string artSource: root.backend ? root.backend.artFor(modelData.image_url || "") : ""
            readonly property bool hasRating: root.backend ? root.backend.ratingFor(modelData.id) !== null : false
            readonly property string ratingText: root.backend ? root.backend.ratingTextFor(modelData.id) : ""
            readonly property string artistsText: (modelData.artists || []).join(", ")
            readonly property string subtitle: modelData.album
                ? `${artistsText || Tr.tr("Unknown artist")} · ${modelData.album}`
                : (artistsText || Tr.tr("Unknown artist"))

            width: list.width
            height: 56

            StyledRect {
                anchors.fill: parent
                anchors.rightMargin: Tokens.spacing.small
                radius: Tokens.rounding.medium
                color: track.current
                    ? Colours.palette.m3secondaryContainer
                    : rowLayer.containsMouse
                        ? Colours.palette.m3surfaceContainerHigh
                        : "transparent"

                Behavior on color {
                    CAnim {}
                }
            }

            StateLayer {
                id: rowLayer

                anchors.fill: parent
                anchors.rightMargin: Tokens.spacing.small
                radius: Tokens.rounding.medium
                color: track.current
                    ? Colours.palette.m3onSecondaryContainer
                    : Colours.palette.m3onSurface
                onClicked: root.playRequested(track.modelData, track.index)
            }

            RowLayout {
                anchors.fill: parent
                anchors.leftMargin: Tokens.spacing.small
                anchors.rightMargin: Tokens.spacing.medium
                spacing: Tokens.spacing.small

                Item {
                    Layout.preferredWidth: 24
                    Layout.fillHeight: true

                    StyledText {
                        anchors.centerIn: parent
                        text: track.index + 1
                        visible: !track.current && !rowLayer.containsMouse
                        color: Colours.palette.m3onSurfaceVariant
                        font: Tokens.font.label.small
                    }

                    MaterialIcon {
                        anchors.centerIn: parent
                        text: track.current ? "graphic_eq" : "play_arrow"
                        visible: track.current || rowLayer.containsMouse
                        color: track.current
                            ? Colours.palette.m3onSecondaryContainer
                            : Colours.palette.m3primary
                        fontStyle: Tokens.font.icon.small
                    }
                }

                StyledClippingRect {
                    implicitWidth: 38
                    implicitHeight: 38
                    radius: Tokens.rounding.small
                    color: Colours.palette.m3surfaceContainerHighest

                    MaterialIcon {
                        anchors.centerIn: parent
                        text: "music_note"
                        color: Colours.palette.m3onSurfaceVariant
                        fontStyle: Tokens.font.icon.small
                        visible: track.artSource === ""
                    }

                    Image {
                        anchors.fill: parent
                        asynchronous: true
                        fillMode: Image.PreserveAspectCrop
                        source: track.artSource
                        visible: source !== "" && status === Image.Ready
                    }
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 0

                    StyledText {
                        Layout.fillWidth: true
                        text: track.modelData.name || track.modelData.id
                        color: track.current
                            ? Colours.palette.m3onSecondaryContainer
                            : Colours.palette.m3onSurface
                        font: Tokens.font.label.large
                        elide: Text.ElideRight
                    }

                    StyledText {
                        Layout.fillWidth: true
                        text: track.subtitle
                        color: track.current
                            ? Colours.palette.m3onSecondaryContainer
                            : Colours.palette.m3onSurfaceVariant
                        font: Tokens.font.label.small
                        elide: Text.ElideRight
                    }
                }

                // Clicking the rating chip selects this track as the rater
                // target instead of starting playback.
                StyledRect {
                    implicitWidth: 68
                    implicitHeight: 30
                    radius: Tokens.rounding.full
                    color: track.isRatingTarget
                        ? Colours.palette.m3primary
                        : track.hasRating
                            ? Colours.palette.m3secondaryContainer
                            : Colours.palette.m3surfaceContainerHighest

                    Behavior on color {
                        CAnim {}
                    }

                    StateLayer {
                        anchors.fill: parent
                        disabled: !root.backend
                        onClicked: root.rateTargetRequested(track.modelData)
                    }

                    RowLayout {
                        anchors.centerIn: parent
                        spacing: 2

                        MaterialIcon {
                            text: track.hasRating ? "star" : "star_border"
                            fill: track.hasRating ? 1 : 0
                            color: track.isRatingTarget
                                ? Colours.palette.m3onPrimary
                                : track.hasRating
                                    ? Colours.palette.m3onSecondaryContainer
                                    : Colours.palette.m3onSurfaceVariant
                            fontStyle: Tokens.font.icon.small
                        }

                        StyledText {
                            text: track.hasRating ? track.ratingText : "—"
                            color: track.isRatingTarget
                                ? Colours.palette.m3onPrimary
                                : track.hasRating
                                    ? Colours.palette.m3onSecondaryContainer
                                    : Colours.palette.m3onSurfaceVariant
                            font: Tokens.font.label.small
                        }
                    }
                }
            }
        }
    }

    ColumnLayout {
        anchors.centerIn: parent
        spacing: Tokens.spacing.small
        visible: root.tracks.length === 0

        MaterialIcon {
            Layout.alignment: Qt.AlignHCenter
            text: "music_note"
            color: Colours.palette.m3onSurfaceVariant
            fontStyle: Tokens.font.icon.large
        }

        StyledText {
            Layout.alignment: Qt.AlignHCenter
            text: root.emptyText
            color: Colours.palette.m3onSurfaceVariant
            font: Tokens.font.body.small
        }
    }
}
