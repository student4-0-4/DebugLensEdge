"""Storage ports: what the service needs from any storage backend."""

import json
from collections.abc import Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Final, Protocol, Self, TypeAlias

from debuglens import Event, EventKind, Severity

_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)


def microseconds_since_epoch(value: datetime) -> int:
    """The stored form of an event time: whole microseconds since 1970-01-01 UTC.

    ``value`` must be timezone-aware.
    """
    return (value - _EPOCH) // timedelta(microseconds=1)


def trace_id_of(event: Event) -> str | None:
    """The event's W3C trace id, which the trace index records; None without one."""
    return None if event.correlation is None else event.correlation.trace_id


FAILURE_SEVERITIES: Final = (Severity.WARNING, Severity.ERROR, Severity.CRITICAL)
"""Severities that count as failures for the trace-order hypotheses (ADR-013)."""


class StoreError(Exception):
    """A storage operation failed for a reason the caller can act on."""


class DeviceExistsError(StoreError):
    """The device id is already registered."""


class UnknownDeviceError(StoreError):
    """No device with this id is registered."""


class OperatorExistsError(StoreError):
    """The operator name is already registered."""


class UnknownOperatorError(StoreError):
    """No operator with this name is registered."""


class StoreOutcome(StrEnum):
    """What happened when storing one event."""

    STORED = "stored"
    DUPLICATE = "duplicate"
    CONFLICT = "conflict"


@dataclass(frozen=True, slots=True)
class Device:
    """A registered device. Its token is never stored, only a hash of it."""

    device_id: str
    created_at: datetime
    token_rotated_at: datetime | None
    revoked_at: datetime | None

    @property
    def active(self) -> bool:
        """Whether the device may send events."""
        return self.revoked_at is None


@dataclass(frozen=True, slots=True)
class DeviceSummary:
    """A registered device with what is stored for it."""

    device: Device
    event_count: int
    last_received_at: datetime | None


@dataclass(frozen=True, slots=True)
class DeviceDeletion:
    """What deleting a device deleted with it."""

    events: int
    findings: int
    incidents: int


class Role(StrEnum):
    """What an operator may do (ADR-016); each role can do what the one before it can."""

    VIEWER = "viewer"
    """Reads stored data."""
    RESPONDER = "responder"
    """Also exports Incident Capsules and requests AI analyses."""
    ADMIN = "admin"
    """Also reads the audit log."""


@dataclass(frozen=True, slots=True)
class Operator:
    """A registered operator. Its token is never stored, only a hash of it."""

    name: str
    created_at: datetime
    token_rotated_at: datetime | None
    revoked_at: datetime | None
    role: Role = Role.VIEWER

    @property
    def active(self) -> bool:
        """Whether the operator may sign in."""
        return self.revoked_at is None


class ActorKind(StrEnum):
    """Who did what an audit entry records."""

    OPERATOR = "operator"
    """An operator signed in with their token."""
    HOST = "host"
    """A ``debuglens-api`` command on the API host, named by its operating system account."""
    SYSTEM = "system"
    """DebugLens itself, such as retention."""


@dataclass(frozen=True, slots=True)
class Actor:
    """The operator, host account, or part of DebugLens that acted."""

    kind: ActorKind
    name: str


class AuditAction(StrEnum):
    """What an audit entry records (ADR-016)."""

    DEVICE_REGISTER = "device.register"
    DEVICE_ROTATE_TOKEN = "device.rotate_token"  # noqa: S105 (an action, not a token)
    DEVICE_REVOKE = "device.revoke"
    DEVICE_DELETE = "device.delete"
    OPERATOR_REGISTER = "operator.register"
    OPERATOR_ROTATE_TOKEN = "operator.rotate_token"  # noqa: S105 (an action, not a token)
    OPERATOR_REVOKE = "operator.revoke"
    OPERATOR_SET_ROLE = "operator.set_role"
    CAPSULE_EXPORT = "capsule.export"
    AI_ANALYSIS_REVIEW = "ai_analysis.review"
    """Recorded only when refused: reviewing is not an outflow."""
    AI_ANALYSIS_REQUEST = "ai_analysis.request"
    AUDIT_LOG_READ = "audit_log.read"
    """Recorded only when refused: reads are not recorded."""
    RETENTION_DELETE_EVENTS = "retention.delete_events"
    RETENTION_DELETE_AUDIT_ENTRIES = "retention.delete_audit_entries"


