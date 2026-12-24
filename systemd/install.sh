#!/bin/sh
# Install the memfacts sync timer (every 30 s) for the current user.
#   systemd/install.sh                   sync timer only
#   systemd/install.sh --with-summaries  also the summary timer; needs the MEMFACTS_* settings in the top of why.py
set -e
repo=$(cd "$(dirname "$0")/.." && pwd)
dest="$HOME/.config/systemd/user"
mkdir -p "$dest"
units="memfacts-sync.service memfacts-sync.timer"
[ "$1" = "--with-summaries" ] && units="$units memfacts-why.service memfacts-why.timer"
for u in $units; do
    sed "s|@REPO@|$repo|g" "$repo/systemd/$u" > "$dest/$u"
done
systemctl --user daemon-reload
systemctl --user enable --now memfacts-sync.timer
[ "$1" = "--with-summaries" ] && systemctl --user enable --now memfacts-why.timer
systemctl --user list-timers --no-pager | grep memfacts || true
