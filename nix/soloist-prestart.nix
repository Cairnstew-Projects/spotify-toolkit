# Wait for Spotify's auth hostname and create Soloist's runtime directories.
#
# Soloist attempts login once at startup. On a desktop boot a user service can
# start before the network/DNS is online; Soloist then logs
# "login failed: make sure the API key is valid" and stays running logged out
# forever. Waiting here (and letting systemd retry on failure) makes the
# service eventually start cleanly after boot.
{ pkgs }:
pkgs.writeShellApplication {
  name = "spotify-soloist-prestart";
  runtimeInputs = [ pkgs.coreutils pkgs.getent ];
  text = ''
    if [ "$#" -gt 0 ]; then
      mkdir -p "$@"
    fi

    for _ in $(seq 1 60); do
      if getent hosts accounts.spotify.com >/dev/null 2>&1; then
        exit 0
      fi
      sleep 1
    done

    echo "spotify-soloist: accounts.spotify.com not resolvable after 60s; retrying service start" >&2
    exit 1
  '';
}
