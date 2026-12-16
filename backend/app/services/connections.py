"""Connections (AI endpoints): storing them, and calling one model on one of them.

SPEC 6.3a. A connection is an OpenAI-compatible server the person named. Which model on
which connection does what is a configuration's business (services/configurations.py);
this module only knows how to reach one, and never tries another on its own.
"""

import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from sqlmodel import Session, select

from app.config import settings as config
from app.models import AiConfiguration, AiEndpoint, AiJsonMode, AiTask, AuditAction
from app.services import ai, audit, crypto, metrics, progress, urls
from app.services.ai import AIUnavailable, PromptTooLong, Unreachable
from app.services.audit import Actor
from app.services.errors import NotFoundError, ValidationError
from app.services.times import utc_now

logger = logging.getLogger(__name__)

_VERBS = {AiTask.extraction: "Reading the document", AiTask.filing: "Choosing a name and folder"}


@dataclass(frozen=True)
class ResolvedStep:
    """A connection and model with the key already decrypted, ready to call."""

    endpoint_name: str
    endpoint_url: str
    api_key: str | None
    model_name: str
    endpoint_id: str | None = None
    timeout_seconds: float = ai.REQUEST_TIMEOUT_SECONDS
    context_limit: int | None = None
    json_mode: AiJsonMode = AiJsonMode.auto
    price_input: float | None = None
    price_output: float | None = None
    currency: str = ai.DEFAULT_CURRENCY

    @classmethod
    def of(cls, endpoint: AiEndpoint, model_name: str) -> "ResolvedStep":
        price = Capabilities.of(endpoint).price_of(model_name)
        return cls(
            endpoint_name=endpoint.name,
            endpoint_url=endpoint.base_url,
            api_key=decrypt_key(endpoint),
            model_name=model_name,
            endpoint_id=endpoint.id,
            timeout_seconds=endpoint.timeout_seconds,
            context_limit=endpoint.context_limit,
            json_mode=endpoint.json_mode,
            price_input=price.price_input_per_million if price else None,
            price_output=price.price_output_per_million if price else None,
            currency=endpoint.currency,
        )

    @property
    def label(self) -> str:
        """How this step is named in a failure message, and on the review screen."""
        return f"{self.endpoint_name} · {self.model_name}"

    def usage(self, meter: ai.UsageMeter, task: AiTask) -> ai.UsageRecorder:
        """A recorder for calls made through this step, carrying what usage is grouped by."""
        return meter.scope(
            task,
            self.label,
            endpoint_id=self.endpoint_id,
            connection=self.endpoint_name,
            model=self.model_name,
            price_input=self.price_input,
            price_output=self.price_output,
            currency=self.currency,
        )


def call_step[T](step: ResolvedStep, call: Callable[[ResolvedStep], T], task: AiTask) -> T:
    """Make one step's call, saying so on the review screen, in the log and in /metrics.

    Exceptions pass through unchanged: what a failure means for the document (wait, or fail
    with the reason) is the caller's decision, never a reason to try somewhere else.
    """
    progress.report(f"{_VERBS.get(task, str(task))} with {step.label}…")
    started = time.monotonic()
    try:
        with progress.using(step.endpoint_id):
            result = call(step)
    except PromptTooLong as exc:
        _observe(task, step, "too_long", started)
        logger.warning("%s via %s not sent: %s", task, step.label, exc.message)
        raise
    except Unreachable as exc:
        _observe(task, step, "unreachable", started)
        logger.warning("%s via %s unreachable: %s", task, step.label, exc.message)
        raise
    except AIUnavailable as exc:
        _observe(task, step, "unavailable", started)
        logger.warning(
            "%s via %s failed after %.1fs: %s",
            task,
            step.label,
            time.monotonic() - started,
            exc.message,
        )
        raise
    except Exception as exc:
        _observe(task, step, "rejected", started)
        # The line that says which model produced the unusable reply -- the exception itself
        # only says what was wrong with it.
        logger.info(
            "%s via %s answered in %.1fs, unusably: %s",
            task,
            step.label,
            time.monotonic() - started,
            getattr(exc, "reason", None) or getattr(exc, "message", None) or exc,
        )
        raise
    _observe(task, step, "ok", started)
    logger.info("%s via %s answered in %.1fs", task, step.label, time.monotonic() - started)
    return result


def _observe(task: AiTask, step: ResolvedStep, outcome: str, started: float) -> None:
    metrics.ai_requests.labels(task, step.label, outcome).inc()
    metrics.ai_request_duration.labels(task, step.label).observe(time.monotonic() - started)


