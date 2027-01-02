"""Tokens for the owner's own agent, and the one-time tickets it uploads with (SPEC 6.5b).

A token opens the agent's own routes and nothing else: every other route still wants the
session cookie, so a leaked token cannot read or change settings, or make more tokens.
"""

import hashlib
import secrets
import threading
from dataclasses import dataclass
from datetime import timedelta

from sqlmodel import Session, col, select

from app.models import AgentAccess, AgentToken, AuditAction, User
from app.services import audit, emails, naming
from app.services.audit import Actor
from app.services.errors import (
    AgentAccessDenied,
    AuthenticationRequired,
    NotFoundError,
    ValidationError,
)
from app.services.extraction import extension_of
from app.services.times import to_storage, to_utc_aware, utc_now

TOKEN_PREFIX = "adr_"
MAX_NAME_LENGTH = 60
# last_used_at answers "is this still in use?", so a write per call would be for nothing.
LAST_USED_STEP = timedelta(minutes=1)

TICKET_LIFETIME = timedelta(minutes=10)
# Per user, not per token (a user can make any number of those) and not for the whole instance,
# where one user could use up everyone's.
MAX_TICKETS = 100
# What the analysis can read and the review can show.
UPLOAD_TYPES = (".pdf", ".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", *emails.EMAIL_TYPES)

_LEVELS = list(AgentAccess)


@dataclass(frozen=True)
class Caller:
    """Who is behind a request with an agent token."""

    user: User
    token_id: str
    token_name: str
    access: AgentAccess

    @property
    def actor(self) -> Actor:
        return Actor.from_agent(self.user, self.token_name)


def allows(access: AgentAccess, needed: AgentAccess) -> bool:
    return _LEVELS.index(access) >= _LEVELS.index(needed)


def require(caller: Caller, needed: AgentAccess) -> None:
    if not allows(caller.access, needed):
        raise AgentAccessDenied(
            f'This token has "{caller.access.value}" access; this needs "{needed.value}". '
            "The user can make another token in Settings."
        )


# -- tokens -----------------------------------------------------------------------------


def list_tokens(session: Session, user_id: str) -> list[AgentToken]:
    return list(
        session.exec(
            select(AgentToken)
            .where(AgentToken.user_id == user_id)
            .order_by(col(AgentToken.created_at).desc())
        ).all()
    )


def create_token(
    session: Session, user: User, name: str, access: AgentAccess, expires_in_days: int | None
) -> tuple[AgentToken, str]:
    """Returns the row and the token itself, which is never available again."""
    label = name.strip()
    if not label:
        raise ValidationError("Give the token a name.")
    if len(label) > MAX_NAME_LENGTH:
        raise ValidationError(f"The name must be {MAX_NAME_LENGTH} characters or fewer.")
    now = utc_now()
    secret = TOKEN_PREFIX + secrets.token_urlsafe(32)
    token = AgentToken(
        user_id=user.id,
        name=label,
        token_hash=_hash(secret),
        access=access,
        created_at=to_storage(now),
        expires_at=to_storage(now + timedelta(days=expires_in_days)) if expires_in_days else None,
    )
    session.add(token)
    audit.record(
        session,
        AuditAction.agent_token_created,
        actor=Actor.from_user(user),
        summary=f"Made the agent token '{label}'",
        details={"access": access.value, "expires_in_days": expires_in_days},
    )
    session.commit()
    session.refresh(token)
    return token, secret


def revoke_token(session: Session, user: User, token_id: str) -> None:
    token = session.get(AgentToken, token_id)
    if token is None or token.user_id != user.id:
        raise NotFoundError("That token no longer exists.")
    session.delete(token)
    audit.record(
        session,
        AuditAction.agent_token_revoked,
        actor=Actor.from_user(user),
        summary=f"Revoked the agent token '{token.name}'",
    )
    session.commit()


def resolve(session: Session, authorization: str | None) -> Caller:
    """The caller behind an `Authorization: Bearer` header, or 401."""
    secret = _bearer(authorization)
    token = session.exec(select(AgentToken).where(AgentToken.token_hash == _hash(secret))).first()
    return _caller(session, token)


def _caller(session: Session, token: AgentToken | None) -> Caller:
    user = session.get(User, token.user_id) if token is not None else None
    if token is None or user is None:
        raise AuthenticationRequired("This agent token is not valid.")
    now = utc_now()
    if token.expires_at is not None and to_utc_aware(token.expires_at) <= now:
        raise AuthenticationRequired("This agent token has expired. Make a new one in Settings.")
    caller = Caller(user=user, token_id=token.id, token_name=token.name, access=token.access)
    if token.last_used_at is None or now - to_utc_aware(token.last_used_at) >= LAST_USED_STEP:
        token.last_used_at = to_storage(now)
        session.add(token)
        session.commit()
    return caller


def _bearer(authorization: str | None) -> str:
    scheme, _, value = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not value.strip():
        raise AuthenticationRequired("Send a token as 'Authorization: Bearer …'.")
    return value.strip()


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


# -- upload tickets ---------------------------------------------------------------------


@dataclass(frozen=True)
class Ticket:
    user_id: str
    token_id: str
    filename: str
    expires_at: float


# In memory: there is one worker process, a ticket lives ten minutes, and one lost to a
# restart is simply asked for again.
_tickets: dict[str, Ticket] = {}
_tickets_lock = threading.Lock()


def check_filename(filename: str) -> str:
    name = filename.strip()
    extension = extension_of(name)
    if extension not in UPLOAD_TYPES:
        raise ValidationError(f"Only these file types can be uploaded: {', '.join(UPLOAD_TYPES)}.")
    return naming.validate_stem(name[: -len(extension)]) + name[-len(extension) :]


def issue_ticket(caller: Caller, filename: str) -> str:
    """A secret that uploads one file under this name. It goes into a shell command the agent
    writes, where the token itself would end up in transcripts and shell history."""
    require(caller, AgentAccess.upload)
    name = check_filename(filename)
    secret = "upl_" + secrets.token_urlsafe(32)
    now = utc_now().timestamp()
    with _tickets_lock:
        for key in [key for key, ticket in _tickets.items() if ticket.expires_at <= now]:
            del _tickets[key]
        waiting = sum(ticket.user_id == caller.user.id for ticket in _tickets.values())
        if waiting >= MAX_TICKETS:
            raise ValidationError("Too many uploads are waiting. Use or wait out the open ones.")
        _tickets[_hash(secret)] = Ticket(
            caller.user.id, caller.token_id, name, now + TICKET_LIFETIME.total_seconds()
        )
    return secret


def claim_ticket(session: Session, authorization: str | None) -> tuple[Caller, str]:
    """Who uploads, and the file name. Spent by this, whether or not the upload then works:
    asking for another costs nothing. The token behind it must still be good."""
    key = _hash(_bearer(authorization))
    with _tickets_lock:
        ticket = _tickets.pop(key, None)
    if ticket is None or ticket.expires_at <= utc_now().timestamp():
        raise AuthenticationRequired(
            "This upload link was used already or has expired. Ask for a new one."
        )
    caller = _caller(session, session.get(AgentToken, ticket.token_id))
    require(caller, AgentAccess.upload)
    return caller, ticket.filename
