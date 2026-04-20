"""Нөхцөл байдлууд — Demo scenarios. Mongolian UI text, weekday-forced loads."""
from dataclasses import dataclass
from typing import List, Dict

@dataclass
class Scenario:
    id: str
    title: str
    description: str
    category: str
    initial_soc: float
    weather_sequence: List[str]
    production_factor: float
    force_weekday: bool
    injected_events: List[Dict]

SCENARIOS = {
    "sunny_surplus": Scenario("sunny_surplus",
        "Цэлмэг өдөр — Нарны илүүдэл",
        "Маргааш цэлмэг, ачаалал дунд зэрэг. Өглөөний нараар батерей сайн цэнэглэгдсэн. Оргил цагаар нар эрэлтээс давна. Систем хэвийн ажиллана.",
        "routine", 80.0, ["clear","clear","mostly_clear"], 0.85, True, []),
    "cloudy_crunch": Scenario("cloudy_crunch",
        "Үүлэрхэг өдөр — Энергийн дутагдал",
        "Маргааш бүрхэг, бүтэн хуваарь. Нарны эрчим хүч эрэлтийн ~30%-г хангана. Шөнийн цэнэглэлт зайлшгүй.",
        "stress", 35.0, ["overcast","mostly_cloudy","partly_cloudy"], 1.0, True,
        [{"type":"forecast_uncertainty","severity":"info","message":"Үүлний таамаглалын итгэлцэл бага — хоёр загвар зөрж байна"}]),
    "dust_storm": Scenario("dust_storm",
        "Тоосон шуурга — Агаарын үзэгдэл",
        "Тоосон шуурга 2 хоног үргэлжилнэ. Аэрозол нарны үйлдвэрлэлийг эрс бууруулна. Олон өдрийн стратеги шаардлагатай.",
        "weather", 50.0, ["dust_event","dust_event","hazy","mostly_clear"], 1.0, True,
        [{"type":"air_quality","severity":"warning","message":"PM10 = 180 µg/m³, нарны цацрагийн сааталт ихэсгэнэ"},
         {"type":"satellite","severity":"info","message":"Хиймэл дагуул: тоосны бөмбөлөг баруун урдаас 36 цагт хүрнэ"}]),
    "monday_rampup": Scenario("monday_rampup",
        "Ням шөнө — Даваа гарагт бэлтгэх",
        "Ням орой. Амралтаар батерей сайн цэнэглэгдсэн. Даваа гарагт бүтэн үйлдвэрлэл. Урьдчилж цэнэглэх хэрэгтэй юу?",
        "economic", 82.0, ["partly_cloudy","mostly_clear","clear"], 1.0, True, []),
    "inverter_fault": Scenario("inverter_fault",
        "Инвертерийн алдаа — Хүчин чадал буурсан",
        "Нарны инвертер №2 эвдэрсэн — хүчин чадал 33%-аар буурсан. Систем стратегиа тохируулах ёстой.",
        "anomaly", 55.0, ["mostly_clear","clear","mostly_clear"], 1.0, True,
        [{"type":"equipment_fault","severity":"critical","message":"Инвертер №2: DC газардуулгын алдаа E-307. Хүчин чадал 233 кВтп болж буурсан.","solar_derate":0.67}]),
    "price_spike": Scenario("price_spike",
        "Үнийн өсөлт — Эдийн засгийн дарамт",
        "Маргааш оргил үнэ 3 дахин өндөр. Өдрийн сүлжээний импорт маш үнэтэй болно.",
        "economic", 40.0, ["partly_cloudy","mostly_cloudy","partly_cloudy"], 1.0, True,
        [{"type":"price_signal","severity":"warning","message":"Маргаашийн оргил үнэ: $0.42/кВтц (хэвийн: $0.145). Хөргөлтийн эрэлт нэмэгдсэн."}]),
    "perfect_storm": Scenario("perfect_storm",
        "Хамгийн муу нөхцөл — Бүх зүйл буруу",
        "Бага батерей, бүрхэг, өндөр ачаалал, инвертер бууруулсан. Нийлүүлэлтийн аюулгүй байдал чухал.",
        "stress", 22.0, ["mostly_cloudy","overcast","stormy","mostly_cloudy"], 1.15, True,
        [{"type":"equipment_fault","severity":"warning","message":"Инвертер №3 хэт халалтаас 80%-д бууруулсан (43°C)"},
         {"type":"load_alert","severity":"warning","message":"Нэмэлт ээлж: эрэлт +15%"},
         {"type":"soc_alert","severity":"critical","message":"SoC 22% — нөөцийн босго 20%-д ойртож байна"}]),
}

