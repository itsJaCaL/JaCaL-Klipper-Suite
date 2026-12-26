#!/bin/sh
# Gives JKS Deck its own port on the printer's nginx, next to Mainsail. Changes nothing of Mainsail.
#   sudo sh deck_site.sh /home/you        (port 7140, or give another one as the second word)
#   sudo sh deck_site.sh --remove
set -u
N=${NGINX_DIR:-/etc/nginx}
SITE=$N/sites-available/jks-deck
LINK=$N/sites-enabled/jks-deck
if [ "${1:-}" = --remove ]; then
    rm -f "$LINK" "$SITE"
    nginx -t && systemctl reload nginx && echo "JKS Deck's port is off. The files are still in ~/jks-deck."
    exit
fi
HOME_DIR=${1:-}
PORT=${2:-7140}
stop() { echo "Nothing changed: $1"; exit 1; }
[ -f "$HOME_DIR/jks-deck/index.html" ] || stop "no JKS Deck in $HOME_DIR/jks-deck"
[ -f "$N/sites-available/mainsail" ] || stop "no Mainsail site in $N/sites-available"
case $PORT in ''|*[!0-9]*) stop "the port has to be a number";; esac
if [ ! -e "$SITE" ] && ss -ltn | awk '{print $4}' | grep -q ":$PORT\$"; then stop "port $PORT is taken"; fi
nginx -t 2>/dev/null || stop "nginx already has a problem of its own, see: sudo nginx -t"
OLD=
[ -f "$SITE" ] && OLD=$(cat "$SITE")
sed -e "s|^\( *listen  *\)80\( default_server\)\{0,1\};|\1$PORT;|" \
    -e "s|^\( *root  *\).*;|\1$HOME_DIR/jks-deck;|" \
    -e 's|mainsail-\(access\|error\)\.log|jks-deck-\1.log|' \
    -e '/creality-bridge/d' "$N/sites-available/mainsail" > "$SITE.new"
if ! grep -q "listen $PORT;" "$SITE.new" || ! grep -q "root $HOME_DIR/jks-deck;" "$SITE.new" || [ "$(grep -c '^ *listen ' "$SITE.new")" != 1 ]; then
    rm -f "$SITE.new"
    stop "Mainsail's site looks different from what this script knows"
fi
mv "$SITE.new" "$SITE"
ln -sf "$SITE" "$LINK"
if nginx -t; then
    systemctl reload nginx && echo "JKS Deck is on port $PORT."
else
    if [ -n "$OLD" ]; then printf '%s\n' "$OLD" > "$SITE"; else rm -f "$LINK" "$SITE"; fi
    echo "nginx did not accept it, so it is taken out again. Mainsail still runs as before."
    exit 1
fi
