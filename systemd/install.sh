#!/usr/bin/env bash
# install memfacts timers (sync every 30 s, why-queue every 2 min while Qwen idle)
set -e
cp "$(dirname "$0")"/memfacts-*.{service,timer} ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now memfacts-sync.timer memfacts-why.timer
systemctl --user list-timers --no-pager | grep memfacts
