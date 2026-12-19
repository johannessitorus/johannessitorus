#!/usr/bin/env python3
"""Generate a self-contained animated SVG of a GitHub contribution calendar."""
import argparse
import calendar
import datetime as dt
import html
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import sys
from urllib.request import Request, urlopen

QUERY = """
query ($login: String!) {
  user(login: $login) {
    contributionsCollection {
      contributionCalendar {
        weeks {
          contributionDays {
            date
            contributionCount
            contributionLevel
          }
        }
      }
    }
  }
}
"""
LEVELS = dict(NONE=0, FIRST_QUARTILE=1, SECOND_QUARTILE=2,
              THIRD_QUARTILE=3, FOURTH_QUARTILE=4)
COLORS = ["#20282c", "#0e4429", "#176739", "#258c4a", "#43cc73"]


def request(url, data=None, token=None):
    headers = {"User-Agent": "github-contribution-energy-flow/1.0",
               "Accept-Language": "en-US,en;q=0.9"}
    if data is not None:
        headers["Content-Type"] = "application/json"
        headers["Accept"] = "application/vnd.github+json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = Request(url, data=data, headers=headers)
    with urlopen(req, timeout=30) as response:
        return response.read().decode("utf-8")


def graphql_days(username, token):
    response = json.loads(request(
        "https://api.github.com/graphql",
        json.dumps({"query": QUERY, "variables": {"login": username}}).encode(),
        token,
    ))
    if response.get("errors"):
        raise ValueError("GitHub GraphQL returned an error")
    weeks = response["data"]["user"]["contributionsCollection"]["contributionCalendar"]["weeks"]
    return [(dt.date.fromisoformat(day["date"]), int(day["contributionCount"]),
             LEVELS[day["contributionLevel"]])
            for week in weeks for day in week["contributionDays"]]


class ContributionParser(HTMLParser):
    """Read the public contribution grid and its English contribution tooltips."""
    def __init__(self):
        super().__init__()
        self.cells = {}
        self.tooltips = {}
        self.current = None
        self.buffer = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if a.get("data-date") and a.get("data-level") is not None:
            if tag in ("td", "rect"):
                date = dt.date.fromisoformat(a["data-date"])
                self.cells[date] = (int(a["data-level"]), a.get("id"),
                                    a.get("data-count"), a.get("aria-label", ""))
        if tag == "tool-tip" and a.get("for"):
            self.current = a["for"]
            self.buffer = []

    def handle_data(self, data):
        if self.current is not None:
            self.buffer.append(data)

    def handle_endtag(self, tag):
        if tag == "tool-tip" and self.current is not None:
            self.tooltips[self.current] = "".join(self.buffer)
            self.current = None
            self.buffer = []


def public_days(username):
    parser = ContributionParser()
    parser.feed(request(f"https://github.com/users/{username}/contributions"))
    days = []
    for date, (level, cell_id, raw_count, label) in parser.cells.items():
        tooltip = parser.tooltips.get(cell_id, "") or label
        if raw_count is not None:
            count = int(raw_count)
        elif level == 0:
            count = 0
        else:
            match = re.search(r"([\d,]+)\s+contributions?\b", tooltip, re.I)
            # The level is real even if a tooltip's exact count is unavailable.
            count = int(match.group(1).replace(",", "")) if match else None
        days.append((date, count, level))
    return days


def validated(days):
    days = sorted(days)
    if not 350 <= len(days) <= 380:
        raise ValueError("GitHub did not return a complete yearly contribution calendar")
    if len({d for d, _, _ in days}) != len(days):
        raise ValueError("Duplicate contribution dates")
    if (days[-1][0] - days[0][0]).days != len(days) - 1:
        raise ValueError("Missing contribution dates")
    for _, count, level in days:
        if level not in range(5) or (count is not None and count < 0):
            raise ValueError("Invalid contribution count or intensity")
    return days


def load_days(username):
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        try:
            return validated(graphql_days(username, token))
        except Exception:
            print("GraphQL unavailable; trying the public GitHub calendar.", file=sys.stderr)
    return validated(public_days(username))


