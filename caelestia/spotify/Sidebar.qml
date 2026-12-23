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
    property string playlistFilterText: ""
    property string playlistVisibility: "all"
    property string playlistSort: "recent"

    readonly property bool hasPlaylistFilter: root.playlistFilterText.trim().length > 0
        || root.playlistVisibility !== "all"
    readonly property var visiblePlaylists: {
        const source = root.backend && Array.isArray(root.backend.playlists) ? root.backend.playlists : [];
        const query = root.playlistFilterText.trim().toLowerCase();
        const visibility = root.playlistVisibility;
        const sort = root.playlistSort;
        const lastId = root.backend ? (root.backend.lastPlaylistId || "") : "";
        const list = source.filter(item => {
            if (!item)
                return false;
            if (visibility === "public" && !item.public)
                return false;
            if (visibility === "private" && item.public)
                return false;
            if (!query)
                return true;
            const haystack = `${item.name || ""} ${item.owner || ""} ${item.description || ""}`.toLowerCase();
            return haystack.includes(query);
        });
        if (sort === "name") {
            list.sort((a, b) => String(a.name || "").localeCompare(String(b.name || "")));
        } else if (sort === "tracks") {
            list.sort((a, b) => (Number(b.track_count) || 0) - (Number(a.track_count) || 0));
        } else if (sort === "recent" && lastId) {
            const idx = list.findIndex(item => item.id === lastId);
            if (idx > 0) {
                const last = list.splice(idx, 1)[0];
                list.unshift(last);
            }
        }
        return list;
    }

    readonly property list<MenuItem> visibilityMenuItems: [
        MenuItem {
            text: Tr.tr("All playlists")
            icon: "queue_music"
            value: "all"
        },
        MenuItem {
            text: Tr.tr("Public")
            icon: "public"
            value: "public"
        },
        MenuItem {
            text: Tr.tr("Private")
            icon: "lock"
            value: "private"
        }
    ]

    readonly property list<MenuItem> sortMenuItems: [
        MenuItem {
            text: Tr.tr("Last used first")
            icon: "history"
            value: "recent"
        },
        MenuItem {
            text: Tr.tr("Name (A–Z)")
            icon: "sort_by_alpha"
            value: "name"
        },
        MenuItem {
            text: Tr.tr("Most tracks first")
            icon: "format_list_numbered"
            value: "tracks"
        }
    ]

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

    RowLayout {
        Layout.fillWidth: true
        Layout.topMargin: Tokens.spacing.small
        spacing: Tokens.spacing.extraSmall

        StyledText {
            Layout.fillWidth: true
            text: Tr.tr("PLAYLISTS")
            color: Colours.palette.m3onSurfaceVariant
            font: Tokens.font.label.small
        }

        StyledText {
            visible: root.hasPlaylistFilter
            text: `${root.visiblePlaylists.length}/${root.backend?.playlists?.length ?? 0}`
            color: Colours.palette.m3onSurfaceVariant
            font: Tokens.font.label.small
        }

        IconButton {
            id: visibilityButton
            type: root.playlistVisibility === "all" ? IconButton.Text : IconButton.Tonal
            icon: "filter_list"
            isRound: true
            onClicked: visibilityMenu.expanded = !visibilityMenu.expanded
        }

        IconButton {
            id: sortButton
            type: root.playlistSort === "recent" ? IconButton.Text : IconButton.Tonal
            icon: "sort"
            isRound: true
            onClicked: sortMenu.expanded = !sortMenu.expanded
        }
    }

    SearchBar {
        id: playlistFilterBar
        Layout.fillWidth: true
        placeholderText: Tr.tr("Filter playlists...")
        onTextChanged: root.playlistFilterText = text
    }

    Menu {
        id: visibilityMenu
        attachTo: visibilityButton
        attachSideY: Menu.Bottom
        thisSideY: Menu.Top
        marginY: Tokens.spacing.small
        items: root.visibilityMenuItems
        active: root.visibilityMenuItems.find(item => item.value === root.playlistVisibility) ?? null
        onItemSelected: item => {
            root.playlistVisibility = item.value ?? "all";
        }
    }

    Menu {
        id: sortMenu
        attachTo: sortButton
        attachSideY: Menu.Bottom
        thisSideY: Menu.Top
        marginY: Tokens.spacing.small
        items: root.sortMenuItems
        active: root.sortMenuItems.find(item => item.value === root.playlistSort) ?? null
        onItemSelected: item => {
            root.playlistSort = item.value ?? "recent";
        }
    }

    Item {
        Layout.fillWidth: true
        Layout.fillHeight: true

        StyledListView {
            id: playlistList

            anchors.fill: parent
            clip: true
            spacing: Tokens.spacing.extraSmall / 2
            model: root.visiblePlaylists

            StyledScrollBar.vertical: StyledScrollBar {
                flickable: playlistList
            }

            delegate: Item {
                id: playlistRow

                required property var modelData

                width: playlistList.width
                height: 48

                readonly property bool selected: root.selectedPlaylistId === modelData.id
                readonly property string artSource: root.backend ? root.backend.artFor(modelData.image_url || "") : ""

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
                            visible: playlistRow.artSource === ""
                        }

                        Image {
                            anchors.fill: parent
                            asynchronous: true
                            fillMode: Image.PreserveAspectCrop
                            source: playlistRow.artSource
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
                    : root.hasPlaylistFilter
                        ? Tr.tr("No matching playlists")
                        : Tr.tr("No playlists found")
                color: Colours.palette.m3onSurfaceVariant
                font: Tokens.font.body.small
            }
        }
    }
}
