#!/bin/sh
# Install the memfacts sync timer (every 30 s) for the current user.
#   systemd/install.sh                   sync timer only
#   systemd/install.sh --with-summaries  also the summary timer; needs the MEMFACTS_* settings in the top of why.py
set -e
repo=$(cd "$(dirname "$0")/.." && pwd)
case "$repo" in
    *[!A-Za-z0-9/._+@-]*) echo "install.sh: the folder name has characters a systemd unit cannot carry safely; move the repo first: $repo" >&2; exit 1 ;;
esac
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
