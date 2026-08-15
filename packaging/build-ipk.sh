#!/usr/bin/env bash
# Build Entware/OpenWrt-style .ipk and Packages index for a GitHub feed.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VERSION="$(tr -d '[:space:]' <"$ROOT/VERSION")"
PKG_NAME="keen-shell-bridge"
ARCH="all"
OUT_DIR="${OUT_DIR:-$ROOT/dist}"
WORK="$OUT_DIR/work"
IPK_NAME="${PKG_NAME}_${VERSION}_${ARCH}.ipk"

rm -rf "$WORK"
mkdir -p "$WORK/data" "$WORK/control" "$OUT_DIR"

# --- data ---
install -d \
	"$WORK/data/opt/share/keen-shell-bridge" \
	"$WORK/data/opt/etc/init.d" \
	"$WORK/data/opt/etc" \
	"$WORK/data/opt/var/keen-shell-bridge" \
	"$WORK/data/opt/var/log" \
	"$WORK/data/opt/var/run"

install -m 755 "$ROOT/router/keen_shell_bridge.py" "$WORK/data/opt/share/keen-shell-bridge/keen_shell_bridge.py"
install -m 644 "$ROOT/router/keen-shell-bridge.conf" "$WORK/data/opt/share/keen-shell-bridge/keen-shell-bridge.conf"
install -m 644 "$ROOT/router/keen-shell-bridge.conf" "$WORK/data/opt/etc/keen-shell-bridge.conf"
install -m 755 "$ROOT/router/S99keen-shell-bridge" "$WORK/data/opt/etc/init.d/S99keen-shell-bridge"

# --- control ---
sed "s/__VERSION__/${VERSION}/g" "$ROOT/packaging/control.in" >"$WORK/control/control"
install -m 644 "$ROOT/packaging/conffiles" "$WORK/control/conffiles"
install -m 755 "$ROOT/packaging/postinst" "$WORK/control/postinst"
install -m 755 "$ROOT/packaging/prerm" "$WORK/control/prerm"

(
	cd "$WORK/data"
	tar --format=gnu -czf "$WORK/data.tar.gz" .
)
(
	cd "$WORK/control"
	tar --format=gnu -czf "$WORK/control.tar.gz" .
)
echo "2.0" >"$WORK/debian-binary"

(
	cd "$WORK"
	tar --format=gnu -czf "$OUT_DIR/$IPK_NAME" debian-binary control.tar.gz data.tar.gz
)

# --- Packages index (for opkg feed via GitHub Releases latest/download) ---
SIZE="$(wc -c <"$OUT_DIR/$IPK_NAME" | tr -d ' ')"
SHA256="$(sha256sum "$OUT_DIR/$IPK_NAME" | awk '{print $1}')"
MD5="$(md5sum "$OUT_DIR/$IPK_NAME" | awk '{print $1}')"

{
	sed "s/__VERSION__/${VERSION}/g" "$ROOT/packaging/control.in"
	echo "Filename: ${IPK_NAME}"
	echo "Size: ${SIZE}"
	echo "SHA256sum: ${SHA256}"
	echo "MD5Sum: ${MD5}"
	echo
} >"$OUT_DIR/Packages"

gzip -c -n "$OUT_DIR/Packages" >"$OUT_DIR/Packages.gz"

echo "Built:"
ls -la "$OUT_DIR/$IPK_NAME" "$OUT_DIR/Packages" "$OUT_DIR/Packages.gz"
