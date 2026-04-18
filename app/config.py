"""
BESS Controller — Configuration

All system parameters centralized. Designed to be ratio-agnostic:
change battery capacity or solar size and all logic adapts.
"""
import os
from dataclasses import dataclass, field
from pathlib import Path

BASE_DIR = Path(__file__).parent.parent  # backend/


@dataclass
class BatteryConfig:
    capacity_kwh: float = 500.0
    soc_min_pct: float = 10.0
    soc_max_pct: float = 95.0
    soc_reserve_pct: float = 20.0
    max_charge_rate_kw: float = 125.0
    max_discharge_rate_kw: float = 200.0
    charge_efficiency: float = 0.96
    discharge_efficiency: float = 0.96
    cycle_aging_pct_per_cycle: float = 0.005
    nominal_voltage: float = 800.0
    thermal_derate_above_c: float = 40.0
    optimal_temp_c: float = 25.0
    initial_soc_pct: float = 65.0


@dataclass
class SolarConfig:
    capacity_kwp: float = 350.0
    inverter_capacity_kw: float = 291.7
    temp_coefficient_pct_per_c: float = -0.35
    system_loss_pct: float = 6.5          # Combined soiling+mismatch+wiring
    inverter_efficiency: float = 0.97
    tilt_deg: float = 20.0
    azimuth_deg: float = 180.0
    latitude: float = 24.5                # Site latitude
    longitude: float = 54.5               # Site longitude
    altitude_m: float = 10.0


@dataclass
class FactoryConfig:
    peak_load_kw: float = 280.0
    base_load_kw: float = 40.0
    shift_1_start: int = 6
    shift_1_end: int = 14
    shift_2_start: int = 14
    shift_2_end: int = 22
    weekend_load_factor: float = 0.15
    startup_surge_factor: float = 1.35


@dataclass
class TariffConfig:
    off_peak_rate: float = 0.045          # $/kWh nighttime
    shoulder_rate: float = 0.085          # $/kWh transition hours
    peak_rate: float = 0.145              # $/kWh daytime
    demand_charge: float = 12.50          # $/kW-month peak demand
    off_peak_start: int = 23
    off_peak_end: int = 6
    peak_start: int = 9
    peak_end: int = 18


@dataclass
class SystemConfig:
    battery: BatteryConfig = field(default_factory=BatteryConfig)
    solar: SolarConfig = field(default_factory=SolarConfig)
    factory: FactoryConfig = field(default_factory=FactoryConfig)
    tariff: TariffConfig = field(default_factory=TariffConfig)

    # System-level settings
    db_path: str = str(BASE_DIR / "bess_controller.db")
    operating_mode: str = "autonomous"      # autonomous | assisted | manual
    system_mode: str = "simulated"          # simulated | real
    risk_aversion: float = 0.7             # 0=risk-neutral, 1=worst-case
    battery_cycle_cost_per_kwh: float = 0.025
    planning_horizon_hours: int = 36

    # LLM
    llm_api_key: str = ""
    llm_model: str = "claude-sonnet-4-20250514"
    llm_enabled: bool = False

    def load_env(self):
        """Load settings from environment / .env file."""
        env_path = BASE_DIR / ".env"
        if env_path.exists():
            for line in env_path.read_text().splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, val = line.split("=", 1)
                    os.environ.setdefault(key.strip(), val.strip())

        self.llm_api_key = os.environ.get("LLM_API_KEY", "")
        self.llm_enabled = bool(self.llm_api_key)

        # Allow overriding mode from env
        self.system_mode = os.environ.get("SYSTEM_MODE", self.system_mode)
        self.operating_mode = os.environ.get("OPERATING_MODE", self.operating_mode)


# Singleton
config = SystemConfig()
config.load_env()