def is_reachable(step: ResolvedStep) -> bool:
    """Whether the connection answers at all (SPEC 6.3a). Any HTTP reply counts: a wrong key
    is a reason for the call to fail with that reason, not for the document to wait."""
    return ai.probe(endpoint_url=step.endpoint_url, api_key=step.api_key)


def decrypt_key(endpoint: AiEndpoint) -> str | None:
    if endpoint.api_key_encrypted is None:
        return None
    return crypto.decrypt(config.secret_key, endpoint.api_key_encrypted)


def get_endpoint(session: Session, user_id: str, endpoint_id: str) -> AiEndpoint:
    """Someone else's endpoint is as missing as a deleted one: 404, not 403, so ids do not
    confirm that an endpoint exists."""
    endpoint = session.get(AiEndpoint, endpoint_id)
    if endpoint is None or endpoint.user_id != user_id:
        raise NotFoundError("That AI endpoint no longer exists.")
    return endpoint


def list_endpoints(session: Session, user_id: str) -> list[AiEndpoint]:
    return list(
        session.exec(
            select(AiEndpoint).where(AiEndpoint.user_id == user_id).order_by(AiEndpoint.name)
        ).all()
    )


# endpoint id -> (checked at, reachable). The header polls every minute from every open tab;
# probing on each would knock on a switched-off computer far more often than it can change.
STATUS_MAX_AGE_SECONDS = 60.0
_status_cache: dict[str, tuple[float, bool]] = {}
_status_lock = threading.Lock()


@dataclass(frozen=True)
class EndpointStatus:
    id: str
    name: str
    reachable: bool


def statuses(session: Session, user_id: str) -> list[EndpointStatus]:
    """Whether each of the user's connections answers, probed in parallel (SPEC 6.4b)."""
    endpoints = list_endpoints(session, user_id)
    now = time.monotonic()
    with _status_lock:
        fresh = {
            endpoint.id: hit[1]
            for endpoint in endpoints
            if (hit := _status_cache.get(endpoint.id)) and now - hit[0] < STATUS_MAX_AGE_SECONDS
        }
    stale = [endpoint for endpoint in endpoints if endpoint.id not in fresh]
    if stale:
        with ThreadPoolExecutor(max_workers=min(len(stale), 8)) as pool:
            answers = pool.map(
                lambda endpoint: ai.probe(
                    endpoint_url=endpoint.base_url, api_key=decrypt_key(endpoint)
                ),
                stale,
            )
            probed = dict(zip((endpoint.id for endpoint in stale), answers, strict=True))
        with _status_lock:
            for endpoint_id, reachable in probed.items():
                _status_cache[endpoint_id] = (time.monotonic(), reachable)
        fresh.update(probed)
    return [
        EndpointStatus(endpoint.id, endpoint.name, fresh[endpoint.id]) for endpoint in endpoints
    ]


def clear_status_cache() -> None:
    """Forget every probe. Used by tests, and after a connection is changed."""
    with _status_lock:
        _status_cache.clear()


def endpoint_in_use(session: Session, endpoint_id: str) -> list[str]:
    """Names of the configurations that use this endpoint for either step."""
    rows = session.exec(
        select(AiConfiguration.name).where(
            (AiConfiguration.reading_endpoint_id == endpoint_id)
            | (AiConfiguration.filing_endpoint_id == endpoint_id)
        )
    ).all()
    return sorted(rows)


def create_endpoint(
    session: Session,
    user_id: str,
    name: str,
    base_url: str,
    api_key: str | None,
    *,
    timeout_seconds: int | None = None,
    capabilities: "Capabilities | None" = None,
    actor: Actor,
) -> AiEndpoint:
    caps = (capabilities or Capabilities()).validated()
    endpoint = AiEndpoint(
        user_id=user_id,
        name=_validate_name(session, user_id, name, endpoint_id=None),
        base_url=validate_endpoint_url(base_url),
        api_key_encrypted=crypto.encrypt(config.secret_key, api_key) if api_key else None,
        timeout_seconds=_validate_timeout(timeout_seconds),
        created_at=utc_now(),
    )
    caps.apply(endpoint)
    session.add(endpoint)
    audit.record(
        session,
        AuditAction.ai_endpoint_created,
        actor=actor,
        summary=f"Added the AI endpoint '{endpoint.name}'",
        # Whether a key was given, never the key: CLAUDE.md rule 5 covers this table too.
        details={
            "name": endpoint.name,
            "base_url": endpoint.base_url,
            "timeout_seconds": endpoint.timeout_seconds,
            **Capabilities.of(endpoint).describe(),
            "api_key_set": endpoint.api_key_encrypted is not None,
        },
    )
    session.commit()
    session.refresh(endpoint)
    return endpoint


