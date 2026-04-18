"""
Battery Energy Storage System — Physics Model

Models a lithium-ion NMC battery pack with:
- Non-linear OCV-SoC curve
- Temperature-dependent efficiency
- C-rate losses
- Cycle degradation tracking
"""
import math
from dataclasses import dataclass
from typing import Optional
from app.config import config


@dataclass
class BatteryState:
    soc_pct: float
    voltage: float
    current_a: float
    power_kw: float
    temperature_c: float
    charge_state: str       # 'charging' | 'discharging' | 'idle'
    health_pct: float
    cumulative_cycles: float
    energy_throughput_kwh: float

    @property
    def usable_energy_kwh(self) -> float:
        cfg = config.battery
        effective = cfg.capacity_kwh * (self.health_pct / 100.0)
        return effective * max(0, self.soc_pct - cfg.soc_min_pct) / 100.0

    @property
    def is_critical(self) -> bool:
        return self.soc_pct <= config.battery.soc_reserve_pct


class BatteryModel:
    """Physics-based battery with realistic non-linear behavior."""

    def __init__(self):
        cfg = config.battery
        self.state = BatteryState(
            soc_pct=cfg.initial_soc_pct,
            voltage=self._soc_to_ocv(cfg.initial_soc_pct),
            current_a=0.0, power_kw=0.0,
            temperature_c=cfg.optimal_temp_c,
            charge_state='idle',
            health_pct=100.0,
            cumulative_cycles=0.0,
            energy_throughput_kwh=0.0,
        )

    def _soc_to_ocv(self, soc_pct: float) -> float:
        """NMC cell OCV curve scaled to pack voltage."""
        s = max(0.001, min(0.999, soc_pct / 100.0))
        cell_ocv = 3.0 + 1.2 * s - 0.8 * s**2 + 0.6 * s**3
        cells_in_series = config.battery.nominal_voltage / 3.7
        return cell_ocv * cells_in_series

    def _thermal_derate(self, temp_c: float) -> float:
        if temp_c > config.battery.thermal_derate_above_c:
            return max(1.0 - 0.02 * (temp_c - config.battery.thermal_derate_above_c), 0.5)
        if temp_c < 5.0:
            return max(1.0 - 0.03 * (5.0 - temp_c), 0.4)
        return 1.0

    def step(self, power_kw: float, duration_h: float,
             ambient_temp_c: Optional[float] = None) -> dict:
        """
        Simulate one timestep.
        power_kw > 0 = charging, < 0 = discharging.
        """
        cfg = config.battery
        if ambient_temp_c is not None:
            self.state.temperature_c += 0.1 * (ambient_temp_c - self.state.temperature_c)
            self.state.temperature_c += abs(power_kw) * 0.005 * duration_h

        thermal = self._thermal_derate(self.state.temperature_c)
        clipped = False

        if power_kw > 0:  # Charging
            actual = min(power_kw, cfg.max_charge_rate_kw * thermal)
            headroom = cfg.capacity_kwh * (cfg.soc_max_pct - self.state.soc_pct) / 100
            energy_stored = actual * duration_h * cfg.charge_efficiency
            if energy_stored > headroom:
                energy_stored = headroom
                actual = headroom / (duration_h * cfg.charge_efficiency)
                clipped = True
            self.state.soc_pct += (energy_stored / cfg.capacity_kwh) * 100

        elif power_kw < 0:  # Discharging
            actual = max(power_kw, -cfg.max_discharge_rate_kw * thermal)
            available = cfg.capacity_kwh * (self.state.soc_pct - cfg.soc_min_pct) / 100
            energy_out = abs(actual) * duration_h
            energy_drain = energy_out / cfg.discharge_efficiency
            if energy_drain > available:
                energy_drain = available
                actual = -(available * cfg.discharge_efficiency / duration_h)
                clipped = True
            self.state.soc_pct -= (energy_drain / cfg.capacity_kwh) * 100
        else:
            actual = 0

        self.state.soc_pct = max(cfg.soc_min_pct, min(cfg.soc_max_pct, self.state.soc_pct))
        self.state.voltage = self._soc_to_ocv(self.state.soc_pct)
        self.state.current_a = (actual * 1000 / self.state.voltage) if self.state.voltage > 0 else 0
        self.state.power_kw = actual
        self.state.charge_state = 'charging' if actual > 0.1 else ('discharging' if actual < -0.1 else 'idle')

        # Degradation
        energy_moved = abs(actual) * duration_h
        if energy_moved > 0:
            delta_cycles = energy_moved / cfg.capacity_kwh / 2.0
            temp_factor = math.exp(0.05 * (self.state.temperature_c - cfg.optimal_temp_c))
            self.state.cumulative_cycles += delta_cycles * temp_factor
            self.state.energy_throughput_kwh += energy_moved
            self.state.health_pct = max(100 - self.state.cumulative_cycles * cfg.cycle_aging_pct_per_cycle, 70)

        return {
            "actual_power_kw": round(actual, 2),
            "soc_pct": round(self.state.soc_pct, 1),
            "clipped": clipped,
        }
