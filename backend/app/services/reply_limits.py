"""How long a reply each configuration step may be, against its connection's window (SPEC 6.3d).

The connection's context limit is the whole request, prompt and reply; a step's output limit
is the part of it the model may write, thinking included. People mix the two up, so this
puts them side by side with what the step's prompts actually measured, and suggests a higher
output limit when replies keep using all of it and the window has room.
"""

import math
from dataclasses import dataclass
from datetime import timedelta
from typing import Literal

from sqlmodel import Session, col, select

from app.models import AiCall, AiConfiguration, AiEndpoint, AuditAction, ReadingMethod
from app.services import audit, configurations
from app.services.audit import Actor
from app.services.errors import ValidationError
from app.services.times import to_storage, utc_now

Step = Literal["reading", "filing"]

# The calls a step's prompt size is measured from: recent enough to follow edits to the
# prompt, enough of them for a percentile to mean something.
SAMPLE_CALLS = 50
# Below this many calls there is no suggestion: one long document is not a pattern.
MIN_CALLS = 5
# A high percentile rather than the mean, so a long document still fits under the
# suggestion; the app shrinks the reply for the rare longer one anyway (ai.reply_budget).
PROMPT_PERCENTILE = 0.9
RECENT = timedelta(days=7)
# Round numbers people recognise. The suggestion is a ceiling against a model thinking in
# circles, not a target, so it stops at the largest step that fits rather than at "all".
# The last step is not the highest limit allowed: the model's own maximum is unknown here, so
# going past it is left to the person.
SUGGESTION_STEPS = (4096, 8192, 16_384, 32_768)

# What the usage table calls each step's calls.
_FEATURE: dict[Step, str] = {"reading": "extraction", "filing": "filing"}


@dataclass(frozen=True)
class StepLimit:
    configuration_id: str
    configuration_name: str
    is_default: bool
    step: Step
    endpoint_id: str
    model_name: str | None
    output_limit: int
    context_limit: int | None
    # The step's prompts, measured: None until one call has reported usage.
    typical_prompt: int | None
    calls: int
    # Calls in the last RECENT that wrote at least the current output limit.
    ran_out: int
    suggested: int | None


def list_limits(session: Session, user_id: str) -> list[StepLimit]:
    """Every model step of the user's configurations, default first, then by name."""
    endpoints = {
        endpoint.id: endpoint
        for endpoint in session.exec(select(AiEndpoint).where(AiEndpoint.user_id == user_id))
    }
    rows = session.exec(select(AiConfiguration).where(AiConfiguration.user_id == user_id)).all()
    limits: list[StepLimit] = []
    for configuration in sorted(rows, key=lambda c: (not c.is_default, c.name.lower())):
        for step in _model_steps(configuration):
            endpoint = endpoints.get(_endpoint_id(configuration, step) or "")
            if endpoint is not None:
                limits.append(_limit(session, user_id, configuration, step, endpoint))
    return limits


def raise_output_limit(
    session: Session,
    user_id: str,
    configuration_id: str,
    step: Step,
    max_tokens: int,
    *,
    actor: Actor,
) -> AiConfiguration:
    """Set one step's output limit and nothing else, so the one-click raise in Settings does
    not have to send back a whole configuration it never showed."""
    configuration = configurations.get_configuration(session, user_id, configuration_id)
    low, high = configurations.MAX_TOKENS_RANGE
    if not low <= max_tokens <= high:
        raise ValidationError(f"The output limit must be between {low:,} and {high:,}.")
    before = _output_limit(configuration, step)
    if step == "reading":
        configuration.reading_max_tokens = max_tokens
    else:
        configuration.filing_max_tokens = max_tokens
    session.add(configuration)
    audit.record(
        session,
        AuditAction.configuration_updated,
        actor=actor,
        summary=f"Edited the configuration '{configuration.name}'",
        details={
            "changed": {f"{step}_max_tokens": {"from": before, "to": max_tokens}},
        },
    )
    session.commit()
    session.refresh(configuration)
    return configuration


def suggestion(
    output_limit: int,
    context_limit: int | None,
    typical_prompt: int | None,
    calls: int,
    ran_out: int,
) -> int | None:
    """The largest round output limit the window leaves room for, when replies have been
    using all of the current one and that is more than it."""
    if context_limit is None or typical_prompt is None or calls < MIN_CALLS or not ran_out:
        return None
    room = context_limit - typical_prompt
    fitting = [size for size in SUGGESTION_STEPS if size <= room]
    if not fitting or fitting[-1] <= output_limit:
        return None
    return fitting[-1]


def _limit(
    session: Session,
    user_id: str,
    configuration: AiConfiguration,
    step: Step,
    endpoint: AiEndpoint,
) -> StepLimit:
    calls = session.exec(
        select(AiCall)
        .where(
            AiCall.user_id == user_id,
            AiCall.configuration_id == configuration.id,
            AiCall.endpoint_id == endpoint.id,
            AiCall.feature == _FEATURE[step],
            AiCall.failed == 0,
            AiCall.prompt_tokens > 0,
        )
        .order_by(col(AiCall.occurred_at).desc())
        .limit(SAMPLE_CALLS)
    ).all()
    output_limit = _output_limit(configuration, step)
    since = to_storage(utc_now() - RECENT)
    # A call that wrote the whole current limit would have been cut off by it, whatever
    # the limit was then; counting that rather than a stored flag covers calls from before
    # anyone thought to store one.
    ran_out = sum(
        1 for call in calls if call.occurred_at >= since and call.completion_tokens >= output_limit
    )
    typical = _percentile([call.prompt_tokens for call in calls], PROMPT_PERCENTILE)
    return StepLimit(
        configuration_id=configuration.id,
        configuration_name=configuration.name,
        is_default=configuration.is_default,
        step=step,
        endpoint_id=endpoint.id,
        model_name=_model_name(configuration, step),
        output_limit=output_limit,
        context_limit=endpoint.context_limit,
        typical_prompt=typical,
        calls=len(calls),
        ran_out=ran_out,
        suggested=suggestion(output_limit, endpoint.context_limit, typical, len(calls), ran_out),
    )


def _percentile(values: list[int], fraction: float) -> int | None:
    """Nearest-rank: always one of the measured values, never an interpolation of two."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(fraction * len(ordered)) - 1)]


def _model_steps(configuration: AiConfiguration) -> list[Step]:
    # Reading only calls a model when a vision model reads the pages.
    if configuration.reading_method == ReadingMethod.vision:
        return ["reading", "filing"]
    return ["filing"]


def _endpoint_id(configuration: AiConfiguration, step: Step) -> str | None:
    if step == "reading":
        return configuration.reading_endpoint_id
    return configuration.filing_endpoint_id


def _model_name(configuration: AiConfiguration, step: Step) -> str | None:
    if step == "reading":
        return configuration.reading_model_name
    return configuration.filing_model_name


def _output_limit(configuration: AiConfiguration, step: Step) -> int:
    if step == "reading":
        return configuration.reading_max_tokens
    return configuration.filing_max_tokens
