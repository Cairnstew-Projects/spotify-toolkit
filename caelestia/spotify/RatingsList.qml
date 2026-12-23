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

    signal playRequested(var entry)
    signal removeRequested(string trackId)

    StyledListView {
        id: list

        anchors.fill: parent
        clip: true
        spacing: 2
        model: root.backend ? root.backend.ratings : []

        StyledScrollBar.vertical: StyledScrollBar {
            flickable: list
        }

        delegate: Item {
            id: row

            required property var modelData

            readonly property string artistsText: (modelData.artists || []).join(", ")

            width: list.width
            height: 56

            StyledRect {
                anchors.fill: parent
                anchors.rightMargin: Tokens.spacing.small
                radius: Tokens.rounding.medium
                color: rowLayer.containsMouse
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
                color: Colours.palette.m3onSurface
                onClicked: {
                    if (row.modelData.uri)
                        root.playRequested(row.modelData);
                }
            }

            RowLayout {
                anchors.fill: parent
                anchors.leftMargin: Tokens.spacing.small
                anchors.rightMargin: Tokens.spacing.small
                spacing: Tokens.spacing.small

                StyledRect {
                    implicitWidth: 46
                    implicitHeight: 30
                    radius: Tokens.rounding.full
                    color: Colours.palette.m3secondaryContainer

                    RowLayout {
                        anchors.centerIn: parent
                        spacing: 2

                        MaterialIcon {
                            text: "star"
                            fill: 1
                            color: Colours.palette.m3onSecondaryContainer
                            fontStyle: Tokens.font.icon.small
                        }

                        StyledText {
                            text: row.modelData.rating_text || String(row.modelData.rating)
                            color: Colours.palette.m3onSecondaryContainer
                            font: Tokens.font.label.small
                        }
                    }
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 0

                    StyledText {
                        Layout.fillWidth: true
                        text: row.modelData.name || row.modelData.track_id
                        font: Tokens.font.label.large
                        elide: Text.ElideRight
                    }

                    StyledText {
                        Layout.fillWidth: true
                        text: row.artistsText || Tr.tr("Unknown artist")
                        color: Colours.palette.m3onSurfaceVariant
                        font: Tokens.font.label.small
                        elide: Text.ElideRight
                    }
                }

                StyledText {
                    visible: (row.modelData.count || 0) > 1
                    text: `${row.modelData.count} ${Tr.tr("ratings")}`
                    color: Colours.palette.m3onSurfaceVariant
                    font: Tokens.font.label.small
                }

                IconButton {
                    type: IconButton.Text
                    icon: "delete"
                    isRound: true
                    font: Tokens.font.icon.small
                    disabled: root.backend?.ratingInFlight ?? false
                    onClicked: root.removeRequested(row.modelData.track_id)
                }
            }
        }
    }

    ColumnLayout {
        anchors.centerIn: parent
        spacing: Tokens.spacing.small
        visible: !root.backend || root.backend.ratings.length === 0

        MaterialIcon {
            Layout.alignment: Qt.AlignHCenter
            text: "star_border"
            color: Colours.palette.m3onSurfaceVariant
            fontStyle: Tokens.font.icon.large
        }

        StyledText {
            Layout.alignment: Qt.AlignHCenter
            text: (root.backend?.loadingRatings ?? false)
                ? Tr.tr("Loading ratings...")
                : Tr.tr("No ratings yet — rate a song from the player bar")
            color: Colours.palette.m3onSurfaceVariant
            font: Tokens.font.body.small
        }
    }
}
