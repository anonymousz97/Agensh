from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .agents import Runtime, TaskAgent
from .gitops import safe_check


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=1, max_length=1000)


class ProjectInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    repository: str = Field(min_length=1, max_length=2000)
    require_pr: bool = False
    affected_ci: bool = Field(default=False, strict=True)
    require_product_acceptance: bool = Field(False, strict=True)
    base_branch: str = Field(default="main", min_length=1, max_length=200)
    checks: list[list[str]] = Field(default_factory=list, max_length=20)

    setup: list[list[str]] | None = Field(default=None, max_length=12)

    @field_validator("checks", "setup")
    @classmethod
    def valid_checks(cls, value):
        return [safe_check(command) for command in value] if value is not None else None

    @field_validator("name", "repository", "base_branch")
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError("Value cannot be blank")
        return value.strip()


class TaskInput(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=20000)
    criteria: str = Field(min_length=1, max_length=10000)
    priority: Literal["low", "normal", "high", "urgent"] = "normal"
    agent: TaskAgent | None = None
    dependencies: list[str] = Field(default_factory=list, max_length=100)

    @field_validator("title", "criteria")
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError("Value cannot be blank")
        return value.strip()


class TaskEdit(TaskInput):
    version: int = Field(ge=1)


class Dispatch(BaseModel):
    expected_base_sha: str | None = Field(default=None, pattern=r"^[0-9a-f]{40}([0-9a-f]{24})?$")
    independent_qa: bool = Field(default=False, strict=True)
    version: int = Field(ge=1)
    runtime: Runtime
    agent_revision: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    run_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    idempotency_key: str = Field(min_length=8, max_length=100)


class Review(BaseModel):
    product_version: int | None = Field(None, ge=1, strict=True)
    head_sha: str = Field(pattern=r"^[0-9a-f]{40,64}$")
    reason: str = Field(min_length=5, max_length=2000)
    confirm_protected: bool = False

    @field_validator("reason")
    @classmethod
    def evidence(cls, value):
        if len(value.strip()) < 5:
            raise ValueError("Provide a review reason")
        return value.strip()


class Rejection(Review):
    revision: bool = Field(default=False, strict=True)
    merged_sha: str | None = Field(default=None, pattern="^[0-9a-f]{40}$")


class ConflictInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=100)
    expected_base: str | None = Field(default=None, pattern=r"^[a-f0-9]{40}([a-f0-9]{24})?$")
    expected_head: str | None = Field(default=None, pattern=r"^[a-f0-9]{40}([a-f0-9]{24})?$")
    base: str = Field(min_length=1, max_length=200)
    head: str = Field(min_length=1, max_length=200)


class ControlInput(BaseModel):
    paused: bool
    token_limit: int = Field(default=0, ge=0, le=2_000_000_000)


class ProjectChecks(BaseModel):
    previous_revision: str | None = Field(None, pattern=r"^[a-f0-9]{64}$")
    require_product_acceptance: bool | None = Field(None, strict=True)
    checks: list[list[str]] = Field(min_length=1, max_length=20)
    affected_ci: bool = Field(default=False, strict=True)

    setup: list[list[str]] | None = Field(default=None, max_length=12)

    @field_validator("checks", "setup")
    @classmethod
    def valid_checks(cls, value):
        return [safe_check(command) for command in value] if value is not None else None
