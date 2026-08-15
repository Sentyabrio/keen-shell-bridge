#!/bin/sh
# Install keen-shell-bridge onto Keenetic Entware.
# Run from Linux shell after: SSH → exec sh

set -e

ROOT="$(CDPATH= cd -- "$(dirname "$0")" && pwd)"
SHARE=/opt/share/keen-shell-bridge
INIT=/opt/etc/init.d/S99keen-shell-bridge
CONF=/opt/etc/keen-shell-bridge.conf

if [ ! -x /opt/bin/opkg ] && [ ! -d /opt ]; then
	echo "Entware (/opt) not found"
	exit 1
fi

if [ ! -x /opt/bin/python3 ]; then
	echo "Installing python3 via opkg ..."
	opkg update
	opkg install python3-light python3-codecs || opkg install python3
fi

mkdir -p "$SHARE" /opt/var/keen-shell-bridge /opt/var/log /opt/var/run /opt/etc/init.d
cp -f "$ROOT/keen_shell_bridge.py" "$SHARE/keen_shell_bridge.py"
cp -f "$ROOT/S99keen-shell-bridge" "$INIT"
chmod 755 "$SHARE/keen_shell_bridge.py" "$INIT"

if [ ! -f "$CONF" ]; then
	cp -f "$ROOT/keen-shell-bridge.conf" "$CONF"
	chmod 600 "$CONF"
fi

echo "Installed."
echo "  start:   $INIT start"
echo "  stop:    $INIT stop"
echo "  status:  $INIT status"
echo "  port:    $INIT restart --port 8787"
echo "  host:    $INIT restart --host lan"
echo "  conf:    $CONF"
echo "  listen:  LAN IP only; non-private clients dropped"
echo ""
echo "Starting service ..."
"$INIT" start
