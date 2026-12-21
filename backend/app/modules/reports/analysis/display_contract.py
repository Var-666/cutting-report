"""Project verified report data into a compact, channel-independent reading order."""
from __future__ import annotations

import re
from typing import TypedDict
from decimal import Decimal

from app.models.analysis_brief import BriefAction
from app.models.analysis_display import AnalysisDisplay, DisplayFinding, DisplayScope
from app.models.domain import AnalysisResult
from app.modules.reports.analysis.common import production_comparison
from app.modules.reports.analysis.display import analysis_sentences
from app.modules.reports.analysis.profiles import AnalysisProfile, resolve_analysis_profile


def _cards(profile: AnalysisProfile, context: dict, facts: dict, scope: DisplayScope) -> list[dict]:
    cards = []
    values = context["metric_values"]
    comparisons = context.get("comparisons", {})
    daily = []
    if scope.report_type == "leadership":
        daily = sorted(context["tables"][0]["rows"], key=lambda row: row["period_start"])
    elif profile.id == "welding":
        daily = sorted(context["tables"][1]["rows"], key=lambda row: row.get("production_date", ""))
    for priority, (key, metric) in enumerate(profile.metrics, 1):
        value = values.get(key)
        if value is None or key not in facts or (metric.id == "pending_confirmation" and not value):
            continue
        unit = metric.unit
        status = "normal"
        coverage = None
        if metric.source in ("gas", "electricity"):
            channel = metric.source
            unit = context["energy_units"][channel]
            counts = context["energy_coverage"]
            coverage = f'{counts[channel]}/{counts["tasks"]} 项'
            if context["energy_data_mode"] == "mock":
                status = "demo"
            elif counts[channel] < counts["tasks"]:
                status = "partial"
        elif metric.id in ("pending_confirmation", "exception_count", "issue_count") and value:
            status = "attention"
        if metric.aggregation in ("count", "distinct"):
            formatted = f"{int(value):,} {unit}"
        elif profile.id == "welding":
            formatted = f"{value:,} {unit}"
        else:
            formatted = facts[key]["value"]
        change = comparisons.get(metric.comparison) if scope.comparison_start and not scope.ongoing else None
        series = [row[metric.series_field] for row in daily if row.get(metric.series_field) is not None]
        cards.append(dict(id=metric.id, fact_id=key, label=metric.label, value=value, display_value=formatted,
                          unit=unit, icon=metric.icon, priority=priority, status=status, coverage=coverage,
                          trend=change, series=series[-12:]))
    return cards[:5]


def _welding_brief(result: AnalysisResult, cards: list[dict]) -> dict:
    # Model prose explains the facts. Only the metric cards supply quantities.
    units = {"m": "米", "h": "小时"}
    suffixes = (*units, *units.values(), "次", "件", "条", "项", "%", "％")

    def qualitative(text: str) -> str:
        kept = []
        for sentence in analysis_sentences(text):
            if any(c.isdecimal() or (c.isnumeric() and sentence[i + 1:].lstrip().startswith(suffixes))
                   for i, c in enumerate(sentence)):
                continue
            kept.append(sentence)
        return "".join(kept)

    production = [card["fact_id"] for card in cards]
    statements = []
    for card in cards:
        unit = units.get(card["unit"], card["unit"])
        value = Decimal(str(card["value"])).normalize()
        statements.append(f'{card["label"]}为{value:f}{unit}。')
    headline = qualitative(result.overview)
    if not headline and statements:
        headline = statements.pop(0)
    features = "".join(statements) + qualitative(result.features)
    issues = [f for f in result.facts if f["id"] not in production and f["value"]]
    alerts = qualitative(result.alerts) or "、".join(f'{f["label"]} {f["value"]} {f["unit"]}' for f in issues)
    findings = [
        dict(candidate_id=key, title=title, detail=text, evidence_ids=ids, reference_count=0)
        for key, title, text, ids in (
            ("quality", "数据关注点", alerts, [f["id"] for f in issues]),
            ("production", "生产特点", features, production),
        ) if text
    ]
    actions = []
    suggestion = qualitative(result.suggestions)
    if findings and suggestion and suggestion.rstrip("。") != "暂无待办":
        actions.append(dict(candidate_id=findings[0]["candidate_id"], title="班组跟进", detail=suggestion))
    return dict(headline=headline, summary="", findings=findings, actions=actions)


