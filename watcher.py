#!/usr/bin/env python3
"""
BookMyShow watcher for Allu Cinemas, Kokapet (Dolby Cinema screen).

Polls the official BookMyShow cinema widget that allucinemas.com embeds, and
alerts you (Pushover + iMessage + Mac notification + opens the booking page)
the moment a matching Dolby show for one of your movies becomes bookable.

It does NOT book or pay - you finish seat selection + payment yourself.

Usage:
  python3 watcher.py            # run forever (until all movies found)
  python3 watcher.py --once     # single check, print what it sees, no alerts
  python3 watcher.py --test     # send a test alert on every channel
  python3 watcher.py --reset    # forget which movies were already alerted
"""
import json
import os
import random
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "config.json")
STATE_PATH = os.path.join(HERE, "state.json")

API = "https://cinemas.bookmyshow.com/api/getShowtimesByVenue"
REFERER = "https://cinemas.bookmyshow.com/iframe?domain=www.allucinemas.com"
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")

AVAIL_LABEL = {"0": "SOLD OUT", "1": "almost full", "2": "filling fast", "3": "available"}


def log(msg):
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


def load_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


# --------------------------------------------------------------------------- fetch
def fetch(cfg, date_code=None):
    params = {"venueCode": cfg["venue_code"], "companyCode": cfg["company_code"],
              "regionCode": cfg["region_code"]}
    if date_code:
        params["dateCode"] = date_code
    req = urllib.request.Request(API + "?" + urllib.parse.urlencode(params),
                                 headers={"User-Agent": UA, "Referer": REFERER,
                                          "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode())


def extract_shows(data):
    shows = []
    for sd in data.get("ShowDetails") or []:
        for ev in sd.get("Event") or []:
            for child in ev.get("ChildEvents") or []:
                for st in child.get("ShowTimes") or []:
                    shows.append({
                        "title": ev.get("EventTitle", ""),
                        "variant": child.get("EventName", ""),
                        "event_code": child.get("EventCode", ""),
                        "dimension": child.get("EventDimension", "") or "",
                        "language": child.get("EventLanguage", "") or "",
                        "date": st.get("ShowDateCode", ""),
                        "time_code": st.get("ShowTimeCode", ""),     # e.g. "1945"
                        "time": st.get("ShowTime", ""),              # e.g. "07:45 PM"
                        "screen": st.get("ScreenName", "") or "",
                        "attributes": st.get("Attributes", "") or "",
                        "avail": str(st.get("AvailStatus", "")),
                        "session_id": st.get("SessionId", ""),
                        "cutoff": st.get("CutOffDateTime", ""),
                        "min_price": st.get("MinPrice"),
                        "max_price": st.get("MaxPrice"),
                    })
    return shows


def get_all_shows(cfg):
    base = fetch(cfg)
    dates = [d["DateCode"] for d in base.get("ShowDatesArray") or []
             if not d.get("isDisabled") and d["DateCode"] >= cfg.get("min_date", "0")]
    shows = []
    for d in dates:
        time.sleep(random.uniform(1.5, 3.0))  # be gentle
        shows.extend(extract_shows(fetch(cfg, d)))
    return dates, shows


# --------------------------------------------------------------------------- filter
def is_dolby(s):
    blob = f"{s['dimension']} {s['attributes']} {s['screen']}".upper()
    return "DOLBY" in blob or s["screen"].strip().upper() == "SCREEN 1"


def hhmm(t):
    return int(t.replace(":", ""))


def bookable(s):
    if s["avail"] == "0":
        return False
    if s["cutoff"] and s["cutoff"] < datetime.now().strftime("%Y%m%d%H%M"):
        return False
    return True


def matching(cfg, movie, shows, dolby_only=True):
    rx = re.compile(movie["match"], re.I)
    lo, hi = hhmm(cfg["earliest_show_time"]), hhmm(cfg["latest_show_time"])
    out = []
    for s in shows:
        if not rx.search(s["title"] + " " + s["variant"]):
            continue
        if dolby_only and not is_dolby(s):
            continue
        if not s["time_code"].isdigit() or not (lo <= int(s["time_code"]) <= hi):
            continue
        if not bookable(s):
            continue
        out.append(s)
    out.sort(key=lambda s: (s["date"], s["time_code"]))
    return out


def booking_url(cfg, s):
    return (f"https://in.bookmyshow.com/movies/{cfg['city_slug']}/seat-layout/"
            f"{s['event_code']}/{cfg['venue_code']}/{s['session_id']}/{s['date']}")


def pretty_date(d):
    return datetime.strptime(d, "%Y%m%d").strftime("%a %d %b")


# --------------------------------------------------------------------------- alerts
def pushover(cfg, title, message, url=None, urgent=False):
    if not cfg.get("pushover_app_token") or not cfg.get("pushover_user_key"):
        return
    payload = {"token": cfg["pushover_app_token"], "user": cfg["pushover_user_key"],
               "title": title, "message": message}
    if url:
        payload.update(url=url, url_title="Open booking page")
    if urgent:  # emergency: repeats every 60s for 1h until you acknowledge
        payload.update(priority=2, retry=60, expire=3600, sound="persistent")
    try:
        req = urllib.request.Request("https://api.pushover.net/1/messages.json",
                                     data=urllib.parse.urlencode(payload).encode())
        urllib.request.urlopen(req, timeout=20).read()
    except Exception as e:
        log(f"Pushover failed: {e}")


def applescript_str(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def imessage(cfg, text):
    for to in cfg.get("imessage_to") or []:
        script = f'''
        tell application "Messages"
            set svc to 1st account whose service type = iMessage
            send {applescript_str(text)} to participant {applescript_str(to)} of svc
        end tell'''
        r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
        if r.returncode != 0:
            log(f"iMessage to {to} failed: {r.stderr.strip()}")


def mac_notify(title, text, urgent=False):
    subprocess.run(["osascript", "-e",
                    f"display notification {applescript_str(text)} with title "
                    f"{applescript_str(title)} sound name \"Glass\""], capture_output=True)
    if urgent:
        for _ in range(3):
            subprocess.run(["afplay", "/System/Library/Sounds/Sosumi.aiff"])


def alert(cfg, title, text, url=None, urgent=False):
    log(f"ALERT: {title} | {text} | {url or ''}")
    full = f"{title}\n{text}" + (f"\n{url}" if url else "")
    pushover(cfg, title, text, url, urgent)
    if sys.platform != "darwin":
        return
    imessage(cfg, full)
    mac_notify(title, text, urgent)
    if url and urgent and cfg.get("open_browser", True):
        subprocess.run(["open", url])


# --------------------------------------------------------------------------- main
def describe(s):
    price = f" Rs{s['min_price']}-{s['max_price']}" if s.get("min_price") else ""
    return (f"{pretty_date(s['date'])} {s['time']} | {s['screen']} "
            f"{s['dimension']} {s['language']} | {AVAIL_LABEL.get(s['avail'], s['avail'])}{price}")


def check(cfg, state, notify=True):
    dates, shows = get_all_shows(cfg)
    log(f"Dates on sale (>= {cfg.get('min_date')}): {', '.join(dates) or 'none'} | {len(shows)} shows")
    for movie in cfg["movies"]:
        name = movie["name"]
        ms = state.setdefault(name, {})
        if ms.get("dolby_alerted"):
            continue

        hits = matching(cfg, movie, shows, dolby_only=cfg.get("dolby_only", True))
        if hits:
            best = hits[0]
            others = "\n".join(describe(h) for h in hits[1:4])
            text = describe(best) + (f"\nAlso: \n{others}" if others else "")
            if notify:
                alert(cfg, f"BOOK NOW: {name} - Allu Dolby", text, booking_url(cfg, best), urgent=True)
                ms["dolby_alerted"] = best
            else:
                log(f"[would alert] {name}: {text} -> {booking_url(cfg, best)}")
            continue

        # FYI: movie is on sale but not (yet) on the Dolby screen
        anyfmt = matching(cfg, movie, shows, dolby_only=False)
        if anyfmt and not ms.get("fyi_sent"):
            msg = (f"{name} is booking at Allu but NOT on the Dolby screen yet. "
                   f"Earliest: {describe(anyfmt[0])}. Still watching for Dolby.")
            if notify and cfg.get("fyi_non_dolby", True):
                alert(cfg, f"FYI: {name} on sale (non-Dolby)", msg)
                ms["fyi_sent"] = True
            else:
                log(f"[fyi] {msg}")
        elif not anyfmt:
            log(f"{name}: nothing yet")
        else:
            log(f"{name}: only non-Dolby shows so far, still waiting")
    return all(state.get(m["name"], {}).get("dolby_alerted") for m in cfg["movies"])


def main():
    cfg = load_json(CONFIG_PATH, None) or load_json(os.path.join(HERE, "config.example.json"), None)
    if cfg is None:
        sys.exit(f"Missing/invalid {CONFIG_PATH}")
    args = set(sys.argv[1:])

    if "--reset" in args:
        save_json(STATE_PATH, {})
        log("State reset.")
        return
    if "--test" in args:
        alert(cfg, "Test: BMS watcher", "If you see this, alerts work.",
              "https://in.bookmyshow.com/cinemas/hyderabad/allu-cinemas-kokapet/buytickets/ALUC",
              urgent=False)
        return
    if "--cloud" in args:  # single check for GitHub Actions; keys come from env secrets
        cfg["pushover_app_token"] = os.environ.get("PUSHOVER_APP_TOKEN", "")
        cfg["pushover_user_key"] = os.environ.get("PUSHOVER_USER_KEY", "")
        cfg["fyi_non_dolby"] = False  # the Mac watcher already handles FYIs
        state = load_json(STATE_PATH, {})
        check(cfg, state)
        save_json(STATE_PATH, state)
        return
    if "--once" in args:
        check(cfg, load_json(STATE_PATH, {}), notify=False)
        return

    log("Watcher started.")
    failures = 0
    while True:
        state = load_json(STATE_PATH, {})
        try:
            done = check(cfg, state)
            save_json(STATE_PATH, state)
            if failures >= 5:
                alert(cfg, "BMS watcher recovered", "Checks are working again.")
            failures = 0
            if done:
                alert(cfg, "BMS watcher finished", "All movies found on the Dolby screen. Stopping.")
                return
        except Exception as e:
            failures += 1
            log(f"Check failed ({failures}): {e!r}")
            if failures == 5:
                alert(cfg, "BMS watcher having trouble",
                      f"5 checks in a row failed (last error: {e}). Will keep retrying.")
        time.sleep(cfg.get("poll_seconds", 150) + random.uniform(-20, 20))


if __name__ == "__main__":
    main()
