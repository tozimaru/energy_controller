"""БЭХС Удирдлага — API Server"""
import json, random as stdlib_random
from datetime import datetime, timedelta
from typing import Optional
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel
from pathlib import Path
from app.config import config
from app.database import init_db, get_db, log_event
from app.battery import BatteryModel
from app.simulator import SimulationEngine, WEATHER_ARCHETYPES
from app.decision import DecisionEngine
from app.scenarios import SCENARIOS, list_scenarios, get_scenario, get_intraday_result
from app import weather as weather_api
from app import llm
from app.intraday import IntradayOptimizer

app = FastAPI(title="BESS Controller", version="0.2.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

battery = BatteryModel()
sim = SimulationEngine(seed=42)
engine = DecisionEngine()
intraday = IntradayOptimizer()
HISTORY = {}

@app.on_event("startup")
def startup():
    init_db(); _build_history()

def _build_history():
    """Generate 7 days of varied historical data — realistic weekday/weekend mix."""
    base = datetime.now().replace(hour=0,minute=0,second=0,microsecond=0) - timedelta(days=7)
    weather_seq = sim.generate_weather_sequence(base, 10, "mostly_clear")
    rng = stdlib_random.Random(123)
    soc = config.battery.initial_soc_pct

    for d in range(7):
        date = base + timedelta(days=d)
        key = date.strftime("%Y-%m-%d")
        wtype = weather_seq[d][1]
        scn = WEATHER_ARCHETYPES[wtype]
        is_weekend = date.weekday() >= 5

        solar = sim.generate_solar_profile(date, wtype)
        load = sim.generate_load_profile(date, production_factor=rng.uniform(0.8, 1.1))

        # Simulate day
        traj = [soc]; grid_imports = []
        for i, (s, l) in enumerate(zip(solar, load)):
            net = s["power_kw"] - l["power_kw"]
            h = datetime.fromisoformat(s["timestamp"]).hour
            if net >= 0:
                ch = min(net*0.25*config.battery.charge_efficiency,
                         config.battery.capacity_kwh*(config.battery.soc_max_pct-soc)/100)
                soc += ch/config.battery.capacity_kwh*100
            else:
                need = abs(net)*0.25/config.battery.discharge_efficiency
                avail = config.battery.capacity_kwh*(soc-config.battery.soc_min_pct)/100
                if need <= avail:
                    soc -= need/config.battery.capacity_kwh*100
                else:
                    gk = (need-avail)*config.battery.discharge_efficiency/0.25
                    grid_imports.append({"hour":h,"power_kw":round(gk,1)})
                    soc = config.battery.soc_min_pct
            soc = max(config.battery.soc_min_pct, min(config.battery.soc_max_pct, soc))
            traj.append(round(soc,1))

        solar_kwh = sum(s["power_kw"] for s in solar)*0.25
        load_kwh = sum(l["power_kw"] for l in load)*0.25

        # Varied nightly charge — depends on end-of-day SoC and next day weather
        nxt = weather_seq[d+1][1] if d+1 < len(weather_seq) else "partly_cloudy"
        nxt_cloud = WEATHER_ARCHETYPES[nxt].cloud_cover_base
        # Determine charge target based on conditions
        if soc > 70 and nxt_cloud < 0.3:
            charge = 0  # Battery full enough, tomorrow is clear
        elif soc > 50 and nxt_cloud < 0.5:
            charge = rng.uniform(20, 60)  # Moderate top-up
        elif soc < 30:
            charge = config.battery.capacity_kwh * rng.uniform(0.3, 0.5)  # Aggressive charge
        else:
            charge = config.battery.capacity_kwh * (rng.uniform(60, 85) - soc) / 100  # Fill to 60-85%
        charge = max(0, min(charge, config.battery.capacity_kwh*(config.battery.soc_max_pct-soc)/100))

        if charge > 0:
            soc = min(config.battery.soc_max_pct,
                      soc + charge*config.battery.charge_efficiency/config.battery.capacity_kwh*100)

        HISTORY[key] = {
            "date":key, "weather_type":wtype, "weather_label":scn.name,
            "solar_profile":solar, "load_profile":load,
            "satellite_data": sim.generate_satellite_data(date, wtype),
            "soc_trajectory":traj,
            "solar_total_kwh":round(solar_kwh,1), "load_total_kwh":round(load_kwh,1),
            "grid_imports":grid_imports, "night_charge_kwh":round(charge,1),
            "end_soc":round(soc,1), "is_weekend": is_weekend,
        }

class ModeRequest(BaseModel):
    mode: str
class ManualChargeRequest(BaseModel):
    target_soc_pct: float; reason: Optional[str] = None
class AlertInput(BaseModel):
    event_type: str; severity: str = "warning"; message: str; source: str = "operator"

@app.get("/")
def root():
    return {"system":"BESS Controller","version":"0.2.0","system_mode":config.system_mode,
            "operating_mode":config.operating_mode,"battery_soc":round(battery.state.soc_pct,1),"llm_enabled":config.llm_enabled}

@app.get("/api/status")
def system_status():
    s = battery.state
    latest = HISTORY[max(HISTORY.keys())] if HISTORY else None
    hour_idx = min(datetime.now().hour*4, 95)
    solar_kw = latest["solar_profile"][hour_idx]["power_kw"] if latest else 0
    load_kw = latest["load_profile"][hour_idx]["power_kw"] if latest else config.factory.base_load_kw
    net = solar_kw - load_kw
    net_load = max(load_kw - solar_kw, 0)
    runtime_h = round(s.usable_energy_kwh / max(net_load, 1), 1) if net_load > 0 else 99.0
    return {
        "timestamp":datetime.now().isoformat(), "system_mode":config.system_mode, "operating_mode":config.operating_mode,
        "battery":{"soc_pct":round(s.soc_pct,1),"power_kw":round(s.power_kw,1),"temperature_c":round(s.temperature_c,1),
            "charge_state":s.charge_state,"health_pct":round(s.health_pct,1),"usable_energy_kwh":round(s.usable_energy_kwh,1),"is_critical":s.is_critical,
            "runtime_hours":runtime_h, "equiv_cycles_total":round(s.cumulative_cycles,1)},
        "solar":{"power_kw":round(solar_kw,1),"daily_total_kwh":latest["solar_total_kwh"] if latest else 0},
        "factory":{"power_kw":round(load_kw,1),"daily_total_kwh":latest["load_total_kwh"] if latest else 0},
        "grid":{"importing":net<0 and s.soc_pct<=config.battery.soc_min_pct+1,"tariff_period":_period_now(),"current_rate":_rate_now()},
        "energy_flow":{
            "solar_to_factory_kw":round(min(solar_kw,load_kw),1) if solar_kw>0 else 0,
            "solar_to_battery_kw":round(max(0,net),1) if net>0 and s.soc_pct<config.battery.soc_max_pct else 0,
            "battery_to_factory_kw":round(min(abs(net), s.usable_energy_kwh*4),1) if net<0 else 0,
        },
    }

@app.get("/api/decision/run")
def run_decision(scenario_id: Optional[str] = None):
    solar_derate = 1.0; events = []; tomorrow = datetime.now() + timedelta(days=1)
    if scenario_id:
        scn = get_scenario(scenario_id); battery.state.soc_pct = scn.initial_soc
        wtype = scn.weather_sequence[0]
        solar_forecast = sim.generate_solar_profile(tomorrow, wtype)
        load_forecast = sim.generate_load_profile(tomorrow, scn.production_factor, force_weekday=scn.force_weekday)
        satellite = sim.generate_satellite_data(tomorrow, wtype)
        weather = {"condition":wtype,"label":WEATHER_ARCHETYPES[wtype].name,"cloud_cover_pct":WEATHER_ARCHETYPES[wtype].cloud_cover_base*100}
        multi_day = [{"condition":w,"label":WEATHER_ARCHETYPES[w].name} for w in scn.weather_sequence]
        events = scn.injected_events
        for e in events:
            if "solar_derate" in e: solar_derate = e["solar_derate"]
    else:
        return _run_sim_decision(tomorrow)
    result = engine.run(battery.state.soc_pct, solar_forecast, load_forecast, weather, satellite, multi_day, events, solar_derate)
    briefing = llm.generate_briefing(result) if config.llm_enabled else None
    result["briefing"] = briefing or llm.generate_static_briefing(result)
    if scenario_id: result["scenario"] = {"id":scenario_id,"title":get_scenario(scenario_id).title}
    _save_decision(result); return result

def _run_sim_decision(tomorrow):
    ws = sim.generate_weather_sequence(tomorrow, 3); wt = ws[0][1]
    sol = sim.generate_solar_profile(tomorrow, wt)
    ld = sim.generate_load_profile(tomorrow, force_weekday=True)
    sat = sim.generate_satellite_data(tomorrow, wt)
    wx = {"condition":wt,"label":WEATHER_ARCHETYPES[wt].name,"cloud_cover_pct":WEATHER_ARCHETYPES[wt].cloud_cover_base*100}
    md = [{"condition":w,"label":WEATHER_ARCHETYPES[w].name} for _,w in ws]
    r = engine.run(battery.state.soc_pct, sol, ld, wx, sat, md)
    briefing = llm.generate_briefing(r) if config.llm_enabled else None
    r["briefing"] = briefing or llm.generate_static_briefing(r)
    _save_decision(r); return r

def _save_decision(r):
    with get_db() as conn:
        conn.execute("INSERT INTO charge_decisions (decision_time,operating_mode,decision,target_soc_pct,charge_energy_kwh,estimated_cost,risk_score,confidence,thinking_steps,inputs_snapshot,llm_briefing) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (r["decision_time"],r["operating_mode"],r["decision"],r["target_soc_pct"],r["charge_energy_kwh"],
             r["estimated_cost"],r["risk_score"],r["confidence"],json.dumps(r["thinking_steps"]),json.dumps(r["inputs_snapshot"]),r.get("briefing","")))

