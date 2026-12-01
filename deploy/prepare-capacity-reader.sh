#!/bin/sh
# Run as the existing server administrator with the public key and bundled reader.
set -eu
pub=$1
program=$2
account=printpulse-meter
home=/var/lib/printpulse-meter
test -d /var/lib/printpulse/incoming
grep -Eq '^ssh-ed25519 [A-Za-z0-9+/=]+( [A-Za-z0-9_-]+)?$' "$pub"
test "$(wc -l < "$pub")" -eq 1
if ! getent passwd "$account" >/dev/null; then
    useradd --system --user-group --no-create-home --home-dir "$home" --shell /bin/sh "$account"
fi
test "$(getent passwd "$account" | cut -d: -f6-7)" = "$home:/bin/sh"
install -d -o root -g root -m 0755 "$home" "$home/.ssh" /usr/local/libexec
install -o root -g root -m 0755 "$program" /usr/local/libexec/printpulse-capacity
forced='restrict,command="/usr/bin/python3 -I /usr/local/libexec/printpulse-capacity"'
entry="$forced $(cat "$pub")"
auth="$home/.ssh/authorized_keys"
if test -f "$auth" && ! grep -Fqx "$entry" "$auth"; then
    echo 'Existing capacity reader key differs. Retain the paired key for upgrades.' >&2
    exit 1
fi
if ! test -f "$auth"; then
    printf '%s\n' "$entry" > "$auth.new"
    chmod 0644 "$auth.new"
    mv "$auth.new" "$auth"
fi
# Traverse two fixed directories to stat the placeholder. No directory listing is granted.
setfacl -m "u:$account:--x" /var/lib/printpulse /var/lib/printpulse/incoming
runuser -u "$account" -- /usr/bin/python3 -I /usr/local/libexec/printpulse-capacity
