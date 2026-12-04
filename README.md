# Allu Cinemas Dolby watcher

Watches the Dolby Cinema screen (Screen 1) at Allu Cinemas, Kokapet for **Avengers: Doomsday** and **Dune: Part Three**.
When a show that is bookable and starts at or before 10 PM appears, it alerts you through Pushover (emergency priority), iMessage and a Mac notification, and opens the booking page.
It does not book tickets for you: you pick the seats and pay.

Data comes from the official BookMyShow cinema widget embedded on allucinemas.com.

| Command | What it does |
|---|---|
| `python3 watcher.py --once` | Dry run that shows the current status |
| `python3 watcher.py --test` | Sends a test alert on every channel |
| `./install.sh` | Starts the background service, which survives reboots. Re-run it after editing `config.json`. |
| `./uninstall.sh` | Stops the service |
| `tail -f ~/Library/Application\ Support/bms-watcher/watcher.log` | Shows the live log |

Settings are in `config.json` (show-time window, poll interval, alert targets).
