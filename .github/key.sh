#!/usr/bin/env bash
# Locks and unlocks the key that signs the Android app. Phones only update an app when the new
# version is signed with the same key, so this one has to last.
#   key.sh lock   KEYSTORE LOCKED     encrypts the key with the password
#   key.sh unlock LOCKED KEYSTORE     gets it back
# The password is in UNVEIL_KEY_PASSWORD, never on the command line or in the output. The locked
# file is public, so the password has to be long. See README.md in this folder.
set -euo pipefail
umask 077
OURS=${UNVEIL_KEY_SHA256:-864aaba9c2605d675b7079361000bd4b8a36a621a12d29bd2cc7beba717acde8}      # its certificate, not a secret
stop() { echo "key.sh: $*" >&2; exit 1; }

is_ours() {
  local shown
  shown=$(keytool -list -v -keystore "$1" -storepass android 2>/dev/null | tr -d ': \t' | tr '[:upper:]' '[:lower:]') || return 1
  grep -qx "sha256$OURS" <<< "$shown"
}
crypt() { openssl enc -aes-256-cbc -md sha512 -pbkdf2 -iter 2000000 -salt -base64 -pass env:PASSWORD "$@"; }

[ $# -eq 3 ] || stop "use: key.sh lock|unlock FROM TO"
PASSWORD=$(printf %s "${UNVEIL_KEY_PASSWORD:-}" | tr -d '[:space:]')      # a phone's paste can add a space or a new line
export PASSWORD
[ -n "$PASSWORD" ] || stop "there is no password: add the repository secret UNVEIL_KEY_PASSWORD"
[ -f "$2" ] || stop "$2 is missing"
case $1 in
  lock)
    [ ${#PASSWORD} -ge 32 ] || stop "the password is too short: use at least 32 characters"
    is_ours "$2" || stop "this is not the key the app on people's phones was signed with"
    crypt -in "$2" -out "$3"
    check=$(mktemp); trap 'rm -f "$check"' EXIT
    crypt -d -in "$3" -out "$check"
    cmp -s "$2" "$check" || stop "the locked key can't be opened again" ;;
  unlock)
    crypt -d -in "$2" -out "$3" 2>/dev/null && is_ours "$3" || { rm -f "$3"; stop "the password in UNVEIL_KEY_PASSWORD doesn't open the key"; } ;;
  *) stop "use: key.sh lock|unlock FROM TO" ;;
esac
