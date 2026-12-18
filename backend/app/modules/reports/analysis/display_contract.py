"""Project verified report data into a compact, channel-independent reading order."""
from __future__ import annotations

import re

from app.models.analysis_display import AnalysisDisplay, DisplayScope
from app.models.domain import AnalysisResult
from app.modules.reports.analysis.common import production_comparison
from app.modules.reports.analysis.display import analysis_sentences
from app.modules.reports.analysis.profiles import PROFILES, AnalysisProfile, resolve_analysis_profile

# Capture signs and require complete units. In particular, "m" cannot match
# the prefix of "mm" or the numerator of "m/h".
QUANTITY = re.compile(
    r"((?:[+＋−－﹣负-]\s*)?\d+(?:[.,:]\d+)*)\s*"
    r"(?:(项|次|件|米|m|h|小时)(?!\s*(?:[a-zA-Z/／%％²³]|每)))?"
)
WELDING_PRODUCTION_IDS = {key for key, _ in PROFILES["welding"].metrics}


def _cards(profile: AnalysisProfile, context: dict, facts: dict, scope: DisplayScope) -> list[dict]:
    cards = []
    values = context["metric_values"]
    comparisons = context.get("comparisons", {})
    daily = []
    if scope.report_type == "leadership":
        daily = sorted(context["tables"][0]["rows"], key=lambda row: row["period_start"])
        comparisons = dict(task_change_percent=comparisons.get("task_mom_percent"),
                           cut_length_change_percent=comparisons.get("cut_length_mom_percent"))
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


def _welding_brief(result: AnalysisResult) -> dict:
    production = [fact["id"] for fact in result.facts if fact["id"] in WELDING_PRODUCTION_IDS]
    quality = [fact["id"] for fact in result.facts if fact["id"] not in WELDING_PRODUCTION_IDS and fact["value"]]
    return dict(headline=result.overview, summary="",
                findings=[dict(candidate_id=key, title=title, detail=text, evidence_ids=ids, reference_count=0)
                          for key, title, text, ids in (
                              ("quality", "数据关注点", result.alerts, quality),
                              ("production", "生产特点", result.features, production)) if text],
                actions=[dict(candidate_id="quality" if quality else "production", title="班组跟进",
                              detail=result.suggestions)] if result.suggestions and result.suggestions.rstrip("。") != "暂无待办" else [])


