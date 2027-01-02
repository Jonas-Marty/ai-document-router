"""The owner's agent: its tokens, the file upload and the MCP endpoint (SPEC 6.5b)."""

from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse

from app.config import settings as config
from app.deps import CurrentUserDep, SessionDep
from app.models import AgentToken
from app.schemas import AgentTokenCreated, AgentTokenRead, AgentTokensRead, AgentTokenWrite
from app.services import agent_access, agent_tools, mcp
from app.services.agent_access import Caller
from app.services.errors import AppError, TooLargeError

router = APIRouter()

MAX_MESSAGE_BYTES = 1_000_000


@router.get("/settings/agent-tokens")
def list_agent_tokens(session: SessionDep, user: CurrentUserDep) -> AgentTokensRead:
    return AgentTokensRead(
        mcp_url=f"{config.app_base_url.rstrip('/')}/api/v1/mcp",
        tokens=[_to_read(token) for token in agent_access.list_tokens(session, user.id)],
    )


@router.post("/settings/agent-tokens", status_code=201)
def create_agent_token(
    payload: AgentTokenWrite, session: SessionDep, user: CurrentUserDep
) -> AgentTokenCreated:
    token, secret = agent_access.create_token(
        session, user, payload.name, payload.access, payload.expires_in_days
    )
    return AgentTokenCreated(**_to_read(token).model_dump(), token=secret)


@router.delete("/settings/agent-tokens/{token_id}", status_code=204)
def revoke_agent_token(token_id: str, session: SessionDep, user: CurrentUserDep) -> None:
    agent_access.revoke_token(session, user, token_id)


Authorization = Annotated[str | None, Header()]


def _agent(session: SessionDep, authorization: Authorization = None) -> Caller:
    return agent_access.resolve(session, authorization)


def _uploader(session: SessionDep, authorization: Authorization = None) -> tuple[Caller, str]:
    return agent_access.claim_ticket(session, authorization)


AgentDep = Annotated[Caller, Depends(_agent)]
UploaderDep = Annotated[tuple[Caller, str], Depends(_uploader)]


# Both bodies depend on who is asking, so a stranger is turned away before anything is read.
async def _message_body(request: Request, _caller: AgentDep) -> bytes:
    return await _read_body(request, MAX_MESSAGE_BYTES)


async def _file_body(request: Request, _uploader: UploaderDep) -> bytes:
    return await _read_body(request, config.upload_max_bytes)


async def _read_body(request: Request, limit: int) -> bytes:
    """Counted while it arrives: Content-Length may be missing, or wrong."""
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > limit:
            raise TooLargeError(f"That is more than the limit of {limit // 1_000_000} MB.")
    return bytes(body)


# AUTH: an upload ticket, not the session cookie.
@router.put("/agent/upload", status_code=201)
def upload(
    uploader: UploaderDep, data: Annotated[bytes, Depends(_file_body)], session: SessionDep
) -> dict[str, object]:
    caller, filename = uploader
    return agent_tools.upload(session, caller, filename, data)


# AUTH: an agent token, not the session cookie.
@router.post("/mcp")
def post_mcp(
    request: Request,
    caller: AgentDep,
    body: Annotated[bytes, Depends(_message_body)],
    session: SessionDep,
) -> Response:
    _check_origin(request.headers.get("origin"))
    reply = mcp.handle(agent_tools.Context(session, caller), body, request.headers)
    if reply.body is None:
        return Response(status_code=reply.status)
    return JSONResponse(reply.body, status_code=reply.status)


class ForbiddenOrigin(AppError):
    code = "forbidden_origin"
    status_code = 403


def _check_origin(origin: str | None) -> None:
    """The protocol asks for this against DNS rebinding. Agents send no Origin; a page does."""
    if origin is None:
        return
    base = urlsplit(config.app_base_url)
    if origin not in (f"{base.scheme}://{base.netloc}", *config.cors_origins):
        raise ForbiddenOrigin("Requests from that website aren't accepted.")


def _to_read(token: AgentToken) -> AgentTokenRead:
    return AgentTokenRead.model_validate(token, from_attributes=True)
