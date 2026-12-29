#!/bin/bash
# Prints the words of still.S for game.py's STILL. Needs devkitPPC; DEVKITPPC says where it is.
set -e -o pipefail
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
P=${DEVKITPPC:-/opt/devkitpro/devkitPPC}/bin/powerpc-eabi
"$P-as" -mregnames -m750cl -o "$T/still.o" "$(dirname "$0")/still.S"
"$P-objcopy" -O binary "$T/still.o" "$T/still.bin"
od -An -v -tx1 -w16 "$T/still.bin" | tr -d ' '