@app.get("/api/scenarios")
def get_scenarios():
    return list_scenarios()

@app.get("/api/intraday/evaluate")
def intraday_evaluate(scenario_id: Optional[str]=None, sim_hour: float=Query(default=11.0)):
    """Return pre-computed intraday evaluation + generated day profiles for the chart."""
    if not scenario_id:
        raise HTTPException(400, "scenario_id required")
    result = get_intraday_result(scenario_id)
    if not result:
        raise HTTPException(404, f"No intraday data for {scenario_id}")

    # Generate 24-hour profiles matching the scenario's weather/conditions.
    # This is pure math — fast, no external calls.
    scn = get_scenario(scenario_id)
    today = datetime.now()
    wtype = scn.weather_sequence[0]
    solar_derate = 1.0
    for e in scn.injected_events:
        if "solar_derate" in e: solar_derate = e["solar_derate"]

    solar_profile = sim.generate_solar_profile(today, wtype)
    load_profile = sim.generate_load_profile(today, scn.production_factor, force_weekday=scn.force_weekday)

    result["day_profile"] = {
        "solar": [round(s["power_kw"] * solar_derate, 1) for s in solar_profile],
        "load": [round(l["power_kw"], 1) for l in load_profile],
    }
    return result

@app.get("/api/llm/status")
def llm_status(): return llm.get_llm_status()

