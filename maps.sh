#!/usr/bin/env bash
set -euo pipefail
case ${1:-helsinki} in
    helsinki|finland) ;;
    *) echo "Usage: ./maps.sh [helsinki|finland] [--refresh]" >&2; exit 2 ;;
esac
podman run --rm --user 0:0 --cap-drop=all --security-opt=no-new-privileges \
    -v kia-map:/maps:z --entrypoint python localhost/kia:local mapdata.py "${1:-helsinki}" "${2:-}"
