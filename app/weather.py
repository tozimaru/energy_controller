"""
Real Weather Data — Open-Meteo API integration.

Open-Meteo provides free weather forecasts and historical data.
No API key required. Used in 'real' system mode.

Also includes helper to map real weather to our internal format.
"""
import json
import urllib.request
import urllib.error
from datetime import datetime, timedelta
from typing import Dict, List, Optional
from app.config import config


OPEN_METEO_FORECAST = "https://api.open-meteo.com/v1/forecast"
OPEN_METEO_SOLAR = "https://api.open-meteo.com/v1/forecast"  # Same API, solar params


def fetch_weather_forecast(days: int = 3) -> Optional[Dict]:
    """
    Fetch weather forecast from Open-Meteo.

    Returns hourly data including solar radiation, temperature,
    cloud cover, and wind — everything needed for PV forecasting.
    """
    params = {
        "latitude": config.solar.latitude,
        "longitude": config.solar.longitude,
        "hourly": ",".join([
            "temperature_2m",
            "relative_humidity_2m",
            "cloud_cover",
            "cloud_cover_low",
            "cloud_cover_mid",
            "cloud_cover_high",
            "wind_speed_10m",
            "shortwave_radiation",          # GHI
            "direct_normal_irradiance",     # DNI
            "diffuse_radiation",            # DHI
            "precipitation_probability",
        ]),
        "forecast_days": days,
        "timezone": "auto",
    }

    url = OPEN_METEO_FORECAST + "?" + "&".join(f"{k}={v}" for k, v in params.items())

    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            data = json.loads(resp.read().decode())
        return _parse_forecast(data)
    except (urllib.error.URLError, json.JSONDecodeError, KeyError) as e:
        print(f"[weather] Forecast fetch failed: {e}")
        return None


def fetch_historical_weather(date: datetime) -> Optional[Dict]:
    """Fetch actual weather for a past date (for backtesting)."""
    date_str = date.strftime("%Y-%m-%d")
    params = {
        "latitude": config.solar.latitude,
        "longitude": config.solar.longitude,
        "hourly": "temperature_2m,cloud_cover,shortwave_radiation,direct_normal_irradiance,diffuse_radiation,wind_speed_10m",
        "start_date": date_str,
        "end_date": date_str,
        "timezone": "auto",
    }
    url = "https://archive-api.open-meteo.com/v1/archive?" + "&".join(f"{k}={v}" for k, v in params.items())

    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            data = json.loads(resp.read().decode())
        return _parse_forecast(data)
    except Exception as e:
        print(f"[weather] Historical fetch failed: {e}")
        return None


def _parse_forecast(raw: Dict) -> Dict:
    """Convert Open-Meteo response into our internal format."""
    hourly = raw.get("hourly", {})
    times = hourly.get("time", [])

    hours = []
    for i, t in enumerate(times):
        hours.append({
            "timestamp": t,
            "temperature_c": hourly.get("temperature_2m", [None])[i],
            "humidity_pct": hourly.get("relative_humidity_2m", [None])[i],
            "cloud_cover_pct": hourly.get("cloud_cover", [None])[i],
            "cloud_cover_low_pct": hourly.get("cloud_cover_low", [None])[i],
            "cloud_cover_mid_pct": hourly.get("cloud_cover_mid", [None])[i],
            "cloud_cover_high_pct": hourly.get("cloud_cover_high", [None])[i],
            "wind_speed_m_s": hourly.get("wind_speed_10m", [None])[i],
            "ghi_w_m2": hourly.get("shortwave_radiation", [None])[i],
            "dni_w_m2": hourly.get("direct_normal_irradiance", [None])[i],
            "dhi_w_m2": hourly.get("diffuse_radiation", [None])[i],
            "precipitation_prob_pct": hourly.get("precipitation_probability", [None])[i],
        })

    # Derive a daily summary
    daily_summaries = _summarize_by_day(hours)

    return {
        "source": "open-meteo",
        "location": {"lat": config.solar.latitude, "lon": config.solar.longitude},
        "timezone": raw.get("timezone", "UTC"),
        "hourly": hours,
        "daily": daily_summaries,
    }


