#!/usr/bin/env bash
# Run only in the isolated test container with a fake keyring and runtime.
set -euo pipefail

function systemctl() {
    [[ $* == "--user restart kiad.service" ]]
}
export -f systemctl
function secret-tool() {
    [[ $1 == store ]] || return 1
    test "$(< /dev/stdin)" = $'test@example.org\nABCDEFGH123456789\nfake pass'
}
export -f secret-tool
printf 'test@example.org\nabcdefgh123456789\nfake pass\n\n' | bash kiad setup >/dev/null
if printf 'test@example.org\ninvalid\nfake pass\n\n' | bash kiad setup &>/dev/null; then
    echo "Setup accepted an invalid VIN" >&2
    exit 1
fi

function secret-tool() {
    case $1 in
        lookup) printf 'test@example.org\nABCDEFGH123456789\nfake pass\n\n' ;;
        store) test "$(< /dev/stdin)" = $'test@example.org\nABCDEFGH123456789\nfake pass\n9876' ;;
    esac
}
export -f secret-tool
printf '9876\n' | bash kiad pin >/dev/null