def update_endpoint(
    session: Session,
    user_id: str,
    endpoint_id: str,
    name: str,
    base_url: str,
    api_key: str | None,
    *,
    timeout_seconds: int | None = None,
    capabilities: "Capabilities | None" = None,
    actor: Actor,
) -> AiEndpoint:
    """A blank key leaves the stored one alone -- the form is never given it back to resend.
    Capabilities are replaced as given: the form always sends all of them."""
    endpoint = get_endpoint(session, user_id, endpoint_id)
    caps = (capabilities or Capabilities()).validated()
    before: dict[str, object] = {
        "name": endpoint.name,
        "base_url": endpoint.base_url,
        "timeout_seconds": endpoint.timeout_seconds,
        **Capabilities.of(endpoint).describe(),
    }
    endpoint.name = _validate_name(session, user_id, name, endpoint_id=endpoint_id)
    new_url = validate_endpoint_url(base_url)
    urls.require_secret_for_new_url(
        typed_url=new_url,
        saved_url=endpoint.base_url,
        secret_typed=bool(api_key),
        secret_stored=endpoint.api_key_encrypted is not None,
        message=KEY_FOR_NEW_URL,
    )
    endpoint.base_url = new_url
    if timeout_seconds is not None:
        endpoint.timeout_seconds = _validate_timeout(timeout_seconds)
    if api_key:
        endpoint.api_key_encrypted = crypto.encrypt(config.secret_key, api_key)
    caps.apply(endpoint)
    # A new address or key answers differently; the header should not show the old one's state.
    with _status_lock:
        _status_cache.pop(endpoint.id, None)

    session.add(endpoint)
    after: dict[str, object] = {
        "name": endpoint.name,
        "base_url": endpoint.base_url,
        "timeout_seconds": endpoint.timeout_seconds,
        **Capabilities.of(endpoint).describe(),
    }
    audit.record(
        session,
        AuditAction.ai_endpoint_updated,
        actor=actor,
        summary=f"Edited the AI endpoint '{endpoint.name}'",
        details={
            "changed": {
                field: {"from": before[field], "to": after[field]}
                for field in before
                if before[field] != after[field]
            },
            # That it changed, and nothing else about it (rule 5).
            "api_key_changed": bool(api_key),
        },
    )
    session.commit()
    session.refresh(endpoint)
    return endpoint


MIN_CONTEXT_LIMIT = 1024
MAX_CONTEXT_LIMIT = 2_000_000
MAX_PRICE_PER_MILLION = 10_000.0


@dataclass(frozen=True)
class ModelPrice:
    """What one model on a connection costs per million tokens. One side may be missing: a
    provider that bills only output is a real thing."""

    model_name: str
    price_input_per_million: float | None = None
    price_output_per_million: float | None = None

    def describe(self) -> dict[str, object]:
        return {
            "model_name": self.model_name,
            "price_input_per_million": self.price_input_per_million,
            "price_output_per_million": self.price_output_per_million,
        }


def _price_or_none(value: object) -> float | None:
    return float(value) if isinstance(value, int | float) else None


@dataclass(frozen=True)
class Capabilities:
    """What a connection's server can take and what its models cost (SPEC 6.3b). Not secrets."""

    context_limit: int | None = None
    json_mode: AiJsonMode = AiJsonMode.auto
    model_prices: tuple[ModelPrice, ...] = ()
    # What the prices are in. One per connection: a provider bills in one currency.
    currency: str = ai.DEFAULT_CURRENCY

    @classmethod
    def of(cls, endpoint: AiEndpoint) -> "Capabilities":
        return cls(
            currency=endpoint.currency,
            context_limit=endpoint.context_limit,
            json_mode=endpoint.json_mode,
            model_prices=tuple(
                ModelPrice(
                    model_name=str(entry.get("model_name", "")),
                    price_input_per_million=_price_or_none(entry.get("price_input_per_million")),
                    price_output_per_million=_price_or_none(entry.get("price_output_per_million")),
                )
                for entry in endpoint.model_prices or []
            ),
        )

    def price_of(self, model_name: str) -> ModelPrice | None:
        return next((p for p in self.model_prices if p.model_name == model_name), None)

    def validated(self) -> "Capabilities":
        limit = self.context_limit
        if limit is not None and not MIN_CONTEXT_LIMIT <= limit <= MAX_CONTEXT_LIMIT:
            raise ValidationError(
                f"The context limit must be between {MIN_CONTEXT_LIMIT:,} and "
                f"{MAX_CONTEXT_LIMIT:,} tokens, or left empty."
            )
        prices: list[ModelPrice] = []
        seen: set[str] = set()
        for entry in self.model_prices:
            name = entry.model_name.strip()
            if not name:
                raise ValidationError("Each price needs the model it is for.")
            if name in seen:
                raise ValidationError(f"The model '{name}' has more than one price.")
            seen.add(name)
            sides = (entry.price_input_per_million, entry.price_output_per_million)
            if all(price is None for price in sides):
                raise ValidationError(f"Enter at least one price for '{name}', or remove it.")
            for price in sides:
                if price is not None and not 0 <= price <= MAX_PRICE_PER_MILLION:
                    raise ValidationError(
                        f"A price per million tokens must be between 0 and "
                        f"{MAX_PRICE_PER_MILLION:,.0f}, or left empty."
                    )
            prices.append(
                ModelPrice(name, entry.price_input_per_million, entry.price_output_per_million)
            )
        if self.currency not in ai.CURRENCIES:
            raise ValidationError(f"Choose the currency from {', '.join(ai.CURRENCIES)}.")
        return Capabilities(self.context_limit, self.json_mode, tuple(prices), self.currency)

    def apply(self, endpoint: AiEndpoint) -> None:
        endpoint.context_limit = self.context_limit
        endpoint.json_mode = self.json_mode
        endpoint.currency = self.currency
        endpoint.model_prices = [price.describe() for price in self.model_prices]

    def describe(self) -> dict[str, object]:
        """For audit details; plain values so the JSON column takes them."""
        return {
            "context_limit": self.context_limit,
            "json_mode": str(self.json_mode),
            "model_prices": [price.describe() for price in self.model_prices],
            "currency": self.currency,
        }


