"""
LLM Intelligence Layer — Claude API integration.

Four capabilities:
1. Situation Narrator   — Writes natural-language decision briefings
2. Alert Triage         — Reviews events and decides escalation level
3. Anomaly Interpreter  — Analyzes unexpected data patterns
4. Operator Q&A         — Answers natural-language questions about the system

Each call is lean: short prompts, focused responses, logged for transparency.
"""
import json
import time
import urllib.request
import urllib.error
from datetime import datetime
from typing import Dict, Optional, List
from app.config import config
from app.database import log_llm_interaction


ANTHROPIC_API = "https://api.anthropic.com/v1/messages"

# ── System context shared across all LLM calls ──

SYSTEM_CONTEXT = """You are the intelligence layer of a Battery Energy Storage System (BESS) controller.
You manage a {capacity_kwh} kWh battery that powers a factory ({peak_load} kW peak) using solar ({solar_kwp} kWp) and grid backup.

Key facts you always know:
- Off-peak grid rate: ${off_peak}/kWh (night), Peak: ${peak}/kWh (day)
- Battery SoC operating range: {soc_min}%–{soc_max}%
- Every unnecessary charge cycle costs ~${cycle_cost}/kWh in battery degradation
- Solar is preferred. Grid is fallback. Daytime grid import is a failure state.
- The factory must NEVER lose power.

You communicate like a sharp, experienced plant engineer — direct, specific, no fluff.
Use numbers. Reference the actual data. Flag what matters, skip what doesn't.

IMPORTANT: Always respond in Mongolian (монгол хэлээр). Use technical terms in their original form when no standard Mongolian equivalent exists (SoC, kWh, kW, etc)."""


def _get_system_prompt() -> str:
    return SYSTEM_CONTEXT.format(
        capacity_kwh=config.battery.capacity_kwh,
        peak_load=config.factory.peak_load_kw,
        solar_kwp=config.solar.capacity_kwp,
        off_peak=config.tariff.off_peak_rate,
        peak=config.tariff.peak_rate,
        soc_min=config.battery.soc_min_pct,
        soc_max=config.battery.soc_max_pct,
        cycle_cost=config.battery_cycle_cost_per_kwh,
    )


def _call_llm(prompt: str, interaction_type: str,
              max_tokens: int = 500, temperature: float = 0.3) -> Optional[str]:
    """
    Call Claude API. Returns response text or None on failure.
    All calls are logged for transparency and cost tracking.
    """
    if not config.llm_enabled:
        return None

    headers = {
        "Content-Type": "application/json",
        "x-api-key": config.llm_api_key,
        "anthropic-version": "2023-06-01",
    }

    body = json.dumps({
        "model": config.llm_model,
        "max_tokens": max_tokens,
        "system": _get_system_prompt(),
        "messages": [{"role": "user", "content": prompt}],
        "temperature": temperature,
    }).encode("utf-8")

    req = urllib.request.Request(ANTHROPIC_API, data=body, headers=headers, method="POST")

    start = time.time()
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode())
        latency = (time.time() - start) * 1000

        text = ""
        tokens = 0
        for block in data.get("content", []):
            if block.get("type") == "text":
                text += block["text"]
        tokens = data.get("usage", {}).get("output_tokens", 0)

        # Log interaction
        log_llm_interaction(
            interaction_type=interaction_type,
            prompt_summary=prompt[:200],
            response=text,
            tokens=tokens,
            latency_ms=latency,
        )

        return text

    except (urllib.error.URLError, json.JSONDecodeError, KeyError, TimeoutError, OSError) as e:
        latency = (time.time() - start) * 1000
        log_llm_interaction(
            interaction_type=interaction_type,
            prompt_summary=prompt[:200],
            response=f"ERROR: {e}",
            latency_ms=latency,
        )
        return None


# ═══════════════════════════════════════════════════════════
# 1. SITUATION NARRATOR — Decision briefings
# ═══════════════════════════════════════════════════════════

def generate_briefing(decision: Dict) -> Optional[str]:
    """
    Generate a natural-language briefing for a charge decision.
    Called after the decision engine runs.
    """
    prompt = f"""Write a concise evening briefing (3-5 sentences) for the night shift operator.

DECISION DATA:
- Decision: {decision['decision']} (charge {decision.get('charge_energy_kwh', 0)} kWh tonight)
- Current battery: {decision['inputs_snapshot']['current_soc']}% SoC
- Tomorrow's solar forecast: {decision['inputs_snapshot']['solar_forecast_total_kwh']} kWh expected
- Tomorrow's factory demand: {decision['inputs_snapshot']['load_forecast_total_kwh']} kWh expected
- Weather: {decision['inputs_snapshot']['weather'].get('label', 'unknown')}
- Risk score: {decision['risk_score']} (0=safe, 1=risky)
- Confidence: {decision['confidence']}
- Expected cost: ${decision['estimated_cost']}
- Min SoC tomorrow: {decision.get('min_soc_tomorrow', 'N/A')}%

Write as if you're handing off to the next shift. Be specific with numbers.
Start with the headline action, then the rationale, then any watch-items."""

    return _call_llm(prompt, "briefing", max_tokens=300)


