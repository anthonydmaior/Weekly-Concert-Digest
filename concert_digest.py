#!/usr/bin/env python3
"""Weekly email of concerts in Philadelphia and New Jersey.

Needs at least one of: TICKETMASTER_API_KEY, SEATGEEK_CLIENT_ID
Email needs: GMAIL_ADDRESS, GMAIL_APP_PASSWORD, RECIPIENT_EMAIL
Run with --preview to write concerts.html instead of sending.
"""
import html, json, os, re, smtplib, sys, time
import urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from zoneinfo import ZoneInfo

DAYS_AHEAD = 30            # how far ahead to look
EMAIL_DAYS = 10            # days shown in the email body; all are attached
PHILLY = (39.9526, -75.1652)
PHILLY_RADIUS = 25         # miles
ET = ZoneInfo("America/New_York")
# Your venues: (name, page to check, data feed URL or "")
# For Union Transfer and Franklin, paste the address ending in events.json.
VENUES = [
    ("Theatre of Living Arts", "https://www.tlaphilly.com/shows", ""),
    ("The Fillmore", "https://www.thefillmorephilly.com/shows", ""),
    ("Franklin Music Hall", "https://franklinmusichall.com/calendar/",
     "https://aegwebprod.blob.core.windows.net/json/events/133/events.json"),
    ("Union Transfer", "https://www.utphilly.com/calendar/",
     "https://aegwebprod.blob.core.windows.net/json/events/289/events.json"),
]
SKIP = re.compile(r"\b(parking|vip package|voucher|shuttle|upgrade)\b", re.I)


