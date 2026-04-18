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
        "Маргааш цэлмэг, ачаалал дунд зэрэг. Нарны эрчим хүч эрэлтээс давна. Ухаалаг шийдвэр: сүлжээнээс цэнэглэхгүй.",
        "routine", 55.0, ["clear","clear","mostly_clear"], 0.85, True, []),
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
        "economic", 78.0, ["partly_cloudy","mostly_clear","clear"], 1.0, True, []),
    "inverter_fault": Scenario("inverter_fault",
        "Инвертерийн алдаа — Хүчин чадал буурсан",
        "Нарны инвертер №2 эвдэрсэн — хүчин чадал 33%-аар буурсан. Систем стратегиа тохируулах ёстой.",
        "anomaly", 45.0, ["mostly_clear","clear","mostly_clear"], 1.0, True,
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