class AuditOutcome(StrEnum):
    """How the recorded action ended."""

    SUCCEEDED = "succeeded"
    DENIED = "denied"
    """Refused because the operator's role lacks the permission."""


class TargetKind(StrEnum):
    """What an audit entry's target is."""

    DEVICE = "device"
    OPERATOR = "operator"
    INCIDENT = "incident"
    EVENTS = "events"
    AUDIT_LOG = "audit_log"


AuditValue: TypeAlias = str | int | bool
"""A value in an audit entry's details."""


@dataclass(frozen=True, slots=True)
class NewAuditEntry:
    """An audit entry to record. Its details never hold tokens or event content."""

    occurred_at: datetime
    actor: Actor
    action: AuditAction
    outcome: AuditOutcome = AuditOutcome.SUCCEEDED
    target_kind: TargetKind | None = None
    target: str | None = None
    details: Mapping[str, AuditValue] = field(default_factory=dict)

    def with_details(self, **details: AuditValue) -> Self:
        """This entry with more details (the storage adapters add counts)."""
        return replace(self, details={**self.details, **details})


@dataclass(frozen=True, slots=True)
class AuditEntry:
    """A recorded audit entry; ``sequence`` grows and is never reused."""

    sequence: int
    occurred_at: datetime
    actor_kind: str
    actor: str
    action: str
    outcome: str
    target_kind: str | None
    target: str | None
    details: dict[str, AuditValue]


@dataclass(frozen=True, slots=True)
class AuditQuery:
    """Which audit entries to list, newest first. Filters compare exactly."""

    limit: int
    before: int | None = None
    """Only entries with a smaller sequence number (the paging cursor)."""
    action: AuditAction | None = None
    actor: str | None = None
    target: str | None = None
    outcome: AuditOutcome | None = None


@dataclass(frozen=True, slots=True)
class AuditPage:
    """One page of audit entries, newest first."""

    entries: list[AuditEntry]
    has_more: bool


