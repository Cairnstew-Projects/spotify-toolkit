# nix/module.nix — NixOS module for spotify-playlist-manager
#
# Provides the package on PATH and optional credential configuration.
# Import from the flake:
#
#   inputs.spotify-playlist-manager.url = "github:Cairnstew-Projects/spotify-toolkit";
#
#   imports = [ inputs.spotify-playlist-manager.nixosModules.default ];
#   my.services.spotify-playlist-manager.enable = true;

{ config, lib, pkgs, ... }:

let
  cfg = config.services.spotify-playlist-manager;

  soloistArgs = [
    "${cfg.soloist.binary}"
    "-n" (lib.escapeShellArg cfg.soloist.deviceName)
    "-D" (lib.escapeShellArg cfg.soloist.dataDir)
    "-C" (lib.escapeShellArg cfg.soloist.cacheDir)
    "-w" (lib.escapeShellArg cfg.soloist.ws)
  ]
  ++ lib.optional (cfg.soloist.audioDevice != null)
    "-d ${lib.escapeShellArg cfg.soloist.audioDevice}"
  ++ lib.optional (cfg.soloist.apiKeyFile != null)
    "-k \${SOLOIST_API_KEY}"
  ++ map lib.escapeShellArg cfg.soloist.extraArgs;

  soloistExec = lib.concatStringsSep " " soloistArgs;

  # Soloist's bundled audio backend dlopens libpipewire and looks for
  # client.conf in system locations; NixOS keeps both in the store, so expose
  # them explicitly or Soloist falls back to a dummy audio driver and pauses
  # every track immediately at 0:00.
  soloistEnv = lib.optionalAttrs pkgs.stdenv.hostPlatform.isLinux {
    PIPEWIRE_CONFIG_DIR = "${pkgs.pipewire}/share/pipewire";
    LD_LIBRARY_PATH = lib.makeLibraryPath [ pkgs.pipewire ];
  };

  webArgs = [
    "--host" (lib.escapeShellArg cfg.web.host)
    "--port" (toString cfg.web.port)
    "--poll-interval" (toString cfg.web.pollInterval)
    "--idle-timeout" (toString cfg.web.idleTimeout)
    "--no-browser"
  ]
  ++ lib.optional (cfg.web.db != null) "--db ${lib.escapeShellArg cfg.web.db}"
  ++ lib.optional (cfg.web.themeFile != null) "--theme-file ${lib.escapeShellArg cfg.web.themeFile}";

  webExec = "${cfg.package}/bin/spotify-playlist-manager web "
    + lib.concatStringsSep " " webArgs;

  soloistPrestart = import ./soloist-prestart.nix { inherit pkgs; };
