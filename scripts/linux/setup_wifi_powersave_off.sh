#!/usr/bin/env bash
# Keep the Pi's Wi-Fi awake so it stays reachable over SSH from the LAN.
#
# The Pi Zero 2 W's Wi-Fi chip dozes through ARP requests while power saving,
# so outbound links (Raspberry Pi Connect) keep working but nothing on the LAN
# can reach the Pi. NetworkManager's wifi.powersave = 2 disables power saving
# for every Wi-Fi connection from the next (re)connect; it is also switched
# off immediately for the current link.
set -euo pipefail

CONF=/etc/NetworkManager/conf.d/foxdash-wifi-powersave-off.conf

sudo tee "$CONF" >/dev/null <<'CONF'
# Installed by FoxDash scripts/linux/setup_wifi_powersave_off.sh
[connection]
wifi.powersave = 2
CONF
sudo systemctl reload NetworkManager

for dev in $(nmcli -t -f DEVICE,TYPE device status | awk -F: '$2=="wifi"{print $1}'); do
    sudo /usr/sbin/iw dev "$dev" set power_save off || true
    echo "$dev: $(/usr/sbin/iw dev "$dev" get power_save 2>/dev/null || echo unknown)"
done
echo "Wrote $CONF"