def get_json(url, params):
    full = url + "?" + urllib.parse.urlencode(params)
    for attempt in range(3):
        try:
            req = urllib.request.Request(full, headers={"User-Agent": "concert-digest"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except Exception:
            if attempt == 2:
                raise
            time.sleep(5 * (attempt + 1))


def ticketmaster(key, start, end):
    areas = [{"stateCode": "NJ"},
             {"latlong": f"{PHILLY[0]},{PHILLY[1]}", "radius": PHILLY_RADIUS, "unit": "miles"}]
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    for area in areas:
        lo = start
        while lo < end:    # small date windows avoid the 1,000-result paging cap
            hi = min(lo + timedelta(days=5), end)
            for page in range(5):
                data = get_json("https://app.ticketmaster.com/discovery/v2/events.json", {
                    "apikey": key, "classificationName": "music", "size": 200, "page": page,
                    "sort": "date,asc", "startDateTime": lo.strftime(fmt),
                    "endDateTime": hi.strftime(fmt), **area})
                for e in data.get("_embedded", {}).get("events", []):
                    d = e.get("dates", {})
                    s = d.get("start", {})
                    if d.get("status", {}).get("code") == "cancelled" or not s.get("localDate"):
                        continue
                    v = (e.get("_embedded", {}).get("venues") or [{}])[0]
                    yield {"name": e["name"], "date": s["localDate"],
                           "time": (s.get("localTime") or "")[:5],
                           "venue": v.get("name", "Venue TBA"),
                           "city": v.get("city", {}).get("name", ""),
                           "state": v.get("state", {}).get("stateCode", ""),
                           "url": e.get("url", ""),
                           "img": next((i["url"] for i in e.get("images", [])
                                        if i.get("ratio") == "4_3" and i.get("width", 0) >= 200), "")}
                if page + 1 >= data.get("page", {}).get("totalPages", 0):
                    break
                time.sleep(0.25)
            lo = hi


def seatgeek(client_id, start, end):
    areas = [{"venue.state": "NJ"},
             {"lat": PHILLY[0], "lon": PHILLY[1], "range": f"{PHILLY_RADIUS}mi"}]
    fmt = "%Y-%m-%dT%H:%M:%S"
    for area in areas:
        page = 1
        while True:
            data = get_json("https://api.seatgeek.com/2/events", {
                "client_id": client_id, "taxonomies.name": "concert", "per_page": 100,
                "page": page, "datetime_utc.gte": start.strftime(fmt),
                "datetime_utc.lte": end.strftime(fmt), **area})
            for e in data.get("events", []):
                when, v = e["datetime_local"], e.get("venue", {})
                yield {"name": e.get("short_title") or e["title"], "date": when[:10],
                       "time": "" if e.get("time_tbd") else when[11:16],
                       "venue": v.get("name", "Venue TBA"), "city": v.get("city", ""),
                       "state": v.get("state", ""), "url": e.get("url", ""),
                       "img": next((p["image"] for p in e.get("performers", []) if p.get("image")), "")}
            if page * 100 >= data.get("meta", {}).get("total", 0):
                break
            page += 1
            time.sleep(0.25)


def venue_feed(name, feed, start, end):
    """Reads the events.json feed used by AEG / Bowery Presents venue sites."""
    lo, hi = (d.astimezone(ET).strftime("%Y-%m-%d") for d in (start, end))
    for e in get_json(feed, {})["events"]:
        when = e.get("eventDateTime") or ""
        if not e.get("active", True) or e.get("private") or not lo <= when[:10] <= hi:
            continue
        t = e.get("title") or {}
        title = (t.get("headlinersText") or t.get("eventTitleText") or "").strip()
        ticket = e.get("ticketing") or {}
        if not title or "cancel" in (ticket.get("status") or "").lower():
            continue
        media = e.get("media") or {}
        img = next((media[k]["file_name"] for k in ("18", "3", "17")
                    if isinstance(media, dict) and k in media), "")
        yield {"img": img, "name": title, "date": when[:10], "time": when[11:16], "venue": name,
               "city": "Philadelphia", "state": "PA",
               "url": ticket.get("url") or ticket.get("ticketURL") or ""}


def dedupe(events):
    seen, out = set(), []
    norm = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())
    for e in events:
        if SKIP.search(e["name"]):
            continue
        # same show: same day and time, plus same venue or same title
        keys = {(e["date"], e["time"], "v", norm(e["venue"])),
                (e["date"], e["time"], "n", norm(e["name"]))}
        if keys & seen:
            continue
        seen |= keys
        out.append(e)
    return sorted(out, key=lambda e: (e["date"], e["time"], e["name"]))


def card(e):
    esc = html.escape
    t = datetime.strptime(e["time"], "%H:%M").strftime("%I:%M %p").lstrip("0") if e["time"] else "Time TBA"
    place = ", ".join(x for x in (e["venue"], e["city"], e["state"]) if x)
    img = e.get("img", "")
    photo = (f'<img src="{esc(img)}" width="96" height="96" alt="" '
             'style="display:block;object-fit:cover;border-radius:6px">'
             if img.startswith("https://") else
             '<div style="width:96px;height:96px;line-height:96px;text-align:center;'
             'background:#2a2a38;border-radius:6px;font-size:36px">&#127925;</div>')
    button = (f'<a href="{esc(e["url"])}" style="display:inline-block;margin-top:8px;padding:6px 14px;'
              'background:#ff3d7f;color:#ffffff;text-decoration:none;border-radius:4px;'
              'font-size:12px;font-weight:bold">GET TICKETS</a>'
              if e["url"].startswith("https://") else "")
    return ('<tr><td style="padding:12px 16px;border-bottom:1px solid #2a2a38">'
            '<table role="presentation" cellpadding="0" cellspacing="0"><tr>'
            f'<td width="96" valign="top">{photo}</td><td valign="top" style="padding-left:14px">'
            f'<div style="font-size:17px;font-weight:bold;color:#ffffff">{esc(e["name"])}</div>'
            f'<div style="font-size:13px;color:#ffc857;padding-top:4px">{t}</div>'
            f'<div style="font-size:13px;color:#b8b8c8">{esc(place)}</div>{button}'
            '</td></tr></table></td></tr>')


def render(events, notes, max_bytes=None):
    esc = html.escape
    rows, day, size, shown = [], None, 0, 0
    for e in events:
        row = ""
        if e["date"] != day:
            label = datetime.strptime(e["date"], "%Y-%m-%d").strftime("%A, %B %d").upper()
            row = ('<tr><td style="padding:22px 16px 6px;color:#ff3d7f;font-size:14px;'
                   f'font-weight:bold;letter-spacing:2px">{label}</td></tr>')
        row += card(e)
        size += len(row.encode())
        if max_bytes and size > max_bytes:    # Gmail clips emails over about 102 KB
            break
        day = e["date"]
        rows.append(row)
        shown += 1
    if shown < len(events):
        notes = notes + [f"{len(events) - shown} more shows are in the attachment."]
    note_html = "".join(f'<div style="padding-top:8px">{esc(n)}</div>' for n in notes)
    links = " &nbsp;|&nbsp; ".join(
        f'<a href="{esc(u)}" style="color:#ffc857">{esc(n)}</a>' for n, u, _ in VENUES)
    return ('<div style="background:#0d0d14;padding:16px 0;font-family:Arial,Helvetica,sans-serif">'
            '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
            'style="max-width:600px;margin:auto;background:#171722">'
            '<tr><td style="padding:30px 16px;text-align:center;background:#6d28d9">'
            '<div style="font-size:12px;letter-spacing:4px;color:#ffc857">THE WEEKLY</div>'
            '<div style="font-size:34px;font-weight:bold;color:#ffffff">SETLIST &#127928;</div>'
            '<div style="font-size:14px;color:#ffffff">Live music in Philadelphia &amp; New Jersey</div>'
            f'<div style="font-size:12px;color:#e9ddff;padding-top:8px">{datetime.now(ET):%B %d, %Y}'
            f' &middot; {len(events)} shows</div></td></tr>'
            f'<tr><td style="padding:8px 16px;color:#b8b8c8;font-size:13px">{note_html}</td></tr>'
            + "".join(rows) +
            '<tr><td style="padding:24px 16px;text-align:center;font-size:13px;color:#b8b8c8">'
            f'<div style="padding-bottom:8px">YOUR VENUES</div>{links}</td></tr></table></div>')


def main():
    start = datetime.now(timezone.utc)
    end = start + timedelta(days=DAYS_AHEAD)
    sources = [("Ticketmaster", ticketmaster, os.getenv("TICKETMASTER_API_KEY")),
               ("SeatGeek", seatgeek, os.getenv("SEATGEEK_CLIENT_ID"))]
    sources += [(name, lambda feed, a, b, n=name: venue_feed(n, feed, a, b), feed)
                for name, _, feed in VENUES]
    if not any(key for _, _, key in sources):
        sys.exit("Add an API key or a venue feed URL first.")
    events, notes, ok = [], [], 0
    for label, fetch, key in sources:
        if not key:
            continue
        try:
            events += list(fetch(key, start, end))
            ok += 1
        except Exception as ex:    # never print the URL: it contains the key
            print(f"{label} failed: {type(ex).__name__} {getattr(ex, 'code', '')}")
            notes.append(f"{label} could not be reached, so this list may be incomplete.")
    if not ok:
        sys.exit("Every source failed; no email sent.")
    events = dedupe(events)
    cutoff = (datetime.now(ET) + timedelta(days=EMAIL_DAYS)).strftime("%Y-%m-%d")
    full = render(events, notes)
    body = render([e for e in events if e["date"] <= cutoff],
                  notes + [f"Next {EMAIL_DAYS} days below. Open the attachment for all {DAYS_AHEAD} days."], max_bytes=85000)

    if "--preview" in sys.argv:
        with open("concerts.html", "w", encoding="utf-8") as f:
            f.write('<meta charset="utf-8">' + full)
        print(f"Wrote {len(events)} shows to concerts.html")
        return

    msg = EmailMessage()
    msg["Subject"] = f"The Weekly Setlist: {datetime.now(ET):%b %d}"
    msg["From"] = os.environ["GMAIL_ADDRESS"]
    msg["To"] = os.environ["RECIPIENT_EMAIL"]
    msg.set_content("Open in an HTML email viewer to see this week's concerts.")
    msg.add_alternative(body, subtype="html")
    msg.add_attachment(('<meta charset="utf-8">' + full).encode(), maintype="text",
                       subtype="html", filename="all-concerts.html")
    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as smtp:
        smtp.login(os.environ["GMAIL_ADDRESS"], os.environ["GMAIL_APP_PASSWORD"])
        smtp.send_message(msg)
    print(f"Sent {len(events)} shows")


if __name__ == "__main__":
    main()