def audit_details_json(details: Mapping[str, AuditValue]) -> str:
    """The stored form of an audit entry's details: compact JSON with sorted keys."""
    return json.dumps(dict(details), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def parse_audit_details(text: str) -> dict[str, AuditValue]:
    """The details of a stored audit entry; members that are not scalars are left out."""
    try:
        value: object = json.loads(text)
    except ValueError:
        return {}
    if not isinstance(value, dict):
        return {}
    return {str(key): item for key, item in value.items() if isinstance(item, str | int | bool)}


@dataclass(frozen=True, slots=True)
class EventPosition:
    """Where a page of events ended: the last event's occurrence time and id."""

    occurred_at_us: int
    event_id: str


@dataclass(frozen=True, slots=True)
class EventQuery:
    """Which stored events to list, newest ``occurred_at`` first.

    Attributes:
        device_id: Only events of this device.
        kind: Only events of this kind.
        severities: Only events with one of these severities.
        since_us: Only events that occurred at or after this time (microseconds
            since the Unix epoch).
        until_us: Only events that occurred before this time.
        after: Continue after this position (from the previous page).
        limit: Maximum number of events to return.
    """

    limit: int
    device_id: str | None = None
    kind: EventKind | None = None
    severities: frozenset[Severity] | None = None
    since_us: int | None = None
    until_us: int | None = None
    after: EventPosition | None = None


@dataclass(frozen=True, slots=True)
class StoredEvent:
    """An event as stored: its canonical v1 document and when it was received."""

    document: str
    received_at: datetime
    position: EventPosition


@dataclass(frozen=True, slots=True)
class EventPage:
    """One page of stored events and whether more follow."""

    events: list[StoredEvent]
    has_more: bool


@dataclass(frozen=True, slots=True)
class PendingEvent:
    """A stored event that the detection rules have not evaluated yet."""

    event_id: str
    device_id: str
    occurred_at_us: int
    document: str


@dataclass(frozen=True, slots=True)
class FindingSpan:
    """The time span of a finding's evidence (``occurred_at``, microseconds)."""

    finding_id: str
    first_seen_us: int
    last_seen_us: int


class FindingKind(StrEnum):
    """What produced a finding."""

    RULE = "rule"
    """A detection rule: its conditions held for the evidence (ADR-012)."""

    ANOMALY = "anomaly"
    """An anomaly detector: the evidence deviates from the device's baseline (ADR-019)."""


@dataclass(frozen=True, slots=True)
class NewFinding:
    """A finding to record; its evidence is assigned when it is created."""

    finding_id: str
    rule_id: str
    title: str
    severity: Severity
    device_id: str
    first_seen_us: int
    last_seen_us: int
    created_at: datetime
    kind: FindingKind = FindingKind.RULE


@dataclass(frozen=True, slots=True)
class Finding:
    """What a rule detected on one device, with the time span of its evidence.

    ``title`` and ``severity`` are those of the rule when the finding was
    created; ``event_count`` counts the evidence events still stored.
    """

    finding_id: str
    rule_id: str
    title: str
    severity: Severity
    device_id: str
    first_seen_us: int
    last_seen_us: int
    event_count: int
    created_at: datetime
    updated_at: datetime
    kind: FindingKind = FindingKind.RULE


@dataclass(frozen=True, slots=True)
class FindingQuery:
    """Which findings to list, newest first.

    Attributes:
        limit: Maximum number of findings to return.
        rule_id: Only findings of this rule.
        device_id: Only findings of this device.
        severities: Only findings with one of these severities.
        after: Continue after this finding id (from the previous page).
    """

    limit: int
    rule_id: str | None = None
    device_id: str | None = None
    severities: frozenset[Severity] | None = None
    after: str | None = None


@dataclass(frozen=True, slots=True)
class FindingPage:
    """One page of findings and whether more follow."""

    findings: list[Finding]
    has_more: bool


@dataclass(frozen=True, slots=True)
class RuleActivity:
    """How many findings a rule has, and when the latest one last changed."""

    finding_count: int
    last_finding_at: datetime | None


class ReferenceKind(StrEnum):
    """What a finding's evidence refers to, for correlation (ADR-013)."""

    TRACE = "trace"
    """A W3C trace id (``correlation.trace_id``)."""
    PARENT = "parent"
    """The id of a parent event (``correlation.parent_event_id``)."""


@dataclass(frozen=True, slots=True)
class PendingEvidence:
    """A finding waiting for correlation, with the evidence event it gained.

    ``event_id`` and ``document`` are None when the finding has to be
    correlated again without new evidence (after a device was deleted).
    """

    seq: int
    finding_id: str
    event_id: str | None
    document: str | None


@dataclass(frozen=True, slots=True)
class CorrelatedFinding:
    """What correlation needs to know about a finding."""

    finding_id: str
    device_id: str
    first_seen_us: int
    last_seen_us: int
    incident_id: str | None


@dataclass(frozen=True, slots=True)
class EventSnapshot:
    """The essentials of a stored event, kept with hypotheses that cite it."""

    event_id: str
    device_id: str
    kind: EventKind
    name: str
    severity: Severity
    occurred_at_us: int


@dataclass(frozen=True, slots=True)
class MemberFinding:
    """A finding of an incident, with its earliest evidence event that is still stored."""

    finding_id: str
    rule_id: str
    title: str
    severity: Severity
    device_id: str
    first_seen_us: int
    last_seen_us: int
    first_event: EventSnapshot | None


@dataclass(frozen=True, slots=True)
class IncidentStats:
    """Aggregates over all findings of an incident."""

    severities: frozenset[Severity]
    first_seen_us: int
    last_seen_us: int
    finding_count: int


@dataclass(frozen=True, slots=True)
class IncidentRecord:
    """What correlation stores about an incident."""

    severity: Severity
    first_seen_us: int
    last_seen_us: int
    finding_count: int


@dataclass(frozen=True, slots=True)
class Incident:
    """A group of related findings (ADR-013).

    Attributes:
        incident_id: The incident's id (a UUID that grows with time).
        severity: The highest severity of its findings.
        first_seen_us: ``occurred_at`` of its earliest evidence event.
        last_seen_us: ``occurred_at`` of its latest evidence event.
        finding_count: Number of its findings.
        device_ids: Devices of its findings, ordered by id (at most
            :data:`MAX_LISTED_DEVICES`).
        device_count: Number of devices of its findings.
        titles: Distinct titles of its findings, earliest first (at most
            :data:`MAX_LISTED_TITLES`).
        hypothesis_count: Number of its hypotheses.
        created_at: When the incident was created.
        updated_at: When its findings or hypotheses last changed.
    """

    incident_id: str
    severity: Severity
    first_seen_us: int
    last_seen_us: int
    finding_count: int
    device_ids: tuple[str, ...]
    device_count: int
    titles: tuple[str, ...]
    hypothesis_count: int
    created_at: datetime
    updated_at: datetime


MAX_LISTED_DEVICES: Final = 10
"""Devices named with an incident at most."""

MAX_LISTED_TITLES: Final = 5
"""Finding titles named with an incident at most."""


@dataclass(frozen=True, slots=True)
class IncidentQuery:
    """Which incidents to list, newest first.

    Attributes:
        limit: Maximum number of incidents to return.
        device_id: Only incidents with a finding of this device.
        severities: Only incidents with one of these severities.
        after: Continue after this incident id (from the previous page).
    """

    limit: int
    device_id: str | None = None
    severities: frozenset[Severity] | None = None
    after: str | None = None


@dataclass(frozen=True, slots=True)
class IncidentPage:
    """One page of incidents and whether more follow."""

    incidents: list[Incident]
    has_more: bool


@dataclass(frozen=True, slots=True)
class TraceEvent:
    """A stored event of an incident's traces, with the incident's findings it is evidence of."""

    event: StoredEvent
    finding_ids: tuple[str, ...]


class AnalysisStatus(StrEnum):
    """Where an AI analysis of an incident stands (ADR-015)."""

    PENDING = "pending"
    """Requested, and waiting for the background worker."""
    RUNNING = "running"
    """Sent to the provider, and waiting for its answer."""
    COMPLETED = "completed"
    """Answered with at least one statement that passed the checks."""
    FAILED = "failed"
    """Not answered usably; the analysis says why."""


WAITING_STATUSES: Final = (AnalysisStatus.PENDING, AnalysisStatus.RUNNING)
"""Statuses of analyses that have not ended yet."""

MAX_WAITING_ANALYSES: Final = 20
"""Analyses that may wait (pending or running) at once, across all incidents."""

MAX_KEPT_ANALYSES: Final = 20
"""Analyses kept per incident: the newest."""


class AnalysisRefusal(StrEnum):
    """Why an analysis cannot be recorded."""

    INCIDENT_GONE = "incident_gone"
    """The incident no longer exists."""
    EVIDENCE_GONE = "evidence_gone"
    """An event that the request holds is no longer stored."""
    IN_PROGRESS = "in_progress"
    """The incident already has an analysis that has not ended."""
    QUEUE_FULL = "queue_full"
    """:data:`MAX_WAITING_ANALYSES` analyses are waiting already."""


class AnalysisRefusedError(StoreError):
    """An analysis cannot be recorded; :attr:`reason` says why."""

    def __init__(self, reason: AnalysisRefusal) -> None:
        super().__init__(reason.value)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class NewAnalysis:
    """An AI analysis to record, with the exact request an operator approved.

    Attributes:
        analysis_id: The analysis's id (a UUID that grows with time).
        incident_id: The analyzed incident.
        provider: The provider's name (``ollama`` or ``anthropic``).
        model: The model asked.
        url: Where the request is sent.
        requested_by: The name of the operator who requested it.
        requested_at: When it was requested.
        incident_updated_at: When the incident had last changed at that time.
        request: The exact request body (JSON).
        request_sha256: The SHA-256 digest of ``request`` encoded as UTF-8, in hex.
        labels: What the labels of the request's brief stand for (JSON).
        event_ids: The stored events whose content the request holds.
    """

    analysis_id: str
    incident_id: str
    provider: str
    model: str
    url: str
    requested_by: str
    requested_at: datetime
    incident_updated_at: datetime
    request: str
    request_sha256: str
    labels: str
    event_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Analysis:
    """A recorded AI analysis, without its request and the provider's raw answer.

    ``result`` is the checked answer (JSON) of a completed analysis; ``error``
    says why a failed one failed.
    """

    analysis_id: str
    incident_id: str
    status: AnalysisStatus
    provider: str
    model: str
    url: str
    requested_by: str
    requested_at: datetime
    incident_updated_at: datetime
    request_sha256: str
    request_bytes: int
    started_at: datetime | None
    completed_at: datetime | None
    answered_by: str | None
    result: str | None
    error: str | None


@dataclass(frozen=True, slots=True)
class AnalysisDetail:
    """A recorded AI analysis with its exact request, its labels, and the raw answer."""

    analysis: Analysis
    request: str
    labels: str
    output: str | None


@dataclass(frozen=True, slots=True)
class ClaimedAnalysis:
    """An analysis the worker started: what to send, and what the brief's labels stand for."""

    analysis_id: str
    provider: str
    model: str
    url: str
    request: str
    labels: str
    started_at: datetime


@dataclass(frozen=True, slots=True)
class AnalysisOutcome:
    """How an analysis ended: :attr:`AnalysisStatus.COMPLETED` or :attr:`AnalysisStatus.FAILED`."""

    status: AnalysisStatus
    completed_at: datetime
    answered_by: str | None = None
    output: str | None = None
    result: str | None = None
    error: str | None = None


class DeviceStore(Protocol):
    """Registered devices and the hashes of their tokens.

    The methods that change a device take an optional audit entry, which is
    recorded in the same transaction as the change (ADR-016).
    """

    def add_device(
        self, device_id: str, token_hash: str, now: datetime, *, audit: NewAuditEntry | None = None
    ) -> None:
        """Register a device. Raises :class:`DeviceExistsError`."""
        ...

    def replace_token(
        self, device_id: str, token_hash: str, now: datetime, *, audit: NewAuditEntry | None = None
    ) -> None:
        """Store a new token hash and re-enable the device. Raises :class:`UnknownDeviceError`."""
        ...

    def revoke_device(
        self, device_id: str, now: datetime, *, audit: NewAuditEntry | None = None
    ) -> None:
        """Disable a device's token. Raises :class:`UnknownDeviceError`."""
        ...

    def delete_device(
        self, device_id: str, *, audit: NewAuditEntry | None = None
    ) -> DeviceDeletion:
        """Delete a device, all its events, and its findings; say how many went with it.

        The incidents that its findings belong to are deleted as well; the
        other findings of those incidents are queued for correlation again.
        The AI analyses whose requests hold any of its events are deleted too.
        The audit entry is recorded with the counts of :class:`DeviceDeletion`
        added to its details. Raises :class:`UnknownDeviceError`.
        """
        ...

    def list_devices(self) -> list[Device]:
        """All registered devices, ordered by id."""
        ...

    def device_summaries(self) -> list[DeviceSummary]:
        """All registered devices with their event counts, ordered by id."""
        ...

    def find_active_device(self, token_hash: str) -> Device | None:
        """The active device holding the token with this hash, if any."""
        ...


class OperatorStore(Protocol):
    """Registered operators, their roles, and the hashes of their tokens.

    The methods that change an operator take an optional audit entry, which is
    recorded in the same transaction as the change (ADR-016).
    """

    def add_operator(
        self,
        name: str,
        token_hash: str,
        now: datetime,
        *,
        role: Role = Role.VIEWER,
        audit: NewAuditEntry | None = None,
    ) -> None:
        """Register an operator with a role. Raises :class:`OperatorExistsError`."""
        ...

    def replace_operator_token(
        self, name: str, token_hash: str, now: datetime, *, audit: NewAuditEntry | None = None
    ) -> None:
        """Store a new token hash and re-enable the operator.

        Raises :class:`UnknownOperatorError`.
        """
        ...

    def revoke_operator(
        self, name: str, now: datetime, *, audit: NewAuditEntry | None = None
    ) -> None:
        """Disable an operator's token. Raises :class:`UnknownOperatorError`."""
        ...

    def set_operator_role(
        self, name: str, role: Role, *, audit: NewAuditEntry | None = None
    ) -> Role:
        """Give an operator another role; return the role they had.

        If they already have ``role``, nothing is changed or recorded. The
        audit entry is recorded with ``previous_role`` added to its details.
        Raises :class:`UnknownOperatorError`.
        """
        ...

    def list_operators(self) -> list[Operator]:
        """All registered operators, ordered by name."""
        ...

    def find_active_operator(self, token_hash: str) -> Operator | None:
        """The active operator holding the token with this hash, if any."""
        ...


class EventStore(Protocol):
    """Accepted events, stored once per event id."""

    def store_events(
        self, device_id: str, events: Sequence[Event], received_at: datetime
    ) -> list[StoreOutcome]:
        """Store events of one device atomically; return one outcome per event, in order.

        An event whose id is already stored is a duplicate if it was stored by
        the same device with identical content, and a conflict otherwise. Newly
        stored events are queued for rule evaluation in the same transaction,
        and their trace ids are indexed.
        """
        ...

    def count_events(self, device_id: str | None = None) -> int:
        """Number of stored events, optionally for one device."""
        ...

    def query_events(self, query: EventQuery) -> EventPage:
        """List stored events, newest ``occurred_at`` first (ties: highest event id first)."""
        ...

    def delete_events_received_before(self, kind: EventKind, cutoff: datetime) -> int:
        """Delete events of ``kind`` received before ``cutoff``; return how many.

        Afterwards, the AI analyses whose requests hold an event that is no
        longer stored are deleted too.
        """
        ...


class RuleWork(Protocol):
    """One step of rule evaluation (ADR-012).

    Everything happens in one transaction, and only one evaluator works at a
    time, also across processes. Rule matches are recorded per rule and event;
    findings group matches of one rule and one device.
    """

    def pending_events(self, limit: int) -> list[PendingEvent]:
        """Stored events not yet evaluated, oldest in the queue first."""
        ...

    def record_match(self, rule_id: str, event: PendingEvent) -> None:
        """Record that ``event`` matches the rule (once; repeats are ignored)."""
        ...

    def finding_overlapping(
        self, rule_id: str, device_id: str, start_us: int, end_us: int
    ) -> FindingSpan | None:
        """The rule's latest finding for the device whose span overlaps the time range."""
        ...

    def unassigned_matches(
        self, rule_id: str, device_id: str, start_us: int, end_us: int, limit: int
    ) -> list[tuple[int, str]]:
        """Matches in the time range that belong to no finding, as (time, event id), by time."""
        ...

    def create_finding(self, finding: NewFinding, event_ids: Sequence[str]) -> None:
        """Record a finding with the rule's matches of these events as its evidence.

        The evidence is queued for correlation.
        """
        ...

    def add_to_finding(
        self,
        finding_id: str,
        rule_id: str,
        event_ids: Sequence[str],
        span: tuple[int, int],
        now: datetime,
    ) -> None:
        """Assign the rule's matches of these events to the finding and widen its span.

        The new evidence is queued for correlation.
        """
        ...

    def mark_evaluated(self, event_ids: Sequence[str]) -> None:
        """Remove these events from the evaluation queue."""
        ...

    def baseline_values(
        self, detector_id: str, event: PendingEvent, limit: int, since_us: int | None
    ) -> list[float]:
        """The device's latest readings of the anomaly detector before ``event``, oldest first.

        Readings come before ``event`` by ``occurred_at`` (ties by event id);
        at most ``limit``, and none that occurred before ``since_us`` when set.
        """
        ...

    def record_sample(
        self, detector_id: str, event: PendingEvent, value: float, assessment: str | None
    ) -> None:
        """Record the detector's reading in ``event`` and its assessment (once per event).

        ``assessment`` is the JSON document of the reading's assessment, or
        None while the baseline was too short for a verdict.
        """
        ...


class FindingStore(Protocol):
    """Rule evaluation and the findings it records."""

    def rule_work(self) -> AbstractContextManager[RuleWork]:
        """Start one step of rule evaluation; committed when the block ends without error."""
        ...

    def count_pending_events(self) -> int:
        """Number of stored events waiting for rule evaluation."""
        ...

    def query_findings(self, query: FindingQuery) -> FindingPage:
        """List findings, newest first (by finding id, which grows with time)."""
        ...

    def get_finding(self, finding_id: str) -> Finding | None:
        """The finding with this id, if any."""
        ...

    def finding_evidence(self, finding_id: str, limit: int) -> list[StoredEvent]:
        """The finding's evidence events that are still stored, oldest ``occurred_at`` first."""
        ...

    def rule_activity(self) -> dict[str, RuleActivity]:
        """Finding counts and latest activity per rule id."""
        ...

    def finding_assessments(self, finding_id: str) -> dict[str, str]:
        """The stored assessments of an anomaly finding's evidence, by event id."""
        ...

    def sample_counts(self) -> dict[str, int]:
        """Readings recorded per anomaly detector id."""
        ...

    def count_findings(self, device_id: str | None = None) -> int:
        """Number of findings, optionally for one device."""
        ...


class CorrelationWork(Protocol):
    """One step of correlation (ADR-013).

    Everything happens in one transaction, and only one correlator or rule
    evaluator works at a time, also across processes. Incidents group related
    findings; each finding belongs to at most one incident.
    """

    def pending_evidence(self, limit: int) -> list[PendingEvidence]:
        """Evidence that findings gained and correlation has not handled, oldest first."""
        ...

    def index_trace(self, event_id: str, trace_id: str) -> None:
        """Record the event's trace id in the trace index, unless it is recorded already."""
        ...

    def add_reference(self, finding_id: str, kind: ReferenceKind, value: str) -> None:
        """Record that the finding's evidence refers to a trace or a parent event (once)."""
        ...

    def finding(self, finding_id: str) -> CorrelatedFinding | None:
        """The finding with its span and incident, if it still exists."""
        ...

    def incidents_near(self, device_id: str, start_us: int, end_us: int) -> set[str]:
        """Incidents of the device's findings whose span overlaps the time range."""
        ...

    def linked_incidents(self, finding_id: str) -> set[str]:
        """Incidents of the findings whose evidence is linked to this finding's evidence.

        Evidence is linked when it shares a trace or a parent event, or when
        one evidence event is the parent of the other.
        """
        ...

    def create_incident(self, incident_id: str, now: datetime) -> None:
        """Record a new, still empty incident."""
        ...

    def assign(self, finding_id: str, incident_id: str) -> None:
        """Put the finding into the incident."""
        ...

    def merge(self, survivor: str, merged: Sequence[str]) -> None:
        """Move the findings of the ``merged`` incidents into ``survivor`` and delete them.

        Their ids, and the ids that were aliases of them, become aliases of
        ``survivor``; their AI analyses move to ``survivor``.
        """
        ...

    def incident_stats(self, incident_id: str) -> IncidentStats:
        """Aggregates over all findings of the incident."""
        ...

    def incident_findings(self, incident_id: str, limit: int) -> list[MemberFinding]:
        """The incident's findings, earliest ``first_seen`` first (ties: by id)."""
        ...

    def incident_traces(self, incident_id: str, limit: int) -> list[str]:
        """Trace ids that the evidence of the incident's findings refers to, in id order."""
        ...

    def first_failure(self, trace_id: str, start_us: int, end_us: int) -> EventSnapshot | None:
        """The trace's earliest indexed event of severity warning or higher in the time range."""
        ...

    def trace_evidence(self, incident_id: str, trace_id: str) -> list[tuple[str, EventSnapshot]]:
        """The incident's findings with evidence in the trace, each with its earliest one."""
        ...

    def save_incident(
        self, incident_id: str, record: IncidentRecord, hypotheses: Sequence[str], now: datetime
    ) -> None:
        """Store the incident's aggregates and replace its hypotheses (JSON documents, by rank)."""
        ...

    def mark_correlated(self, seqs: Sequence[int]) -> None:
        """Remove these entries from the correlation queue."""
        ...


class IncidentStore(Protocol):
    """Correlation and the incidents it records (ADR-013)."""

    def correlation_work(self) -> AbstractContextManager[CorrelationWork]:
        """Start one step of correlation; committed when the block ends without error."""
        ...

    def count_pending_evidence(self) -> int:
        """Number of evidence events waiting for correlation."""
        ...

    def query_incidents(self, query: IncidentQuery) -> IncidentPage:
        """List incidents, newest first (by incident id, which grows with time)."""
        ...

    def get_incident(self, incident_id: str) -> Incident | None:
        """The incident with this id, or the one an incident with this id was merged into."""
        ...

    def findings_of_incident(self, incident_id: str, limit: int) -> list[Finding]:
        """The incident's findings, earliest ``first_seen`` first."""
        ...

    def hypotheses_of_incident(self, incident_id: str) -> list[str]:
        """The incident's hypotheses as stored (JSON documents), strongest first."""
        ...

    def stored_events(self, event_ids: Sequence[str]) -> list[StoredEvent]:
        """Those of these events that are still stored, oldest ``occurred_at`` first."""
        ...

    def trace_context(
        self, incident_id: str, start_us: int, end_us: int, trace_limit: int, event_limit: int
    ) -> tuple[list[str], list[TraceEvent]]:
        """The incident's trace ids and the stored events of those traces in the time range.

        Returns:
            At most ``trace_limit`` trace ids in id order, and at most
            ``event_limit`` events of those traces, oldest ``occurred_at`` first.
        """
        ...


class AnalysisStore(Protocol):
    """AI analyses of incidents and the exact requests they were sent with (ADR-015)."""

    def add_analysis(self, analysis: NewAnalysis, *, audit: NewAuditEntry | None = None) -> None:
        """Record a pending analysis, and keep the incident's :data:`MAX_KEPT_ANALYSES` newest.

        The audit entry is recorded in the same transaction, only if the
        analysis is recorded.

        Raises:
            AnalysisRefusedError: If the incident no longer exists, an event
                that the request holds is no longer stored, the incident
                already has an analysis that has not ended, or
                :data:`MAX_WAITING_ANALYSES` analyses are waiting.
        """
        ...

    def analyses_of_incident(self, incident_id: str, limit: int) -> list[Analysis]:
        """The incident's analyses, newest first."""
        ...

    def latest_finished_analysis(self, provider: str, url: str) -> Analysis | None:
        """The provider's latest analysis that was sent to it and has finished, if any."""
        ...

    def get_analysis(self, analysis_id: str) -> AnalysisDetail | None:
        """The analysis with this id, with its request and the raw answer, if any."""
        ...

    def fail_stale_analyses(self, started_before: datetime, error: str, now: datetime) -> int:
        """Mark analyses running since before ``started_before`` as failed; return how many."""
        ...

    def fail_waiting_analyses(self, error: str, now: datetime) -> int:
        """Mark every analysis that has not ended as failed; return how many."""
        ...

    def claim_analysis(self, now: datetime) -> ClaimedAnalysis | None:
        """Start the oldest pending analysis, if any: it is running from ``now``."""
        ...

    def finish_analysis(
        self, analysis_id: str, started_at: datetime, outcome: AnalysisOutcome
    ) -> bool:
        """Record how a running analysis ended.

        Returns:
            False, and changes nothing, if the analysis is no longer running
            from ``started_at`` (it was marked failed as stale meanwhile).
        """
        ...


class AuditStore(Protocol):
    """The audit log (ADR-016): entries are added and listed, never changed.

    Only retention deletes entries, and it records that it did.
    """

    def record_audit(self, entry: NewAuditEntry) -> None:
        """Append an entry to the audit log."""
        ...

    def audit_entries(self, query: AuditQuery) -> AuditPage:
        """List audit entries, newest first (highest sequence number first)."""
        ...

    def delete_audit_entries_before(self, cutoff: datetime, *, audit: NewAuditEntry) -> int:
        """Delete the entries that occurred before ``cutoff``; return how many.

        If any were deleted, ``audit`` is recorded in the same transaction,
        with ``entries`` (how many) added to its details.
        """
        ...


class Store(
    DeviceStore,
    OperatorStore,
    EventStore,
    FindingStore,
    IncidentStore,
    AnalysisStore,
    AuditStore,
    Protocol,
):
    """A storage backend: devices, operators, events, findings, incidents, analyses, audit."""

    def check(self) -> None:
        """Verify that the store can be used. Raises :class:`StoreError`."""
        ...

    def close(self) -> None:
        """Release the backend's resources."""
        ...