MIN_TIMEOUT_SECONDS = 10
MAX_TIMEOUT_SECONDS = 900
DEFAULT_TIMEOUT_SECONDS = 120


def _validate_timeout(value: int | None) -> int:
    if value is None:
        return DEFAULT_TIMEOUT_SECONDS
    if not MIN_TIMEOUT_SECONDS <= value <= MAX_TIMEOUT_SECONDS:
        raise ValidationError(
            f"The reply timeout must be between {MIN_TIMEOUT_SECONDS} and "
            f"{MAX_TIMEOUT_SECONDS} seconds."
        )
    return value


def delete_endpoint(session: Session, user_id: str, endpoint_id: str, *, actor: Actor) -> None:
    """Refused while a configuration still uses it, rather than leaving that one broken."""
    endpoint = get_endpoint(session, user_id, endpoint_id)
    in_use = endpoint_in_use(session, endpoint_id)
    if in_use:
        names = ", ".join(f"'{name}'" for name in in_use)
        raise ValidationError(
            f"'{endpoint.name}' is still used by the configuration {names}. "
            "Change or delete that first."
        )

    session.delete(endpoint)
    audit.record(
        session,
        AuditAction.ai_endpoint_deleted,
        actor=actor,
        summary=f"Removed the AI endpoint '{endpoint.name}'",
        details={"name": endpoint.name, "base_url": endpoint.base_url},
    )
    session.commit()


def list_models(
    session: Session, user_id: str, base_url: str, api_key: str | None, endpoint_id: str | None
) -> list[str]:
    """Models offered by an endpoint, saved or still being typed into the add form.

    The URL comes from the request rather than the database so the button works before the
    endpoint is saved -- which is the point, since it is how you find out the URL is wrong.
    """
    url = validate_endpoint_url(base_url)
    key = (api_key or "").strip()
    if not key and endpoint_id is not None:
        endpoint = get_endpoint(session, user_id, endpoint_id)
        urls.require_secret_for_new_url(
            typed_url=url,
            saved_url=endpoint.base_url,
            secret_typed=False,
            secret_stored=endpoint.api_key_encrypted is not None,
            message=KEY_FOR_NEW_URL,
        )
        key = decrypt_key(endpoint) or ""

    return ai.list_models(endpoint_url=url, api_key=key or None)


KEY_FOR_NEW_URL = "Enter the API key again for a different endpoint URL."


def validate_endpoint_url(url: str) -> str:
    """https anywhere, http only on a private host: the key travels on this connection."""
    return urls.validate_service_url(url, "Endpoint URL")


def _validate_name(session: Session, user_id: str, name: str, *, endpoint_id: str | None) -> str:
    trimmed = name.strip()
    if not trimmed:
        raise ValidationError("Give the endpoint a name so you can tell it apart from the others.")

    clash = session.exec(
        select(AiEndpoint).where(AiEndpoint.user_id == user_id, AiEndpoint.name == trimmed)
    ).first()
    if clash is not None and clash.id != endpoint_id:
        raise ValidationError(f"There is already an endpoint called '{trimmed}'.")
    return trimmed
