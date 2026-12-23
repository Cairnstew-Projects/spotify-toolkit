# nix/spotify-client.nix — `spotify` wrapper combining Soloist + playlist manager.
#
# The Soloist binary itself is intentionally NOT vendored or fetched here:
# Spotify asks users to download official builds themselves and not
# redistribute them. Put `soloist` on PATH or set SOLOIST_BINARY.
{ lib, pkgs, spotify-playlist-manager, envFile ? null, cachePath ? null, soloistBinary ? null, soloistDataDir ? null }:

let
  envPreamble = lib.concatStringsSep "\n" (
    lib.optional (cachePath != null)
      "export SPOTIFY_CACHE_PATH=${lib.escapeShellArg cachePath}"
    ++ lib.optional (soloistBinary != null)
      "export SOLOIST_BINARY=${lib.escapeShellArg (toString soloistBinary)}"
    ++ lib.optional (soloistDataDir != null)
      "export SOLOIST_DATA_DIR=${lib.escapeShellArg soloistDataDir}"
    ++ lib.optional (envFile != null) ''
      if [ -r ${lib.escapeShellArg envFile} ]; then
        set -a
        # shellcheck disable=SC1090,SC1091
        . ${lib.escapeShellArg envFile}
        set +a
      fi
    ''
  );
in
pkgs.writeShellApplication {
  name = "spotify";

  runtimeInputs = [ spotify-playlist-manager pkgs.xdg-utils ];

  text = ''
    ${envPreamble}

    usage() {
      cat <<'EOF'
    Custom Spotify client: Soloist playback + playlist manager CLI + web UI.

      spotify [web] [web-options]   start the NiceGUI rating web app
      spotify open [url]            open the running web UI in a browser
      spotify mpris [options]       expose playback over MPRIS (Caelestia)
      spotify ui <command>          JSON surface for desktop UIs (playlists/search/rating)
      spotify cli <args...>         run spotify-playlist-manager CLI commands
      spotify soloist <args...>     run the Soloist daemon/ctl (SOLOIST_BINARY)
      spotify help                  show this message

    Anything else is forwarded to spotify-playlist-manager.
    EOF
    }

    case "''${1:-web}" in
      help|-h|--help)
        usage
        ;;
      web)
        shift || true
        exec spotify-playlist-manager web "$@"
        ;;
      open)
        shift || true
        url="''${1:-http://''${SPM_WEB_HOST:-127.0.0.1}:''${SPM_WEB_PORT:-8080}/}"
        exec xdg-open "$url"
        ;;
      mpris)
        shift
        exec spotify-playlist-manager mpris "$@"
        ;;
      cli)
        shift
        exec spotify-playlist-manager "$@"
        ;;
      soloist)
        shift
        ${lib.optionalString pkgs.stdenv.hostPlatform.isLinux ''
          export PIPEWIRE_CONFIG_DIR=${lib.escapeShellArg "${pkgs.pipewire}/share/pipewire"}
          export LD_LIBRARY_PATH=${lib.escapeShellArg (lib.makeLibraryPath [ pkgs.pipewire ])}
        ''}
        exec "''${SOLOIST_BINARY:-soloist}" "$@"
        ;;
      *)
        exec spotify-playlist-manager "$@"
        ;;
    esac
  '';

  meta = with lib; {
    description = "Custom Spotify client wrapper (Soloist + playlist manager CLI/web)";
    license = licenses.mit;
    mainProgram = "spotify";
  };
}
