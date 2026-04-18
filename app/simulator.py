"""Simulation Engine — Generates realistic synthetic data."""
import math, random
from datetime import datetime, timedelta
from typing import List, Dict, Tuple
from dataclasses import dataclass
from app.config import config

@dataclass
class WeatherScenario:
    name: str; cloud_cover_base: float; cloud_variability: float
    temperature_peak_c: float; humidity_pct: float; wind_speed_m_s: float
    aerosol_od: float; rain_probability: float

WEATHER_ARCHETYPES = {
    "clear":         WeatherScenario("Цэлмэг",           0.05,0.05,38,30,3.0,0.15,0.0),
    "mostly_clear":  WeatherScenario("Ихэвчлэн цэлмэг",  0.15,0.10,36,40,4.0,0.20,0.0),
    "partly_cloudy": WeatherScenario("Хагас үүлэрхэг",   0.40,0.25,34,50,5.0,0.25,0.05),
    "mostly_cloudy": WeatherScenario("Ихэвчлэн үүлэрхэг",0.70,0.20,30,65,6.0,0.30,0.15),
    "overcast":      WeatherScenario("Бүрхэг",           0.90,0.10,28,75,7.0,0.35,0.30),
    "hazy":          WeatherScenario("Будантай",          0.20,0.10,37,55,2.0,0.65,0.0),
    "stormy":        WeatherScenario("Шуурганатай",       0.85,0.30,26,85,12.0,0.40,0.70),
    "dust_event":    WeatherScenario("Тоосон шуурга",     0.30,0.15,40,20,8.0,1.20,0.0),
}

WEATHER_TRANSITIONS = {
    "clear":{"clear":.4,"mostly_clear":.35,"partly_cloudy":.15,"hazy":.10},
    "mostly_clear":{"clear":.25,"mostly_clear":.30,"partly_cloudy":.25,"hazy":.10,"mostly_cloudy":.10},
    "partly_cloudy":{"mostly_clear":.20,"partly_cloudy":.30,"mostly_cloudy":.30,"overcast":.10,"stormy":.10},
    "mostly_cloudy":{"partly_cloudy":.20,"mostly_cloudy":.30,"overcast":.30,"stormy":.15,"clear":.05},
    "overcast":{"mostly_cloudy":.30,"overcast":.30,"stormy":.20,"partly_cloudy":.15,"clear":.05},
    "hazy":{"hazy":.30,"clear":.20,"mostly_clear":.20,"dust_event":.15,"partly_cloudy":.15},
    "stormy":{"overcast":.30,"mostly_cloudy":.30,"stormy":.15,"partly_cloudy":.20,"clear":.05},
    "dust_event":{"hazy":.40,"dust_event":.20,"mostly_clear":.20,"partly_cloudy":.20},
}

