"""The weather at her window, and what she has to look forward to.

Asked how she is, she described rain and a humming tank she had no way of
knowing about. These are true instead, from feeds:

- **Weather**: Open-Meteo's current conditions at `sky.location`, at most once
  an hour (no key; data CC BY 4.0, "weather data by Open-Meteo.com" when
  quoted). She is never told the place, only what it is like outside.
- **Ahead**: tonight's visible ISS pass (CelesTrak elements, the same cache as
  `!iss`), a meteor shower near its peak (`passes.SHOWERS`), and a number
  station she has recorded before that is due on the air in the next few hours
  (the Priyom schedule the radio poll keeps; never fetched from here).

`refresh()` runs from an hourly background task. A turn and a thought read only
the cached snapshot (`weather_line`, `ahead`), so nothing waits on the network.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from typing import Optional

from utils.infrastructure.logging.kaia_logger import log_debug
from utils.infrastructure.logging.swallowed import swallowed

WEATHER_CACHE = "surroundings_weather"
AHEAD_CACHE = "surroundings_ahead"
WEATHER_EVERY_S = 3600
ISS_EVERY_S = 6 * 3600
#: A weather reading older than this is not offered: it may have changed.
WEATHER_FRESH_S = 3 * 3600
STATION_HOURS = 6

#: WMO weather interpretation codes, as Open-Meteo reports them.
WMO = {
    0: "it's clear", 1: "it's mostly clear", 2: "it's partly cloudy", 3: "it's overcast",
    45: "it's foggy", 48: "it's foggy, with rime", 51: "it's drizzling lightly", 53: "it's drizzling",
    55: "it's drizzling heavily", 56: "there's freezing drizzle", 57: "there's freezing drizzle",
    61: "it's raining lightly", 63: "it's raining", 65: "it's raining heavily", 66: "there's freezing rain",
    67: "there's freezing rain", 71: "it's snowing lightly", 73: "it's snowing", 75: "it's snowing heavily",
    77: "there are snow grains falling", 80: "there are rain showers", 81: "there are heavy rain showers",
    82: "there are violent rain showers", 85: "there are snow showers", 86: "there are heavy snow showers",
    95: "there's a thunderstorm", 96: "there's a thunderstorm with hail",
    99: "there's a thunderstorm with heavy hail",
}


def _cache():
    from utils.radio import fetch
    return fetch


def _showers() -> list:
    from utils.sky import passes
    return passes.SHOWERS


def _here():
    from utils.sky import passes
    return passes.observer()


# ── refreshing (network, hourly) ─────────────────────────────────────

async def _refresh_weather(here) -> None:
    fetch = _cache()
    if not fetch.is_stale(fetch.read_cache(WEATHER_CACHE), WEATHER_EVERY_S - 60):
        return
    d = await fetch.get_json("https://api.open-meteo.com/v1/forecast", {
        "latitude": f"{here.lat:.2f}", "longitude": f"{here.lon:.2f}",
        "current": "temperature_2m,weather_code,wind_speed_10m,is_day", "timezone": "auto"})
    cur = d.get("current") if isinstance(d, dict) else None
    if not isinstance(cur, dict) or "temperature_2m" not in cur or "weather_code" not in cur:
        raise fetch.FeedError("Open-Meteo no longer answers in the expected shape")
    fetch.write_cache(WEATHER_CACHE, {"data": {k: cur.get(k) for k in
                                               ("temperature_2m", "weather_code", "wind_speed_10m", "is_day")}})


async def _refresh_iss(here) -> None:
    import asyncio
    from utils.sky import passes
    fetch = _cache()
    if not fetch.is_stale(fetch.read_cache(AHEAD_CACHE), ISS_EVERY_S - 60):
        return
    elements = await passes._iss_elements()
    found = await asyncio.to_thread(passes._passes, elements, here, 1.5)
    nxt = next((p for p in found if p.visible), None)
    iss = None if nxt is None else {"rise": nxt.rise.timestamp(), "max_alt": round(nxt.max_alt),
                                    "minutes": round(nxt.duration_min)}
    fetch.write_cache(AHEAD_CACHE, {"iss": iss})


async def refresh() -> None:
    """Weather hourly, the ISS every six hours. Never raises."""
    here = _here()
    if here is None:
        return
    for step in (_refresh_weather, _refresh_iss):
        try:
            await step(here)
        except Exception as e:
            log_debug(f"[surroundings] {step.__name__} skipped: {type(e).__name__}: {e}")


# ── reading (cache only) ─────────────────────────────────────────────

def _wind(kmh) -> str:
    try:
        kmh = float(kmh)
    except (TypeError, ValueError):
        return ""
    if kmh < 8:
        return "no wind to speak of"
    if kmh < 25:
        return "a light breeze"
    if kmh < 45:
        return "a strong wind"
    return "a gale"


def weather(now: Optional[float] = None) -> Optional[dict]:
    """The cached reading while fresh: {"temp_c", "sky", "wind", "dark", "light", "code"}, else None."""
    now = time.time() if now is None else now
    cache = _cache().read_cache(WEATHER_CACHE)
    data = cache.get("data")
    if not isinstance(data, dict) or now - float(cache.get("fetched_at", 0)) > WEATHER_FRESH_S:
        return None
    try:
        temp = float(data["temperature_2m"])
        code = int(data["weather_code"])
    except (KeyError, TypeError, ValueError):
        return None
    return {"temp_c": temp, "sky": WMO.get(code, ""), "wind": _wind(data.get("wind_speed_10m")),
            "dark": data.get("is_day") == 0, "light": data.get("is_day") == 1, "code": code}


def weather_line(now: Optional[float] = None) -> str:
    """"outside your window it's raining, 8°C (46°F), with a light breeze", or ""."""
    w = weather(now)
    if not w:
        return ""
    temp = f"{round(w['temp_c'])}°C ({round(w['temp_c'] * 9 / 5 + 32)}°F)"
    line = f"outside your window {w['sky']}, {temp}" if w["sky"] else f"outside your window it's {temp}"
    if w["wind"] and w["wind"] != "no wind to speak of":
        line += f", with {w['wind']}"
    return line + (", and it's dark out" if w["dark"] else ", and it's daylight" if w["light"] else "")


def _at(ts: float, now: float) -> str:
    t, today = datetime.fromtimestamp(ts), datetime.fromtimestamp(now).date()
    day = "" if t.date() == today else (" tomorrow" if t.date() == today + timedelta(days=1)
                                        else f" on {t:%A}")
    return f"at {t:%H:%M}{day}"


def _how_high(degrees) -> str:
    """A pass's highest point in words with the number after: from the number
    alone she took 21 degrees, which is low over the roofs, for high."""
    d = float(degrees)
    where = "low in the sky" if d < 30 else "halfway up the sky" if d < 60 else "nearly overhead"
    return f"{where} at its highest ({degrees}°)"


def _stations_she_has_recorded() -> set:
    try:
        from utils.radio import log as radio_log
        return {str(e.get("station")).upper() for e in radio_log.entries() if e.get("station")}
    except Exception as _lost:
        swallowed(_lost)
        return set()


def ahead(now: Optional[float] = None) -> list:
    """[(key, line)] for what is coming up, soonest first."""
    now = time.time() if now is None else now
    out = []                                     # (when, key, line)
    fetch = _cache()
    iss = (fetch.read_cache(AHEAD_CACHE) or {}).get("iss")
    if isinstance(iss, dict) and now < float(iss.get("rise", 0)) < now + 24 * 3600:
        # By the hour: each new fix of the orbit moves the rise by a second or two, and
        # the pass after it is an hour and a half away.
        out.append((iss["rise"], f"iss:{round(iss['rise'] / 3600)}",
                    f"the ISS passes over {_at(iss['rise'], now)}, {_how_high(iss['max_alt'])}, "
                    f"for about {iss['minutes']} minutes"))
    try:
        today = datetime.fromtimestamp(now, timezone.utc)
        for name, (m, d), _window, zhr in _showers():
            peaks = [today.replace(year=today.year + k, month=m, day=d, hour=0, minute=0, second=0,
                                   microsecond=0) for k in (-1, 0, 1)]
            peak = min(peaks, key=lambda p: abs((p - today).total_seconds()))
            days = (peak.date() - today.date()).days
            if 0 <= days <= 3:
                when = "tonight" if days == 0 else ("tomorrow night" if days == 1 else f"in {days} nights")
                out.append((peak.timestamp(), f"shower:{name}:{peak:%Y}",
                            f"the {name} peak {when}, up to about {zhr} meteors an hour under a dark sky"))
    except Exception as e:
        log_debug(f"[surroundings] showers skipped: {e}")
    followed = _stations_she_has_recorded()
    if followed:
        try:
            from utils.radio import priyom
            schedule = priyom.upcoming(fetch.read_cache(priyom.CACHE), hours=STATION_HOURS,
                                       now=datetime.fromtimestamp(now, timezone.utc))
            seen = set()
            for t in schedule:
                if t.station.upper() in followed and t.station not in seen and t.start.timestamp() > now:
                    seen.add(t.station)
                    on = f" on {t.khz:g} kHz" if t.khz else ""
                    out.append((t.start.timestamp(), f"station:{t.station}:{int(t.start.timestamp())}",
                                f"{t.station} is due on the air{on} {_at(t.start.timestamp(), now)}"))
        except Exception as e:
            log_debug(f"[surroundings] stations skipped: {e}")
    out.sort(key=lambda o: o[0])
    return [(key, line) for _, key, line in out]
