"""
Intra-Day Re-Optimization Engine

The nightly decision is the STRATEGY. This module is the TACTICS.

Every 15 minutes during daylight, it:
1. Compares actual solar/load against the forecast
2. Projects the SoC trajectory for the rest of the day
3. Detects deviations early and recommends corrective action
4. Learns from the deviation pattern (persistent bias vs one-off event)

This is the Model Predictive Control (MPC) layer — re-plan as reality unfolds.
"""
import math
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple
from dataclasses import dataclass, field, asdict
from app.config import config


@dataclass
class DeviationSignal:
    """A detected deviation between forecast and actuals."""
    signal_type: str          # 'solar_under', 'solar_over', 'load_spike', 'load_drop'
    magnitude_pct: float      # How far off (e.g., -25 means 25% below forecast)
    persistence_hours: float  # How long has this deviation lasted?
    trending: str             # 'worsening', 'stable', 'improving'
    confidence: float


@dataclass
class IntradayRecommendation:
    """A tactical recommendation from the intra-day engine."""
    action: str               # 'continue', 'alert', 'pre_charge', 'shed_load', 'grid_import'
    urgency: str              # 'routine', 'advisory', 'urgent', 'critical'
    reason: str
    projected_min_soc: float
    projected_grid_events: int
    cost_impact: float        # Estimated $ impact if we do nothing vs act now
    data: dict = field(default_factory=dict)


