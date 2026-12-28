"""Versioned control-plane entities; external payloads are bounded at the API."""

import time
import uuid

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Double,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

PR_DELIVERIES = ("gitea", "github")


def identifier():
    return uuid.uuid4().hex


class Base(DeclarativeBase):
    pass


class Account(Base):
    __tablename__ = "accounts"
    username: Mapped[str] = mapped_column(String(120), primary_key=True)
    password_hash: Mapped[str] = mapped_column(String(512))


class LoginSession(Base):
    __tablename__ = "login_sessions"
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    username: Mapped[str] = mapped_column(String(120), index=True)
    expires_at: Mapped[float] = mapped_column(Double, index=True)


class Membership(Base):
    __tablename__ = "memberships"
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), primary_key=True)
    username: Mapped[str] = mapped_column(ForeignKey("accounts.username"), primary_key=True)
    role: Mapped[str] = mapped_column(String(16))


class Project(Base):
    __tablename__ = "projects"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=identifier)
    name: Mapped[str] = mapped_column(String(120))
    repository: Mapped[str] = mapped_column(Text)
    base_branch: Mapped[str] = mapped_column(String(200), default="main")
    setup: Mapped[list | None] = mapped_column(JSON(none_as_null=True))
    require_pr: Mapped[bool] = mapped_column(Boolean, default=False)
    affected_ci: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    require_product_acceptance: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    github_config: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    checks: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[float] = mapped_column(Double, default=time.time)


class Allocation(Base):
    __tablename__ = "project_allocations"
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), primary_key=True)
    token_limit: Mapped[int] = mapped_column(BigInteger, default=0)
    reservation_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    on_exhaustion: Mapped[str] = mapped_column(String(10), default="pause")
    max_workers: Mapped[int] = mapped_column(Integer, default=0)
    last_dispatch_at: Mapped[float | None] = mapped_column(Double)
    version: Mapped[int] = mapped_column(Integer, default=0)


class AgentPolicy(Base):
    __tablename__ = "agent_policies"
    scope: Mapped[str] = mapped_column(String(32), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    actor: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[float] = mapped_column(Double, default=time.time)
    profiles: Mapped[dict] = mapped_column(JSON)
    rules: Mapped[list] = mapped_column(JSON)
    disabled_models: Mapped[list] = mapped_column(JSON)


class WorkPlan(Base):
    """One requested outcome. Step zero is a read-only analysis, never a delivery."""

    __tablename__ = "work_plans"
    __table_args__ = (
        UniqueConstraint("project_id", "request_key", name="uq_plan_request"),
        Index("ix_plans_project_run_created", "project_id", "run_id", "created_at"),
        Index("ix_plans_state", "state"),
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=identifier)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"))
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id"))
    request_key: Mapped[str] = mapped_column(String(100))
    created_by: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[float] = mapped_column(Double, default=time.time)
    goal: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String(16), default="planning")
    summary: Mapped[str | None] = mapped_column(Text)
    steps: Mapped[list] = mapped_column(JSON, default=list)
    proposal_id: Mapped[str | None] = mapped_column(String(32))
    approved_by: Mapped[str | None] = mapped_column(String(120))
    dispatch_by: Mapped[str | None] = mapped_column(String(120))
    approved_at: Mapped[float | None] = mapped_column(Double)
    blocked_reason: Mapped[str | None] = mapped_column(String(240))


class Task(Base):
    __tablename__ = "tasks"
    __table_args__ = (
        Index("uq_tasks_plan_step", "plan_id", "plan_step", unique=True),
        Index("ix_tasks_project_created_id", "project_id", "created_at", "id"),
        Index("ix_tasks_project_status_created_id", "project_id", "status", "created_at", "id"),
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=identifier)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    agent: Mapped[dict | None] = mapped_column(JSON)
    description: Mapped[str] = mapped_column(Text, default="")
    criteria: Mapped[str] = mapped_column(Text)
    priority: Mapped[str] = mapped_column(String(12), default="normal")
    status: Mapped[str] = mapped_column(String(20), default="backlog", index=True)
    dependencies: Mapped[list] = mapped_column(JSON, default=list)
    # Terminal proof, assigned only while recording a verified acceptance.
    staged_attempt_id: Mapped[str | None] = mapped_column(String(32))
    accepted_attempt_id: Mapped[str | None] = mapped_column(String(32))
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[float] = mapped_column(Double, default=time.time)
    updated_at: Mapped[float] = mapped_column(Double, default=time.time)
    plan_id: Mapped[str | None] = mapped_column(ForeignKey("work_plans.id"))
    plan_step: Mapped[int | None] = mapped_column(Integer)
    plan_dialogue: Mapped[list | None] = mapped_column(JSON)


