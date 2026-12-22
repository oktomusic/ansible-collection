#!/bin/sh
set -eu

# Skip the password prompt, but do not leave a passwordless root console.
password=$(head -c 32 /dev/urandom | base64)
printf 'root:%s\n' "$password" | chpasswd

ERASE_DISKS=/dev/vda setup-alpine -e -f /tmp/oktomusic-answers </dev/null