def _summarize_by_day(hours: List[Dict]) -> List[Dict]:
    """Group hourly data into daily summaries with weather classification."""
    days = {}
    for h in hours:
        day = h["timestamp"][:10]
        if day not in days:
            days[day] = []
        days[day].append(h)

    summaries = []
    for day, day_hours in days.items():
        # Only use daylight hours (6am–8pm) for solar stats
        daylight = [h for h in day_hours
                    if h["timestamp"][11:13].isdigit() and 6 <= int(h["timestamp"][11:13]) <= 19]

        if not daylight:
            daylight = day_hours  # Fallback

        avg_cloud = _safe_avg([h["cloud_cover_pct"] for h in daylight])
        max_ghi = max((h["ghi_w_m2"] or 0) for h in daylight)
        total_ghi = sum((h["ghi_w_m2"] or 0) for h in daylight)  # W/m² summed hourly ≈ Wh/m²
        avg_temp = _safe_avg([h["temperature_c"] for h in day_hours])
        max_rain = max((h["precipitation_prob_pct"] or 0) for h in day_hours)

        # Classify weather
        weather_type = _classify_weather(avg_cloud, max_ghi, max_rain)

        summaries.append({
            "date": day,
            "weather_type": weather_type,
            "avg_cloud_cover_pct": round(avg_cloud, 1) if avg_cloud else None,
            "max_ghi_w_m2": round(max_ghi, 1),
            "total_solar_wh_m2": round(total_ghi, 0),
            "avg_temperature_c": round(avg_temp, 1) if avg_temp else None,
            "max_rain_probability_pct": round(max_rain, 0),
        })

    return summaries


def _classify_weather(avg_cloud: Optional[float], max_ghi: float,
                       max_rain: float) -> str:
    """Map real weather data to our scenario archetypes."""
    if avg_cloud is None:
        return "partly_cloudy"
    if max_rain > 50:
        return "stormy"
    if avg_cloud < 15:
        return "clear"
    if avg_cloud < 30:
        return "mostly_clear"
    if avg_cloud < 55:
        return "partly_cloudy"
    if avg_cloud < 80:
        return "mostly_cloudy"
    return "overcast"


def weather_to_solar_profile(weather_hours: List[Dict]) -> List[Dict]:
    """
    Convert real weather hourly data into 15-min solar generation profile.
    Interpolates hourly → 15-min and applies PV model.
    """
    profile = []
    for h in weather_hours:
        ghi = h.get("ghi_w_m2") or 0
        temp = h.get("temperature_c") or 25

        if ghi > 0:
            dc = config.solar.capacity_kwp * (ghi / 1000)
            cell_temp = temp + 0.03 * ghi
            dc *= max(0.7, 1 + config.solar.temp_coefficient_pct_per_c / 100 * (cell_temp - 25))
            dc *= (1 - config.solar.system_loss_pct / 100)
            ac = min(dc * config.solar.inverter_efficiency, config.solar.inverter_capacity_kw)
        else:
            ac = 0

        # Expand each hour into four 15-min intervals (with slight variation)
        for q in range(4):
            ts_str = h["timestamp"]
            try:
                base = datetime.fromisoformat(ts_str)
            except ValueError:
                base = datetime.strptime(ts_str, "%Y-%m-%dT%H:%M")
            ts = base + timedelta(minutes=q * 15)

            profile.append({
                "timestamp": ts.isoformat(),
                "power_kw": round(ac, 2),
                "ghi_w_m2": round(ghi, 1),
                "cloud_cover_pct": h.get("cloud_cover_pct", 0),
                "ambient_temp_c": round(temp, 1),
            })

    return profile


def _safe_avg(values):
    valid = [v for v in values if v is not None]
    return sum(valid) / len(valid) if valid else None