class IntradayOptimizer:
    """
    Continuous re-optimization during the day.
    
    Tracks forecast vs actuals, detects deviations early,
    and recommends tactical adjustments.
    """

    def __init__(self):
        # Rolling buffers for forecast vs actual comparison
        self.forecast_buffer: List[Dict] = []   # What we predicted
        self.actual_buffer: List[Dict] = []      # What actually happened
        self.bias_history: List[float] = []      # Running bias tracker

    def load_forecast(self, solar_forecast: List[Dict], load_forecast: List[Dict]):
        """Load today's forecasts (set at the start of the day)."""
        self.forecast_buffer = []
        for s, l in zip(solar_forecast, load_forecast):
            self.forecast_buffer.append({
                "timestamp": s["timestamp"],
                "solar_forecast_kw": s["power_kw"],
                "load_forecast_kw": l["power_kw"],
            })
        self.actual_buffer = []

    def record_actual(self, timestamp: str, solar_kw: float, load_kw: float):
        """Record an actual measurement (called every 15 min from sensors)."""
        self.actual_buffer.append({
            "timestamp": timestamp,
            "solar_actual_kw": solar_kw,
            "load_actual_kw": load_kw,
        })

    def evaluate(self, current_soc: float, current_hour: float) -> Dict:
        """
        Main evaluation — called every 15 minutes.
        
        Compares actuals to forecast, projects forward,
        and returns a recommendation.
        """
        # ── Step 1: Measure deviation so far today ──
        solar_deviation = self._compute_deviation("solar")
        load_deviation = self._compute_deviation("load")

        # ── Step 2: Detect signals ──
        signals = []

        if solar_deviation["samples"] >= 4:  # At least 1 hour of data
            if solar_deviation["mean_pct"] < -15:
                persistence = solar_deviation["samples"] * 0.25
                trend = "worsening" if solar_deviation["recent_pct"] < solar_deviation["mean_pct"] else (
                    "improving" if solar_deviation["recent_pct"] > solar_deviation["mean_pct"] * 0.5 else "stable")
                signals.append(DeviationSignal(
                    "solar_under", solar_deviation["mean_pct"], persistence, trend,
                    confidence=min(0.95, 0.5 + 0.05 * solar_deviation["samples"])
                ))
            elif solar_deviation["mean_pct"] > 15:
                signals.append(DeviationSignal(
                    "solar_over", solar_deviation["mean_pct"],
                    solar_deviation["samples"] * 0.25, "stable",
                    confidence=min(0.9, 0.5 + 0.05 * solar_deviation["samples"])
                ))

        if load_deviation["samples"] >= 4:
            if load_deviation["mean_pct"] > 15:
                signals.append(DeviationSignal(
                    "load_spike", load_deviation["mean_pct"],
                    load_deviation["samples"] * 0.25, "stable",
                    confidence=0.85
                ))

        # ── Step 3: Project remaining day ──
        projection = self._project_remaining(current_soc, current_hour, solar_deviation, load_deviation)

        # ── Step 4: Generate recommendation ──
        recommendation = self._recommend(current_soc, current_hour, signals, projection)

        # ── Step 5: Update bias tracker ──
        if solar_deviation["samples"] > 0:
            self.bias_history.append(solar_deviation["mean_pct"])
            # Keep last 30 days of bias data (30 * 96 quarter-hours, but we store daily)
            if len(self.bias_history) > 200:
                self.bias_history = self.bias_history[-200:]

        return {
            "timestamp": datetime.now().isoformat(),
            "current_soc": current_soc,
            "current_hour": current_hour,
            "solar_deviation": solar_deviation,
            "load_deviation": load_deviation,
            "signals": [asdict(s) for s in signals],
            "projection": projection,
            "recommendation": asdict(recommendation),
            "learned_bias": self._get_learned_bias(),
        }

    def _compute_deviation(self, source: str) -> Dict:
        """Compare actuals to forecast for solar or load."""
        if not self.actual_buffer or not self.forecast_buffer:
            return {"mean_pct": 0, "recent_pct": 0, "samples": 0, "total_kwh_delta": 0}

        deviations = []
        for actual in self.actual_buffer:
            # Find matching forecast timestamp
            ts = actual["timestamp"]
            forecast_val = None
            for f in self.forecast_buffer:
                if f["timestamp"] == ts:
                    forecast_val = f[f"{'solar' if source == 'solar' else 'load'}_forecast_kw"]
                    break

            if forecast_val is not None and forecast_val > 5:  # Ignore near-zero forecasts
                actual_val = actual[f"{'solar' if source == 'solar' else 'load'}_actual_kw"]
                pct = ((actual_val - forecast_val) / forecast_val) * 100
                deviations.append(pct)

        if not deviations:
            return {"mean_pct": 0, "recent_pct": 0, "samples": 0, "total_kwh_delta": 0}

        recent = deviations[-4:] if len(deviations) >= 4 else deviations  # Last hour
        total_delta = sum(
            (a.get(f"{'solar' if source == 'solar' else 'load'}_actual_kw", 0) -
             self._get_forecast_at(a["timestamp"], source))
            * 0.25 for a in self.actual_buffer
        )

        return {
            "mean_pct": round(sum(deviations) / len(deviations), 1),
            "recent_pct": round(sum(recent) / len(recent), 1),
            "samples": len(deviations),
            "total_kwh_delta": round(total_delta, 1),
        }

    def _get_forecast_at(self, timestamp: str, source: str) -> float:
        key = f"{'solar' if source == 'solar' else 'load'}_forecast_kw"
        for f in self.forecast_buffer:
            if f["timestamp"] == timestamp:
                return f[key]
        return 0

    def _project_remaining(self, soc: float, hour: float,
                            solar_dev: Dict, load_dev: Dict) -> Dict:
        """
        Project SoC trajectory for the rest of the day.
        Adjusts forecast by the observed deviation.
        """
        cap = config.battery.capacity_kwh

        # Use simulation hour to determine remaining steps, not wall-clock time.
        # The forecast timestamps are 15-min intervals starting at midnight.
        # Step index = hour * 4, so we take all steps after that index.
        cutoff_idx = int(hour * 4)
        remaining_steps = self.forecast_buffer[cutoff_idx:]

        if not remaining_steps:
            return {"min_soc": soc, "end_soc": soc, "grid_events": 0,
                    "trajectory": [soc], "hours_remaining": 0}

        # Apply learned correction factor
        solar_correction = 1 + (solar_dev["mean_pct"] / 100) if solar_dev["samples"] >= 4 else 1.0
        load_correction = 1 + (load_dev["mean_pct"] / 100) if load_dev["samples"] >= 4 else 1.0

        projected_soc = soc
        min_soc = soc
        trajectory = [soc]
        grid_events = 0
        peak_grid_events = 0

        for idx, step in enumerate(remaining_steps):
            solar = step["solar_forecast_kw"] * solar_correction
            load = step["load_forecast_kw"] * load_correction
            net = solar - load
            step_hour = (cutoff_idx + idx) * 0.25

            if net >= 0:
                charge = min(net * 0.25 * config.battery.charge_efficiency,
                           cap * (config.battery.soc_max_pct - projected_soc) / 100)
                projected_soc += charge / cap * 100
            else:
                drain = abs(net) * 0.25 / config.battery.discharge_efficiency
                avail = cap * (projected_soc - config.battery.soc_min_pct) / 100
                if drain <= avail:
                    projected_soc -= drain / cap * 100
                else:
                    grid_events += 1
                    if config.tariff.peak_start <= step_hour < config.tariff.peak_end:
                        peak_grid_events += 1
                    projected_soc = config.battery.soc_min_pct

            projected_soc = max(config.battery.soc_min_pct, min(config.battery.soc_max_pct, projected_soc))
            min_soc = min(min_soc, projected_soc)
            trajectory.append(round(projected_soc, 1))

        return {
            "min_soc": round(min_soc, 1),
            "end_soc": round(projected_soc, 1),
            "grid_events": grid_events,
            "peak_grid_events": peak_grid_events,
            "trajectory": trajectory,
            "hours_remaining": len(remaining_steps) * 0.25,
            "solar_correction_applied": round(solar_correction, 3),
            "load_correction_applied": round(load_correction, 3),
        }

    def _recommend(self, soc: float, hour: float,
                    signals: List[DeviationSignal], projection: Dict) -> IntradayRecommendation:
        """Generate a tactical recommendation."""

        min_soc = projection["min_soc"]
        grid_events = projection["grid_events"]
        peak_grid = projection.get("peak_grid_events", 0)
        offpeak_grid = grid_events - peak_grid

        # ── Critical: Peak-hour grid imports (expensive) ──
        if peak_grid > 0:
            est_grid_kwh = peak_grid * 50
            cost = est_grid_kwh * config.tariff.peak_rate

            if hour < config.tariff.peak_start:
                return IntradayRecommendation(
                    action="pre_charge",
                    urgency="urgent",
                    reason=f"Оргил цагаар сүлжээний импорт хүлээгдэж байна ({peak_grid} удаа). "
                           f"Одоо шилжилтийн тарифаар (${config.tariff.shoulder_rate}/кВтц) цэнэглэвэл "
                           f"~${cost - est_grid_kwh * config.tariff.shoulder_rate:.2f} хэмнэнэ.",
                    projected_min_soc=min_soc,
                    projected_grid_events=grid_events,
                    cost_impact=round(cost - est_grid_kwh * config.tariff.shoulder_rate, 2),
                    data={"recommended_charge_kwh": round(est_grid_kwh * 0.7, 0),
                          "window": f"Одооноос {config.tariff.peak_start}:00 хүртэл"},
                )
            else:
                return IntradayRecommendation(
                    action="grid_import",
                    urgency="critical",
                    reason=f"Оргил цагаар батерей дуусах төлөвтэй. Сүлжээний импорт зайлшгүй. "
                           f"Таамаглалт зардал: ${cost:.2f}. Чухал бус ачааллыг бууруулах боломжтой.",
                    projected_min_soc=min_soc,
                    projected_grid_events=grid_events,
                    cost_impact=round(cost, 2),
                )

        # ── Advisory: Only off-peak/shoulder grid events (expected, cheap) ──
        if offpeak_grid > 0:
            est_cost = offpeak_grid * 50 * config.tariff.shoulder_rate
            return IntradayRecommendation(
                action="continue",
                urgency="advisory" if offpeak_grid > 8 else "routine",
                reason=f"Оргил бус цагаар сүлжээний импорт хүлээгдэж байна ({offpeak_grid} удаа, ~${est_cost:.1f}). "
                       f"Оргил цагаар батерей хангалттай. Хэвийн горимд ажиллаж байна.",
                projected_min_soc=min_soc,
                projected_grid_events=grid_events,
                cost_impact=0,
            )

        # ── Warning: Solar significantly underperforming ──
        under_signals = [s for s in signals if s.signal_type == "solar_under" and s.magnitude_pct < -20]
        if under_signals:
            sig = under_signals[0]
            if sig.trending == "worsening":
                return IntradayRecommendation(
                    action="alert",
                    urgency="advisory",
                    reason=f"Нарны үйлдвэрлэл таамаглалаас {abs(sig.magnitude_pct):.0f}% доогуур, муудах хандлагатай. "
                           f"Зөрүү {sig.persistence_hours:.1f} цаг үргэлжилсэн. "
                           f"Өдрийн эцсийн SoC: {projection['end_soc']:.0f}%. Хянаж байна.",
                    projected_min_soc=min_soc,
                    projected_grid_events=grid_events,
                    cost_impact=0,
                    data={"deviation_pct": sig.magnitude_pct, "trending": sig.trending},
                )

        # ── Info: Load higher than expected ──
        load_signals = [s for s in signals if s.signal_type == "load_spike"]
        if load_signals:
            sig = load_signals[0]
            return IntradayRecommendation(
                action="alert",
                urgency="advisory",
                reason=f"Үйлдвэрийн ачаалал таамаглалаас {sig.magnitude_pct:.0f}% өндөр. "
                       f"Үргэлжилбэл өдрийн эцсийн SoC {projection['end_soc']:.0f}% болно.",
                projected_min_soc=min_soc,
                projected_grid_events=grid_events,
                cost_impact=0,
            )

        # ── All good ──
        return IntradayRecommendation(
            action="continue",
            urgency="routine",
            reason=f"Систем таамаглалын хүрээнд ажиллаж байна. "
                   f"SoC төлөв хэвийн — хамгийн бага {min_soc:.0f}%, "
                   f"өдрийн эцэст {projection['end_soc']:.0f}%.",
            projected_min_soc=min_soc,
            projected_grid_events=grid_events,
            cost_impact=0,
        )

    def _get_learned_bias(self) -> Dict:
        """Report what the system has learned about forecast bias."""
        if len(self.bias_history) < 5:
            return {"status": "learning", "samples": len(self.bias_history),
                    "message": "Хэв маягийг тогтоохын тулд илүү их мэдээлэл хэрэгтэй."}

        recent = self.bias_history[-20:]
        mean_bias = sum(recent) / len(recent)
        trend = "stable"
        if len(recent) >= 10:
            first_half = sum(recent[:len(recent)//2]) / (len(recent)//2)
            second_half = sum(recent[len(recent)//2:]) / (len(recent) - len(recent)//2)
            if second_half - first_half > 5:
                trend = "increasing_over_prediction"
            elif second_half - first_half < -5:
                trend = "increasing_under_prediction"

        return {
            "status": "calibrated",
            "mean_bias_pct": round(mean_bias, 1),
            "trend": trend,
            "samples": len(self.bias_history),
            "correction_factor": round(1 + mean_bias / 100, 3),
            "message": (
                f"Нарны таамаглал {'эерэг' if mean_bias > 0 else 'сөрөг'} хазайлттай ({abs(mean_bias):.1f}%). "
                f"{'Таамаглал хэт өндөр — залруулга хийж байна.' if mean_bias > 3 else ''}"
                f"{'Таамаглал хэт бага — залруулга хийж байна.' if mean_bias < -3 else ''}"
                f"{'Таамаглал сайн тохируулагдсан.' if abs(mean_bias) <= 3 else ''}"
            ),
        }