class _FindingEvidence(TypedDict):
    candidate_id: str
    evidence_ids: list[str]
    reference_count: int
    title: str
    detail: str


class _DisplayCopy:
    def __init__(self, report_type: str, profile: AnalysisProfile, scope: DisplayScope,
                 context: dict, facts: dict, candidates: dict) -> None:
        self.welding = report_type == "welding"
        self.profile = profile
        self.facts = facts
        self.context = context
        self.business_names = {scope.line_name}
        if profile.id == "comprehensive_production":
            self.business_names.update(facts[key]["label"] for key in candidates.get("C_production", {}).get("evidence_ids", []))
        if profile.id == "cutting_energy":
            self.business_names.update(f'{row["project_name"]}{row["task_count"]}项任务'
                                  for row in context["energy_by_project"])
        pending_count = context.get("unconfirmed_count") if profile.id == "cutting_workshop" else None
        self.pending_phrase = re.compile(
            rf"(?<![\d.,+＋负−-]){pending_count}\s*项(?:待确认任务|未确认任务|任务(?:工时)?(?:尚未|未|待)确认)"
        ) if pending_count else None

    def text(self, text: str, evidence: list[str]) -> str:
        if self.welding:
            return text
        kept = []
        for sentence in analysis_sentences(text):
            plain = self.pending_phrase.sub("", sentence) if self.pending_phrase else sentence
            for name in self.business_names:
                plain = plain.replace(name, "")
            for key in evidence:
                if key == "F020" or (key == "F006" and self.profile.id == "profile_cutting"):
                    plain = plain.replace(str(self.facts[key]["value"]), "")
            if not any(char.isdecimal() for char in plain):
                kept.append(sentence)
        return "".join(kept)

    def finding(self, item: _FindingEvidence, candidate: dict) -> tuple[str, str]:
        context, profile, facts = self.context, self.profile, self.facts
        key = item["candidate_id"]
        ids = item["evidence_ids"]
        title = self.text(item["title"], ids) or candidate.get("title", "")
        detail = self.text(item["detail"], ids)
        if statement := candidate.get("statement"):
            detail = facts[statement]["value"].rstrip("。") + "。" + detail
        elif key == "C_confirmation" and profile.id == "cutting_workshop":
            pending = context["unconfirmed_count"]
            count = context["task_count"]
            if not detail:
                detail = "待确认任务已计入产量，暂未计入工人工时。"
            if not self.pending_phrase or not self.pending_phrase.search(detail):
                detail = f"{count} 项任务中，{count - pending} 项已确认，{pending} 项待确认。" + detail
        if key == "C_energy_quality" and profile.id == "cutting_energy":
            counts = context["energy_coverage"]
            detail = (f'{counts["tasks"]} 项任务中，气耗有记录 {counts["gas"]} 项，'
                      f'电耗有记录 {counts["electricity"]} 项。' + detail)
        if key == "C_production" and profile.id == "profile_cutting" and not candidate.get("statement"):
            detail = f'正常完工 {facts["F007"]["value"]}，异常未完成 {facts["F009"]["value"]}。' + detail
        if len(title) > 48 and candidate:
            detail = title + " " + detail
            title = candidate["title"]
        if candidate.get("required") and "F020" in ids and not detail:
            detail = facts["F020"]["value"]
        return title, detail


def _findings(brief: dict, candidates: dict, copy: _DisplayCopy) -> list[DisplayFinding]:
    profile, facts, context = copy.profile, copy.facts, copy.context
    metrics = {key: metric.id for key, metric in profile.metrics if key in facts}

    def order(item: _FindingEvidence) -> tuple[bool, int]:
        candidate = candidates.get(item["candidate_id"], {})
        # Keep the model's reading order within the three available slots.
        return not candidate.get("required"), -candidate.get("priority", 1) if len(brief["findings"]) > 3 else 0

    findings: list[DisplayFinding] = []
    seen = set()
    for item in sorted(brief.get("findings", []), key=order):
        key = item["candidate_id"]
        candidate = candidates.get(key, {})
        ids = item["evidence_ids"]
        title, detail = copy.finding(item, candidate)
        if (title, detail) in seen and not candidate.get("required"):
            continue
        seen.add((title, detail))
        findings.append(DisplayFinding(candidate_id=key, title=title, detail=detail if title != detail else "",
                             priority=len(findings) + 1, reference_count=item["reference_count"],
                             attention=candidate.get("category") in ("confirmation", "data_quality") or
                             (key == "quality" and bool(ids)), evidence_ids=ids,
                             metric_ids=[metrics[i] for i in ids if i in metrics]))
        if len(findings) == 3:
            break
    if copy.welding and context.get("composition"):
        findings.insert(0, DisplayFinding(candidate_id="composition", title="工艺构成与单位产出",
                                detail=context["composition"], priority=1, reference_count=0, attention=False,
                                evidence_ids=[], metric_ids=[]))
        for idx, finding in enumerate(findings, 1):
            finding.priority = idx
    return findings