def render(username, days):
    days = validated(days)
    username = html.escape(username)
    first, last = days[0][0], days[-1][0]
    start = first - dt.timedelta(days=(first.weekday() + 1) % 7)
    cols = (last - start).days // 7 + 1
    width, height = 960, 248
    pitch = min(16, 864 / cols)
    size = pitch - 3
    left = (width - cols * pitch) / 2 + 12
    top = 77
    active = sum(level > 0 for _, _, level in days)
    exact = all(count is not None for _, count, _ in days)
    total = f"{sum(count for _, count, _ in days):,} contributions" if exact else f"{active} active days"
    subtitle = f"{first:%b %d, %Y} — {last:%b %d, %Y}  ·  {total}"
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-labelledby="title desc">',
        '<title id="title">Contribution Energy Flow</title>',
        f'<desc id="desc">GitHub contributions for {username}. Brighter green represents higher activity; a luminous pulse crosses the calendar.</desc>',
        '<defs>',
        '<linearGradient id="bg" x1="0" y1="0" x2="1" y2="1"><stop stop-color="#15191c"/><stop offset="1" stop-color="#101010"/></linearGradient>',
        '<radialGradient id="glow"><stop stop-color="#b6fbd0" stop-opacity=".65"/><stop offset="1" stop-color="#4ade80" stop-opacity="0"/></radialGradient>',
        '</defs>',
        '<rect x="1" y="1" width="958" height="246" rx="13" fill="url(#bg)" stroke="#343a3d"/>',
        '<g font-family="ui-monospace, SFMono-Regular, Consolas, monospace">',
        '<text x="28" y="29" fill="#fafafa" font-size="17" font-weight="600">Contribution energy flow</text>',
        f'<text x="28" y="48" fill="#a3a3a3" font-size="11">{html.escape(subtitle)}</text>',
        '<circle cx="811" cy="25" r="3.5" fill="#43cc73"/>',
        '<text x="821" y="29" fill="#a3a3a3" font-size="11">GITHUB ACTIVITY</text>',
    ]
    for row, label in ((1, "Mon"), (3, "Wed"), (5, "Fri")):
        parts.append(f'<text x="{left - 9:.2f}" y="{top + row*pitch + 10:.2f}" text-anchor="end" fill="#9ca3af" font-size="10">{label}</text>')
    # Subtle circuit tracks give the moving energy a continuous path.
    for row in range(7):
        cy = top + row*pitch + size/2
        parts.append(f'<path d="M {left:.2f} {cy:.2f} H {left + (cols-1)*pitch + size:.2f}" stroke="#23332b" stroke-width="1" fill="none"/>')
        parts.append(
            f'<circle cx="{left:.2f}" cy="{cy:.2f}" r="10" fill="url(#glow)" opacity="0">'
            f'<animate attributeName="cx" values="{left:.2f};{left+(cols-1)*pitch+size:.2f};{left+(cols-1)*pitch+size:.2f}" keyTimes="0;.78;1" dur="8s" begin="{row*.13:.2f}s" repeatCount="indefinite"/>'
            f'<animate attributeName="opacity" values="0;.55;.55;0;0" keyTimes="0;.04;.73;.78;1" dur="8s" begin="{row*.13:.2f}s" repeatCount="indefinite"/>'
            '</circle>')
    month_seen = set()
    last_label_col = -4
    for day, count, level in days:
        col = (day - start).days // 7
        row = (day.weekday() + 1) % 7
        x, y = left + col*pitch, top + row*pitch
        if (day.year, day.month) not in month_seen:
            month_seen.add((day.year, day.month))
            if col - last_label_col >= 3:
                parts.append(f'<text x="{x:.2f}" y="68" fill="#9ca3af" font-size="10">{calendar.month_abbr[day.month]}</text>')
                last_label_col = col
        tip = f"{day.isoformat()}: {count} contributions" if count is not None else f"{day.isoformat()}: activity level {level}/4"
        parts.append(f'<rect x="{x:.2f}" y="{y:.2f}" width="{size:.2f}" height="{size:.2f}" rx="2.7" fill="{COLORS[level]}"><title>{tip}</title></rect>')
        if level > 0:
            # Timing is synchronized across columns, creating a wave that follows real activity.
            begin = col/max(1, cols-1)*6.24 + row*.13
            parts.append(
                f'<rect x="{x:.2f}" y="{y:.2f}" width="{size:.2f}" height="{size:.2f}" rx="2.7" fill="#c4ffd9" opacity="0" pointer-events="none">'
                f'<animate attributeName="opacity" values="0;0.9;0.15;0;0" keyTimes="0;0.025;0.065;0.10;1" dur="8s" begin="{begin:.2f}s" repeatCount="indefinite"/>'
                '</rect>')
    # Recurring sweeps across the circuit, behind a moving bright trace in each row.
    for row in range(7):
        cy = top + row*pitch + size/2
        x0, x1 = left, left+(cols-1)*pitch+size
        parts.append(f'<circle cx="{x0:.2f}" cy="{cy:.2f}" r="2.1" fill="#d5ffe2" opacity="0"><animate attributeName="cx" values="{x0:.2f};{x1:.2f};{x1:.2f}" keyTimes="0;0.78;1" dur="8s" begin="{row*.13:.2f}s" repeatCount="indefinite"/><animate attributeName="opacity" values="0;.82;.82;0;0" keyTimes="0;.05;.72;.78;1" dur="8s" begin="{row*.13:.2f}s" repeatCount="indefinite"/></circle>')
    parts.append('<text x="28" y="211" font-size="11" fill="#a3a3a3">Less</text>')
    for i, color in enumerate(COLORS):
        parts.append(f'<rect x="{66+i*16}" y="201" width="12" height="12" rx="2.5" fill="{color}"/>')
    parts.append('<text x="150" y="211" font-size="11" fill="#a3a3a3">More</text>')
    parts.append(f'<text x="932" y="211" text-anchor="end" font-size="11" fill="#a3a3a3">@{username}  ·  {active} active days</text>')
    parts.append('<path d="M28 226 H932" stroke="#30363d"/>')
    parts.append('<text x="28" y="239" font-size="9" fill="#8b949e">Each block represents one day of activity.</text>')
    parts.append('</g></svg>')
    return "\n".join(parts) + "\n"


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--username", required=True)
    p.add_argument("--output", default="dist/contribution-energy-flow.svg")
    args = p.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9-]{1,39}", args.username):
        p.error("Invalid GitHub username")
    output = Path(args.output)
    days = load_days(args.username)
    svg = render(args.username, days)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(svg, encoding="utf-8")
    print(f"Generated {output} using {len(days)} contribution days.")


if __name__ == "__main__":
    main()