class QuotaPool(Base):
    __tablename__ = "quota_pools"
    __table_args__ = (UniqueConstraint("project_id", "name", name="uq_quota_pool_name"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=identifier)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"))
    name: Mapped[str] = mapped_column(String(80))
    version: Mapped[int] = mapped_column(Integer)
    token_limit: Mapped[int] = mapped_column(BigInteger)
    reservation_tokens: Mapped[int] = mapped_column(BigInteger)
    max_workers: Mapped[int] = mapped_column(Integer)
    paused: Mapped[bool] = mapped_column(Boolean)
    rules: Mapped[list] = mapped_column(JSON)
    updated_at: Mapped[float] = mapped_column(Double)


class Run(Base):
    __tablename__ = "runs"
    __table_args__ = (
        Index("ix_runs_project_created_id", "project_id", "created_at", "id"),
        Index("ix_runs_delivery_state_project", "delivery", "state", "project_id"),
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=identifier)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    runtime: Mapped[str] = mapped_column(String(16))
    harness: Mapped[str] = mapped_column(String(16), default="codex")
    quota_pool_id: Mapped[str | None] = mapped_column(ForeignKey("quota_pools.id", name="fk_run_pool"))
    mgy_profile: Mapped[str | None] = mapped_column(String(64))
    model: Mapped[str | None] = mapped_column(String(120))
    effort: Mapped[str | None] = mapped_column(String(32))
    workers: Mapped[int] = mapped_column(Integer, default=1)
    timeout: Mapped[int] = mapped_column(Integer, default=300)
    duration: Mapped[int] = mapped_column(Integer, default=3600)
    token_limit: Mapped[int] = mapped_column(BigInteger, default=0)
    reservation_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    on_exhaustion: Mapped[str] = mapped_column(String(10), default="pause")
    checks: Mapped[list] = mapped_column(JSON)
    state: Mapped[str] = mapped_column(String(20), default="draft")
    desired_state: Mapped[str] = mapped_column(String(20), default="draft")
    version: Mapped[int] = mapped_column(Integer, default=1)
    started_at: Mapped[float | None] = mapped_column(Double)
    renewed_at: Mapped[float | None] = mapped_column(Double)
    ended_at: Mapped[float | None] = mapped_column(Double)
    heartbeat_at: Mapped[float | None] = mapped_column(Double)
    reason: Mapped[str | None] = mapped_column(Text)
    preflight: Mapped[dict | None] = mapped_column(JSON)
    setup: Mapped[list | None] = mapped_column(JSON(none_as_null=True))
    workflow: Mapped[str] = mapped_column(String(16), default="manual", server_default="manual")
    auto_recover: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    affected_ci: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    require_product_acceptance: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    delivery: Mapped[str] = mapped_column(String(16), default="local")
    github_config: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    grace_seconds: Mapped[int] = mapped_column(Integer, default=60)
    grace_until: Mapped[float | None] = mapped_column(Double)
    prepare_token: Mapped[str | None] = mapped_column(String(32))
    prepare_until: Mapped[float | None] = mapped_column(Double)
    checkpoint: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[float] = mapped_column(Double, default=time.time)

    @property
    def deadline_at(self):
        anchor = self.renewed_at if self.renewed_at is not None else self.started_at
        return anchor + self.duration if anchor is not None else None


class RunCommand(Base):
    __tablename__ = "run_commands"
    __table_args__ = (UniqueConstraint("run_id", "idempotency_key"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=identifier)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id"), index=True)
    action: Mapped[str] = mapped_column(String(16))
    idempotency_key: Mapped[str] = mapped_column(String(100))
    state: Mapped[str] = mapped_column(String(20), default="pending")
    version: Mapped[int] = mapped_column(Integer)
    actor: Mapped[str] = mapped_column(String(120))
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[float] = mapped_column(Double, default=time.time)
    finished_at: Mapped[float | None] = mapped_column(Double)


class Attempt(Base):
    __tablename__ = "attempts"
    __table_args__ = (
        UniqueConstraint("task_id", "idempotency_key"),
        UniqueConstraint("project_id", "sync_key", name="uq_attempts_source_sync"),
        UniqueConstraint("slot", name="uq_attempts_active_slot"),
        # Reverse index scans support created_at DESC, id DESC after the equality prefix.
        Index("ix_attempts_project_created_id", "project_id", "created_at", "id"),
        Index("ix_attempts_task_created_id", "task_id", "created_at", "id"),
        Index("ix_attempts_project_run_created_id", "project_id", "run_id", "created_at", "id"),
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=identifier)
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    run_id: Mapped[str | None] = mapped_column(ForeignKey("runs.id"), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(100))
    requested_by: Mapped[str | None] = mapped_column(String(120))
    agent_role: Mapped[str | None] = mapped_column(String(32))
    agent_profile: Mapped[dict | None] = mapped_column(JSON)
    routing: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    independent_qa: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    waiting: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    recovery: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    worker_checkpoint: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    flow: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    repair: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    request_version: Mapped[int | None] = mapped_column(Integer)
    reservation_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    slot: Mapped[int | None] = mapped_column(Integer)
    lease_until: Mapped[float | None] = mapped_column(Double)
    received_at: Mapped[float | None] = mapped_column(Double)
    runtime: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    generation: Mapped[str | None] = mapped_column(String(100))
    native_session: Mapped[str | None] = mapped_column(String(120))
    telemetry_offset: Mapped[int] = mapped_column(BigInteger, default=0)
    telemetry_identity: Mapped[str | None] = mapped_column(String(100))
    telemetry_error: Mapped[str | None] = mapped_column(Text)
    workspace: Mapped[str | None] = mapped_column(Text)
    checkout: Mapped[dict | None] = mapped_column(JSON)
    affected_ci: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    branch: Mapped[str | None] = mapped_column(String(100))
    base_sha: Mapped[str | None] = mapped_column(String(64))
    source_sha: Mapped[str | None] = mapped_column(String(64))
    sync_key: Mapped[str | None] = mapped_column(String(100))
    head_sha: Mapped[str | None] = mapped_column(String(64))
    started_at: Mapped[float | None] = mapped_column(Double)
    ended_at: Mapped[float | None] = mapped_column(Double)
    heartbeat_at: Mapped[float | None] = mapped_column(Double)
    checks: Mapped[list] = mapped_column(JSON, default=list)
    review: Mapped[dict | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(Text)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[float] = mapped_column(Double, default=time.time)


class QuotaClaim(Base):
    """One receipt per admitted attempt. The lease and the usage ledger remain authoritative."""

    __tablename__ = "quota_claims"
    attempt_id: Mapped[str] = mapped_column(ForeignKey("attempts.id"), primary_key=True)
    pool_id: Mapped[str] = mapped_column(ForeignKey("quota_pools.id"), index=True)
    generation: Mapped[str] = mapped_column(String(100))
    launched_at: Mapped[float | None] = mapped_column(Double)
    acknowledged_at: Mapped[float | None] = mapped_column(Double)


class ProductReview(Base):
    """Immutable owner observations, keyed by attempt and compare-and-swap version."""

    __tablename__ = "product_reviews"
    attempt_id: Mapped[str] = mapped_column(ForeignKey("attempts.id"), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    revision: Mapped[str] = mapped_column(String(64))
    actor: Mapped[str] = mapped_column(String(120))
    entries: Mapped[list] = mapped_column(JSON)
    created_at: Mapped[float] = mapped_column(Double, default=time.time)


class Lesson(Base):
    """One immutable observation and its project-local activation history."""

    __tablename__ = "lessons"
    __table_args__ = (
        UniqueConstraint("project_id", "revision", name="uq_lessons_project_revision"),
        Index("ix_lessons_scope", "project_id", "status", "kind", "verified_at"),
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=identifier)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"))
    attempt_id: Mapped[str] = mapped_column(ForeignKey("attempts.id"))
    head_sha: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(32))
    check_index: Mapped[int] = mapped_column(Integer)
    observation: Mapped[str] = mapped_column(String(500))
    suite: Mapped[str] = mapped_column(String(64))
    revision: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="proposed")
    created_by: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[float] = mapped_column(Double, default=time.time)
    verified_by: Mapped[str | None] = mapped_column(String(120))
    verified_at: Mapped[float | None] = mapped_column(Double)
    retired_by: Mapped[str | None] = mapped_column(String(120))
    retired_at: Mapped[float | None] = mapped_column(Double)


class LessonUse(Base):
    """Recorded under the receiver lease, once per launch and lesson."""

    __tablename__ = "lesson_uses"
    attempt_id: Mapped[str] = mapped_column(ForeignKey("attempts.id"), primary_key=True)
    lesson_id: Mapped[str] = mapped_column(ForeignKey("lessons.id"), primary_key=True, index=True)
    generation: Mapped[str] = mapped_column(String(100))
    revision: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[float] = mapped_column(Double, default=time.time)


class SessionTrace(Base):
    __tablename__ = "session_traces"
    attempt_id: Mapped[str] = mapped_column(ForeignKey("attempts.id"), primary_key=True)
    generation: Mapped[str] = mapped_column(String(100))
    emitter: Mapped[str | None] = mapped_column(String(40))
    last_seq: Mapped[int] = mapped_column(BigInteger, default=0)
    active_turn: Mapped[int | None] = mapped_column(Integer)
    guard: Mapped[str | None] = mapped_column(String(64))
    last_event_at: Mapped[float | None] = mapped_column(Double)
    activity_at: Mapped[float | None] = mapped_column(Double)
    closed_at: Mapped[float | None] = mapped_column(Double)
    stop_reason: Mapped[str | None] = mapped_column(String(120))


class SessionTurn(Base):
    __tablename__ = "session_turns"
    attempt_id: Mapped[str] = mapped_column(ForeignKey("session_traces.attempt_id"), primary_key=True)
    number: Mapped[int] = mapped_column(Integer, primary_key=True)
    started_at: Mapped[float] = mapped_column(Double)
    ended_at: Mapped[float | None] = mapped_column(Double)
    stop: Mapped[str | None] = mapped_column(String(120))
    tool_calls: Mapped[int] = mapped_column(Integer, default=0)


class Delivery(Base):
    __tablename__ = "deliveries"
    __table_args__ = (
        UniqueConstraint("locked_project", name="uq_delivery_active_integration"),
        UniqueConstraint("run_id", "pull", name="uq_delivery_pull"),
        Index("ix_delivery_queue", "state", "updated_at"),
        Index("ix_delivery_sync", "next_sync_at", "attempt_id"),
        Index("ix_delivery_project", "project_id", "updated_at"),
    )
    attempt_id: Mapped[str] = mapped_column(ForeignKey("attempts.id"), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"))
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id"))
    generation: Mapped[str] = mapped_column(String(100))
    base_sha: Mapped[str] = mapped_column(String(64))
    head_sha: Mapped[str] = mapped_column(String(64))
    issue: Mapped[int | None] = mapped_column(Integer)
    pull: Mapped[int | None] = mapped_column(Integer)
    external: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    next_sync_at: Mapped[float | None] = mapped_column(Double)
    protected_paths: Mapped[list] = mapped_column(JSON, default=list)
    base_checks: Mapped[list] = mapped_column(JSON, default=list)
    state: Mapped[str] = mapped_column(String(24))
    decision: Mapped[dict | None] = mapped_column(JSON)
    receipt: Mapped[dict | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(Text)
    locked_project: Mapped[str | None] = mapped_column(String(32))
    lease_id: Mapped[str | None] = mapped_column(String(32))
    lease_until: Mapped[float | None] = mapped_column(Double)
    created_at: Mapped[float] = mapped_column(Double, default=time.time)
    updated_at: Mapped[float] = mapped_column(Double, default=time.time, onupdate=time.time)


class Artifact(Base):
    """A bounded redacted excerpt, never a client-controlled filesystem path."""

    __tablename__ = "artifacts"
    __table_args__ = (UniqueConstraint("attempt_id", "kind", "position", name="uq_attempt_artifact"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=identifier)
    attempt_id: Mapped[str] = mapped_column(ForeignKey("attempts.id"))
    kind: Mapped[str] = mapped_column(String(16))
    position: Mapped[int] = mapped_column(Integer)
    head_sha: Mapped[str | None] = mapped_column(String(64))
    text: Mapped[str | None] = mapped_column(Text)
    digest: Mapped[str] = mapped_column(String(64))
    size: Mapped[int] = mapped_column(Integer)
    captured_at: Mapped[float] = mapped_column(Double, default=time.time)
    expired_at: Mapped[float | None] = mapped_column(Double)


class Event(Base):
    __tablename__ = "events"
    __table_args__ = (
        UniqueConstraint("project_id", "source_key"),
        Index("ix_events_attempt_timeline", "attempt_id", "created_at", "id"),
        Index("ix_events_project_created_id", "project_id", "created_at", "id"),
        Index("ix_events_project_kind_created", "project_id", "kind", "created_at", "id"),
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=identifier)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    attempt_id: Mapped[str | None] = mapped_column(String(32), index=True)
    source_key: Mapped[str | None] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(64))
    actor: Mapped[str] = mapped_column(String(120))
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[float] = mapped_column(Double, default=time.time, index=True)


class Conflict(Base):
    __tablename__ = "conflicts"
    __table_args__ = (
        Index("uq_conflict_request", "project_id", "request_key", unique=True),
        Index("ix_conflict_claim", "status", "lease_until", "created_at", "id"),
        Index("ix_conflict_page", "project_id", "created_at", "id"),
        Index("ix_conflict_status", "project_id", "status", "created_at", "id"),
    )
    created_at: Mapped[float] = mapped_column(Double, default=time.time)
    version: Mapped[int] = mapped_column(Integer, default=1)
    requested_by: Mapped[str | None] = mapped_column(String(120))
    request_key: Mapped[str | None] = mapped_column(String(100))
    lease_id: Mapped[str | None] = mapped_column(String(32))
    lease_until: Mapped[float | None] = mapped_column(Double)
    tries: Mapped[int] = mapped_column(Integer, default=0)
    path_count: Mapped[int | None] = mapped_column(Integer)
    recheck_of: Mapped[str | None] = mapped_column(String(32), index=True)
    resolution_id: Mapped[str | None] = mapped_column(String(32))
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=identifier)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    base_ref: Mapped[str] = mapped_column(String(200))
    head_ref: Mapped[str] = mapped_column(String(200))
    base_sha: Mapped[str] = mapped_column(String(64))
    head_sha: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(30))
    files: Mapped[list] = mapped_column(JSON, default=list)
    error: Mapped[str | None] = mapped_column(Text)
    owner: Mapped[str | None] = mapped_column(String(120))
    checked_at: Mapped[float] = mapped_column(Double, default=time.time)


class Price(Base):
    __tablename__ = "prices"
    __table_args__ = (
        UniqueConstraint("provider", "model", "effective_at", name="uq_price_start"),
        UniqueConstraint("provider", "model", "version", name="uq_price_version"),
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=identifier)
    provider: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(120))
    version: Mapped[str] = mapped_column(String(64))
    currency: Mapped[str] = mapped_column(String(3))
    effective_at: Mapped[float] = mapped_column(Double)
    input_micros: Mapped[int] = mapped_column(BigInteger)
    read_micros: Mapped[int] = mapped_column(BigInteger)
    write_micros: Mapped[int] = mapped_column(BigInteger)
    output_micros: Mapped[int] = mapped_column(BigInteger)


class Usage(Base):
    __tablename__ = "usage"
    __table_args__ = (
        UniqueConstraint("project_id", "source_key"),
        Index("ix_usage_project_time", "project_id", "created_at", "id"),
        Index("ix_usage_project_run_time", "project_id", "run_id", "created_at", "id"),
        Index("ix_usage_feed", "project_id", "source_id"),
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=identifier)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    attempt_id: Mapped[str | None] = mapped_column(String(32), index=True)
    run_id: Mapped[str | None] = mapped_column(ForeignKey("runs.id"), index=True)
    source_key: Mapped[str] = mapped_column(String(200))
    agent: Mapped[str] = mapped_column(String(120))
    model: Mapped[str] = mapped_column(String(120), default="unknown")
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    cached_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_creation_tokens: Mapped[int | None] = mapped_column(Integer)
    reasoning_tokens: Mapped[int | None] = mapped_column(Integer)
    source_id: Mapped[str | None] = mapped_column(String(100))
    source_position: Mapped[int | None] = mapped_column(BigInteger)
    request_id: Mapped[str | None] = mapped_column(String(100))
    generation: Mapped[str | None] = mapped_column(String(100))
    provider: Mapped[str | None] = mapped_column(String(64))
    raw_usage: Mapped[dict | None] = mapped_column(JSON)
    price_id: Mapped[str | None] = mapped_column(ForeignKey("prices.id", name="fk_usage_price"), index=True)
    final_evaluation: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[float] = mapped_column(Double, default=time.time)


class UsageFeed(Base):
    __tablename__ = "usage_feeds"
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), primary_key=True)
    source_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    identity: Mapped[str | None] = mapped_column(String(100))
    offset: Mapped[int] = mapped_column(BigInteger, default=0)
    line: Mapped[int] = mapped_column(BigInteger, default=0)
    guard: Mapped[str | None] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(24), default="unavailable")
    observed_at: Mapped[float] = mapped_column(Double, default=time.time)
    snapshot: Mapped[dict | None] = mapped_column(JSON)
    attempt_id: Mapped[str | None] = mapped_column(String(32))
    generation: Mapped[str | None] = mapped_column(String(100))
    run_id: Mapped[str | None] = mapped_column(String(32))


