pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import Caelestia.Config
import Caelestia.I18n
import qs.components
import qs.components.containers
import qs.components.controls
import qs.services

ColumnLayout {
    id: root

    property var backend
    property string mode: "playlists"
    property string selectedPlaylistId: ""

    signal modeRequested(string mode)
    signal playlistSelected(string id)
    signal searchEdited(string query)
    signal refreshRequested()

    spacing: Tokens.spacing.medium

    RowLayout {
        Layout.fillWidth: true
        spacing: Tokens.spacing.small

        MaterialIcon {
            text: "music_note"
            color: Colours.palette.m3primary
            fontStyle: Tokens.font.icon.medium
        }

        StyledText {
            Layout.fillWidth: true
            text: Tr.tr("Spotify")
            font: Tokens.font.title.medium
        }

        IconButton {
            type: IconButton.Text
            icon: "refresh"
            isRound: true
            disabled: root.backend?.loadingPlaylists ?? false
            onClicked: root.refreshRequested()
        }
    }

    SearchBar {
        id: searchBar

        Layout.fillWidth: true
        placeholderText: Tr.tr("Search songs...")
        onTextChanged: root.searchEdited(text)
    }

    RowLayout {
        Layout.fillWidth: true
        spacing: Tokens.spacing.extraSmall

        TextButton {
            Layout.fillWidth: true
            text: Tr.tr("Library")
            type: root.mode === "playlists" ? TextButton.Filled : TextButton.Tonal
            onClicked: root.modeRequested("playlists")
        }

        TextButton {
            Layout.fillWidth: true
            text: Tr.tr("Ratings")
            type: root.mode === "ratings" ? TextButton.Filled : TextButton.Tonal
            onClicked: root.modeRequested("ratings")
        }
    }

    StyledText {
        Layout.topMargin: Tokens.spacing.small
        text: Tr.tr("PLAYLISTS")
        color: Colours.palette.m3onSurfaceVariant
        font: Tokens.font.label.small
    }

    Item {
        Layout.fillWidth: true
        Layout.fillHeight: true

        StyledListView {
            id: playlistList

            anchors.fill: parent
            clip: true
            spacing: Tokens.spacing.extraSmall / 2
            model: root.backend ? root.backend.playlists : []

            StyledScrollBar.vertical: StyledScrollBar {
                flickable: playlistList
            }

            delegate: Item {
                id: playlistRow

                required property var modelData

                width: playlistList.width
                height: 48

                readonly property bool selected: root.selectedPlaylistId === modelData.id

                StyledRect {
                    anchors.fill: parent
                    anchors.rightMargin: Tokens.spacing.small
                    radius: Tokens.rounding.medium
                    color: playlistRow.selected
                        ? Colours.palette.m3secondaryContainer
                        : "transparent"
                }

                StateLayer {
                    anchors.fill: parent
                    anchors.rightMargin: Tokens.spacing.small
                    radius: Tokens.rounding.medium
                    color: playlistRow.selected
                        ? Colours.palette.m3onSecondaryContainer
                        : Colours.palette.m3onSurface
                    onClicked: root.playlistSelected(playlistRow.modelData.id)
                }

                RowLayout {
                    anchors.fill: parent
                    anchors.leftMargin: Tokens.spacing.small
                    anchors.rightMargin: Tokens.spacing.small
                    spacing: Tokens.spacing.small

                    StyledClippingRect {
                        implicitWidth: 32
                        implicitHeight: 32
                        radius: Tokens.rounding.small
                        color: Colours.palette.m3surfaceContainerHighest

                        MaterialIcon {
                            anchors.centerIn: parent
                            text: "queue_music"
                            color: Colours.palette.m3onSurfaceVariant
                            fontStyle: Tokens.font.icon.small
                            visible: playlistRow.modelData.image_url ? false : true
                        }

                        Image {
                            anchors.fill: parent
                            asynchronous: true
                            fillMode: Image.PreserveAspectCrop
                            source: playlistRow.modelData.image_url || ""
                            visible: source !== "" && status === Image.Ready
                        }
                    }

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 0

                        StyledText {
                            Layout.fillWidth: true
                            text: playlistRow.modelData.name || playlistRow.modelData.id
                            color: playlistRow.selected
                                ? Colours.palette.m3onSecondaryContainer
                                : Colours.palette.m3onSurface
                            font: Tokens.font.label.large
                            elide: Text.ElideRight
                        }

                        StyledText {
                            Layout.fillWidth: true
                            text: `${playlistRow.modelData.track_count ?? 0} ${Tr.tr("tracks")}`
                            color: playlistRow.selected
                                ? Colours.palette.m3onSecondaryContainer
                                : Colours.palette.m3onSurfaceVariant
                            font: Tokens.font.label.small
                            elide: Text.ElideRight
                        }
                    }
                }
            }
        }

        ColumnLayout {
            anchors.centerIn: parent
            visible: playlistList.count === 0
            spacing: Tokens.spacing.small

            StyledText {
                Layout.alignment: Qt.AlignHCenter
                text: (root.backend?.loadingPlaylists ?? false)
                    ? Tr.tr("Loading playlists...")
                    : Tr.tr("No playlists found")
                color: Colours.palette.m3onSurfaceVariant
                font: Tokens.font.body.small
            }
        }
    }
}
