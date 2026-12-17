#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
for program in secret-tool podman python3 systemctl; do command -v "$program" >/dev/null; done
podman volume create --ignore kia-pip >/dev/null
cache=$(podman volume inspect --format '{{.Mountpoint}}' kia-pip)
podman build --volume "$cache:/root/.cache/pip:Z" -t localhost/kia:candidate .
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
podman run --rm --network=none --read-only --entrypoint bash --userns=keep-id \
    -v "$PWD:/src:ro,Z" -v "$stage:/out:Z" -w /src localhost/kia:candidate -ec '
        for script in kiad install.sh maps.sh; do bash -n "$script"; done
        python -m unittest -v test_kia test_remote test_map test_parking test_server test_mobile test_spot test_autocharge test_chargerate
        bash test_setup.sh
        mkdir /tmp/client
        cp kia /tmp/client/__main__.py
        cp client.py commands.py dashboard.py /tmp/client
        python -m zipapp /tmp/client -p "/usr/bin/python3 -I" -o /out/kia
        cp mobile.py /tmp/client/__main__.py
        cp -r web /tmp/client/
        python -m zipapp /tmp/client -p "/usr/bin/python3 -I" -o /out/kiad-web
        cd /tmp
        python -I /out/kia heat 23 --dry-run
        python -I /out/kia location --help >/dev/null
    '
podman tag localhost/kia:candidate localhost/kia:local
install -Dm755 "$stage/kia" "$HOME/.local/bin/kia"
install -Dm755 kiad "$HOME/.local/bin/kiad"
install -Dm755 "$stage/kiad-web" "$HOME/.local/bin/kiad-web"
./maps.sh || echo "Regional map unavailable. Retry with ./maps.sh" >&2
if systemctl --user is-active --quiet kiad.service; then
    systemctl --user restart kiad.service
fi
