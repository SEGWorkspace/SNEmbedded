#!/bin/sh
# Builds gateway.elf (ARM Cortex-M4) from ../demo_gateway with clang + ld.lld, for the WCET demo:
#   python -m proanaly analyze samples/demo_gateway --elf samples/gateway_build/gateway.elf
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$HERE/../demo_gateway"
OUT="$HERE/obj"; mkdir -p "$OUT"
for f in "$SRC"/src/main.c "$SRC"/src/com/can_gw.c "$SRC"/src/brake/brake_ctrl.c "$SRC"/src/infotain/infotain.c "$HERE"/stubs.c; do
  clang --target=thumbv7em-none-eabi -mcpu=cortex-m4 -mthumb -O1 -ffreestanding -fno-builtin \
        -I"$SRC/include" -isystem "$HERE/sysinclude" -c "$f" -o "$OUT/$(basename "$f" .c).o"
done
ld.lld -e main -o "$HERE/gateway.elf" "$OUT"/*.o
rm -rf "$OUT"
echo "built $HERE/gateway.elf"
