#!/bin/bash
LABEL="com.hrisheek.bmswatcher"
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
rm -f "$HOME/Library/LaunchAgents/$LABEL.plist"
echo "Watcher stopped and removed. (Logs/state kept in ~/Library/Application Support/bms-watcher)"
