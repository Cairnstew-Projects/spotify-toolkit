pragma ComponentBehavior: Bound

import QtQuick
import Quickshell.Io

Item {
    id: root

    // Replaced at package build time with the absolute wrapper path (the
    // `spotify` wrapper sources the runtime env file and sets the token cache).
    readonly property string command: "@SPOTIFY_UI@"

    property var playlists: []
    property var selectedPlaylist: null
    property var tracks: []
    property var searchResults: []
    property var ratings: []
    property var ratingIndex: ({})
    property string selectedPlaylistId: ""
    property string lastPlaylistId: ""
    readonly property int playlistTrackCount: root.tracks.length > 0
        ? root.tracks.length
        : (root.selectedPlaylist ? (root.selectedPlaylist.track_count || 0) : 0)
    property string searchQuery: ""
    property bool loadingPlaylists: false
    property bool loadingPlaylist: false
    property bool loadingSearch: false
    property bool loadingRatings: false
    property bool ratingInFlight: false
    property bool syncInFlight: false
    property bool shuffleInFlight: false
    property string shuffleMode: "off"
    property string shufflePlaylistId: ""
    property bool shuffleAvailable: false
    property var artworkIndex: ({})
    property var artworkQueue: []
    property var artworkQueued: ({})
    property var artworkBatch: []
    property bool artworkBusy: false
    property string errorMessage: ""
    property string infoMessage: ""

    signal playlistLoaded()

    function _log(message) {
        console.log("[spm] " + message);
    }

    function _warn(message, detail) {
        const text = detail ? String(detail).trim().slice(0, 300) : "";
        console.warn("[spm] " + message + (text ? ": " + text : ""));
    }

    function clearMessages() {
        root.errorMessage = "";
        root.infoMessage = "";
    }

    function _cleanError(stderrText) {
        const lines = String(stderrText || "").trim().split("\n")
            .filter(line => line.trim().length > 0 && !line.includes("spm.rate_limit"));
        const last = lines.length ? lines[lines.length - 1] : "";
        const cleaned = last.replace(/^.*?\berror:\s*/i, "").trim();
        return cleaned || last.trim();
    }

    function _parse(text, stderrText) {
        const raw = (text || "").trim();
        if (!raw) {
            const detail = root._cleanError(stderrText);
            root.errorMessage = detail
                ? detail
                : "Spotify backend returned no data";
            root._warn("backend request failed", detail || "no data");
            return null;
        }
        try {
            return JSON.parse(raw);
        } catch (e) {
            root.errorMessage = "Could not parse Spotify backend response";
            root._warn("could not parse backend response", e);
            return null;
        }
    }

    function _indexTracks(list) {
        const idx = Object.assign({}, root.ratingIndex);
        let changed = false;
        for (const track of list || []) {
            if (track && track.id && track.rating !== null && track.rating !== undefined) {
                idx[track.id] = {
                    track_id: track.id,
                    rating: track.rating,
                    rating_text: track.rating_text || "",
                    count: track.rating_count || 0
                };
                changed = true;
            }
        }
        if (changed)
            root.ratingIndex = idx;
    }

    // Quickshell exposes MPRIS object-path metadata (mpris:trackid) as a
    // QVariant wrapper whose String() form is
    //   QVariant(QDBusObjectPath, QDBusObjectPath("/com/spotify/track/t<id>"))
    // so match the Spotify id characters instead of anchoring at end-of-string.
    // Fall back to xesam:url (a plain string) for other players/bridges.
    function trackIdFromMetadata(metadata) {
        const meta = metadata || {};
        const raw = String(meta["mpris:trackid"] ?? "");
        const fromTrackId = raw.match(/\/com\/spotify\/track\/t([A-Za-z0-9]+)/);
        if (fromTrackId)
            return fromTrackId[1];
        const url = String(meta["xesam:url"] ?? "");
        const fromUrl = url.match(/\/track\/([A-Za-z0-9]+)/);
        return fromUrl ? fromUrl[1] : "";
    }

    function ratingFor(trackId) {
        if (!trackId)
            return null;
        const entry = root.ratingIndex[trackId];
        return entry ? entry.rating : null;
    }

    function ratingCountFor(trackId) {
        if (!trackId)
            return 0;
        const entry = root.ratingIndex[trackId];
        return entry ? entry.count : 0;
    }

    function ratingTextFor(trackId) {
        if (!trackId)
            return "";
        const entry = root.ratingIndex[trackId];
        return entry ? (entry.rating_text || String(entry.rating)) : "";
    }

    function _applyLocalRating(trackId, rating, count, ratingText) {
        const idx = Object.assign({}, root.ratingIndex);
        if (rating === null || rating === undefined)
            delete idx[trackId];
        else
            idx[trackId] = {
                track_id: trackId,
                rating: rating,
                rating_text: ratingText || "",
                count: count || 0
            };
        root.ratingIndex = idx;

        const patch = list => list.map(track => track && track.id === trackId
            ? Object.assign({}, track, {
                rating: rating === undefined ? null : rating,
                rating_count: count || 0,
                rating_text: ratingText || ""
            })
            : track);
        root.tracks = patch(root.tracks);
        root.searchResults = patch(root.searchResults);
    }

    function _setErrorFrom(stderrText) {
        const detail = root._cleanError(stderrText);
        root.errorMessage = detail || "Spotify backend request failed";
        root._warn("backend command failed", detail || "no error output");
    }

    // -- reading ---------------------------------------------------------

    function loadPlaylists(refresh) {
        if (playlistsProc.running)
            return;
        root._log("ui playlists" + (refresh ? " --refresh" : ""));
        root.loadingPlaylists = true;
        root.errorMessage = "";
        const args = [root.command, "ui", "playlists"];
        if (refresh)
            args.push("--refresh");
        playlistsProc.command = args;
        playlistsProc.running = true;
    }

    function loadPlaylist(id, refresh) {
        if (!id || playlistProc.running)
            return;
        root._log("ui playlist " + id + (refresh ? " --refresh" : ""));
        root.selectedPlaylistId = id;
        root.lastPlaylistId = id;
        root.loadingPlaylist = true;
        root.errorMessage = "";
        const args = [root.command, "ui", "playlist", id];
        if (refresh)
            args.push("--refresh");
        playlistProc.command = args;
        playlistProc.running = true;
    }

    function search(query, refresh) {
        const q = query.trim();
        root.searchQuery = q;
        if (!q) {
            root.searchResults = [];
            return;
        }
        if (searchProc.running) {
            searchProc.running = false;
            searchProc.requested = "";
        }
        root._log("ui search " + q + (refresh ? " --refresh" : ""));
        root.loadingSearch = true;
        root.errorMessage = "";
        searchProc.requested = q;
        const args = [root.command, "ui", "search", q, "--limit", "40"];
        if (refresh)
            args.push("--refresh");
        searchProc.command = args;
        searchProc.running = true;
    }

    function clearSearch() {
        root.searchQuery = "";
        root.searchResults = [];
        if (searchProc.running)
            searchProc.running = false;
    }

    function loadRatings() {
        if (ratingsProc.running)
            return;
        root._log("ui ratings");
        root.loadingRatings = true;
        ratingsProc.command = [root.command, "ui", "ratings", "--limit", "200"];
        ratingsProc.running = true;
    }

    function _applyShuffleState(data) {
        root.shuffleMode = typeof data.mode === "string" ? data.mode : "off";
        root.shuffleAvailable = !!data.available;
        root.shufflePlaylistId = typeof data.playlist_id === "string" ? data.playlist_id : "";
    }

    function loadShuffleState() {
        if (shuffleStatusProc.running)
            return;
        root._log("ui shuffle");
        shuffleStatusProc.command = [root.command, "ui", "shuffle"];
        shuffleStatusProc.running = true;
    }

    function setShuffleMode(mode) {
        if (!mode || root.shuffleInFlight)
            return;
        root._log("ui shuffle " + mode);
        root.shuffleInFlight = true;
        root.errorMessage = "";
        root.infoMessage = "";
        shuffleProc.command = [root.command, "ui", "shuffle", mode];
        shuffleProc.running = true;
    }

    // Artwork is cached to local files by the backend: Qt 6.12's HTTP/2
    // client crashes on remote image responses, so QML must only load file://
    // URIs.  Requests are batched into one `ui artwork` process.
    function artFor(url) {
        const source = typeof url === "string" ? url : "";
        if (!source)
            return "";
        if (source.startsWith("file://") || source.startsWith("/"))
            return source;
        const resolved = root.artworkIndex[source];
        if (resolved !== undefined)
            return resolved;
        root._queueArtwork(source);
        return "";
    }

    function _queueArtwork(url) {
        if (root.artworkQueued[url])
            return;
        const queued = Object.assign({}, root.artworkQueued);
        queued[url] = true;
        root.artworkQueued = queued;
        root.artworkQueue = root.artworkQueue.concat([url]);
        if (!artworkTimer.running)
            artworkTimer.restart();
    }

    function _flushArtwork() {
        if (root.artworkBusy || root.artworkQueue.length === 0)
            return;
        const batch = root.artworkQueue.slice(0, 24);
        root.artworkQueue = root.artworkQueue.slice(batch.length);
        root.artworkBatch = batch;
        root.artworkBusy = true;
        artworkProc.command = [root.command, "ui", "artwork", ...batch];
        artworkProc.running = true;
    }

    Timer {
        id: artworkTimer

        interval: 80
        repeat: false
        onTriggered: root._flushArtwork()
    }

    function refreshAll(refresh) {
        root._log("refresh all" + (refresh ? " (force)" : ""));
        root.loadPlaylists(refresh);
        root.loadRatings();
        root.loadShuffleState();
        if (root.selectedPlaylistId)
            root.loadPlaylist(root.selectedPlaylistId, refresh);
        if (root.searchQuery.trim().length > 0)
            root.search(root.searchQuery, refresh);
    }

    // -- playback --------------------------------------------------------

    function playTrack(track, playlistId, position) {
        if (!track || !(track.uri || track.id))
            return;
        const ref = track.uri || track.id;
        const args = ["ui", "play", ref];
        if (playlistId) {
            args.push("--playlist", playlistId);
            if (position !== undefined && position !== null)
                args.push("--position", String(position));
            root.lastPlaylistId = playlistId;
        }
        root._log(`ui play ${ref}${playlistId ? " --playlist " + playlistId : ""}`);
        root.errorMessage = "";
        playProc.command = [root.command, ...args];
        playProc.running = true;
    }

    function playPlaylist(id) {
        if (!id)
            return;
        root._log("ui play-playlist " + id);
        root.lastPlaylistId = id;
        root.errorMessage = "";
        playProc.command = [root.command, "ui", "play-playlist", id];
        playProc.running = true;
    }

    function setVolume(value) {
        const level = Math.round(Math.max(0, Math.min(1, Number(value) || 0)) * 100);
        if (volumeProc.running) {
            volumeProc.pending = level;
            root._log("ui volume queued " + level);
            return;
        }
        root._log("ui volume " + level);
        root.errorMessage = "";
        volumeProc.command = [root.command, "ui", "volume", String(level)];
        volumeProc.running = true;
    }

    // -- rating ----------------------------------------------------------

    function rateTrack(track, score) {
        if (!track || !track.id || root.ratingInFlight)
            return;
        root._log(`ui rate ${score} for ${track.id}`);
        root.ratingInFlight = true;
        root.errorMessage = "";
        root.infoMessage = "";
        rateProc.command = [
            root.command,
            "ui",
            "rate",
            String(score),
            "--track-json",
            JSON.stringify(track)
        ];
        rateProc.running = true;
    }

    function rateCurrent(score) {
        if (root.ratingInFlight)
            return;
        root._log("ui rate-current " + score);
        root.ratingInFlight = true;
        root.errorMessage = "";
        root.infoMessage = "";
        rateProc.command = [root.command, "ui", "rate-current", String(score)];
        rateProc.running = true;
    }

    function removeRating(trackId) {
        if (!trackId || root.ratingInFlight)
            return;
        root._log("ui remove-rating " + trackId);
        root.ratingInFlight = true;
        root.errorMessage = "";
        root.infoMessage = "";
        removeRatingProc.command = [root.command, "ui", "remove-rating", trackId];
        removeRatingProc.running = true;
    }

    function syncPlaylist(id) {
        if (!id || root.syncInFlight)
            return;
        root._log("ui sync " + id);
        root.syncInFlight = true;
        root.errorMessage = "";
        root.infoMessage = "";
        syncProc.command = [root.command, "ui", "sync", id];
        syncProc.running = true;
    }

    // -- processes -------------------------------------------------------

    Process {
        id: playlistsProc

        stdout: StdioCollector {
            onStreamFinished: {
                if ((text || "").trim().length === 0)
                    return;
                const data = root._parse(text);
                if (!data)
                    return;
                root.errorMessage = "";
                root.playlists = Array.isArray(data.playlists) ? data.playlists : [];
                if (typeof data.last_playlist_id === "string")
                    root.lastPlaylistId = data.last_playlist_id;
                if (root.selectedPlaylistId === "" && root.playlists.length > 0) {
                    const last = root.lastPlaylistId;
                    const hasLast = last !== "" && root.playlists.some(item => item && item.id === last);
                    root.loadPlaylist(hasLast ? last : root.playlists[0].id);
                }
            }
        }
        stderr: StdioCollector {
            id: playlistsErr
            onStreamFinished: {
                if ((text || "").trim().length > 0)
                    root._setErrorFrom(text);
            }
        }
        onExited: code => {
            root.loadingPlaylists = false;
            if (code !== 0 && root.errorMessage === "")
                root._setErrorFrom(playlistsErr.text);
        }
    }

    Process {
        id: playlistProc

        stdout: StdioCollector {
            onStreamFinished: {
                if ((text || "").trim().length === 0)
                    return;
                const data = root._parse(text);
                if (!data)
                    return;
                root.errorMessage = "";
                root.selectedPlaylist = data.playlist || null;
                root.tracks = Array.isArray(data.tracks) ? data.tracks : [];
                root._indexTracks(root.tracks);
                if (root.selectedPlaylist && root.selectedPlaylist.id) {
                    const id = root.selectedPlaylist.id;
                    const count = root.tracks.length > 0
                        ? root.tracks.length
                        : (root.selectedPlaylist.track_count || 0);
                    root.playlists = root.playlists.map(item => item && item.id === id
                        ? Object.assign({}, item, { track_count: count })
                        : item);
                }
                root.playlistLoaded();
            }
        }
        stderr: StdioCollector {
            id: playlistErr
            onStreamFinished: {
                if ((text || "").trim().length > 0)
                    root._setErrorFrom(text);
            }
        }
        onExited: code => {
            root.loadingPlaylist = false;
            if (code !== 0 && root.errorMessage === "")
                root._setErrorFrom(playlistErr.text);
        }
    }

    Process {
        id: searchProc

        property string requested: ""

        stdout: StdioCollector {
            onStreamFinished: {
                if ((text || "").trim().length === 0)
                    return;
                const data = root._parse(text);
                if (!data)
                    return;
                if (searchProc.requested !== root.searchQuery)
                    return;
                root.errorMessage = "";
                root.searchResults = Array.isArray(data.tracks) ? data.tracks : [];
                root._indexTracks(root.searchResults);
            }
        }
        stderr: StdioCollector {
            id: searchErr
            onStreamFinished: {
                if ((text || "").trim().length > 0)
                    root._setErrorFrom(text);
            }
        }
        onExited: code => {
            root.loadingSearch = false;
            if (code !== 0 && root.errorMessage === "")
                root._setErrorFrom(searchErr.text);
        }
    }

    Process {
        id: ratingsProc

        stdout: StdioCollector {
            onStreamFinished: {
                const data = root._parse(text, ratingsErr.text);
                if (!data)
                    return;
                root.ratings = Array.isArray(data.ratings) ? data.ratings : [];
                const idx = {};
                for (const entry of root.ratings) {
                    if (entry && entry.track_id)
                        idx[entry.track_id] = entry;
                }
                root.ratingIndex = idx;
            }
        }
        stderr: StdioCollector {
            id: ratingsErr
        }
        onExited: root.loadingRatings = false
    }

    Process {
        id: shuffleStatusProc

        stdout: StdioCollector {
            onStreamFinished: {
                const data = root._parse(text, shuffleStatusErr.text);
                if (!data)
                    return;
                root._applyShuffleState(data);
            }
        }
        stderr: StdioCollector {
            id: shuffleStatusErr
        }
    }

    Process {
        id: shuffleProc

        stdout: StdioCollector {
            onStreamFinished: {
                const data = root._parse(text, shuffleErr.text);
                if (!data)
                    return;
                root.errorMessage = "";
                root._applyShuffleState(data);
            }
        }
        stderr: StdioCollector {
            id: shuffleErr
        }
        onExited: root.shuffleInFlight = false
    }

    Process {
        id: artworkProc

        stdout: StdioCollector {
            onStreamFinished: {
                let data = null;
                try {
                    data = JSON.parse((text || "").trim());
                } catch (e) {
                    data = null;
                }
                const updates = {};
                for (const url of root.artworkBatch) {
                    const value = data && data.artwork ? data.artwork[url] : "";
                    updates[url] = typeof value === "string" ? value : "";
                }
                root.artworkIndex = Object.assign({}, root.artworkIndex, updates);
                const queued = Object.assign({}, root.artworkQueued);
                for (const url of root.artworkBatch)
                    delete queued[url];
                root.artworkQueued = queued;
                root.artworkBatch = [];
                root.artworkBusy = false;
                if (root.artworkQueue.length > 0)
                    artworkTimer.restart();
            }
        }
        stderr: StdioCollector {
            id: artworkErr
        }
    }

    Process {
        id: playProc

        stderr: StdioCollector {
            id: playErr
        }
        onExited: code => {
            if (code !== 0)
                root._setErrorFrom(playErr.text);
            else
                root.loadShuffleState();
        }
    }

    Process {
        id: volumeProc

        property int pending: -1

        stderr: StdioCollector {
            id: volumeErr
        }
        onExited: code => {
            if (code !== 0)
                root._setErrorFrom(volumeErr.text);
            if (volumeProc.pending >= 0) {
                const next = volumeProc.pending;
                volumeProc.pending = -1;
                volumeProc.command = [root.command, "ui", "volume", String(next)];
                volumeProc.running = true;
            }
        }
    }

    Process {
        id: rateProc

        stdout: StdioCollector {
            onStreamFinished: {
                const data = root._parse(text, rateErr.text);
                if (!data)
                    return;
                root.errorMessage = "";
                const track = data.track || {};
                const trackId = data.track_id || track.id || "";
                if (trackId) {
                    root._applyLocalRating(
                        trackId,
                        data.rating,
                        data.count,
                        data.rating_text
                    );
                }
                root.infoMessage = `Saved rating ${data.rating_text || data.rating}/10`;
                root.loadRatings();
            }
        }
        stderr: StdioCollector {
            id: rateErr
        }
        onExited: root.ratingInFlight = false
    }

    Process {
        id: removeRatingProc

        stdout: StdioCollector {
            onStreamFinished: {
                const data = root._parse(text, removeErr.text);
                if (!data)
                    return;
                root.errorMessage = "";
                if (data.track_id)
                    root._applyLocalRating(data.track_id, null, 0, "");
                root.infoMessage = data.removed ? "Rating removed" : "No rating to remove";
                root.loadRatings();
            }
        }
        stderr: StdioCollector {
            id: removeErr
        }
        onExited: root.ratingInFlight = false
    }

    Process {
        id: syncProc

        stdout: StdioCollector {
            onStreamFinished: {
                const data = root._parse(text, syncErr.text);
                if (!data)
                    return;
                root.errorMessage = "";
                root.infoMessage = data.changed
                    ? `Sorted playlist by rating (${data.rated_count} rated)`
                    : "Playlist is already in rating order";
                if (root.selectedPlaylistId)
                    root.loadPlaylist(root.selectedPlaylistId, true);
            }
        }
        stderr: StdioCollector {
            id: syncErr
        }
        onExited: root.syncInFlight = false
    }
}