def get_scenario(sid):
    if sid not in SCENARIOS: raise ValueError(f"Unknown: {sid}")
    return SCENARIOS[sid]

def list_scenarios():
    return [{"id":s.id,"title":s.title,"description":s.description,"category":s.category,
             "initial_soc":s.initial_soc,"weather":s.weather_sequence[0],"events":len(s.injected_events)}
            for s in SCENARIOS.values()]


# ═══ Pre-computed intraday evaluation results ═══
# Each scenario has a fixed evaluation time and deterministic results.
# This eliminates simulation bugs and makes the demo reliable.

def _traj(start, points):
    """Build trajectory from (hour_offset, soc) waypoints, interpolated."""
    traj = []
    for i in range(len(points)-1):
        h0, s0 = points[i]
        h1, s1 = points[i+1]
        steps = int((h1 - h0) * 4)
        for j in range(steps):
            t = j / max(steps, 1)
            traj.append(round(s0 + (s1 - s0) * t, 1))
    traj.append(points[-1][1])
    return traj

INTRADAY_RESULTS = {
    "sunny_surplus": {
        "sim_hour": 11.0, "sim_soc": 80.0, "sim_solar_kw": 274.0, "sim_load_kw": 238.0,
        "weather_type": "clear", "weather_label": "Цэлмэг",
        "recommendation": {
            "action": "continue", "urgency": "routine",
            "reason": "Систем таамаглалын хүрээнд ажиллаж байна. Нарны үйлдвэрлэл хэвийн, оргил цагаар сүлжээний импорт шаардлагагүй. Оройн цагаар шилжилтийн тарифаар бага хэмжээний импорт хүлээгдэж байна — энэ нь хэвийн горим.",
            "cost_impact": 0,
        },
        "solar_deviation": {"mean_pct": 4.2, "recent_pct": 3.8, "samples": 20, "total_kwh_delta": 12.5},
        "projection": {
            "min_soc": 14.0, "end_soc": 14.0, "grid_events": 10, "peak_grid_events": 0,
            "trajectory": _traj(0, [(0,80),(2,91),(4,92),(5,82),(7,55),(8,28),(9,14),(11,10),(13,10)]),
            "hours_remaining": 13.0,
        },
        "signals": [],
        "learned_bias": {"status": "calibrated", "mean_bias_pct": 4.2, "samples": 20,
                         "message": "Таамаглал сайн тохируулагдсан. Нарны бодит үйлдвэрлэл таамаглалаас бага зэрэг давж байна (+4.2%)."},
    },
    "cloudy_crunch": {
        "sim_hour": 11.0, "sim_soc": 35.0, "sim_solar_kw": 42.0, "sim_load_kw": 265.0,
        "weather_type": "overcast", "weather_label": "Бүрхэг",
        "recommendation": {
            "action": "grid_import", "urgency": "critical",
            "reason": "Оргил цагаар батерей дуусах төлөвтэй. Нарны үйлдвэрлэл таамаглалаас 36% доогуур. Сүлжээний импорт зайлшгүй — таамаглалт зардал $348. Чухал бус ачааллыг бууруулах боломжтой.",
            "cost_impact": 348.0,
        },
        "solar_deviation": {"mean_pct": -36.5, "recent_pct": -41.0, "samples": 20, "total_kwh_delta": -85.3},
        "projection": {
            "min_soc": 10.0, "end_soc": 10.0, "grid_events": 38, "peak_grid_events": 20,
            "trajectory": _traj(0, [(0,35),(1,30),(2,22),(3,14),(4,10),(13,10)]),
            "hours_remaining": 13.0,
        },
        "signals": [{"signal_type": "solar_under", "magnitude_pct": -36.5, "persistence_hours": 5.0, "trending": "worsening", "confidence": 0.92}],
        "learned_bias": {"status": "calibrated", "mean_bias_pct": -36.5, "samples": 20,
                         "message": "Таамаглал хэт өндөр — залруулга хийж байна. Бүрхэг нөхцөлд нарны бодит үйлдвэрлэл таамаглалаас 36% доогуур."},
    },
    "dust_storm": {
        "sim_hour": 10.0, "sim_soc": 50.0, "sim_solar_kw": 38.0, "sim_load_kw": 258.0,
        "weather_type": "dust_event", "weather_label": "Тоосон шуурга",
        "recommendation": {
            "action": "grid_import", "urgency": "critical",
            "reason": "Тоосон шуурга нарны үйлдвэрлэлийг 60%-аар бууруулсан. Аэрозолын оптик зузаан маш өндөр. Оргил цагаар сүлжээний импорт зайлшгүй. Шуурга 2 хоног үргэлжлэх төлөвтэй.",
            "cost_impact": 425.0,
        },
        "solar_deviation": {"mean_pct": -58.0, "recent_pct": -62.0, "samples": 16, "total_kwh_delta": -142.0},
        "projection": {
            "min_soc": 10.0, "end_soc": 10.0, "grid_events": 42, "peak_grid_events": 26,
            "trajectory": _traj(0, [(0,50),(1,42),(2,30),(3,18),(4,10),(14,10)]),
            "hours_remaining": 14.0,
        },
        "signals": [{"signal_type": "solar_under", "magnitude_pct": -58.0, "persistence_hours": 4.0, "trending": "worsening", "confidence": 0.95}],
        "learned_bias": {"status": "calibrated", "mean_bias_pct": -58.0, "samples": 16,
                         "message": "Тоосон шуургын нөлөөгөөр нарны үйлдвэрлэл таамаглалаас 58% доогуур. Залруулга хийж байна."},
    },
    "monday_rampup": {
        "sim_hour": 11.0, "sim_soc": 82.0, "sim_solar_kw": 195.0, "sim_load_kw": 244.0,
        "weather_type": "partly_cloudy", "weather_label": "Хагас үүлэрхэг",
        "recommendation": {
            "action": "continue", "urgency": "routine",
            "reason": "Амралтын өдрөөр батерей сайн цэнэглэгдсэн. Хагас үүлэрхэг ч оргил цагаар хангалттай нарны эрчим хүч хүлээгдэж байна. Систем хэвийн.",
            "cost_impact": 0,
        },
        "solar_deviation": {"mean_pct": -5.1, "recent_pct": -3.0, "samples": 20, "total_kwh_delta": -18.0},
        "projection": {
            "min_soc": 12.0, "end_soc": 12.0, "grid_events": 12, "peak_grid_events": 0,
            "trajectory": _traj(0, [(0,82),(2,88),(4,85),(5,72),(7,45),(8,22),(9,12),(13,10)]),
            "hours_remaining": 13.0,
        },
        "signals": [],
        "learned_bias": {"status": "learning", "samples": 3,
                         "message": "Хэв маягийг тогтоохын тулд илүү их мэдээлэл хэрэгтэй."},
    },
    "inverter_fault": {
        "sim_hour": 11.0, "sim_soc": 55.0, "sim_solar_kw": 118.0, "sim_load_kw": 252.0,
        "weather_type": "mostly_clear", "weather_label": "Ихэвчлэн цэлмэг",
        "recommendation": {
            "action": "pre_charge", "urgency": "urgent",
            "reason": "Инвертер №2 эвдэрснээр нарны хүчин чадал 33%-аар буурсан. Одоогийн нарны үйлдвэрлэл 118 кВт (хэвийн: 276 кВт). Оргил цагаар сүлжээний импорт хүлээгдэж байна. Шилжилтийн тарифаар урьдчилж цэнэглэвэл ~$85 хэмнэнэ.",
            "cost_impact": 85.0,
        },
        "solar_deviation": {"mean_pct": -42.0, "recent_pct": -40.0, "samples": 20, "total_kwh_delta": -95.0},
        "projection": {
            "min_soc": 10.0, "end_soc": 10.0, "grid_events": 28, "peak_grid_events": 8,
            "trajectory": _traj(0, [(0,55),(2,58),(4,48),(5,35),(6,18),(7,10),(13,10)]),
            "hours_remaining": 13.0,
        },
        "signals": [{"signal_type": "solar_under", "magnitude_pct": -42.0, "persistence_hours": 5.0, "trending": "stable", "confidence": 0.95}],
        "learned_bias": {"status": "calibrated", "mean_bias_pct": -42.0, "samples": 20,
                         "message": "Инвертер алдааны улмаас нарны бодит үйлдвэрлэл таамаглалаас 42% доогуур. Тоног төхөөрөмжийн асуудал."},
    },
    "price_spike": {
        "sim_hour": 9.0, "sim_soc": 40.0, "sim_solar_kw": 165.0, "sim_load_kw": 248.0,
        "weather_type": "partly_cloudy", "weather_label": "Хагас үүлэрхэг",
        "recommendation": {
            "action": "pre_charge", "urgency": "urgent",
            "reason": "Маргаашийн оргил тариф $0.42/кВтц (хэвийнх: $0.145). Батерей 40% дээр байгаа нь хангалтгүй. Одоо шилжилтийн тарифаар ($0.085) цэнэглэвэл оргил цагийн импортоос ~$186 хэмнэнэ.",
            "cost_impact": 186.0,
        },
        "solar_deviation": {"mean_pct": -22.0, "recent_pct": -18.0, "samples": 12, "total_kwh_delta": -48.0},
        "projection": {
            "min_soc": 10.0, "end_soc": 10.0, "grid_events": 32, "peak_grid_events": 12,
            "trajectory": _traj(0, [(0,40),(2,48),(4,42),(5,30),(7,15),(8,10),(15,10)]),
            "hours_remaining": 15.0,
        },
        "signals": [{"signal_type": "solar_under", "magnitude_pct": -22.0, "persistence_hours": 3.0, "trending": "stable", "confidence": 0.80}],
        "learned_bias": {"status": "learning", "samples": 4,
                         "message": "Хэв маягийг тогтоохын тулд илүү их мэдээлэл хэрэгтэй."},
    },
    "perfect_storm": {
        "sim_hour": 14.0, "sim_soc": 22.0, "sim_solar_kw": 55.0, "sim_load_kw": 310.0,
        "weather_type": "mostly_cloudy", "weather_label": "Ихэвчлэн үүлэрхэг",
        "recommendation": {
            "action": "grid_import", "urgency": "critical",
            "reason": "Бүх нөхцөл муу: SoC 22%, нар 50%-аар буурсан, ачаалал +15%, инвертер хэт халсан. Сүлжээний импорт яг одоо шаардлагатай. Нийлүүлэлтийн тасалдлын эрсдэл өндөр.",
            "cost_impact": 520.0,
        },
        "solar_deviation": {"mean_pct": -52.0, "recent_pct": -58.0, "samples": 24, "total_kwh_delta": -210.0},
        "projection": {
            "min_soc": 10.0, "end_soc": 10.0, "grid_events": 34, "peak_grid_events": 14,
            "trajectory": _traj(0, [(0,22),(1,14),(2,10),(10,10)]),
            "hours_remaining": 10.0,
        },
        "signals": [
            {"signal_type": "solar_under", "magnitude_pct": -52.0, "persistence_hours": 6.0, "trending": "worsening", "confidence": 0.95},
            {"signal_type": "load_spike", "magnitude_pct": 15.0, "persistence_hours": 4.0, "trending": "stable", "confidence": 0.88},
        ],
        "learned_bias": {"status": "calibrated", "mean_bias_pct": -52.0, "samples": 24,
                         "message": "Олон хүчин зүйлийн нөлөөгөөр нарны бодит үйлдвэрлэл таамаглалаас 52% доогуур."},
    },
}

