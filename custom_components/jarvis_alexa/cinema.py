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


async def async_sessions(hass: HomeAssistant, cinema: str = "victoria point") -> dict[str, Any]:
    """Fetch every film's sessions for the cinema."""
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
    return {"cinema": f"Cineplex {cinema.title()}", "source": f"{BASE}/MovieSessions/{slug}",
            "legend": "Sessions are 2D unless marked: 3D, DX = Deluxe (recliners, 18+ unless family), DF = Deluxe Family.",
            "films": films}
