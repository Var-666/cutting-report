"""Resolve the report, capability and local fact IDs before calling the model."""
from dataclasses import dataclass

from app.modules.reports.analysis import metrics as m

PROFILE_VERSION = "profiles-v1"


@dataclass(frozen=True)
class AnalysisProfile:
    id: str
    metrics: tuple[tuple[str, m.Metric], ...]


WORKSHOP = (("F001", m.TASKS), ("F002", m.LENGTH), ("F003", m.TIME))
EQUIPMENT = (("F001", m.TASKS), ("F002", m.TIME))
TOTALS = (("F030", m.CUT_TASKS), ("F031", m.LENGTH), ("F032", m.WELD_TASKS),
          ("F033", m.WELD), ("F020", m.ISSUES), ("F034", m.TIME), ("F035", m.HOURS))
PROFILES = {
    "leadership": AnalysisProfile("cutting_leadership", (*WORKSHOP, ("F007", m.GROOVE))),
    "workshop": AnalysisProfile("cutting_workshop", (*WORKSHOP, ("F004", m.CONFIRMATION), ("F005", m.PENDING))),
    "equipment": AnalysisProfile("cutting_standard", (*EQUIPMENT, ("F015", m.LENGTH))),
    "energy": AnalysisProfile("cutting_energy", (*EQUIPMENT, ("F003", m.GAS), ("F004", m.POWER), ("F015", m.LENGTH))),
    "profile_cutting": AnalysisProfile("profile_cutting", (
        ("F001", m.LOTS), ("F007", m.COMPLETED), ("F003", m.LOT_LENGTH), ("F012", m.UTILIZATION),
        ("F016", m.EXCEPTIONS), ("F002", m.PARTS))),
    "welding": AnalysisProfile("welding", (("F001", m.JOBS), ("F002", m.WELD), ("F003", m.INVOLVED), ("F004", m.HOURS))),
    "task_anomalies": AnalysisProfile("comprehensive_cutting", TOTALS),
    "production_comprehensive": AnalysisProfile("comprehensive_production", TOTALS),
}


def resolve_analysis_profile(report_type: str, context: dict) -> AnalysisProfile:
    focus = context.get("scope", {}).get("analysis_focus")
    if focus:
        return PROFILES[focus]
    if report_type == "equipment" and context.get("energy_connected"):
        return PROFILES["energy"]
    return PROFILES[report_type]


def prepare_profile(report_type: str, context: dict) -> None:
    profile = resolve_analysis_profile(report_type, context)
    context["profile_id"] = profile.id
    available = {fact["id"] for fact in context["facts"] if fact.get("id")}
    context["metrics"] = {metric.id: key for key, metric in profile.metrics if key in available}
    if "candidates" in context:
        context["candidates"].sort(key=lambda c: (not c.get("required"), -c["priority"]))