in
{
  options.services.spotify-playlist-manager = {
    enable = lib.mkEnableOption "spotify-playlist-manager CLI";

    package = lib.mkOption {
      type = lib.types.package;
      default = pkgs.spotify-playlist-manager;
      defaultText = "pkgs.spotify-playlist-manager";
      description = "The spotify-playlist-manager package to use.";
    };

    # Credential environment variables.  These are written to a
    # mode-0600 EnvironmentFile and loaded by any systemd service
    # that uses this module.  For interactive use, source the file
    # or set the variables in your shell environment directly.
    credentials = {
      clientId = lib.mkOption {
        type = lib.types.str;
        default = "";
        description = "SPOTIFY_CLIENT_ID value.";
      };

      clientSecret = lib.mkOption {
        type = lib.types.str;
        default = "";
        description = "SPOTIFY_CLIENT_SECRET value.";
      };

      redirectUri = lib.mkOption {
        type = lib.types.str;
        default = "http://127.0.0.1:8877/callback";
        description = "SPOTIFY_REDIRECT_URI value.";
      };
    };

    # Path to an existing .env file (alternative to setting individual
    # credential options above).  When set, this takes precedence over
    # the individual credential options.
    envFile = lib.mkOption {
      type = lib.types.nullOr lib.types.path;
      default = null;
      description = "Path to a .env file with SPOTIFY_* variables.";
    };

    # ── Spotify Soloist (optional headless Connect client) ──────────────
    soloist = {
      enable = lib.mkEnableOption "Spotify Soloist headless client";

      binary = lib.mkOption {
        type = lib.types.nullOr lib.types.path;
        default = null;
        description = "Path to the official Spotify Soloist executable (not vendored).";
      };

      deviceName = lib.mkOption {
        type = lib.types.str;
        default = "Spm-Soloist";
        description = "Spotify Connect device name.";
      };

      apiKeyFile = lib.mkOption {
        type = lib.types.nullOr lib.types.path;
        default = null;
        description = "Environment file containing SOLOIST_API_KEY=... (mode 0600).";
      };

      ws = lib.mkOption {
        type = lib.types.str;
        default = "127.0.0.1:0";
        description = "Soloist WebSocket bind address:port (0 chooses a free port).";
      };

      dataDir = lib.mkOption {
        type = lib.types.str;
        default = "%h/.local/share/soloist";
        description = "Soloist persistent data directory.";
      };

      cacheDir = lib.mkOption {
        type = lib.types.str;
        default = "%h/.cache/soloist";
        description = "Soloist cache directory.";
      };

      audioDevice = lib.mkOption {
        type = lib.types.nullOr lib.types.str;
        default = null;
        description = "Optional PipeWire/audio output device name or ID.";
      };

      user = lib.mkOption {
        type = lib.types.nullOr lib.types.str;
        default = null;
        description = "User for a system-level service; null creates a systemd user service.";
      };

      extraArgs = lib.mkOption {
        type = lib.types.listOf lib.types.str;
        default = [ ];
        description = "Extra arguments passed to the Soloist daemon.";
      };
    };

    web = {
      enable = lib.mkEnableOption "NiceGUI song-rating web app as a systemd service";
      host = lib.mkOption {
        type = lib.types.str;
        default = "127.0.0.1";
      };
      port = lib.mkOption {
        type = lib.types.port;
        default = 8080;
      };
      pollInterval = lib.mkOption {
        type = lib.types.number;
        default = 10;
      };
      idleTimeout = lib.mkOption {
        type = lib.types.number;
        default = 60;
        description = "Seconds without page interaction before pausing Spotify polling (0 disables).";
      };
      db = lib.mkOption {
        type = lib.types.nullOr lib.types.str;
        default = null;
        description = "Optional ratings JSON database path.";
      };
      themeFile = lib.mkOption {
        type = lib.types.nullOr lib.types.str;
        default = null;
        description = "Optional JSON theme palette (Caelestia scheme.json or flat theme).";
      };
      user = lib.mkOption {
        type = lib.types.nullOr lib.types.str;
        default = null;
        description = "User for a system-level service; null creates a systemd user service.";
      };
    };

    customClient = {
      enable = lib.mkEnableOption "Install the custom `spotify` client wrapper (Soloist + CLI + web UI)";
      package = lib.mkOption {
        type = lib.types.package;
        default = import ./spotify-client.nix {
          inherit lib pkgs;
          spotify-playlist-manager = cfg.package;
          envFile = cfg.envFile;
          soloistBinary = cfg.soloist.binary;
          soloistDataDir =
            if cfg.soloist.enable && cfg.soloist.binary != null
              && !(lib.hasInfix "%" cfg.soloist.dataDir)
            then cfg.soloist.dataDir
            else null;
        };
        defaultText = "spotify-client wrapper around cfg.package";
        description = "Custom client package to install on PATH.";
      };
    };
  };

  config = lib.mkIf cfg.enable {
    # Make the package available system-wide.
    environment.systemPackages = [ cfg.package ]
      ++ lib.optional cfg.customClient.enable cfg.customClient.package;

    environment.sessionVariables = lib.optionalAttrs
      (cfg.soloist.enable && cfg.soloist.binary != null)
      ({ SOLOIST_BINARY = toString cfg.soloist.binary; }
        // lib.optionalAttrs (!(lib.hasInfix "%" cfg.soloist.dataDir)) {
          SOLOIST_DATA_DIR = cfg.soloist.dataDir;
        });

    # Write a credentials file if individual options are provided.
    # The file is mode 0600 and owned by root, loadable by systemd.
    systemd.services.spotify-playlist-manager-env = lib.mkIf (cfg.envFile == null && cfg.credentials.clientId != "") {
      description = "Write spotify-playlist-manager credentials";
      wantedBy = [ "multi-user.target" ];
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        UMask = "0077";
      };
      script = ''
        install -d -m 0700 /run/spotify-playlist-manager
        cat > /run/spotify-playlist-manager/.env <<'EOF'
        SPOTIFY_CLIENT_ID=${cfg.credentials.clientId}
        SPOTIFY_CLIENT_SECRET=${cfg.credentials.clientSecret}
        SPOTIFY_REDIRECT_URI=${cfg.credentials.redirectUri}
        EOF
        chmod 0600 /run/spotify-playlist-manager/.env
      '';
    };

    assertions = [
      {
        assertion = !(cfg.soloist.enable && cfg.soloist.binary == null);
        message = "services.spotify-playlist-manager.soloist.binary must point to the official Soloist executable (not vendored).";
      }
    ];

    # ── Soloist daemon (system service when user != null) ───────────────
    systemd.services.spotify-soloist = lib.mkIf (cfg.soloist.enable && cfg.soloist.user != null) {
      description = "Spotify Soloist headless Connect client";
      wantedBy = [ "multi-user.target" ];
      after = [ "network-online.target" "sound.target" ];
      wants = [ "network-online.target" ];
      serviceConfig = {
        ExecStartPre = lib.escapeShellArgs [
          "${soloistPrestart}/bin/spotify-soloist-prestart"
          cfg.soloist.dataDir
          cfg.soloist.cacheDir
        ];
        ExecStart = soloistExec;
        User = cfg.soloist.user;
        Restart = "on-failure";
        RestartSec = 5;
        Environment = lib.mapAttrsToList (name: value: "${name}=${value}") soloistEnv;
      } // lib.optionalAttrs (cfg.soloist.apiKeyFile != null) {
        EnvironmentFile = cfg.soloist.apiKeyFile;
      };
    };

    # ── Soloist daemon (user service by default) ────────────────────────
    systemd.user.services.spotify-soloist = lib.mkIf (cfg.soloist.enable && cfg.soloist.user == null) {
      description = "Spotify Soloist headless Connect client";
      wantedBy = [ "default.target" ];
      serviceConfig = {
        ExecStartPre = lib.escapeShellArgs [
          "${soloistPrestart}/bin/spotify-soloist-prestart"
          cfg.soloist.dataDir
          cfg.soloist.cacheDir
        ];
        ExecStart = soloistExec;
        Restart = "on-failure";
        RestartSec = 5;
        Environment = lib.mapAttrsToList (name: value: "${name}=${value}") soloistEnv;
      } // lib.optionalAttrs (cfg.soloist.apiKeyFile != null) {
        EnvironmentFile = cfg.soloist.apiKeyFile;
      };
    };

    # ── Web app (system service when user != null) ──────────────────────
    systemd.services.spotify-playlist-manager-web = lib.mkIf (cfg.web.enable && cfg.web.user != null) {
      description = "Spotify toolkit web app";
      wantedBy = [ "multi-user.target" ];
      after = [ "network-online.target" ];
      wants = [ "network-online.target" ];
      serviceConfig = {
        ExecStart = webExec;
        User = cfg.web.user;
        Restart = "on-failure";
        RestartSec = 5;
      } // lib.optionalAttrs (cfg.envFile != null) {
        EnvironmentFile = cfg.envFile;
      };
    };

    # ── Web app (user service by default) ───────────────────────────────
    systemd.user.services.spotify-playlist-manager-web = lib.mkIf (cfg.web.enable && cfg.web.user == null) {
      description = "Spotify toolkit web app";
      wantedBy = [ "default.target" ];
      serviceConfig = {
        ExecStart = webExec;
        Restart = "on-failure";
        RestartSec = 5;
      } // lib.optionalAttrs (cfg.envFile != null) {
        EnvironmentFile = cfg.envFile;
      };
    };
  };
}
