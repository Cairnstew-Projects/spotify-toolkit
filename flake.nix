{
  description = "Spotify Toolkit — playlist/library API, Soloist/MPRIS playback, Caelestia tab, and Nix modules";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
  };

  outputs = { self, nixpkgs }:
    let
      supportedSystems = [ "x86_64-linux" "aarch64-linux" "aarch64-darwin" "x86_64-darwin" ];
      forAllSystems = nixpkgs.lib.genAttrs supportedSystems;
    in
    {
      # ── Packages ──────────────────────────────────────────────────────────
      # Exposes the Python app as `nix build .#spotify-playlist-manager`
      # and as the default package.
      packages = forAllSystems (system:
        let
          pkgs = nixpkgs.legacyPackages.${system};
          spotify-pkg = pkgs.callPackage ./nix/default.nix { };
          spotify-client = pkgs.callPackage ./nix/spotify-client.nix {
            spotify-playlist-manager = spotify-pkg;
          };
        in
        {
          default = spotify-pkg;
          spotify-playlist-manager = spotify-pkg;
          spotify-client = spotify-client;
        }
      );

      # ── NixOS Module ──────────────────────────────────────────────────────
      # Import in your NixOS config:
      #
      #   inputs.spotify-playlist-manager.url = "github:Cairnstew-Projects/spotify-toolkit";
      #
      #   imports = [ inputs.spotify-playlist-manager.nixosModules.default ];
      #   services.spotify-playlist-manager.enable = true;
      #
      nixosModules.default = import ./nix/module.nix;

      # ── Home Manager Module ───────────────────────────────────────────────
      # Import in a Home Manager config:
      #
      #   inputs.spotify-playlist-manager.url = "github:Cairnstew-Projects/spotify-toolkit";
      #
      #   imports = [ inputs.spotify-playlist-manager.homeManagerModules.default ];
      #   services.spotify-playlist-manager = {
      #     enable = true;
      #     soloist.enable = true;
      #     web.enable = true;
      #     mpris.enable = true;      # Caelestia media card
      #     customClient.enable = true; # `spotify` wrapper + desktop entry
      #   };
      homeManagerModules = {
        default = import ./nix/home-manager.nix;
        spotify-playlist-manager = import ./nix/home-manager.nix;
      };

      # ── Dev Shell ─────────────────────────────────────────────────────────
      # `nix develop` (or direnv via .envrc) drops you into a shell with
      # Python, spotipy, pytest, librespot, and a full Jupyter/IPython stack
      # (ipykernel for VS Code notebooks, jupyterlab for the browser UI).
      devShells = forAllSystems (system:
        let
          pkgs = nixpkgs.legacyPackages.${system};
          python = pkgs.python3.withPackages (ps: with ps; [
            # project runtime + tests
            spotipy
            python-dotenv
            nicegui
            dbus-next
            pytest
            # notebook / VS Code Python ipynb stack
            ipython
            ipykernel
            ipywidgets
            jupyterlab
            notebook
            nbformat
            nbconvert
            # common notebook data/plotting libs
            pandas
            matplotlib
          ]);
        in
        {
          default = pkgs.mkShell {
            packages = [ python pkgs.librespot ];
            shellHook = ''
              echo "spotify-playlist-manager dev shell"
              python -c 'import spotipy; print("spotipy:", spotipy.__version__ if hasattr(spotipy, "__version__") else "installed")'
              python -c 'import ipykernel, jupyterlab; print("notebooks: ipykernel", ipykernel.__version__, "/ jupyterlab", jupyterlab.__version__)'
              command -v librespot >/dev/null && echo "librespot: $(command -v librespot)" || echo "librespot: MISSING"
              command -v jupyter-lab >/dev/null && echo "jupyter: $(command -v jupyter-lab)" || echo "jupyter: MISSING"
            '';
          };
        }
      );
    };
}
