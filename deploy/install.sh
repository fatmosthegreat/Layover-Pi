#!/bin/sh
# Installs or updates Layover-Pi. Run on the Pi from the project folder: sudo sh deploy/install.sh
# Safe to run again: it only creates what is missing and replaces the app code.
set -eu
APP=/opt/layover-pi
STATE=/var/lib/layover
MEDIA=${LAYOVER_MEDIA:-/srv/layover}
SRC=$(cd "$(dirname "$0")/.." && pwd)

echo "• Packages"
apt-get update -qq
apt-get install -y -qq python3-venv iw avahi-daemon avahi-utils ffmpeg libimage-exiftool-perl >/dev/null

echo "• User and folders"
id layover >/dev/null 2>&1 || useradd --system --home-dir "$STATE" --shell /usr/sbin/nologin layover
install -d -m 700 -o layover -g layover "$STATE" "$STATE/secrets"
install -d -m 750 -o layover -g layover "$MEDIA"  # photos are private to the app, even from other users on the Pi

echo "• App code"
if [ "$SRC" != "$APP" ]; then
  mkdir -p "$APP" && rm -rf "$APP/layover" "$APP/deploy"
  cp -r "$SRC/layover" "$SRC/deploy" "$SRC/requirements.txt" "$APP/"
fi
[ -x "$APP/.venv/bin/python" ] || python3 -m venv "$APP/.venv"
"$APP/.venv/bin/pip" install -q --disable-pip-version-check -r "$APP/requirements.txt"

echo "• Hotspot"
PW="$STATE/secrets/hotspot-password"
[ -s "$PW" ] || tr -dc 'a-km-np-z2-9' </dev/urandom | head -c 16 >"$PW"
chown layover:layover "$PW" && chmod 600 "$PW"
install -m 644 "$APP/deploy/layover-uap0.service" /etc/systemd/system/
install -m 755 "$APP/deploy/90-layover-ap-channel" /etc/NetworkManager/dispatcher.d/
systemctl daemon-reload
systemctl enable --now layover-uap0.service
if ! nmcli -t -f NAME con show | grep -qx layover-ap; then
  nmcli con add type wifi ifname uap0 con-name layover-ap autoconnect yes ssid layover-pi \
    802-11-wireless.mode ap 802-11-wireless.band bg 802-11-wireless.channel 1 \
    wifi-sec.key-mgmt wpa-psk wifi-sec.proto rsn wifi-sec.pairwise ccmp wifi-sec.group ccmp wifi-sec.pmf disable \
    wifi-sec.psk "$(cat "$PW")" \
    ipv4.method shared ipv4.addresses 10.42.0.1/24 ipv6.method disabled >/dev/null
fi
nmcli -t -f NAME con show --active | grep -qx layover-ap || nmcli con up layover-ap >/dev/null
/etc/NetworkManager/dispatcher.d/90-layover-ap-channel wlan0 up >/dev/null 2>&1 || true

echo "• layover.local"
sed -i '/layover.local/d' /etc/avahi/hosts  # static entries collide with the Pi's own name
install -m 644 "$APP/deploy/layover-mdns.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable layover-mdns.service >/dev/null 2>&1
systemctl restart avahi-daemon layover-mdns.service

echo "• Secure page (https://layover.local)"
# A certificate authority for this Pi only. Name constraints limit it to layover.local and the hotspot
# addresses, so even a stolen key can't impersonate any other website on a phone that trusts it.
TLS="$STATE/tls"
install -d -m 750 -o root -g layover "$TLS"
if [ ! -s "$TLS/ca.key" ]; then
  openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -keyout "$TLS/ca.key" -out "$TLS/ca.crt" \
    -subj "/CN=Layover-Pi $(hostname)" \
    -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign,cRLSign" \
    -addext "nameConstraints=critical,permitted;DNS:layover.local,permitted;IP:10.42.0.0/255.255.255.0" 2>/dev/null
  chmod 600 "$TLS/ca.key" && chmod 644 "$TLS/ca.crt"
  rm -f "$TLS/server.crt"
fi
# The page's own certificate: renewed when under 60 days remain (iPhones accept at most 825 days).
if ! openssl x509 -checkend 5184000 -noout -in "$TLS/server.crt" >/dev/null 2>&1; then
  printf 'subjectAltName=DNS:layover.local,IP:10.42.0.1\nextendedKeyUsage=serverAuth\nbasicConstraints=CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\n' >"$TLS/server.ext"
  openssl req -newkey rsa:2048 -nodes -keyout "$TLS/server.key" -out "$TLS/server.csr" -subj "/CN=layover.local" 2>/dev/null
  openssl x509 -req -in "$TLS/server.csr" -CA "$TLS/ca.crt" -CAkey "$TLS/ca.key" -CAcreateserial -days 800 \
    -extfile "$TLS/server.ext" -out "$TLS/server.crt" 2>/dev/null
  rm -f "$TLS/server.csr" "$TLS/server.ext"
  chown root:layover "$TLS/server.key" && chmod 640 "$TLS/server.key"
fi

echo "• Web interface"
install -m 644 "$APP/deploy/50-layover.rules" /etc/polkit-1/rules.d/
install -m 644 "$APP/deploy/layover-web.service" "$APP/deploy/layover-http.service" "$APP/deploy/layover-upload.service" \
  /etc/systemd/system/
systemctl daemon-reload
systemctl enable layover-web.service layover-http.service layover-upload.service >/dev/null 2>&1
systemctl restart layover-web.service layover-http.service layover-upload.service

echo
echo "Layover-Pi is ready."
echo "  1. On your phone, join the Wi-Fi:  $(nmcli -g 802-11-wireless.ssid con show layover-ap)"
echo "     Password:                       $(cat "$PW")"
echo "  2. Open http://layover.local (or http://10.42.0.1), tap ⚙ and sign in with Google at home."
echo "Guide: https://github.com/fatmosthegreat/Layover-Pi#readme"
