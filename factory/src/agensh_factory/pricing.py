"""Explicit versioned tariffs, expressed in millionths of one currency per million tokens."""

import math
import re
from decimal import Decimal

from sqlalchemy import func, or_, select

from .models import Price, Usage


def micros(rate):
    value = str(rate)
    if not re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,6})?", value):
        raise ValueError("Rate must be nonnegative with up to six fractional digits")
    return int(Decimal(value) * 1000000)


def publish(
    db, *, provider, model, version, effective_at, currency, input_rate, read_rate, write_rate, output_rate
):
    for name, maximum in [(provider, 64), (model, 120), (version, 64)]:
        if not name or len(name) > maximum or any(c.isspace() for c in name) or name == "unknown":
            raise ValueError("Explicit provider, model and version are required")
    if not re.fullmatch(r"[A-Z]{3}", currency) or not math.isfinite(effective_at) or effective_at < 0:
        raise ValueError("Invalid currency or effective date")
    if db.scalar(
        select(Price.id).where(
            Price.provider == provider,
            Price.model == model,
            or_(Price.version == version, Price.effective_at == effective_at),
        )
    ):
        raise ValueError("Version or effective date already registered")
    row = Price(
        provider=provider,
        model=model,
        version=version,
        currency=currency,
        effective_at=effective_at,
        input_micros=micros(input_rate),
        read_micros=micros(read_rate),
        write_micros=micros(write_rate),
        output_micros=micros(output_rate),
    )
    db.add(row)
    db.flush()
    db.info.pop("price_schedules", None)
    return row


def quote(db, provider, model, at):
    if not provider or not model or model == "unknown":
        return None
    schedules = db.info.setdefault("price_schedules", {})
    key = (provider, model)
    if key not in schedules:
        schedules[key] = [
            (p.effective_at, p.id)
            for p in db.scalars(
                select(Price)
                .where(Price.provider == provider, Price.model == model)
                .order_by(Price.effective_at.desc())
            )
            if (p.provider, p.model) == key
        ]
    return next((rate for start, rate in schedules[key] if start <= at), None)


# The original cached_tokens column defaults to zero. Only an explicit
# counter in the normalized record distinguishes a reported zero from absence.
CACHE_READ_REPORTED = or_(
    Usage.cached_tokens > 0,
    Usage.raw_usage["cached_input_tokens"].as_integer().is_not(None),
)


def estimate(db, scope, measured):
    if not measured:
        return None
    sums = (
        select(
            Usage.price_id,
            func.count(),
            func.sum(Usage.input_tokens),
            func.sum(Usage.cached_tokens),
            func.sum(Usage.cache_creation_tokens),
            func.sum(Usage.output_tokens),
        )
        .join(Price, Price.id == Usage.price_id)
        .where(
            *scope,
            # Missing detail is harmless when its rate is the base rate or
            # when the other component already accounts for all input.
            or_(
                Price.read_micros == Price.input_micros,
                CACHE_READ_REPORTED,
                Usage.input_tokens == func.coalesce(Usage.cache_creation_tokens, 0),
            ),
            or_(
                Price.write_micros == Price.input_micros,
                Usage.cache_creation_tokens.is_not(None),
                Usage.input_tokens == Usage.cached_tokens,
            ),
            Usage.input_tokens.is_not(None),
            Usage.output_tokens.is_not(None),
        )
        .group_by(Usage.price_id)
        .subquery()
    )
    rows = db.execute(
        select(Price, *list(sums.c)[1:])
        .join(sums, sums.c.price_id == Price.id)
        .order_by(Price.provider, Price.model, Price.effective_at)
    )
    estimates = []
    priced = 0
    for price, records, inputs, cached, written, outputs in rows:
        written = int(written or 0)
        atoms = (
            (int(inputs) - int(cached) - written) * price.input_micros
            + int(cached) * price.read_micros
            + written * price.write_micros
            + int(outputs) * price.output_micros
        )
        # Integer arithmetic preserves even tiny amounts without rounding per row.
        whole, fraction = divmod(atoms, 10**12)
        amount = f"{whole}.{fraction:012d}".rstrip("0").rstrip(".")
        estimates.append(
            dict(
                provider=price.provider,
                model=price.model,
                version=price.version,
                records=records,
                effective_at=price.effective_at,
                currency=price.currency,
                amount=amount,
            )
        )
        priced += records
    return dict(priced=priced, unpriced=measured - priced, estimates=estimates) if estimates else None
