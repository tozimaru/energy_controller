"""
Database — SQLite for demo. Schema tracks everything the system does.
"""
import sqlite3
import json
from contextlib import contextmanager
from app.config import config


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(config.db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


@contextmanager
def get_db():
    conn = get_connection()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    with get_db() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS charge_decisions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            decision_time TEXT NOT NULL,
            operating_mode TEXT NOT NULL,
            decision TEXT NOT NULL,
            target_soc_pct REAL,
            charge_energy_kwh REAL,
            estimated_cost REAL,
            risk_score REAL,
            confidence REAL,
            thinking_steps TEXT,
            inputs_snapshot TEXT,
            llm_briefing TEXT,
            approved_by TEXT,
            created_at TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS system_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            event_type TEXT NOT NULL,
            severity TEXT NOT NULL,
            source TEXT,
            message TEXT,
            llm_analysis TEXT,
            escalated INTEGER DEFAULT 0,
            escalation_target TEXT,
            acknowledged INTEGER DEFAULT 0,
            created_at TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS llm_interactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            interaction_type TEXT NOT NULL,
            prompt_summary TEXT,
            response TEXT,
            tokens_used INTEGER,
            latency_ms REAL,
            context TEXT
        );

        CREATE TABLE IF NOT EXISTS weather_cache (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            source TEXT NOT NULL,
            location TEXT,
            forecast_data TEXT,
            expires_at TEXT
        );

        CREATE TABLE IF NOT EXISTS data_sources (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_name TEXT UNIQUE NOT NULL,
            source_type TEXT NOT NULL,
            description TEXT,
            status TEXT DEFAULT 'active',
            last_fetch TEXT,
            reliability_score REAL DEFAULT 1.0
        );
        """)

        # Seed data sources registry
        sources = [
            ("gfs_nwp", "weather_api", "NOAA GFS numerical weather prediction — global 0.25° grid, 16-day horizon"),
            ("ecmwf_ens", "weather_api", "ECMWF ensemble forecasts — 51 members, probabilistic uncertainty quantification"),
            ("goes_16_cmv", "satellite", "GOES-16 cloud motion vectors — 15min updates from successive IR imagery"),
            ("himawari_9", "satellite", "Himawari-9 geostationary — 10min full-disk, cloud tracking over Asia-Pacific"),
            ("modis_aod", "satellite", "MODIS aerosol optical depth — affects direct/diffuse irradiance partitioning"),
            ("viirs_dnb", "satellite", "VIIRS Day/Night Band — nighttime cloud detection, complements daytime imagery"),
            ("cams_aerosol", "weather_api", "Copernicus CAMS aerosol forecast — Saharan dust, wildfire smoke, industrial haze"),
            ("lightning_network", "iot", "GLD360 lightning detection — storm cell tracking, 30min solar ramp-down warning"),
            ("radio_scintillation", "iot", "GPS/GNSS scintillation index — atmospheric turbidity proxy from signal degradation"),
            ("grid_frequency", "grid_signal", "Grid frequency deviation — real-time supply/demand imbalance signal"),
            ("electricity_spot", "grid_signal", "Day-ahead and intra-day spot market prices — opportunity cost signals"),
            ("air_quality_pm25", "iot", "PM2.5/PM10 monitoring — particulate matter correlates with irradiance attenuation"),
            ("thermal_ir_sky", "iot", "All-sky infrared camera — sub-minute cloud transit prediction over PV array"),
            ("barometric_sensor", "iot", "On-site barometric pressure — pressure tendency predicts frontal passages"),
            # Predictive & ML sources
            ("load_lstm_model", "ml_model", "LSTM load forecasting — 96-step ahead factory demand prediction, trained on 2yr operational history"),
            ("solar_nowcast_cnn", "ml_model", "CNN solar nowcasting — sky image + satellite fusion for 0-4hr irradiance prediction"),
            ("anomaly_detector", "ml_model", "Isolation Forest anomaly detection — unsupervised identification of unusual generation/consumption patterns"),
            # Industrial integration
            ("bms_modbus", "scada", "Battery Management System — cell-level voltage, temperature, SOH via Modbus TCP/RTU"),
            ("pv_inverter_api", "scada", "PV inverter telemetry — per-string MPPT data, fault codes, curtailment status via SunSpec"),
            ("scada_historian", "scada", "Plant historian (OSIsoft PI) — 1s resolution operational data, 5yr rolling archive"),
            # Advanced grid signals
            ("carbon_intensity", "grid_signal", "Real-time grid carbon intensity — gCO2/kWh, optimizes for lowest-carbon charging windows"),
            ("demand_response", "grid_signal", "Utility DR program signals — automated curtailment events, capacity market participation"),
        ]
        for name, stype, desc in sources:
            conn.execute(
                "INSERT OR IGNORE INTO data_sources (source_name, source_type, description) VALUES (?, ?, ?)",
                (name, stype, desc)
            )


def log_event(event_type: str, severity: str, message: str,
              source: str = "system", llm_analysis: str = None,
              escalated: bool = False, escalation_target: str = None):
    """Log a system event."""
    from datetime import datetime
    with get_db() as conn:
        conn.execute("""
            INSERT INTO system_events
            (timestamp, event_type, severity, source, message, llm_analysis, escalated, escalation_target)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            datetime.now().isoformat(), event_type, severity, source,
            message, llm_analysis, int(escalated), escalation_target
        ))


def log_llm_interaction(interaction_type: str, prompt_summary: str,
                        response: str, tokens: int = 0, latency_ms: float = 0,
                        context: str = None):
    from datetime import datetime
    with get_db() as conn:
        conn.execute("""
            INSERT INTO llm_interactions
            (timestamp, interaction_type, prompt_summary, response, tokens_used, latency_ms, context)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            datetime.now().isoformat(), interaction_type, prompt_summary,
            response, tokens, latency_ms, context
        ))
