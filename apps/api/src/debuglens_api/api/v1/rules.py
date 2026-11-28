"""The detection rules that the API evaluates, for signed-in operators; read-only (ADR-012).

Rules, the hypothesis rules that correlation applies (ADR-013), and the anomaly
detectors (ADR-019) come from rule files on the API host
(``DEBUGLENS_API_RULES_DIR``) and cannot be changed over HTTP.
"""

import logging
from datetime import datetime

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field

from debuglens import Severity
from debuglens_api.anomalies.model import AnomalyDetector, Direction, Method
from debuglens_api.api.v1.dependencies import (
    OPERATOR_RESPONSES,
    SignedInOperator,
    store_of,
    store_unavailable,
)
from debuglens_api.rules.model import Operator, RuleSet
from debuglens_api.storage.base import RuleActivity, StoreError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/rules", tags=["rules"])

ConditionValue = str | int | float | bool | list[str | int | float | bool]


class ConditionModel(BaseModel):
    """One condition of a rule; all of a rule's conditions must hold."""

    model_config = ConfigDict(frozen=True)

    field: str = Field(description="Event field, or `attributes.<name>` for an attribute.")
    operator: Operator = Field(description="How the event's value is compared.")
    value: ConditionValue = Field(description="The rule's value; a list for one_of and none_of.")


class RuleModel(BaseModel):
    """A detection rule, as loaded from its rule file."""

    model_config = ConfigDict(frozen=True)

    rule_id: str
    title: str
    description: str | None
    severity: Severity = Field(description="Severity of the findings the rule produces.")
    enabled: bool = Field(description="Disabled rules are listed but not evaluated.")
    threshold: int = Field(description="Matching events of one device needed within the window.")
    window_seconds: int = Field(description="Matching events closer than this are grouped.")
    source: str = Field(description="Name of the rule file.")
    conditions: list[ConditionModel]
    finding_count: int = Field(description="Findings this rule has produced (still stored).")
    last_finding_at: datetime | None = Field(
        description="When one of the rule's findings last changed; null without findings."
    )


class HypothesisRuleModel(BaseModel):
    """A declared relation: one rule's findings can cause another rule's (ADR-013)."""

    model_config = ConfigDict(frozen=True)

    rule_id: str
    title: str
    description: str | None
    cause_rule_id: str = Field(description="The rule whose findings may cause the effect.")
    effect_rule_id: str = Field(description="The rule whose findings may be caused.")
    max_delay_seconds: int = Field(
        description="Longest time from the cause's last evidence event to the effect's first."
    )
    same_device: bool = Field(description="Whether cause and effect must concern one device.")
    source: str = Field(description="Name of the rule file.")


class AnomalyDetectorModel(BaseModel):
    """A statistical anomaly detector, as loaded from its rule file (ADR-019)."""

    model_config = ConfigDict(frozen=True)

    rule_id: str
    title: str
    description: str | None
    severity: Severity = Field(
        description="Severity of the findings: info, notice, or warning, never more."
    )
    enabled: bool = Field(description="Disabled detectors are listed but not evaluated.")
    metric: str = Field(description="The telemetry metric it watches.")
    unit: str | None = Field(description="Only readings in this unit, when set.")
    name: str | None = Field(description="Only events of this name, when set.")
    component: str | None = Field(description="Only events of this source component, when set.")
    method: Method = Field(description="mad (rolling median and MAD) or ewma.")
    baseline_samples: int = Field(description="Latest readings per device in the baseline.")
    min_samples: int = Field(description="Baseline readings needed before any verdict.")
    threshold: float = Field(description="Score above which a reading is anomalous.")
    direction: Direction = Field(description="Which deviations count.")
    min_deviation: float = Field(description="Smallest deviation that can be anomalous.")
    alpha: float | None = Field(description="Smoothing factor of ewma; null for mad.")
    max_age_seconds: int | None = Field(
        description="Baseline readings older than this are left out; null keeps them."
    )
    window_seconds: int = Field(description="Anomalies closer than this form one finding.")
    source: str = Field(description="Name of the rule file.")
    readings: int = Field(description="Readings recorded for its baselines (still stored).")
    finding_count: int = Field(description="Findings it has produced (still stored).")
    last_finding_at: datetime | None = Field(
        description="When one of its findings last changed; null without findings."
    )


