"""Victoria Point Cineplex session times (cineplex.com.au), for Jarvis."""

from __future__ import annotations

import asyncio
import html
import re
from typing import Any

import aiohttp

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

BASE = "https://www.cineplex.com.au"
CINEMAS = {"victoria point": "VictoriaPoint"}
_DAY = re.compile(
    r"(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday), (\d{1,2} \w+) \d{4}"
)
_TIME = re.compile(r"(\d{1,2}:\d{2} [AP]M) Cinema \d+ (\S+)")


def _text(raw: str) -> str:
    raw = re.sub(r"<script.*?</script>|<style.*?</style>", " ", raw, flags=re.S)
    raw = html.unescape(re.sub(r"<[^>]+>", " ", raw))
    return re.sub(r"\s+", " ", raw).strip()


def _parse_grid(raw: str) -> dict[str, Any] | None:
    text = re.sub(r"^[^\w(]+", "", _text(raw))
    title = text.split(" Close ", 1)[0].strip()
    genre = re.search(r"Genre: (.*?) (?:Cast:|Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)", text)
    days: list[str] = []
    pos = [(m.start(), m) for m in _DAY.finditer(text)]
    for i, (start, m) in enumerate(pos):
        end = pos[i + 1][0] if i + 1 < len(pos) else len(text)
        times = [
            t.group(1).replace(":00 ", " ").lower().replace(" ", "")
            + ("" if t.group(2) == "2D" else f" ({t.group(2)})")
            for t in _TIME.finditer(text, start, end)
        ]
        if times:
            days.append(f"{m.group(1)[:3]} {m.group(2)}: {', '.join(times)}")
    if not title or not days:
        return None
    return {"film": title, "genre": genre.group(1).strip() if genre else "", "sessions": days}


_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def _target_date(day: str):
    """today / tomorrow / a weekday (its next occurrence, today included) / an ISO date."""
    from datetime import date, timedelta

    from homeassistant.util import dt as dt_util

    today = dt_util.now().date()
    d = day.lower().strip()
    if d in ("", "today", "tonight"):
        return today
    if d == "tomorrow":
        return today + timedelta(days=1)
    for i, name in enumerate(_WEEKDAYS):
        if d.startswith(name[:3]):
            return today + timedelta(days=(i - today.weekday()) % 7)
    try:
        return date.fromisoformat(d)
    except ValueError:
        return None


async def async_sessions(
    hass: HomeAssistant, cinema: str = "victoria point", day: str | None = None, film: str | None = None
) -> dict[str, Any]:
    """Fetch the cinema's sessions: one day's, or (with no day) just the film list."""
    slug = CINEMAS.get(cinema.lower().strip(), "VictoriaPoint")
    session = async_get_clientsession(hass)
    timeout = aiohttp.ClientTimeout(total=10)
    headers = {"User-Agent": "Mozilla/5.0 (Home Assistant)"}
    async with session.get(f"{BASE}/MovieSessions/{slug}", timeout=timeout, headers=headers) as resp:
        page = await resp.text()
    ids = re.findall(r'movies\.push\("(\d+)"\)', page)
    loc = re.search(r"loadMovieSessionGrid\(movies,\s*(\d+)", page)
    if not ids or not loc:
        return {"cinema": cinema, "error": "Couldn't read the session list from the cinema's site."}

    async def grid(movie_id: str) -> dict[str, Any] | None:
        url = f"{BASE}/MovieSessions/MovieSessionGrid/{movie_id}/{loc.group(1)}/false"
        async with session.get(url, timeout=timeout, headers=headers) as r:
            return _parse_grid(await r.text())

    films = [f for f in await asyncio.gather(*(grid(i) for i in ids)) if f]
    if film:
        want = film.lower()
        films = [f for f in films if want in f["film"].lower()] or films
    if not day and not film:
        return {
            "cinema": f"Cineplex {cinema.title()}",
            "no_day_given": (
                "Don't list sessions yet. Say something like: 'There are loads of films on this week. "
                "Pick a day and I'll tell you what's on.' You can name a few of the films."
            ),
            "films_this_week": [f["film"] for f in films],
        }
    if day:
        target = _target_date(day)
        if target is None:
            return {"cinema": f"Cineplex {cinema.title()}", "error": f"Couldn't understand the day '{day}'."}
        key = f"{target.day} {target.strftime('%B')}"
        films = [
            {"film": f["film"], "genre": f["genre"],
             "times": [x.split(": ", 1)[1] for x in f["sessions"] if key in x.split(":", 1)[0]]}
            for f in films
        ]
        films = [f for f in films if f["times"]]
        return {
            "cinema": f"Cineplex {cinema.title()}",
            "day": target.strftime("%A %-d %B"),
            "legend": "Times are 2D unless marked: 3D, DX = Deluxe, DF = Deluxe Family, 3F = 3D Family.",
            "films": films or "No sessions listed for that day.",
        }
    return {"cinema": f"Cineplex {cinema.title()}", "source": f"{BASE}/MovieSessions/{slug}",
            "legend": "Sessions are 2D unless marked: 3D, DX = Deluxe, DF = Deluxe Family, 3F = 3D Family.",
            "films": films}