def build_analysis_display(result: AnalysisResult, *, report_type: str, context: dict) -> dict:
    profile = resolve_analysis_profile(report_type, context)
    scope = DisplayScope.model_validate(context["scope"])
    facts = {fact["id"]: fact for fact in result.facts if fact.get("id")}
    cards = _cards(profile, context, facts, scope)
    brief = result.brief or (_welding_brief(result) if report_type == "welding" else {})
    candidates = {c["id"]: c for c in context.get("candidates", [])}
    metrics = {key: metric.id for key, metric in profile.metrics if key in facts}

    def order(item: dict) -> tuple[bool, int]:
        candidate = candidates.get(item["candidate_id"], {})
        # Keep the model's reading order within the three available slots.
        return not candidate.get("required"), -candidate.get("priority", 1) if len(brief["findings"]) > 3 else 0

    # The four-section welding contract allows numbers without placeholders.
    # Do not promote sentences with numbers absent from the report to the summary.
    welding_values: set[tuple[str, str]] = set()
    if report_type == "welding":
        for key, fact in facts.items():
            if key not in WELDING_PRODUCTION_IDS:
                continue
            unit = fact["unit"]
            value = str(fact["value"])
            welding_values.add((value, unit))
            alias = {"m": "米", "h": "小时", "次": "项"}.get(unit)
            if alias:
                welding_values.add((value, alias))

    business_names = {scope.line_name}
    if profile.id == "comprehensive_production":
        business_names.update(facts[key]["label"] for key in candidates.get("C_production", {}).get("evidence_ids", []))
    if profile.id == "cutting_energy":
        business_names.update(f'{row["project_name"]}{row["task_count"]}项任务'
                              for row in context["energy_by_project"])
    pending_count = context.get("unconfirmed_count") if profile.id == "cutting_workshop" else None
    pending_phrase = re.compile(
        rf"(?<![\d.,+＋负−-]){pending_count}\s*项(?:待确认任务|未确认任务|任务(?:工时)?(?:尚未|未|待)确认)"
    ) if pending_count else None

    def display_text(text: str, evidence: list[str], *, production: bool = False) -> str:
        allowed = welding_values if production else set()
        kept = []
        for sentence in analysis_sentences(text):
            plain = pending_phrase.sub("", sentence) if pending_phrase else sentence
            for name in business_names:
                plain = plain.replace(name, "")
            for key in evidence:
                if key == "F020" or (key == "F006" and profile.id == "profile_cutting"):
                    plain = plain.replace(str(facts[key]["value"]), "")
            if set(QUANTITY.findall(plain)) <= allowed:
                kept.append(sentence)
        return "".join(kept)

    findings = []
    seen = set()
    for item in sorted(brief.get("findings", []), key=order):
        key = item["candidate_id"]
        candidate = candidates.get(key, {})
        ids = item["evidence_ids"]
        title = display_text(item["title"], ids) or candidate.get("title", "")
        detail = display_text(item["detail"], ids, production=key == "production")
        if statement := candidate.get("statement"):
            detail = facts[statement]["value"].rstrip("。") + "。" + detail
        elif key == "C_confirmation" and profile.id == "cutting_workshop":
            pending = context["unconfirmed_count"]
            count = context["task_count"]
            if not detail:
                detail = "待确认任务已计入产量，暂未计入工人工时。"
            if not pending_phrase or not pending_phrase.search(detail):
                detail = f"{count} 项任务中，{count - pending} 项已确认，{pending} 项待确认。" + detail
        if key == "C_energy_quality" and profile.id == "cutting_energy":
            counts = context["energy_coverage"]
            detail = (f'{counts["tasks"]} 项任务中，气耗有记录 {counts["gas"]} 项，'
                      f'电耗有记录 {counts["electricity"]} 项。' + detail)
        if key == "C_production" and profile.id == "profile_cutting" and not candidate.get("statement"):
            detail = f'正常完工 {facts["F007"]["value"]}，异常未完成 {facts["F009"]["value"]}。' + detail
        if (key == "production" and profile.id == "welding" and detail and not QUANTITY.search(detail)
                and all(facts.get(i, {}).get("value") is not None for i in ("F001", "F003"))):
            detail = f'本期有 {int(facts["F001"]["value"])} 次焊接作业，涉及 {int(facts["F003"]["value"])} 件工件。' + detail
        if key == "quality" and ids and not detail:
            # Several different quality metrics share 条. A matching count alone
            # cannot identify a category, so use the original labels and counts.
            detail = "、".join(f'{facts[i]["label"]} {facts[i]["value"]} 条' for i in ids)
        if len(title) > 48 and candidate:
            detail = title + " " + detail
            title = candidate["title"]
        if candidate.get("required") and "F020" in ids and not detail:
            detail = facts["F020"]["value"]
        if key in ("quality", "production") and not detail:
            continue
        if (title, detail) in seen and not candidate.get("required"):
            continue
        seen.add((title, detail))
        findings.append(dict(candidate_id=key, title=title, detail=detail if title != detail else "",
                             priority=len(findings) + 1, reference_count=item["reference_count"],
                             attention=candidate.get("category") in ("confirmation", "data_quality") or
                             (key == "quality" and bool(ids)), evidence_ids=ids,
                             metric_ids=[metrics[i] for i in ids if i in metrics]))
        if len(findings) == 3:
            break
    if report_type == "welding" and context.get("composition"):
        findings.insert(0, dict(candidate_id="composition", title="工艺构成与单位产出",
                                detail=context["composition"], priority=1, reference_count=0, attention=False,
                                evidence_ids=[], metric_ids=[]))
        for idx, finding in enumerate(findings, 1):
            finding["priority"] = idx
    ranked = {item["candidate_id"]: item["priority"] for item in findings}
    actions = []
    for action in brief.get("actions", []):
        target = action["candidate_id"]
        if profile.id == "welding" and ranked and target not in ranked:
            target = next(iter(ranked))
        if target not in ranked:
            continue
        title, detail = display_text(action["title"], []), display_text(action["detail"], [])
        if detail or (title and report_type != "welding"):
            actions.append(dict(candidate_id=target, title=title or "核对记录", detail=detail or title))
    actions.sort(key=lambda item: ranked[item["candidate_id"]])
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
    sentences = analysis_sentences(display_text(brief.get("headline") or result.overview, [], production=True))
    summary = "".join(sentences[1:]) or display_text(brief.get("summary", ""), [])
    headline = next((line for line in [
        *sentences[:1], *analysis_sentences(summary)[:1], *(item["title"] for item in findings),
    ] if len(line) <= 64), "暂无可用的分析结论")
    comparison = context.get("comparisons", {})
    production_text = ""
    if "current" in comparison:
        production_text = production_comparison(
            comparison["current"], comparison["previous"] if scope.comparison_start else None, ongoing=scope.ongoing,
        )
    return AnalysisDisplay.model_validate(dict(
        production_comparison=production_text,
        profile_id=profile.id, scope=scope, headline=headline,
        summary=summary if summary and summary != headline else "",
        metric_cards=cards, findings=findings, actions=actions[:2], notices=notices,
        data_quality=list(dict.fromkeys(context.get("data_quality", []))),
    )).model_dump(mode="json")
