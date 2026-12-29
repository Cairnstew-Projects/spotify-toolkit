pragma ComponentBehavior: Bound

import "media"
import "spotify"
import QtQuick
import QtQuick.Layouts
import Caelestia.Config
import Caelestia.I18n
import qs.components
import qs.components.controls
import qs.services

Item {
    id: root

    implicitWidth: Tokens.sizes.dashboard.mediaTabWidth
    // The stock mediaTabHeight token (320) is sized for the compact Media
    // tab; the Spotify browser needs a taller dashboard drawer.
    implicitHeight: Math.max(Tokens.sizes.dashboard.mediaTabHeight, 700)

    property string viewMode: "playlists"
    property var selectedRatingTarget: null
    property string searchQuery: ""

    readonly property string currentTrackId: {
        const player = Players.active;
        if (!player || !backend)
            return "";
        // Read metadata in the binding so it re-evaluates on track changes.
        const metadata = player.metadata || {};
        return backend.trackIdFromMetadata(metadata);
    }

    function refreshCurrentView() {
        if (backend.loadingPlaylists || backend.loadingPlaylist)
            return;
        if (root.viewMode === "ratings")
            backend.loadRatings();
        else if (root.viewMode === "search")
            backend.search(root.searchQuery, true);
        else if (root.selectedPlaylistId)
            backend.loadPlaylist(backend.selectedPlaylistId, true);
    }

    BackgroundShapes {
        anchors.fill: parent
    }

    Backend {
        id: backend
    }

    Timer {
        id: searchDebounce

        interval: 350
        repeat: false
        onTriggered: backend.search(root.searchQuery)
    }

    Component.onCompleted: backend.refreshAll()

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: Tokens.padding.large
        spacing: Tokens.spacing.medium

        RowLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            spacing: Tokens.spacing.medium

            Sidebar {
                Layout.fillHeight: true
                Layout.preferredWidth: 220

                backend: backend
                mode: root.viewMode
                selectedPlaylistId: backend.selectedPlaylistId

                onPlaylistSelected: id => {
                    root.viewMode = "playlists";
                    root.selectedRatingTarget = null;
                    backend.loadPlaylist(id);
                }
                onModeRequested: mode => {
                    root.viewMode = mode;
                    if (mode === "ratings")
                        backend.loadRatings();
                }
                onSearchEdited: text => {
                    root.searchQuery = text;
                    if (text.trim().length === 0) {
                        backend.clearSearch();
                        if (root.viewMode === "search")
                            root.viewMode = "playlists";
                        return;
                    }
                    root.viewMode = "search";
                    searchDebounce.restart();
                }
                onRefreshRequested: backend.refreshAll(true)
            }

            ColumnLayout {
                Layout.fillWidth: true
                Layout.fillHeight: true
                spacing: Tokens.spacing.small

                RowLayout {
                    Layout.fillWidth: true
                    spacing: Tokens.spacing.small

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 0

                        StyledText {
                            Layout.fillWidth: true
                            text: root.viewMode === "playlists"
                                ? (backend.selectedPlaylist?.name || Tr.tr("Library"))
                                : root.viewMode === "search"
                                    ? Tr.tr("Search")
                                    : Tr.tr("Your ratings")
                            font: Tokens.font.title.large
                            elide: Text.ElideRight
                            animate: true
                        }

                        StyledText {
                            Layout.fillWidth: true
                            text: {
                                if (root.viewMode === "playlists") {
                                    if (!backend.selectedPlaylist)
                                        return Tr.tr("Choose a playlist from the sidebar");
                                    const count = backend.playlistTrackCount;
                                    const owner = backend.selectedPlaylist.owner;
                                    return owner
                                        ? `${count} ${Tr.tr("tracks")} · ${owner}`
                                        : `${count} ${Tr.tr("tracks")}`;
                                }
                                if (root.viewMode === "search") {
                                    if (backend.loadingSearch)
                                        return Tr.tr("Searching...");
                                    const query = backend.searchQuery;
                                    return query
                                        ? `${backend.searchResults.length} ${Tr.tr("results")} · ${query}`
                                        : Tr.tr("Type to search Spotify");
                                }
                                const total = backend.ratings.length;
                                return `${total} ${Tr.tr("rated songs")}`;
                            }
                            color: Colours.palette.m3onSurfaceVariant
                            font: Tokens.font.label.medium
                            elide: Text.ElideRight
                        }
                    }

                    IconTextButton {
                        text: Tr.tr("Play")
                        icon: "play_arrow"
                        type: IconTextButton.Filled
                        visible: root.viewMode === "playlists" && backend.selectedPlaylist !== null
                        onClicked: backend.playPlaylist(backend.selectedPlaylistId)
                    }

                    IconTextButton {
                        text: Tr.tr("Sort by rating")
                        icon: "sort"
                        type: IconTextButton.Tonal
                        visible: root.viewMode === "playlists" && backend.selectedPlaylist !== null
                        disabled: backend.syncInFlight
                        onClicked: backend.syncPlaylist(backend.selectedPlaylistId)
                    }

                    IconButton {
                        type: IconButton.Text
                        icon: "refresh"
                        isRound: true
                        visible: root.viewMode !== "ratings"
                        disabled: backend.loadingPlaylist
                        onClicked: root.refreshCurrentView()
                    }
                }

                StyledRect {
                    id: banner

                    readonly property bool isError: backend.errorMessage.length > 0

                    Layout.fillWidth: true
                    visible: backend.errorMessage.length > 0 || backend.infoMessage.length > 0
                    implicitHeight: bannerContent.implicitHeight + Tokens.padding.small * 2
                    radius: Tokens.rounding.medium
                    color: isError
                        ? Colours.palette.m3errorContainer
                        : Colours.palette.m3secondaryContainer

                    RowLayout {
                        id: bannerContent

                        anchors.fill: parent
                        anchors.leftMargin: Tokens.padding.medium
                        anchors.rightMargin: Tokens.padding.extraSmall
                        spacing: Tokens.spacing.small

                        MaterialIcon {
                            text: banner.isError ? "error" : "info"
                            color: banner.isError
                                ? Colours.palette.m3onErrorContainer
                                : Colours.palette.m3onSecondaryContainer
                            fontStyle: Tokens.font.icon.small
                        }

                        StyledText {
                            Layout.fillWidth: true
                            text: banner.isError ? backend.errorMessage : backend.infoMessage
                            color: banner.isError
                                ? Colours.palette.m3onErrorContainer
                                : Colours.palette.m3onSecondaryContainer
                            font: Tokens.font.label.small
                            elide: Text.ElideRight
                        }

                        IconButton {
                            type: IconButton.Text
                            icon: "close"
                            isRound: true
                            font: Tokens.font.icon.small
                            onClicked: backend.clearMessages()
                        }
                    }
                }

                Item {
                    Layout.fillWidth: true
                    Layout.fillHeight: true

                    TrackList {
                        anchors.fill: parent
                        visible: root.viewMode !== "ratings"
                        backend: backend
                        tracks: root.viewMode === "search" ? backend.searchResults : backend.tracks
                        currentTrackId: root.currentTrackId
                        ratingTargetId: root.selectedRatingTarget?.id || ""
                        emptyText: root.viewMode === "search"
                            ? (backend.loadingSearch ? Tr.tr("Searching...") : Tr.tr("No results"))
                            : (backend.loadingPlaylist ? Tr.tr("Loading playlist...") : Tr.tr("Select a playlist from the sidebar"))
                        onPlayRequested: (track, index) => {
                            root.selectedRatingTarget = null;
                            if (root.viewMode === "search")
                                backend.playTrack(track, "", null);
                            else
                                backend.playTrack(track, backend.selectedPlaylistId, index);
                        }
                        onRateTargetRequested: track => root.selectedRatingTarget = track
                    }

                    RatingsList {
                        anchors.fill: parent
                        visible: root.viewMode === "ratings"
                        backend: backend
                        onPlayRequested: entry => {
                            root.selectedRatingTarget = null;
                            backend.playTrack(entry, "", null);
                        }
                        onRemoveRequested: trackId => backend.removeRating(trackId)
                    }
                }
            }
        }

        PlayerBar {
            Layout.fillWidth: true
            backend: backend
            selectedTarget: root.selectedRatingTarget
            onClearTargetRequested: root.selectedRatingTarget = null
        }
    }
}