def get_intraday_result(scenario_id):
    """Return pre-computed intraday evaluation for a scenario, with computed energy flow."""
    if scenario_id not in INTRADAY_RESULTS:
        return None
    import copy
    r = copy.deepcopy(INTRADAY_RESULTS[scenario_id])
    sol = r["sim_solar_kw"]
    ld = r["sim_load_kw"]
    soc = r["sim_soc"]
    urgency = r["recommendation"]["urgency"]
    peak_imports = r["projection"].get("peak_grid_events", 0)

    # Grid is importing if: SoC is very low, OR scenario is critical with peak imports
    grid_on = soc <= 15 or (urgency == "critical" and peak_imports > 10)

    if sol >= ld and not grid_on:
        r["energy_flow"] = {
            "solar_to_factory_kw": round(ld, 1),
            "solar_to_battery_kw": round(sol - ld, 1),
            "battery_to_factory_kw": 0,
        }
    elif not grid_on:
        r["energy_flow"] = {
            "solar_to_factory_kw": round(sol, 1),
            "solar_to_battery_kw": 0,
            "battery_to_factory_kw": round(min(ld - sol, 200), 1),  # capped at max discharge rate
        }
    else:
        # Grid importing — power flows grid→BESS→factory
        r["energy_flow"] = {
            "solar_to_factory_kw": round(sol, 1),
            "solar_to_battery_kw": 0,
            "battery_to_factory_kw": round(ld - sol, 1),  # grid power passes through BESS
        }
    r["grid_importing"] = grid_on
    return r