# ═══════════════════════════════════════════════════════════
# 2. ALERT TRIAGE — Escalation decisions
# ═══════════════════════════════════════════════════════════

def triage_alert(event: Dict, recent_events: List[Dict] = None) -> Dict:
    """
    Review a system event and decide:
    - severity_override: should we upgrade/downgrade the raw severity?
    - escalate: should we notify a human?
    - escalation_target: who? ('operator', 'shift_lead', 'plant_manager', 'admin')
    - message: the notification text
    - reasoning: why this escalation level
    """
    recent_ctx = ""
    if recent_events:
        recent_ctx = "\nRECENT EVENTS (last 6 hours):\n"
        for e in recent_events[-5:]:
            recent_ctx += f"  - [{e.get('severity')}] {e.get('message', '')[:100]}\n"

    prompt = f"""Analyze this system event and decide how to handle it.

EVENT:
- Type: {event.get('event_type', 'unknown')}
- Severity (raw): {event.get('severity', 'info')}
- Source: {event.get('source', 'system')}
- Message: {event.get('message', '')}
- Time: {event.get('timestamp', 'now')}
{recent_ctx}

Respond in this exact JSON format (no markdown, no backticks):
{{
  "severity_assessment": "info|warning|critical",
  "escalate": true or false,
  "escalation_target": "none|operator|shift_lead|plant_manager",
  "notification_text": "The notification message if escalating",
  "reasoning": "1 sentence explaining your judgment"
}}

Guidelines:
- Low SoC (<20%) during production hours = escalate to shift_lead
- Low SoC (<15%) any time = escalate to plant_manager
- Unexpected grid import during peak rate = escalate to operator
- Forecast miss >30% = warning, notify operator
- Equipment fault = critical, escalate to plant_manager
- Routine threshold crossings during off-hours = log only, don't wake anyone
- Repeated related events suggest a systemic issue — escalate higher"""

    response = _call_llm(prompt, "alert_triage", max_tokens=250, temperature=0.1)

    if not response:
        # Fallback: rule-based triage
        return {
            "severity_assessment": event.get("severity", "info"),
            "escalate": event.get("severity") == "critical",
            "escalation_target": "operator" if event.get("severity") == "critical" else "none",
            "notification_text": event.get("message", ""),
            "reasoning": "LLM unavailable — using rule-based fallback",
            "llm_used": False,
        }

    try:
        # Parse JSON from response
        clean = response.strip()
        if clean.startswith("```"):
            clean = clean.split("\n", 1)[1].rsplit("```", 1)[0]
        result = json.loads(clean)
        result["llm_used"] = True
        return result
    except (json.JSONDecodeError, ValueError):
        return {
            "severity_assessment": event.get("severity", "info"),
            "escalate": False,
            "escalation_target": "none",
            "notification_text": response,
            "reasoning": "LLM response parsed as free text",
            "llm_used": True,
        }


# ═══════════════════════════════════════════════════════════
# 3. ANOMALY INTERPRETER — Pattern analysis
# ═══════════════════════════════════════════════════════════

def analyze_anomaly(anomaly_type: str, context: Dict) -> Optional[str]:
    """
    Analyze an unexpected pattern and provide interpretation.

    anomaly_type: 'solar_underperformance', 'load_spike', 'soc_drift',
                  'forecast_miss', 'temperature_anomaly', 'grid_import'
    """
    prompts = {
        "solar_underperformance": f"""Solar generation is {context.get('actual_kwh', 0)} kWh vs forecast {context.get('forecast_kwh', 0)} kWh ({context.get('deviation_pct', 0):.0f}% below).
Weather reports show {context.get('cloud_cover', 'unknown')} cloud cover.

What could explain this? Consider: soiling, inverter issues, shading, tracker misalignment, unusual atmospheric conditions (dust, smoke, humidity), or forecast model error.
Give 2-3 ranked hypotheses with suggested actions. Be specific.""",

        "load_spike": f"""Factory load spiked to {context.get('peak_kw', 0)} kW (normal peak: {config.factory.peak_load_kw} kW, {context.get('deviation_pct', 0):.0f}% above normal).
Time: {context.get('timestamp', 'unknown')}. Shift: {context.get('shift', 'unknown')}.

Possible causes? Consider: compressor cycling, motor startup, production surge, equipment fault, HVAC load.
Should the battery strategy adjust? Any risk to supply continuity?""",

        "forecast_miss": f"""Forecast accuracy has degraded: recent {context.get('metric', 'MAE')} is {context.get('value', 0)} vs typical {context.get('baseline', 0)}.
Affected forecast: {context.get('forecast_type', 'solar')}.
Period: last {context.get('period_days', 7)} days.

Analyze likely causes: weather model bias, seasonal shift, system change, data quality.
Recommend: recalibrate, retrain, or wait?""",

        "grid_import": f"""Unplanned grid import of {context.get('energy_kwh', 0)} kWh at {context.get('timestamp', 'unknown')}.
Tariff period: {context.get('tariff_period', 'peak')} (${context.get('rate', 0)}/kWh).
Battery was at {context.get('soc_at_event', 0)}% SoC. Cost: ${context.get('cost', 0):.2f}.

Why did this happen? Was the nightly charge decision wrong, the forecast off, or did load spike?
Could this have been prevented? What should we adjust?""",
    }

    prompt = prompts.get(anomaly_type)
    if not prompt:
        prompt = f"Analyze this anomaly: {anomaly_type}\nContext: {json.dumps(context, indent=2)}"

    return _call_llm(prompt, f"anomaly_{anomaly_type}", max_tokens=400)


