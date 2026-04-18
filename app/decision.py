"""Шийдвэрийн систем — Charge decision engine with Mongolian reasoning."""
import math, time
from datetime import datetime
from typing import Dict, List, Optional
from dataclasses import dataclass, field, asdict
from app.config import config

WEATHER_MN = {"clear":"Цэлмэг","mostly_clear":"Ихэвчлэн цэлмэг","partly_cloudy":"Хагас үүлэрхэг",
    "mostly_cloudy":"Ихэвчлэн үүлэрхэг","overcast":"Бүрхэг","hazy":"Будантай",
    "stormy":"Шуурганатай","dust_event":"Тоосон шуурга"}

@dataclass
class ThinkingStep:
    step_id: int; title: str; category: str; narrative: str
    data: dict = field(default_factory=dict); confidence: float = 1.0; icon: str = "🔍"
    def to_dict(self): return asdict(self)

@dataclass
class ScenarioResult:
    charge_kwh:float; target_soc:float; night_cost:float; day_grid_cost:float
    degradation_cost:float; total_cost:float; min_soc:float; grid_events:int
    solar_curtailed_kwh:float; soc_trajectory:List[float]; risk_score:float

class DecisionEngine:
    def __init__(self):
        self.thinking = []; self._n = 0

    def _t(self, title, cat, narr, data=None, conf=1.0, icon="🔍"):
        self._n += 1
        s = ThinkingStep(self._n, title, cat, narr, data or {}, conf, icon)
        self.thinking.append(s); return s

    def run(self, soc, solar_forecast, load_forecast, weather, satellite=None,
            multi_day=None, events=None, solar_derate=1.0):
        start = time.time(); self.thinking = []; self._n = 0
        cap = config.battery.capacity_kwh
        usable = cap * (soc - config.battery.soc_min_pct) / 100
        headroom = cap * (config.battery.soc_max_pct - soc) / 100
        wlabel = WEATHER_MN.get(weather.get("condition",""), weather.get("label",""))

        # 1. Battery
        if soc > 40: state_msg = "Хэвийн горимд ажиллаж байна."
        elif soc > 20: state_msg = "⚠️ Нөөц бага — анхааруулга."
        else: state_msg = "🚨 Эгзэгтэй — хамгийн бага босгод ойрхон."
        self._t("Батерейн төлөв үнэлэх", "observation",
            f"Батерей {soc:.1f}% SoC — {usable:.0f} кВтц ашиглах боломжтой, {headroom:.0f} кВтц цэнэглэх зай байна. {state_msg}",
            {"soc_pct":soc,"usable_kwh":round(usable,1),"headroom_kwh":round(headroom,1)}, icon="🔋")

        # 2. Solar
        solar_powers = [s["power_kw"] * solar_derate for s in solar_forecast]
        solar_total = sum(solar_powers) * 0.25
        solar_peak = max(solar_powers) if solar_powers else 0
        p10, p90 = solar_total * 0.55, solar_total * 1.15
        if solar_total > 1200: sol_q = "Маш сайн нарны нөхцөл."
        elif solar_total > 600: sol_q = "Дунд зэргийн нарны өдөр."
        else: sol_q = "Нарны үйлдвэрлэл хязгаарлагдмал."
        self._t("Нарны таамаглал үнэлэх", "forecast",
            f"Маргааш: {solar_total:.0f} кВтц хүлээгдэж байна (P50), хүрээ {p10:.0f}–{p90:.0f} кВтц. "
            f"Оргил: {solar_peak:.0f} кВт. Цаг агаар: {wlabel}. {sol_q}",
            {"p10":round(p10,1),"p50":round(solar_total,1),"p90":round(p90,1)},
            conf=0.75 if weather.get("condition") in ("partly_cloudy","mostly_cloudy") else 0.88, icon="☀️")

        if solar_derate < 1.0:
            self._t("Нарны хүчин чадлын хязгаарлалт", "observation",
                f"⚠️ Нарны хүчин чадал {solar_derate*100:.0f}%-д бууруулсан — үр дүнтэй хүчин чадал {config.solar.capacity_kwp*solar_derate:.0f} кВтп.",
                {"derate_factor":solar_derate}, conf=0.95, icon="⚙️")

        # 3. Load
        load_powers = [l["power_kw"] for l in load_forecast]
        load_total = sum(load_powers) * 0.25
        load_peak = max(load_powers) if load_powers else 0
        if load_total < 500: load_q = "Бага ачааллын хуваарь."
        else: load_q = "Бүтэн үйлдвэрлэл — хоёр ээлж."
        self._t("Үйлдвэрийн эрэлт тооцоолох", "forecast",
            f"Үйлдвэрийн эрэлт: {load_total:.0f} кВтц нийт, {load_peak:.0f} кВт оргил. {load_q}",
            {"total_kwh":round(load_total,1),"peak_kw":round(load_peak,1)}, conf=0.85, icon="🏭")

        # 4. Satellite
        if satellite:
            si = self._sat(satellite)
            self._t("Хиймэл дагуулын мэдээлэл", "analysis", si["narrative"], si["data"], si.get("confidence",.8), icon="🛰️")

        # 5. Events
        if events:
            for ev in events:
                self._t(f"Дохио: {ev.get('type','')}", "observation", ev.get("message",""),
                    ev, 0.95, icon="⚠️" if ev.get("severity")=="warning" else "🚨" if ev.get("severity")=="critical" else "ℹ️")

        # 6. Balance
        gap = load_total - solar_total
        gap_p = load_total - p10
        if gap < 0:
            bal_msg = f"Нарны илүүдэл {-gap:.0f} кВтц — батерей шингээнэ."
        else:
            bal_msg = f"Дутагдал {gap:.0f} кВтц — батерей эсвэл сүлжээнээс нөхөх шаардлагатай."
        self._t("Энергийн тэнцвэр", "analysis",
            f"{bal_msg} Хамгийн муу (P10): {gap_p:.0f} кВтц зөрүү. Нар эрэлтийн {min(100,solar_total/max(load_total,1)*100):.0f}%-г хангана.",
            {"gap_p50":round(gap,1),"coverage_pct":round(min(100,solar_total/max(load_total,1)*100),1)}, icon="⚖️")

        # 7. Simulate
        scenarios = self._sim_scenarios(soc, solar_powers, load_powers)
        top = scenarios[:4]
        lines = []
        for sc in top:
            lbl = "Цэнэглэхгүй" if sc.charge_kwh==0 else f"Цэнэглэх {sc.charge_kwh:.0f} кВтц"
            lines.append(f"{lbl}: ${sc.total_cost:.2f}, мин SoC {sc.min_soc:.0f}%, сүлжээ: {sc.grid_events}")
        self._t("Нөхцөл байдлын шинжилгээ", "simulation",
            f"{len(scenarios)} стратеги шинжилсэн. {' | '.join(lines)}",
            {"scenarios":[{"charge":s.charge_kwh,"cost":round(s.total_cost,2),"min_soc":round(s.min_soc,1),"risk":round(s.risk_score,3)} for s in scenarios]}, icon="🔬")

        # 8. Multi-day
        if multi_day and len(multi_day)>1:
            poor = sum(1 for d in multi_day if d.get("condition") in ("overcast","stormy","mostly_cloudy","dust_event"))
            good = sum(1 for d in multi_day if d.get("condition") in ("clear","mostly_clear"))
            outlook = ", ".join(WEATHER_MN.get(d.get("condition",""),"?") for d in multi_day[:5])
            if poor >= 3: ol_msg = f"⚠️ Удаан хугацааны муу нөхцөл — нөөц бүрдүүлэх нь зүйтэй."
            elif good >= 2: ol_msg = "Таатай төлөв — нар аяндаа нөхнө."
            else: ol_msg = "Холимог — стандарт стратеги."
            self._t("Олон өдрийн төлөв", "analysis", f"Дараагийн {len(multi_day)} өдөр: {outlook}. {ol_msg}",
                {"poor":poor,"good":good}, conf=0.6, icon="📅")

        # 9. Optimal
        opt = self._select(scenarios)
        if opt.charge_kwh > 5:
            opt_msg = f"ЦЭНЭГЛЭХ {opt.charge_kwh:.0f} кВтц → зорилт {opt.target_soc:.0f}% SoC"
        else:
            opt_msg = "ХҮЛЭЭХ — шөнө цэнэглэхгүй"
        self._t("Оновчлолын үр дүн", "decision",
            f"{opt_msg}. Зардал: ${opt.total_cost:.2f}. Хамгийн бага SoC: {opt.min_soc:.0f}%. Эрсдэл: {opt.risk_score:.2f}.",
            {"charge_kwh":round(opt.charge_kwh,1),"cost":round(opt.total_cost,2),"risk":round(opt.risk_score,3)},
            conf=1-opt.risk_score*0.3, icon="🎯")

        # 10. Health
        if opt.charge_kwh > 5:
            eq = opt.charge_kwh / cap
            cc = opt.charge_kwh * config.battery_cycle_cost_per_kwh
            self._t("Батерейн эрүүл мэндийн нөлөө", "risk",
                f"Цэнэглэлт {opt.charge_kwh:.0f} кВтц = {eq:.3f} бүтэн мөчлөг. Элэгдлийн зардал: ${cc:.2f}. {'Хүлээн зөвшөөрөгдөхүйц.' if eq<0.3 else 'Нухацтай — зөвшөөрөгдөхүйц гэдгийг баталгаажуулна уу.'}",
                {"eq_cycles":round(eq,4),"deg_cost":round(cc,2)}, icon="🩺")

        # 11. Summary
        dt = "charge" if opt.charge_kwh > 5 else "hold"
        conf = self._agg_conf()
        if dt == "hold":
            summary = f"Хүлээх — шөнө цэнэглэхгүй. Батерей {soc:.0f}% дээр {solar_total:.0f} кВтц нарны таамаглал {load_total:.0f} кВтц эрэлтийг {wlabel} нөхцөлд хангана."
        else:
            sv = opt.charge_kwh * (config.tariff.peak_rate - config.tariff.off_peak_rate)
            summary = f"Цэнэглэх {opt.charge_kwh:.0f} кВтц (зорилт {opt.target_soc:.0f}%). Нар ({solar_total:.0f} кВтц) эрэлтийг ({load_total:.0f} кВтц) {wlabel} нөхцөлд хангахгүй. Шөнийн хямд үнээр цэнэглэхэд ~${sv:.2f} хэмнэнэ."
        self._t("Зөвлөмж", "decision", summary,
            {"decision":dt,"confidence":conf}, conf=conf, icon="✅" if dt=="hold" else "⚡")

        elapsed = (time.time()-start)*1000
        return {
            "decision_time":datetime.now().isoformat(), "operating_mode":config.operating_mode,
            "decision":dt, "target_soc_pct":round(opt.target_soc,1),
            "charge_energy_kwh":round(opt.charge_kwh,1), "estimated_cost":round(opt.total_cost,2),
            "night_charge_cost":round(opt.night_cost,2), "expected_grid_day_cost":round(opt.day_grid_cost,2),
            "degradation_cost":round(opt.degradation_cost,2), "risk_score":round(opt.risk_score,3),
            "confidence":round(conf,2), "soc_trajectory":[round(s,1) for s in opt.soc_trajectory],
            "min_soc_tomorrow":round(opt.min_soc,1), "solar_curtailed_kwh":round(opt.solar_curtailed_kwh,1),
            "grid_events_expected":opt.grid_events,
            "thinking_steps":[s.to_dict() for s in self.thinking],
            "computation_time_ms":round(elapsed,1),
            "inputs_snapshot":{"current_soc":soc,"solar_forecast_total_kwh":round(solar_total,1),
                "load_forecast_total_kwh":round(load_total,1),"weather":weather},
            "requires_approval":config.operating_mode=="assisted",
        }

    def _sim_scenarios(self, soc, solar, load):
        cap = config.battery.capacity_kwh
        mx = cap * (config.battery.soc_max_pct - soc) / 100
        return [self._sim_day(soc, mx*f, solar, load) for f in [0,.1,.2,.3,.4,.5,.6,.7,.8,.9,1.0]]

    def _sim_day(self, start_soc, charge_kwh, solar, load):
        cap = config.battery.capacity_kwh; soc = start_soc; dt = 0.25
        stored = charge_kwh * config.battery.charge_efficiency
        soc = min(config.battery.soc_max_pct, soc + stored/cap*100); target = soc
        nc = charge_kwh * config.tariff.off_peak_rate
        traj=[soc]; mn=soc; gc=0; ge=0; curt=0
        for s_kw, l_kw in zip(solar, load):
            net = s_kw - l_kw
            if net >= 0:
                st = min(net*dt*config.battery.charge_efficiency, cap*(config.battery.soc_max_pct-soc)/100)
                if net*dt*config.battery.charge_efficiency > st: curt += net*dt*config.battery.charge_efficiency - st
                soc += st/cap*100
            else:
                need = abs(net)*dt/config.battery.discharge_efficiency
                avail = cap*(soc-config.battery.soc_min_pct)/100
                if need <= avail: soc -= need/cap*100
                else:
                    gk = (need-avail)*config.battery.discharge_efficiency
                    gc += gk*config.tariff.peak_rate; ge += 1; soc = config.battery.soc_min_pct
            soc = max(config.battery.soc_min_pct, min(config.battery.soc_max_pct, soc))
            mn = min(mn, soc); traj.append(soc)
        deg = charge_kwh * config.battery_cycle_cost_per_kwh
        total = nc + gc + deg
        sr = max(0, 1-(mn-config.battery.soc_min_pct)/20); gr = min(1, ge*0.3)
        risk = 0.6*sr + 0.4*gr
        return ScenarioResult(charge_kwh, target, nc, gc, deg, total, mn, ge, curt, traj, risk)

    def _select(self, scenarios):
        def score(s):
            return s.total_cost + s.risk_score*50*config.risk_aversion + s.solar_curtailed_kwh*0.02
        return min(scenarios, key=score)

    def _sat(self, data):
        valid = [d for d in data if d.get("cloud_fraction",0)>0.1]
        if not valid:
            return {"narrative":"Хиймэл дагуул: цэлмэг тэнгэр — үүлний саад байхгүй.","data":{"cloud_fraction":0},"confidence":0.90}
        avg_cf = sum(d["cloud_fraction"] for d in valid)/len(valid)
        avg_u = sum(d.get("cloud_motion_u",0) for d in valid)/len(valid)
        avg_v = sum(d.get("cloud_motion_v",0) for d in valid)/len(valid)
        speed = math.sqrt(avg_u**2+avg_v**2)
        avg_cot = sum(d.get("cloud_optical_thickness",0) for d in valid)/len(valid)
        dirs=["Хойд","ЗХ","Зүүн","ЗУ","Урд","БУ","Баруун","БХ"]
        direction = dirs[round(math.degrees(math.atan2(avg_v,avg_u))%360/45)%8]
        if speed>8: motion=f"Үүл {direction} зүгээс {speed:.1f} м/с хурдтай хөдөлж байна — завсарлага хүлээгдэж байна."
        elif speed>3: motion=f"Удаан үүлний хөдөлгөөн {direction} зүгээс — одоогийн нөхцөл үргэлжилнэ."
        else: motion="Үүл бараг хөдөлгөөнгүй."
        thin = "Нимгэн үүл — тархмал цацраг ашиглах боломжтой." if avg_cot<10 else "Зузаан үүлний давхарга — нарны үйлдвэрлэл ихээр буурна."
        return {"narrative":f"Үүлний хэмжээ {avg_cf:.0%}, оптик зузаан {avg_cot:.0f}. {motion} {thin}",
                "data":{"cloud_fraction":round(avg_cf,3),"speed":round(speed,1),"direction":direction},"confidence":0.80}

    def _agg_conf(self):
        if not self.thinking: return 0.5
        wm={"forecast":2,"analysis":1.5,"simulation":1.5,"observation":1,"decision":1,"risk":1}
        tw=0; ls=0
        for s in self.thinking:
            w=wm.get(s.category,1); ls+=w*math.log(max(s.confidence,.01)); tw+=w
        return round(math.exp(ls/tw),2)