def _actions(brief: dict, ranked: dict[str, int], copy: _DisplayCopy) -> list[BriefAction]:
    actions: list[BriefAction] = []
    for action in brief.get("actions", []):
        target = action["candidate_id"]
        if target not in ranked:
            continue
        title, detail = copy.text(action["title"], []), copy.text(action["detail"], [])
        if detail or (title and not copy.welding):
            actions.append(BriefAction(candidate_id=target, title=title or "核对记录", detail=detail or title))
    actions.sort(key=lambda item: ranked[item.candidate_id])
    return actions[:2]


def _notices(scope: DisplayScope, profile: AnalysisProfile, context: dict, facts: dict,
             candidates: dict, ranked: dict[str, int]) -> list[str]:
    notices = []
    if scope.ongoing:
        notices.append("周期未结束")
    if context.get("task_count") == 0 or context.get("current_task_count") == 0:
        notices.append("无任务记录")
    if profile.id == "cutting_energy":
        if context["energy_data_mode"] == "mock":
            notices.append("能耗为模拟数据")
        for channel, name in (("gas", "气耗"), ("electricity", "电耗")):
            if context["task_count"] and not context["energy_coverage"][channel]:
                notices.append(f"{name}无有效记录")
            if count := context["energy_estimates"][channel]:
                notices.append(f"{name}含插值或估算 {count} 项")
    if profile.id == "profile_cutting" and "F021" in facts:
        notices.append(f'采集覆盖率 {facts["F021"]["value"]}')
    for key, candidate in candidates.items():
        if candidate.get("required") and key not in ranked:
            notices.append(facts[candidate["evidence_ids"][0]]["value"])
    return notices


def build_analysis_display(result: AnalysisResult, *, report_type: str, context: dict) -> dict:
    profile = resolve_analysis_profile(report_type, context)
    scope = DisplayScope.model_validate(context["scope"])
    facts = {fact["id"]: fact for fact in result.facts if fact.get("id")}
    cards = _cards(profile, context, facts, scope)
    brief = _welding_brief(result, cards) if report_type == "welding" else result.brief or {}
    candidates = {c["id"]: c for c in context.get("candidates", [])}
    copy = _DisplayCopy(report_type, profile, scope, context, facts, candidates)
    findings = _findings(brief, candidates, copy)
    ranked = {item.candidate_id: item.priority for item in findings}
    actions = _actions(brief, ranked, copy)
    notices = _notices(scope, profile, context, facts, candidates, ranked)
    sentences = analysis_sentences(copy.text(brief.get("headline", result.overview), []))
    summary = "".join(sentences[1:]) or copy.text(brief.get("summary", ""), [])
    headline = next((line for line in [
        *sentences[:1], *analysis_sentences(summary)[:1], *(item.title for item in findings),
    ] if len(line) <= 64), "暂无可用的分析结论")
    comparison = context.get("comparisons", {})
    production_text = ""
    if "current" in comparison:
        production_text = production_comparison(
            comparison, has_previous=scope.comparison_start is not None, ongoing=scope.ongoing,
        )
    return AnalysisDisplay.model_validate(dict(
        production_comparison=production_text,
        profile_id=profile.id, scope=scope, headline=headline,
        summary=summary if summary and summary != headline else "",
        metric_cards=cards, findings=findings, actions=actions, notices=notices,
        data_quality=list(dict.fromkeys(context.get("data_quality", []))),
    )).model_dump(mode="json")