@app.post("/api/llm/triage")
def triage_event(alert: AlertInput):
    event = {"event_type":alert.event_type,"severity":alert.severity,"message":alert.message,"source":alert.source,"timestamp":datetime.now().isoformat()}
    recent = []
    with get_db() as conn:
        rows = conn.execute("SELECT * FROM system_events ORDER BY timestamp DESC LIMIT 5").fetchall()
        recent = [dict(r) for r in rows]
    result = llm.triage_alert(event, recent)
    log_event(alert.event_type, result.get("severity_assessment",alert.severity), alert.message, alert.source,
              json.dumps(result), result.get("escalate",False), result.get("escalation_target"))
    return {"event":event,"triage":result}

@app.get("/api/llm/history")
def llm_history(limit:int=Query(default=20,le=100)):
    with get_db() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM llm_interactions ORDER BY timestamp DESC LIMIT ?", (limit,)).fetchall()]

@app.get("/api/weather/live")
def live_weather():
    data = weather_api.fetch_weather_forecast(days=3)
    if not data: raise HTTPException(502, "Weather API unavailable")
    return data

@app.get("/api/history")
def list_history():
    return sorted([{"date":d["date"],"weather":d["weather_label"],"weather_type":d["weather_type"],
        "solar_kwh":d["solar_total_kwh"],"load_kwh":d["load_total_kwh"],
        "grid_imports":len(d["grid_imports"]),"night_charge_kwh":d["night_charge_kwh"],
        "end_soc_pct":d["end_soc"],"is_weekend":d.get("is_weekend",False)}
        for d in HISTORY.values()], key=lambda x:x["date"])

