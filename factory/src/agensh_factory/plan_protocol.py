"""Bounded, non-executable proposals from the final public message only."""

import json
import re
from typing import Annotated

from pydantic import Field, StringConstraints, field_validator, model_validator

from .agents import Role, Strict
from .evidence import excerpt

Text = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, pattern=r"^[^\x00-\x08\x0b-\x1f\x7f]+$")
]


def checked(value):
    if "[redacted]" in value or excerpt(value, len(value)) != value:
        raise ValueError("Do not include credentials or redacted content")
    return value


class Step(Strict):
    title: Text = Field(max_length=180)
    description: Text = Field(max_length=2000)
    criteria: Text = Field(max_length=1500)
    role: Role | None = None
    depends_on: list[int] = Field(default_factory=list, max_length=19)

    @field_validator("title", "description", "criteria")
    @classmethod
    def safe(cls, value):
        return checked(value)


class Proposal(Strict):
    summary: Text = Field(max_length=2000)
    steps: list[Step] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def ordered(self):
        checked(self.summary)
        names = set()
        for position, step in enumerate(self.steps, 1):
            if step.role == "planner":
                raise ValueError("The planner role is reserved for the read-only planning turn")
            name = " ".join(step.title.casefold().split())
            if name in names or "\n" in step.title:
                raise ValueError("Give each task a distinct, single-line title")
            names.add(name)
            # A reference to an earlier position is acyclic by construction.
            deps = step.depends_on
            if len(set(deps)) != len(deps) or any(ref < 1 or ref >= position for ref in deps):
                raise ValueError("Dependencies must be distinct numbers of earlier tasks")
        return self


class Question(Strict):
    question: Text = Field(max_length=2000)


def unique(fields):
    result = dict(fields)
    if len(result) != len(fields):
        raise ValueError("Duplicate key")
    return result


class InvalidReply(ValueError):
    """A model formatting failure, separate from rejected operation or lost lease."""


def parse_reply(text, *, planning):
    text = (text or "").strip()
    if wrapped := re.fullmatch(r"\x60{3}(?:json)?\s*(\{.*\})\s*\x60{3}", text, re.I | re.S):
        text = wrapped[1]
    if not planning and not re.match(r'^\{\s*"question"\s*:', text):
        return None
    try:
        value = json.loads(text, object_pairs_hook=unique)
        if isinstance(value, dict) and "question" in value:
            reply = Question.model_validate(value)
            checked(reply.question)
            return reply
        if planning:
            return Proposal.model_validate(value)
        raise ValueError
    except (ValueError, RecursionError):
        # Validation errors contain the model's original input, which may be sensitive.
        raise InvalidReply(
            "Invalid plan response. Expected a question or an ordered, verifiable task list"
        ) from None
