# nix/home-manager.nix — Home Manager module for spotify-playlist-manager
#
# Installs the playlist manager / Soloist client replacement for a user:
#
#   inputs.spotify-playlist-manager.url = "github:Cairnstew/spotify-playlist-manager";
#
#   imports = [ inputs.spotify-playlist-manager.homeManagerModules.default ];
#   services.spotify-playlist-manager = {
#     enable = true;
#     envFile = config.age.secrets.spotify-env.path;
#     soloist = {
#       enable = true;
#       binary = "/path/to/official/soloist";  # not vendored by Nix
#     };
#     web.enable = true;
#     mpris.enable = true;
#     customClient.enable = true;
#   };
#
# Secrets are never placed in the Nix store: point `envFile` at an existing
# 0600 file (agenix secret, sops-nix file, …).
{ config, lib, pkgs, ... }:

let
  cfg = config.services.spotify-playlist-manager;
  types = lib.types;
in
{
  options.services.spotify-playlist-manager = {
    enable = lib.mkEnableOption "spotify-playlist-manager client";

    package = lib.mkOption {
      type = types.package;
      default = pkgs.callPackage ./default.nix { };
      defaultText = lib.literalExpression "pkgs.callPackage ./default.nix { }";
      description = "The spotify-playlist-manager package to use.";
    };

    envFile = lib.mkOption {
      type = types.nullOr types.str;
      default = null;
      example = "/run/secrets/spotify.env";
      description = ''
        Quoted path to a runtime environment file with `SPOTIFY_CLIENT_ID`,
        `SPOTIFY_CLIENT_SECRET` (optional) and `SPOTIFY_REDIRECT_URI`, loaded by
        the web and MPRIS user services. Keep it as a string at a runtime path
        (e.g. an agenix secret) — never a Nix path literal or store path, which
        would copy secrets into the world-readable Nix store.
      '';
    };

    cachePath = lib.mkOption {
      type = types.nullOr types.str;
      default = "${config.xdg.cacheHome}/spotify-playlist-manager/token";
      defaultText = lib.literalExpression ''"''${config.xdg.cacheHome}/spotify-playlist-manager/token"'';
      description = ''
        Spotify OAuth token cache path passed as `SPOTIFY_CACHE_PATH` to the
        web and MPRIS services (defaults to a stable XDG location instead of
        the working-directory-relative `.spotify-cache`).
      '';
    };

    soloist = {
      enable = lib.mkEnableOption "Spotify Soloist headless Connect client user service";

      binary = lib.mkOption {
        type = types.nullOr types.str;
        default = null;
        example = "/home/me/bin/soloist";
        description = ''
          Absolute path to the official Spotify Soloist executable. It is not
          vendored or fetched by Nix: download it from
          <https://developer.spotify.com/personal/documentation/soloist/reference/downloads-and-updates>
          (builds expire after 90 days).
        '';
      };

      deviceName = lib.mkOption {
        type = types.str;
        default = "Spm-Soloist";
        description = "Spotify Connect device name.";
      };

      apiKeyFile = lib.mkOption {
        type = types.nullOr types.str;
        default = null;
        example = "/run/secrets/soloist.env";
        description = ''
          Quoted runtime path to an environment file containing
          `SOLOIST_API_KEY=spak_...` (mode 0600, outside the Nix store).
          Alternatively save the key into the data directory once with
          `soloist setup-api-key`.
        '';
      };

      ws = lib.mkOption {
        type = types.str;
        default = "127.0.0.1:0";
        description = "Soloist WebSocket bind address:port (port 0 picks a free port).";
      };

      dataDir = lib.mkOption {
        type = types.str;
        default = "${config.xdg.dataHome}/soloist";
        defaultText = lib.literalExpression ''"''${config.xdg.dataHome}/soloist"'';
        description = "Soloist persistent data directory (device identity, session, API key).";
      };

      cacheDir = lib.mkOption {
        type = types.str;
        default = "${config.xdg.cacheHome}/soloist";
        defaultText = lib.literalExpression ''"''${config.xdg.cacheHome}/soloist"'';
        description = "Soloist cache directory.";
      };

      audioDevice = lib.mkOption {
        type = types.nullOr types.str;
        default = null;
        description = "Optional PipeWire/audio output device name or id passed as `-d`.";
      };

      extraArgs = lib.mkOption {
        type = types.listOf types.str;
        default = [ ];
        description = "Extra arguments passed to the Soloist daemon.";
      };
    };

    web = {
      enable = lib.mkEnableOption "playlist manager / rating NiceGUI web app user service";

      host = lib.mkOption {
        type = types.str;
        default = "127.0.0.1";
        description = "Bind address for the web app.";
      };

      port = lib.mkOption {
        type = types.port;
        default = 8080;
        description = "TCP port for the web app.";
      };

      pollInterval = lib.mkOption {
        type = types.number;
        default = 10;
        description = "Seconds between Spotify playback refreshes (0 disables polling).";
      };

      idleTimeout = lib.mkOption {
        type = types.number;
        default = 60;
        description = "Seconds without page activity before pausing polling (0 disables).";
      };

      db = lib.mkOption {
        type = types.nullOr types.str;
        default = null;
        description = "Optional ratings JSON database path.";
      };

      themeFile = lib.mkOption {
        type = types.nullOr types.str;
        default = null;
        example = "/home/me/.config/caelestia/theme/current.json";
        description = ''
          JSON palette used for the web UI (Caelestia `scheme.json`/pointer or a
          flat theme). Passed as `--theme-file` and exported as `SPM_THEME_FILE`.
        '';
      };
    };

    mpris = {
      enable = lib.mkEnableOption "MPRIS bridge user service (Caelestia media card)";

      backend = lib.mkOption {
        type = types.enum [ "auto" "soloist" "web" ];
        default = "auto";
        description = ''
          Playback backend: `soloist` uses the local Soloist `ctl` API (no Web
          API quota), `web` uses the Spotify Web API, `auto` uses Soloist when
          reachable and falls back to the Web API.
        '';
      };

      interval = lib.mkOption {
        type = types.number;
        default = 1.0;
        description = ''
          Seconds between backend polls. Local Soloist polling uses this
          interval; the Web API fallback is clamped to at least 10s while
          playback is active and 60s while stopped to avoid hammering the API.
        '';
      };

      identity = lib.mkOption {
        type = types.str;
        default = "Spotify";
        description = "MPRIS Identity shown by desktop shells (Caelestia `defaultPlayer`).";
      };

      busName = lib.mkOption {
        type = types.str;
        default = "org.mpris.MediaPlayer2.spotify_playlist_manager";
        description = "D-Bus well-known name to own.";
      };
    };

    customClient = {
      enable = lib.mkEnableOption "install the `spotify` client replacement wrapper";

      package = lib.mkOption {
        type = types.package;
        default = pkgs.callPackage ./spotify-client.nix {
          spotify-playlist-manager = cfg.package;
          envFile = cfg.envFile;
          cachePath = cfg.cachePath;
          soloistBinary = cfg.soloist.binary;
          soloistDataDir = cfg.soloist.dataDir;
        };
        defaultText = lib.literalExpression "spotify-client wrapper around cfg.package";
        description = "Custom `spotify` client wrapper package.";
      };

      desktopEntry = {
        enable = lib.mkOption {
          type = types.bool;
          default = true;
          description = "Install a desktop entry for the client replacement.";
        };

        fileName = lib.mkOption {
          type = types.str;
          default = "spotify-playlist-manager.desktop";
          description = "Desktop entry filename under `~/.local/share/applications`.";
        };

        name = lib.mkOption {
          type = types.str;
          default = "Spotify";
          description = "Display name in launchers (e.g. Caelestia).";
        };

        icon = lib.mkOption {
          type = types.str;
          default = "spotify";
          description = "Icon name for the desktop entry.";
        };
      };
    };
  };

  config = lib.mkIf cfg.enable (
    let
      # home-manager renders a list-valued systemd directive as repeated
      # `<Key>=` lines, which systemd rejects for ExecStart=/ExecStartPre=
      # ("Service has more than one ExecStart= setting"). An argv list must be
      # joined into one quoted command line instead. `{ raw = ...; }` entries
      # are left unquoted so systemd still expands `$VAR`/`${VAR}`.
      mkExec = argv:
        lib.concatMapStringsSep " "
          (a: if builtins.isAttrs a then a.raw else lib.escapeShellArg a)
          argv;

      # Soloist's bundled audio backend dlopens libpipewire and looks for
      # client.conf in system locations; NixOS keeps both in the store, so
      # expose them explicitly or Soloist falls back to a dummy audio driver
      # and pauses every track immediately at 0:00.
      soloistEnv =
        lib.optionalAttrs pkgs.stdenv.hostPlatform.isLinux {
          PIPEWIRE_CONFIG_DIR = "${pkgs.pipewire}/share/pipewire";
          LD_LIBRARY_PATH = lib.makeLibraryPath [ pkgs.pipewire ];
        };

      soloistPrestart = import ./soloist-prestart.nix { inherit pkgs; };

      soloistExec = [ cfg.soloist.binary ]
        ++ [ "-n" cfg.soloist.deviceName "-D" cfg.soloist.dataDir "-C" cfg.soloist.cacheDir "-w" cfg.soloist.ws ]
        ++ lib.optionals (cfg.soloist.audioDevice != null) [ "-d" cfg.soloist.audioDevice ]
        ++ lib.optionals (cfg.soloist.apiKeyFile != null) [ "-k" { raw = "\${SOLOIST_API_KEY}"; } ]
        ++ cfg.soloist.extraArgs;

      webExec = [
        "${cfg.package}/bin/spotify-playlist-manager"
        "web"
        "--host" cfg.web.host
        "--port" (toString cfg.web.port)
        "--poll-interval" (toString cfg.web.pollInterval)
        "--idle-timeout" (toString cfg.web.idleTimeout)
        "--no-browser"
      ]
      ++ lib.optionals (cfg.web.db != null) [ "--db" cfg.web.db ]
      ++ lib.optionals (cfg.web.themeFile != null) [ "--theme-file" cfg.web.themeFile ];

      mprisExec = [
        "${cfg.package}/bin/spotify-playlist-manager"
        "mpris"
        "--backend" cfg.mpris.backend
        "--interval" (toString cfg.mpris.interval)
        "--identity" cfg.mpris.identity
        "--bus-name" cfg.mpris.busName
        "--data-dir" cfg.soloist.dataDir
      ];

      webHost =
        if cfg.web.host == "0.0.0.0" || cfg.web.host == "::" then "127.0.0.1" else cfg.web.host;

      webEnvironment =
        lib.optionals (cfg.web.themeFile != null) [ "SPM_THEME_FILE=${cfg.web.themeFile}" ]
        ++ lib.optionals (cfg.cachePath != null) [ "SPOTIFY_CACHE_PATH=${cfg.cachePath}" ];

      mprisEnvironment =
        lib.optional (cfg.cachePath != null) "SPOTIFY_CACHE_PATH=${cfg.cachePath}"
        ++ lib.optionals (cfg.soloist.enable && cfg.soloist.binary != null) [
          "SOLOIST_BINARY=${cfg.soloist.binary}"
          "SOLOIST_DATA_DIR=${cfg.soloist.dataDir}"
        ];

      desktopExec =
        if cfg.web.enable then
          "${cfg.customClient.package}/bin/spotify open http://${webHost}:${toString cfg.web.port}/"
        else
          "${cfg.customClient.package}/bin/spotify";

      desktopEntryText = ''
        [Desktop Entry]
        Type=Application
        Version=1.0
        Name=${cfg.customClient.desktopEntry.name}
        Comment=Spotify client replacement (Soloist + playlist manager)
        Exec=${desktopExec}
        Icon=${cfg.customClient.desktopEntry.icon}
        Terminal=false
        Categories=AudioVideo;Audio;Player;
        Keywords=spotify;music;playlist;
        StartupNotify=false
      '';
    in
    {
      assertions = [
        {
          assertion = !cfg.soloist.enable || cfg.soloist.binary != null;
          message = "services.spotify-playlist-manager.soloist.binary must point to the official Soloist executable (not vendored).";
        }
        {
          assertion = !(cfg.mpris.enable && cfg.mpris.backend == "web" && cfg.envFile == null);
          message = "services.spotify-playlist-manager.mpris with backend = \"web\" requires envFile with SPOTIFY_* credentials.";
        }
      ];

      home.packages = [ cfg.package ]
        ++ lib.optional cfg.customClient.enable cfg.customClient.package;

      home.sessionVariables = lib.mkMerge [
        (lib.mkIf (cfg.web.themeFile != null) {
          SPM_THEME_FILE = cfg.web.themeFile;
        })
        (lib.mkIf (cfg.soloist.enable && cfg.soloist.binary != null) {
          SOLOIST_BINARY = cfg.soloist.binary;
          SOLOIST_DATA_DIR = cfg.soloist.dataDir;
        })
      ];

      xdg.dataFile = lib.mkIf (cfg.customClient.enable && cfg.customClient.desktopEntry.enable) {
        "applications/${cfg.customClient.desktopEntry.fileName}" = {
          text = desktopEntryText;
        };
      };

      systemd.user.services.spotify-soloist = lib.mkIf cfg.soloist.enable {
        Unit = {
          Description = "Spotify Soloist headless Connect client";
          After = [ "pipewire.service" "wireplumber.service" "network-online.target" ];
          Wants = [ "network-online.target" ];
        };
        Service = {
          ExecStartPre = mkExec [
            "${soloistPrestart}/bin/spotify-soloist-prestart"
            cfg.soloist.dataDir
            cfg.soloist.cacheDir
          ];
          ExecStart = mkExec soloistExec;
          Restart = "on-failure";
          RestartSec = 5;
          Environment = lib.mapAttrsToList (name: value: "${name}=${value}") soloistEnv;
        } // lib.optionalAttrs (cfg.soloist.apiKeyFile != null) {
          EnvironmentFile = [ cfg.soloist.apiKeyFile ];
        };
        Install.WantedBy = [ "default.target" ];
      };

      systemd.user.services.spotify-playlist-manager-web = lib.mkIf cfg.web.enable {
        Unit = {
          Description = "Spotify Playlist Manager web UI";
          After = [ "network-online.target" ];
          Wants = [ "network-online.target" ];
        };
        Service = {
          ExecStart = mkExec webExec;
          Restart = "on-failure";
          RestartSec = 5;
        } // lib.optionalAttrs (cfg.envFile != null) {
          EnvironmentFile = [ cfg.envFile ];
        } // lib.optionalAttrs (webEnvironment != [ ]) {
          Environment = webEnvironment;
        };
        Install.WantedBy = [ "default.target" ];
      };

      systemd.user.services.spotify-playlist-manager-mpris = lib.mkIf cfg.mpris.enable {
        Unit = {
          Description = "Spotify Playlist Manager MPRIS bridge";
          After = [ "spotify-soloist.service" "graphical-session.target" ];
        };
        Service = {
          ExecStart = mkExec mprisExec;
          Restart = "on-failure";
          RestartSec = 5;
        } // lib.optionalAttrs (cfg.envFile != null) {
          EnvironmentFile = [ cfg.envFile ];
        } // lib.optionalAttrs (mprisEnvironment != [ ]) {
          Environment = mprisEnvironment;
        };
        Install.WantedBy = [ "default.target" ];
      };
    }
  );
}