@app.get("/api/today/profile")
def today_profile():
    """Return latest day's solar and load profiles for the 24-hour chart."""
    if not HISTORY: return {"solar": [], "load": [], "soc": []}
    latest = HISTORY[max(HISTORY.keys())]
    return {
        "date": latest["date"],
        "weather": latest["weather_label"],
        "solar": [round(s["power_kw"], 1) for s in latest["solar_profile"]],
        "load": [round(l["power_kw"], 1) for l in latest["load_profile"]],
        "soc": latest.get("soc_trajectory", []),
        "solar_total_kwh": latest["solar_total_kwh"],
        "load_total_kwh": latest["load_total_kwh"],
    }

@app.get("/api/history/{date}")
def get_day(date:str):
    if date not in HISTORY: raise HTTPException(404, f"No data for {date}")
    return HISTORY[date]

@app.get("/api/decision/history")
def decision_history(limit:int=Query(default=10,le=50)):
    with get_db() as conn:
        rows = conn.execute("SELECT * FROM charge_decisions ORDER BY decision_time DESC LIMIT ?", (limit,)).fetchall()
    return [{"id":r["id"],"decision_time":r["decision_time"],"decision":r["decision"],
        "target_soc_pct":r["target_soc_pct"],"charge_energy_kwh":r["charge_energy_kwh"],
        "estimated_cost":r["estimated_cost"],"risk_score":r["risk_score"],"confidence":r["confidence"],
        "llm_briefing":r["llm_briefing"],
        "thinking_steps":json.loads(r["thinking_steps"]) if r["thinking_steps"] else []} for r in rows]

@app.get("/api/events")
def system_events(limit:int=Query(default=20,le=100)):
    with get_db() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM system_events ORDER BY timestamp DESC LIMIT ?", (limit,)).fetchall()]

@app.get("/api/kpis")
def kpis():
    if not HISTORY: return {}
    ts = sum(d["solar_total_kwh"] for d in HISTORY.values())
    tl = sum(d["load_total_kwh"] for d in HISTORY.values())
    tg = sum(len(d["grid_imports"]) for d in HISTORY.values())
    tc = sum(d["night_charge_kwh"] for d in HISTORY.values())
    n = len(HISTORY)
    gc = tc*config.tariff.off_peak_rate + tg*50*config.tariff.peak_rate
    go = tl*config.tariff.peak_rate
    return {"days_analyzed":n,"solar_self_consumption_pct":round(min(ts/max(tl,1),1)*100,1),
        "grid_independence_pct":round((1-tg*50/max(tl,1))*100,1),
        "avg_solar_kwh":round(ts/n,1),"avg_load_kwh":round(tl/n,1),
        "grid_import_events":tg,"cost_savings_pct":round((1-gc/max(go,1))*100,1),
        "battery_health_pct":round(battery.state.health_pct,1)}

@app.post("/api/mode/system")
def set_sys_mode(req:ModeRequest):
    if req.mode not in ("simulated","real"): raise HTTPException(400)
    config.system_mode=req.mode; return {"system_mode":req.mode}