class RuleList(BaseModel):
    """The rules the API loaded at startup."""

    model_config = ConfigDict(frozen=True)

    rules_configured: bool = Field(
        description="Whether a rules directory is configured (DEBUGLENS_API_RULES_DIR)."
    )
    rules: list[RuleModel] = Field(description="Every loaded rule, by file and position.")
    hypothesis_rules: list[HypothesisRuleModel] = Field(
        description="Every loaded hypothesis rule, by file and position."
    )
    anomaly_detectors: list[AnomalyDetectorModel] = Field(
        description="Every loaded anomaly detector, by file and position."
    )


@router.get("", summary="List the detection rules", responses=OPERATOR_RESPONSES)
async def list_rules(request: Request, operator: SignedInOperator) -> RuleList:
    """List the rules loaded from the rule files, with their findings, for signed-in operators."""
    rule_set: RuleSet = request.app.state.rules
    try:
        activity = await run_in_threadpool(store_of(request).rule_activity)
        readings = (
            await run_in_threadpool(store_of(request).sample_counts) if rule_set.anomalies else {}
        )
    except StoreError as error:
        raise store_unavailable(error) from error
    logger.info("rules listed", extra={"operator": operator.name, "count": len(rule_set.rules)})
    rules = []
    for rule in rule_set.rules:
        stats = activity.get(rule.rule_id)
        rules.append(
            RuleModel(
                rule_id=rule.rule_id,
                title=rule.title,
                description=rule.description,
                severity=rule.severity,
                enabled=rule.enabled,
                threshold=rule.threshold,
                window_seconds=rule.window_seconds,
                source=rule.source,
                conditions=[
                    ConditionModel(
                        field=condition.field,
                        operator=condition.operator,
                        value=list(condition.value)
                        if isinstance(condition.value, tuple)
                        else condition.value,
                    )
                    for condition in rule.conditions
                ],
                finding_count=0 if stats is None else stats.finding_count,
                last_finding_at=None if stats is None else stats.last_finding_at,
            )
        )
    return RuleList(
        rules_configured=rule_set.directory is not None,
        rules=rules,
        hypothesis_rules=[
            HypothesisRuleModel(
                rule_id=relation.rule_id,
                title=relation.title,
                description=relation.description,
                cause_rule_id=relation.cause,
                effect_rule_id=relation.effect,
                max_delay_seconds=relation.max_delay_seconds,
                same_device=relation.same_device,
                source=relation.source,
            )
            for relation in rule_set.hypotheses
        ],
        anomaly_detectors=[
            _detector(detector, activity.get(detector.rule_id), readings.get(detector.rule_id, 0))
            for detector in rule_set.anomalies
        ],
    )


def _detector(
    detector: AnomalyDetector, stats: RuleActivity | None, readings: int
) -> AnomalyDetectorModel:
    return AnomalyDetectorModel(
        rule_id=detector.rule_id,
        title=detector.title,
        description=detector.description,
        severity=detector.severity,
        enabled=detector.enabled,
        metric=detector.metric,
        unit=detector.unit,
        name=detector.name,
        component=detector.component,
        method=detector.method,
        baseline_samples=detector.baseline_samples,
        min_samples=detector.min_samples,
        threshold=detector.threshold,
        direction=detector.direction,
        min_deviation=detector.min_deviation,
        alpha=detector.alpha if detector.method is Method.EWMA else None,
        max_age_seconds=detector.max_age_seconds,
        window_seconds=detector.window_seconds,
        source=detector.source,
        readings=readings,
        finding_count=0 if stats is None else stats.finding_count,
        last_finding_at=None if stats is None else stats.last_finding_at,
    )