class WorkerSnapshot(Base):
    __tablename__ = "worker_snapshot"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    observed_at: Mapped[float] = mapped_column(Double)
    samples: Mapped[dict] = mapped_column(JSON)


class Control(Base):
    __tablename__ = "control"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    paused: Mapped[bool] = mapped_column(Boolean, default=False)
    token_limit: Mapped[int] = mapped_column(Integer, default=0)
    runner_heartbeat: Mapped[float | None] = mapped_column(Double)
    restore_id: Mapped[str | None] = mapped_column(String(32))


def serialize(row):
    if isinstance(row, (Account, LoginSession, Artifact, ProductReview, Lesson, LessonUse)):
        raise TypeError("Private records cannot be serialized")
    return {column.name: getattr(row, column.name) for column in row.__table__.columns}


def public_profile(profile, *, admin=False):
    if not profile:
        return profile
    hidden = {"instructions"} if admin else {"instructions", "mgy_profile"}
    return {key: value for key, value in profile.items() if key not in hidden}


def present(db, row):
    """Project-scoped public data. Raw check output and host details require ownership."""
    result = serialize(row)
    if isinstance(row, Task):
        result.pop("plan_dialogue")
    if isinstance(row, Conflict):
        result.pop("request_key")
        result.pop("lease_id")
    if isinstance(row, Run):
        result["deadline_at"] = row.deadline_at
        if not db.info.get("admin"):
            result.pop("mgy_profile")
        result.pop("prepare_token")
        result.pop("prepare_until")
    if isinstance(row, Attempt):
        if row.flow:
            result["flow"] = {
                k: v for k, v in row.flow.items() if k not in ("feedback", "tester_retry_version")
            }
        result["agent_profile"] = public_profile(row.agent_profile, admin=db.info.get("admin"))
        # Detail uses separately authorized projections. Preserve historical null fields.
        result.update(workspace=None, telemetry_identity=None, affected_ci=None, worker_checkpoint=None)
        # Only the scoped evidence route can disclose check log content.
        result["checks"] = [{**c, "output": ""} for c in row.checks]
    if db.info.get("role") == "owner":
        return result
    for key in ("sync_key", "idempotency_key", "source_key"):
        result.pop(key, None)
    if isinstance(row, Attempt):
        result.pop("worker_checkpoint")
        result["checks"] = [
            {
                "head_sha": check.get("head_sha"),
                "exit_code": check.get("exit_code"),
                "command": [],
                "output": "",
                "restricted": True,
            }
            for check in row.checks
        ]
        for field in ("error", "telemetry_error"):
            if result[field]:
                result[field] = "Private diagnostics available to project owners"
    if isinstance(row, Run):
        result.pop("setup", None)
        result.pop("checks", None)
        if row.preflight:
            result["preflight"] = {
                key: row.preflight.get(key)
                for key in ("ok", "transport", "harness_version", "checks", "at", "github")
                if key in row.preflight
            }
    if isinstance(row, Event):
        result["detail"] = {
            k: v
            for k, v in row.detail.items()
            if k in ("task_id", "run_id", "status", "state", "head_sha", "base_sha", "generation", "version")
        }
    return result