@app.post("/api/mode/operating")
def set_op_mode(req:ModeRequest):
    if req.mode not in ("autonomous","assisted","manual"): raise HTTPException(400)
    config.operating_mode=req.mode; return {"operating_mode":req.mode}

@app.post("/api/battery/charge")
def manual_charge(req:ManualChargeRequest):
    charge = config.battery.capacity_kwh*max(0,req.target_soc_pct-battery.state.soc_pct)/100
    if charge <= 0: return {"message":"Already at target","soc_pct":battery.state.soc_pct}
    battery.step(config.battery.max_charge_rate_kw, charge/config.battery.max_charge_rate_kw)
    return {"new_soc_pct":round(battery.state.soc_pct,1),"charged_kwh":round(charge,1)}

@app.get("/api/battery")
def battery_state():
    s = battery.state
    return {"soc_pct":round(s.soc_pct,1),"voltage":round(s.voltage,1),"temperature_c":round(s.temperature_c,1),
        "charge_state":s.charge_state,"health_pct":round(s.health_pct,1),"cumulative_cycles":round(s.cumulative_cycles,2),
        "usable_energy_kwh":round(s.usable_energy_kwh,1)}

@app.get("/api/tariff")
def tariff():
    t = config.tariff
    return {"periods":[{"name":"Хямдралтай","rate":t.off_peak_rate},{"name":"Шилжилтийн","rate":t.shoulder_rate},
        {"name":"Оргил","rate":t.peak_rate}],"current":{"period":_period_now(),"rate":_rate_now()}}

@app.get("/api/config")
def get_config():
    return {
        "battery": {
            "capacity_kwh": config.battery.capacity_kwh,
            "soc_range": f"{config.battery.soc_min_pct}–{config.battery.soc_max_pct}%",
            "usable_kwh": round(config.battery.capacity_kwh * (config.battery.soc_max_pct - config.battery.soc_min_pct) / 100),
            "max_charge_kw": config.battery.max_charge_rate_kw,
            "max_discharge_kw": config.battery.max_discharge_rate_kw,
            "efficiency": f"{config.battery.charge_efficiency*100:.0f}%",
            "cycle_cost_per_kwh": config.battery_cycle_cost_per_kwh,
        },
        "solar": {
            "capacity_kwp": config.solar.capacity_kwp,
            "inverter_kw": config.solar.inverter_capacity_kw,
            "latitude": config.solar.latitude,
            "estimated_daily_kwh": round(config.solar.capacity_kwp * 5.5),
        },
        "factory": {
            "peak_load_kw": config.factory.peak_load_kw,
            "base_load_kw": config.factory.base_load_kw,
            "shift_1": f"{config.factory.shift_1_start}:00–{config.factory.shift_1_end}:00",
            "shift_2": f"{config.factory.shift_2_start}:00–{config.factory.shift_2_end}:00",
            "estimated_daily_kwh": round(config.factory.peak_load_kw * 16 + config.factory.base_load_kw * 8),
        },
        "tariff": {
            "off_peak": {"rate": config.tariff.off_peak_rate, "hours": f"{config.tariff.off_peak_start}:00–{config.tariff.off_peak_end}:00"},
            "shoulder": {"rate": config.tariff.shoulder_rate},
            "peak": {"rate": config.tariff.peak_rate, "hours": f"{config.tariff.peak_start}:00–{config.tariff.peak_end}:00"},
        },
        "modes": {"system": config.system_mode, "operating": config.operating_mode},
    }

@app.get("/api/data-sources")
def data_sources():
    with get_db() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM data_sources ORDER BY source_type, source_name").fetchall()]

FRONTEND_DIR = Path(__file__).parent.parent / "frontend"
@app.get("/ui")
@app.get("/ui/{path:path}")
def serve_frontend(path:str=""):
    index = FRONTEND_DIR / "index.html"
    if index.exists(): return FileResponse(index)
    raise HTTPException(404, "Frontend not found")