# ═══════════════════════════════════════════════════════════
# 4. OPERATOR Q&A — Natural language system queries
# ═══════════════════════════════════════════════════════════

def answer_operator_question(question: str, system_state: Dict) -> Optional[str]:
    """
    Answer a natural-language question about the system.
    The system_state dict provides current context.
    """
    prompt = f"""An operator asks: "{question}"

CURRENT SYSTEM STATE:
- Battery: {system_state.get('soc_pct', '?')}% SoC, {system_state.get('charge_state', '?')}
- Solar: {system_state.get('solar_kw', '?')} kW generating now
- Factory: {system_state.get('load_kw', '?')} kW consuming now
- Weather: {system_state.get('weather', '?')}
- Grid: {system_state.get('grid_status', 'standby')}
- Last decision: {system_state.get('last_decision', 'N/A')}
- Operating mode: {config.operating_mode}
- Time: {datetime.now().strftime('%H:%M')}

Answer directly and concisely. Use specific numbers from the state.
If the question is about a prediction or "what if", explain your reasoning.
If you're not sure, say so — never fabricate data."""

    return _call_llm(prompt, "operator_qa", max_tokens=400, temperature=0.4)


# ═══════════════════════════════════════════════════════════
# FALLBACK: Static intelligence when LLM is unavailable
# ═══════════════════════════════════════════════════════════

def generate_static_briefing(decision: Dict) -> str:
    """Template-based briefing when Claude API is unavailable."""
    inputs = decision.get("inputs_snapshot", {})
    soc = inputs.get("current_soc", 0)
    solar = inputs.get("solar_forecast_total_kwh", 0)
    load = inputs.get("load_forecast_total_kwh", 0)
    weather = inputs.get("weather", {}).get("label", "")
    charge = decision.get("charge_energy_kwh", 0)
    risk = decision.get("risk_score", 0)

    if decision["decision"] == "hold":
        headline = "ХҮЛЭЭХ — Шөнө сүлжээнээс цэнэглэхгүй."
        rationale = (
            f"Батерей {soc:.0f}% дээр байгаа бөгөөд маргааш {solar:.0f} кВтц нарны эрчим хүч хүлээгдэж байна. "
            f"Үйлдвэрийн эрэлт {load:.0f} кВтц. {weather} нөхцөлд нарны хангамж хүрэлцэнэ."
        )
    else:
        headline = f"ЦЭНЭГЛЭХ — Шөнө сүлжээнээс {charge:.0f} кВтц авна."
        savings = charge * (config.tariff.peak_rate - config.tariff.off_peak_rate)
        rationale = (
            f"Маргаашийн нарны таамаглал ({solar:.0f} кВтц) үйлдвэрийн эрэлтийг ({load:.0f} кВтц) "
            f"{weather} нөхцөлд хангахгүй. Шөнийн хямд үнээр цэнэглэхэд ~${savings:.2f} хэмнэнэ."
        )

    risk_note = ""
    if risk > 0.4:
        risk_note = f" ⚠️ Эрсдэлийн оноо {risk:.2f} — өглөөний ээлжинд SoC-г нягт хянах шаардлагатай."

    return f"{headline} {rationale}{risk_note}"


def get_llm_status() -> Dict:
    """Report LLM integration status."""
    return {
        "enabled": config.llm_enabled,
        "model": config.llm_model if config.llm_enabled else None,
        "status": "connected" if config.llm_enabled else "disabled — set LLM_API_KEY in .env",
        "capabilities": [
            {"id": "briefing", "name": "Situation Narrator", "description": "Natural-language decision briefings"},
            {"id": "alert_triage", "name": "Alert Triage", "description": "Intelligent escalation decisions"},
            {"id": "anomaly", "name": "Anomaly Interpreter", "description": "Root-cause analysis of unexpected patterns"},
            {"id": "qa", "name": "Operator Q&A", "description": "Natural-language system queries"},
        ],
    }
