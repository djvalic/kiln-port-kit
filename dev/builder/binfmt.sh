#!/bin/bash
# qemu-mipsel for Kiln's MIPS tests, for a checkout without
# tools/builder/binfmt.sh (the public export). Adapted from Kiln OS's
# tools/builder/binfmt.sh (GPL-3.0-or-later): the same entry, without the
# release builder's own interpreter folder.
#
# The entry: ELF32 little-endian MIPS, EI_ABIVERSION ignored (the
# printer's NaN2008 binaries have 3), flag F (qemu opened at registration,
# so it works inside the tests' bwrap sandboxes). Interpreter:
# $KILN_QEMU_DIR/qemu-mipsel-static when set, else
# /usr/bin/qemu-mipsel-static (Debian's qemu-user-static). An entry with
# this magic, mask and flag F is left alone whatever its interpreter: with
# flag F the kernel holds that file open, so it works here too, and
# another builder on the same kernel (Kiln's own keeps its qemu outside
# any container) may be using it.
#
# Exit: 0 the entry is there (one line on stdout when this changed it);
# 1 could not register; 3 no writable binfmt_misc here (not --privileged,
# or not root: the host's own registration is used).
set -uo pipefail
B=${KILN_BINFMT_PROC:-/proc/sys/fs/binfmt_misc}	# tests: a fake directory
MAGIC='\x7fELF\x01\x01\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00\x02\x00\x08\x00\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00'
MASK='\xff\xff\xff\xff\xff\xff\xff\x00\x00\xff\xff\xff\xff\xff\xff\xff\xfe\xff\xff\xff\xff\xff\xff\xff\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x20\x00\x00\x00'
INTERP=/usr/bin/qemu-mipsel-static
[ -n "${KILN_QEMU_DIR:-}" ] && INTERP=$KILN_QEMU_DIR/qemu-mipsel-static

if [ ! -e "$B"/register ] && [ "$B" = /proc/sys/fs/binfmt_misc ]; then
	modprobe binfmt_misc 2>/dev/null
	mount -t binfmt_misc binfmt_misc "$B" 2>/dev/null
fi
if [ ! -e "$B"/register ] || [ ! -w "$B"/register ]; then
	echo "binfmt: no writable binfmt_misc here: the host's own qemu-mipsel registration is used" >&2
	exit 3
fi

hex() { printf '%b' "$1" | od -An -v -tx1 | tr -d ' \n'; }
have=$(cat "$B"/qemu-mipsel 2>/dev/null || true)
rest="flags: F
offset 0
magic $(hex "$MAGIC")
mask $(hex "$MASK")"
[ "$(sed '/^interpreter /d' <<< "$have")" = "enabled
$rest" ] && exit 0

was=none
[ -n "$have" ] && was="$(sed -n 's/^interpreter //p' <<< "$have"), $(sed -n 's/^flags: /flags /p' <<< "$have")"
if [ -e "$B"/qemu-mipsel ] && ! echo -1 > "$B"/qemu-mipsel; then
	echo "binfmt: could not remove the qemu-mipsel entry ($was)" >&2
	exit 1
fi
if ! printf '%s' ":qemu-mipsel:M::$MAGIC:$MASK:$INTERP:F" > "$B"/register; then
	echo "binfmt: could not register qemu-mipsel ($INTERP)" >&2
	exit 1
fi
echo "binfmt: registered qemu-mipsel ($INTERP; was: $was)"