@app.get("/api/operational")
def operational_metrics():
    """Engineering-grade operational metrics — what a plant engineer watches."""
    if not HISTORY: return {}
    days = sorted(HISTORY.values(), key=lambda d: d["date"])

    # Peak grid demand this period (max single grid import event)
    all_grid = []
    for d in days:
        for gi in d.get("grid_imports", []):
            all_grid.append(gi["power_kw"])
    peak_demand_kw = max(all_grid) if all_grid else 0

    # Solar performance ratio: actual vs theoretical potential
    # (approximation: ratio of actual generation to capacity * ~5.5 peak sun hours)
    theoretical_daily = config.solar.capacity_kwp * 5.5  # kWh at ideal conditions
    weekday_days = [d for d in days if not d.get("is_weekend", False)]
    if weekday_days:
        avg_solar = sum(d["solar_total_kwh"] for d in weekday_days) / len(weekday_days)
        perf_ratio = round(avg_solar / theoretical_daily * 100, 1)
    else:
        perf_ratio = 0

    # Forecast accuracy (simulated: compare solar generation variance day-to-day)
    solar_vals = [d["solar_total_kwh"] for d in days]
    if len(solar_vals) > 1:
        avg_s = sum(solar_vals) / len(solar_vals)
        mape = sum(abs(v - avg_s) / max(avg_s, 1) for v in solar_vals) / len(solar_vals) * 100
        forecast_accuracy = round(100 - mape, 1)
    else:
        forecast_accuracy = 0

    # Decision quality: nights where charge was proportional to next-day shortfall
    correct_decisions = 0
    total_decisions = 0
    for i in range(len(days) - 1):
        d = days[i]
        nxt = days[i + 1]
        charged = d["night_charge_kwh"]
        shortfall = max(0, nxt["load_total_kwh"] - nxt["solar_total_kwh"])
        # "Correct" if: charged when needed (shortfall > 100 and charged > 50)
        # or didn't charge when not needed (shortfall < 100 and charged < 50)
        if (shortfall > 100 and charged > 50) or (shortfall < 100 and charged < 50):
            correct_decisions += 1
        total_decisions += 1
    decision_quality = round(correct_decisions / max(total_decisions, 1) * 100, 0)

    # Equivalent full cycles this month
    equiv_cycles = round(battery.state.cumulative_cycles, 2)

    # Average power factor from load profiles (last weekday)
    last_weekday = [d for d in days if not d.get("is_weekend")]
    if last_weekday:
        pfs = [l["power_factor"] for l in last_weekday[-1]["load_profile"] if l.get("power_factor")]
        avg_pf = round(sum(pfs) / len(pfs), 3) if pfs else 0.90
    else:
        avg_pf = 0.90

    return {
        "runtime_hours": round(battery.state.usable_energy_kwh / max(config.factory.peak_load_kw, 1), 1),
        "peak_demand_kw": round(peak_demand_kw, 1),
        "demand_charge_risk": peak_demand_kw > config.factory.peak_load_kw * 0.8,
        "solar_performance_ratio_pct": perf_ratio,
        "forecast_accuracy_pct": forecast_accuracy,
        "decision_quality_pct": decision_quality,
        "equiv_cycles_total": equiv_cycles,
        "avg_power_factor": avg_pf,
        "pf_penalty_risk": avg_pf < 0.90,
        "battery_capacity_kwh": config.battery.capacity_kwh,
        "contracted_peak_kw": config.factory.peak_load_kw,
    }

def _period_now(): return _period_at(datetime.now().hour)
def _rate_now(): return _rate_at(datetime.now().hour)
def _period_at(h):
    t=config.tariff
    if h>=t.off_peak_start or h<t.off_peak_end: return "off_peak"
    if t.peak_start<=h<t.peak_end: return "peak"
    return "shoulder"
def _rate_at(h):
    return {"off_peak":config.tariff.off_peak_rate,"peak":config.tariff.peak_rate,"shoulder":config.tariff.shoulder_rate}[_period_at(h)]