class SimulationEngine:
    def __init__(self, seed=42):
        self.rng = random.Random(seed)

    def _noise(self, n, rho=0.85):
        out = [self.rng.gauss(0,1)]
        for _ in range(n-1): out.append(rho*out[-1]+math.sqrt(1-rho**2)*self.rng.gauss(0,1))
        return out

    def _pick_next(self, cur):
        trans = WEATHER_TRANSITIONS.get(cur, WEATHER_TRANSITIONS["partly_cloudy"])
        r, cum = self.rng.random(), 0
        for st, p in trans.items():
            cum += p
            if r <= cum: return st
        return list(trans.keys())[-1]

    def generate_weather_sequence(self, start, days, initial="mostly_clear"):
        seq, cur = [], initial
        for d in range(days):
            seq.append((start+timedelta(days=d), cur)); cur = self._pick_next(cur)
        return seq

    def _solar_elev(self, hour, doy):
        lat = math.radians(config.solar.latitude)
        decl = math.radians(23.45*math.sin(math.radians(360/365*(doy-81))))
        ha = math.radians(15*(hour-12))
        sin_e = math.sin(lat)*math.sin(decl)+math.cos(lat)*math.cos(decl)*math.cos(ha)
        return math.degrees(math.asin(max(-1,min(1,sin_e))))

    def _clear_ghi(self, hour, doy):
        elev = self._solar_elev(hour, doy)
        if elev <= 0: return 0
        zen = 90-elev
        am = 1/(math.cos(math.radians(zen))+0.50572*(96.07995-zen)**-1.6364)
        am = min(am, 40)
        return max(0, 1366*math.sin(math.radians(elev))*math.exp(-0.21*am*math.exp(-config.solar.altitude_m/8500)))

    def generate_solar_profile(self, date, weather_type):
        scn = WEATHER_ARCHETYPES[weather_type]; doy = date.timetuple().tm_yday
        cn = self._noise(96, 0.85); profile = []
        for i in range(96):
            hour = i*0.25
            ts = date.replace(hour=0,minute=0,second=0,microsecond=0)+timedelta(minutes=i*15)
            ghi_c = self._clear_ghi(hour, doy)
            cloud = max(0,min(1, scn.cloud_cover_base+scn.cloud_variability*cn[i]))
            ghi = ghi_c*(1-0.75*cloud**1.3)*math.exp(-0.1*scn.aerosol_od)
            temp = scn.temperature_peak_c-6+6*math.sin(2*math.pi*(hour-5)/24)+self.rng.gauss(0,0.5)
            if ghi > 0:
                dc = config.solar.capacity_kwp*(ghi/1000)
                dc *= max(0.7, 1+config.solar.temp_coefficient_pct_per_c/100*(temp+0.03*ghi-25))
                dc *= (1-config.solar.system_loss_pct/100)
                ac = min(dc*config.solar.inverter_efficiency, config.solar.inverter_capacity_kw)
            else: ac, ghi = 0, 0
            profile.append({"timestamp":ts.isoformat(),"power_kw":round(ac,2),"ghi_w_m2":round(ghi,1),
                "cloud_cover_pct":round(cloud*100,1),"ambient_temp_c":round(temp,1)})
        return profile

    def generate_load_profile(self, date, production_factor=1.0, force_weekday=False):
        """Generate factory load. force_weekday=True ignores actual day-of-week."""
        cfg = config.factory
        is_weekend = False if force_weekday else date.weekday() >= 5
        noise = self._noise(96, 0.90); profile = []
        for i in range(96):
            hour = i*0.25
            ts = date.replace(hour=0,minute=0,second=0,microsecond=0)+timedelta(minutes=i*15)
            load = cfg.base_load_kw
            if is_weekend:
                load *= cfg.weekend_load_factor
            else:
                in1 = cfg.shift_1_start <= hour < cfg.shift_1_end
                in2 = cfg.shift_2_start <= hour < cfg.shift_2_end
                if in1 or in2:
                    shift_start = cfg.shift_1_start if in1 else cfg.shift_2_start
                    sl = (cfg.peak_load_kw-cfg.base_load_kw)*production_factor
                    if in2: sl *= 0.90
                    mins = (hour-shift_start)*60
                    if 0 <= mins < 30: sl *= 1+cfg.startup_surge_factor*0.3*(1-mins/30)
                    load += sl
            load *= 1+0.10*noise[i]
            if self.rng.random() < 0.02: load *= self.rng.uniform(1.1,1.4)
            pf = min(1.0, 0.85+0.10*(load/cfg.peak_load_kw))
            shift = "weekend" if is_weekend else ("shift_1" if cfg.shift_1_start<=hour<cfg.shift_1_end else
                ("shift_2" if cfg.shift_2_start<=hour<cfg.shift_2_end else "off_shift"))
            profile.append({"timestamp":ts.isoformat(),"power_kw":round(max(0,load),2),"power_factor":round(pf,3),"shift":shift})
        return profile

    def generate_satellite_data(self, date, weather_type):
        scn = WEATHER_ARCHETYPES[weather_type]
        cn = self._noise(96,.85); mu = self._noise(96,.95); mv = self._noise(96,.95)
        bu, bv = self.rng.uniform(-5,5), self.rng.uniform(-3,3); data = []
        for i in range(96):
            ts = date.replace(hour=0,minute=0,second=0,microsecond=0)+timedelta(minutes=i*15)
            cf = max(0,min(1, scn.cloud_cover_base+scn.cloud_variability*cn[i]))
            data.append({"timestamp":ts.isoformat(),"satellite_source":"Himawari-9" if config.solar.longitude>80 else "GOES-16",
                "cloud_fraction":round(cf,3),"cloud_motion_u":round(bu+2*mu[i],2),"cloud_motion_v":round(bv+2*mv[i],2),
                "cloud_optical_thickness":round(cf*self.rng.uniform(5,40),1) if cf>.1 else 0})
        return data
