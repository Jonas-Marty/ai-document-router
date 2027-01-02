"""Tests for proposal generation and, mostly, for rejecting bad model output.

SPEC 6.3: a proposal is either fully valid or it is a failure with a reason. A half-valid
proposal is worse than none, because it lands in the form pre-filled and pre-trusted.
"""

import json
from typing import Any

import httpx
import pytest

from app.schemas import UsageSummaryRead
from app.services import ai, naming
from app.services.ai import AIUnavailable, ProposalRejected, request_proposal

ROOTS = ["/Documents", "/Archive"]

VALID_REPLY = {
    "reasoning_text": "Invoice header shows Swisscom, dated 21.08.2026.",
    "document_date": "2026-08-21",
    "sender": "Swisscom",
    "account": None,
    "title": "Rechnung",
    "period": "August 2026",
    "number": "1234567",
    "target_folder_path": "/Documents/Finance/2026",
    "confidence_score": 0.91,
}
VALID_NAME = "2026.08.21 Swisscom Rechnung August 2026 1234567"


def completion(reply: dict[str, Any] | str) -> dict[str, Any]:
    content = reply if isinstance(reply, str) else json.dumps(reply)
    return {"choices": [{"message": {"content": content}}]}


def call(
    reply: dict[str, Any] | str,
    roots: list[str] | None = None,
    choices: list[str] | None = None,
) -> ai.Proposal:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=completion(reply))

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        return request_proposal(
            endpoint_url="https://ai.example.com/v1",
            model_name="gpt-4o",
            api_key="k",
            prompt="p",
            allowed_roots=ROOTS if roots is None else roots,
            client=client,
            folder_choices=choices,
        )


class TestValidReply:
    def test_parses_every_field(self) -> None:
        proposal = call(VALID_REPLY)

        assert proposal.suggested_name == VALID_NAME
        assert proposal.fields is not None
        assert (proposal.fields.sender, proposal.fields.account) == ("Swisscom", None)
        assert proposal.target_folder_path == "/Documents/Finance/2026"
        assert proposal.document_date is not None
        assert proposal.document_date.isoformat() == "2026-08-21"
        assert proposal.confidence_score == 0.91
        assert proposal.model_name == "gpt-4o"

    def test_accepts_a_null_date_and_names_without_it(self) -> None:
        proposal = call({**VALID_REPLY, "document_date": None})
        assert proposal.document_date is None
        assert proposal.suggested_name == "Swisscom Rechnung August 2026 1234567"

    @pytest.mark.parametrize("value", [None, "", "null", "N/A", "none", "  "])
    def test_an_optional_field_saying_none_is_left_out(self, value: object) -> None:
        proposal = call({**VALID_REPLY, "number": value})
        assert proposal.fields is not None and proposal.fields.number is None
        assert proposal.suggested_name == "2026.08.21 Swisscom Rechnung August 2026"

    def test_a_number_given_as_a_json_number_is_kept(self) -> None:
        proposal = call({**VALID_REPLY, "number": 9291491})
        assert proposal.suggested_name.endswith(" 9291491")

    def test_trailing_dots_and_dashes_are_trimmed_off_a_field(self) -> None:
        """ "Rechnung Nr." is a good answer; the name it ends would only fail for its dot."""
        proposal = call({**VALID_REPLY, "title": "Rechnung Nr.", "period": None, "number": None})
        assert proposal.suggested_name == "2026.08.21 Swisscom Rechnung Nr"

    @pytest.mark.parametrize("value", ["null", "none", "None", "N/A", "n/a", "-", "  "])
    def test_treats_nullish_strings_as_no_date(self, value: str) -> None:
        """Smaller models routinely emit the *string* "null" rather than JSON null.
        Observed from llama3.1 against real documents; failing the whole proposal over it
        would discard an otherwise perfectly good filename and folder."""
        assert call({**VALID_REPLY, "document_date": value}).document_date is None

    def test_clamps_confidence_rather_than_rejecting(self) -> None:
        # SPEC 6.3 says clamp: a model saying 1.2 is confident, not broken.
        assert call({**VALID_REPLY, "confidence_score": 1.2}).confidence_score == 1.0
        assert call({**VALID_REPLY, "confidence_score": -0.5}).confidence_score == 0.0

    def test_normalizes_the_folder_path(self) -> None:
        proposal = call({**VALID_REPLY, "target_folder_path": "/Documents//Finance/"})

        assert proposal.target_folder_path == "/Documents/Finance"


class TestRejectsBadOutput:
    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("sender", ""),
            ("sender", None),
            ("sender", "null"),
            ("title", "   "),
            ("title", ["Rechnung"]),
            ("title", "Rechnung 01/2026"),
            ("account", "CH33|0070"),
            ("period", "x" * 201),
            ("number", "12\x0034"),
        ],
        ids=lambda v: f"{v!r}"[:40],
    )
    def test_rejects_bad_fields_naming_them(self, field: str, value: object) -> None:
        with pytest.raises(ProposalRejected, match="field|name"):
            call({**VALID_REPLY, field: value})

    def test_rejects_a_name_carrying_an_extension(self) -> None:
        """The real extension is carried from the source file; accepting one here would
        produce 'invoice.pdf.pdf' after the move."""
        with pytest.raises(ProposalRejected, match="extension"):
            call({**VALID_REPLY, "period": None, "number": "invoice.pdf"})

    def test_allows_dots_used_as_date_separators(self) -> None:
        """'YYYY.MM.DD Sender ...' and printed periods are full of dots that are not an
        extension."""
        reply = {**VALID_REPLY, "period": "01.01.2026 - 31.01.2026", "number": "9004761"}
        assert call(reply).suggested_name.endswith("01.01.2026 - 31.01.2026 9004761")

    def test_a_single_date_is_a_period(self) -> None:
        """A dentist's bill covers the day of the treatment, not a range."""
        reply = {**VALID_REPLY, "sender": "Zahnarzt", "period": "14.07.2026", "number": None}
        assert call(reply).suggested_name == "2026.08.21 Zahnarzt Rechnung 14.07.2026"

    @pytest.mark.parametrize("prompt", [ai.SYSTEM_PROMPT, ai.FIELDS_SYSTEM_PROMPT])
    def test_both_prompts_ask_for_a_single_date_where_there_is_no_range(self, prompt: str) -> None:
        line = next(line for line in prompt.splitlines() if line.startswith("- period:"))
        assert "(01.09.2026 - 30.09.2026)" in line
        assert "one date" in line and "(14.09.2026)" in line

    @pytest.mark.parametrize(
        "folder",
        ["/etc/passwd", "/Secret/x", "relative/path", "", "/DocumentsSecret/x"],
        ids=lambda v: f"folder={v!r}",
    )
    def test_rejects_folders_outside_the_allowed_roots(self, folder: str) -> None:
        with pytest.raises(ProposalRejected):
            call({**VALID_REPLY, "target_folder_path": folder})

    def test_rejects_traversal_in_the_folder(self) -> None:
        with pytest.raises(ProposalRejected):
            call({**VALID_REPLY, "target_folder_path": "/Documents/../etc"})

    def test_rejects_a_folder_missing_from_the_list(self) -> None:
        """The prompt shows names only, so a misread tree reads as an invented folder: inside
        the roots, but nowhere on the server."""
        choices = ["/Documents", "/Documents/Finance", "/Documents/Finance/2026"]

        with pytest.raises(ProposalRejected, match="not in your folder list"):
            call({**VALID_REPLY, "target_folder_path": "/Documents/2026"}, choices=choices)

    @pytest.mark.parametrize(
        ("target", "new", "expected"),
        [
            ("/Documents/Bank", "2026", "/Documents/Bank/2026"),
            ("Bank", " 2026 ", "/Documents/Bank/2026"),
            ("/Documents", "Rega/2026", "/Documents/Rega/2026"),
            # An existing folder, named again or in other capitals.
            ("/Documents/Bank", "2025", "/Documents/Bank/2025"),
            ("/Documents/Bank/2025", "2025", "/Documents/Bank/2025"),
            ("/Documents", "bank/2026", "/Documents/Bank/2026"),
            # The sibling year chosen instead of the parent, and the path written whole.
            ("/Documents/Bank/2025", "2026", "/Documents/Bank/2026"),
            ("/Documents/Bank", "/Documents/Bank/2026", "/Documents/Bank/2026"),
            ("/Documents/Bank/2025", "/Documents/Bank/2026", "/Documents/Bank/2026"),
            ("/Documents/Bank", "/documents/bank/2026", "/Documents/Bank/2026"),
            ("/Documents/Bank", "/documents/bank/2025", "/Documents/Bank/2025"),
            ("/Documents/Bank/2026", None, "/Documents/Bank/2026"),
            ("/Documents/Bank", None, "/Documents/Bank"),
            ("/Documents/Bank", "null", "/Documents/Bank"),
            ("/Documents/Bank", "", "/Documents/Bank"),
        ],
    )
    def test_a_new_folder_is_proposed_inside_an_existing_one(
        self, target: str, new: str | None, expected: str
    ) -> None:
        choices = [
            "/Documents",
            "/Documents/Bank",
            "/Documents/Bank/2024",
            "/Documents/Bank/2025",
        ]
        reply = {**VALID_REPLY, "target_folder_path": target, "new_subfolder": new}

        assert call(reply, choices=choices).target_folder_path == expected

    @pytest.mark.parametrize("new", ["..", "../../etc", "a:b", "x" * 101, "a/b/c/d"])
    def test_rejects_an_unusable_new_folder(self, new: str) -> None:
        reply = {**VALID_REPLY, "target_folder_path": "/Documents", "new_subfolder": new}

        with pytest.raises(ProposalRejected, match="new folder"):
            call(reply, choices=["/Documents"])

    @pytest.mark.parametrize("folder", ["2026", "/2026", "Finance/2026", "/Finance/2026"])
    def test_completes_the_tail_of_a_listed_folder(self, folder: str) -> None:
        choices = ["/Documents", "/Documents/Finance", "/Documents/Finance/2026"]

        proposal = call({**VALID_REPLY, "target_folder_path": folder}, choices=choices)

        assert proposal.target_folder_path == "/Documents/Finance/2026"

    def test_rejects_a_tail_that_matches_more_than_one_folder(self) -> None:
        choices = ["/Documents/Finance/2026", "/Documents/Steuern/2026"]

        with pytest.raises(ProposalRejected, match="not in your folder list"):
            call({**VALID_REPLY, "target_folder_path": "2026"}, choices=choices)

    def test_a_tail_matches_whole_folder_names_only(self) -> None:
        choices = ["/Documents/Finance/2026"]

        with pytest.raises(ProposalRejected, match="not in your folder list"):
            call({**VALID_REPLY, "target_folder_path": "/026"}, choices=choices)

    @pytest.mark.parametrize("date", ["21.08.2026", "not-a-date", "2026-13-45", 20260821])
    def test_rejects_unparseable_dates(self, date: object) -> None:
        with pytest.raises(ProposalRejected):
            call({**VALID_REPLY, "document_date": date})

    @pytest.mark.parametrize("score", ["high", None, True])
    def test_rejects_non_numeric_confidence(self, score: object) -> None:
        with pytest.raises(ProposalRejected):
            call({**VALID_REPLY, "confidence_score": score})

    def test_accepts_json_wrapped_in_a_code_fence(self) -> None:
        """Without response_format the model formats the reply its own way, and a markdown
        fence is the usual one. Rejecting it would fail a proposal that is entirely correct."""
        fenced = f"```json\n{json.dumps(VALID_REPLY)}\n```"

        assert call(fenced).suggested_name == VALID_NAME

    def test_rejects_non_json_content(self) -> None:
        with pytest.raises(ProposalRejected, match="JSON"):
            call("I think this is an invoice, actually.")

    def test_rejects_a_json_array(self) -> None:
        with pytest.raises(ProposalRejected):
            call("[1, 2, 3]")

    def test_rejects_when_no_roots_are_configured(self) -> None:
        with pytest.raises(ProposalRejected, match="Settings"):
            call(VALID_REPLY, roots=[])

    def test_rejects_an_empty_choices_list(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"choices": []})

        with (
            httpx.Client(transport=httpx.MockTransport(handler)) as client,
            pytest.raises(ProposalRejected),
        ):
            request_proposal(
                endpoint_url="https://ai.example.com/v1",
                model_name="m",
                api_key=None,
                prompt="p",
                allowed_roots=ROOTS,
                client=client,
            )


class TestTransport:
    def _call(self, handler: Any) -> ai.Proposal:
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            return request_proposal(
                endpoint_url="https://ai.example.com/v1",
                model_name="m",
                api_key="k",
                prompt="p",
                allowed_roots=ROOTS,
                client=client,
            )

    def test_retries_once_on_5xx_then_succeeds(self) -> None:
        calls: list[int] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(1)
            if len(calls) == 1:
                return httpx.Response(503)
            return httpx.Response(200, json=completion(VALID_REPLY))

        assert self._call(handler).suggested_name == VALID_NAME
        assert len(calls) == 2

    def test_retries_once_on_timeout_then_succeeds(self) -> None:
        calls: list[int] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(1)
            if len(calls) == 1:
                raise httpx.ConnectTimeout("slow")
            return httpx.Response(200, json=completion(VALID_REPLY))

        assert self._call(handler).confidence_score == 0.91
        assert len(calls) == 2

    def test_gives_up_after_the_second_5xx(self) -> None:
        calls: list[int] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(1)
            return httpx.Response(500)

        with pytest.raises(AIUnavailable):
            self._call(handler)
        assert len(calls) == 2

    def test_does_not_retry_a_slow_5xx_from_a_proxy_that_already_gave_up(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # LiteLLM retries an unreachable Ollama itself before answering 500; a second request
        # from here repeated all of that and doubled the wait before the next endpoint.
        clock = iter([0.0, ai.SLOW_SERVER_ERROR_SECONDS + 30.0])
        monkeypatch.setattr(ai.time, "monotonic", lambda: next(clock, 1000.0))
        calls: list[int] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(1)
            return httpx.Response(
                500, json={"error": {"message": "Cannot connect to host 100.64.0.1:11434"}}
            )

        with pytest.raises(AIUnavailable, match="Cannot connect to host"):
            self._call(handler)
        assert len(calls) == 1

    def test_does_not_retry_a_4xx(self) -> None:
        """A bad key or wrong model name fails identically twice; retrying only doubles
        the user's wait."""
        calls: list[int] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(1)
            return httpx.Response(401)

        with pytest.raises(AIUnavailable, match="Settings"):
            self._call(handler)
        assert len(calls) == 1

    def test_falls_back_when_the_endpoint_refuses_response_format(self) -> None:
        """Not every OpenAI-compatible server implements response_format; several answer 400
        rather than ignoring it, which failed every document against such an endpoint."""
        bodies: list[dict[str, Any]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            bodies.append(body)
            if "response_format" in body:
                return httpx.Response(400, json={"error": {"message": "response_format"}})
            return httpx.Response(200, json=completion(VALID_REPLY))

        assert self._call(handler).suggested_name == VALID_NAME
        formats = [body.get("response_format", {}).get("type") for body in bodies]
        assert formats == ["json_schema", "json_object", None]
        assert bodies[2]["messages"] == bodies[0]["messages"]

    def test_remembers_the_format_an_endpoint_accepted(self) -> None:
        """A server that refuses json_schema but takes json_object would otherwise double
        every request to it."""
        formats: list[str | None] = []

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            kind = body.get("response_format", {}).get("type")
            formats.append(kind)
            if kind == "json_schema":
                return httpx.Response(400, json={"error": {"message": "use json_object"}})
            return httpx.Response(200, json=completion(VALID_REPLY))

        self._call(handler)
        self._call(handler)

        assert formats == ["json_schema", "json_object", "json_object"]

    def test_a_reply_that_takes_too_long_is_not_asked_again(self) -> None:
        calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            raise httpx.ReadTimeout("slow")

        with pytest.raises(AIUnavailable, match="reply timeout"):
            self._call(handler)
        assert calls == 1

    def test_accepts_one_answer_wrapped_in_a_list(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=completion(json.dumps([VALID_REPLY])))

        assert self._call(handler).suggested_name == VALID_NAME

    def test_reports_the_reason_the_endpoint_gave(self) -> None:
        """A 400 with no detail is unactionable: an unsupported field, a context overflow and
        an unknown model all read the same."""

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(400, json={"error": {"message": "model 'm' does not exist"}})

        with pytest.raises(AIUnavailable, match="does not exist"):
            self._call(handler)

    def test_reports_a_non_json_rejection_body(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(400, text="Bad Request: unknown field")

        with pytest.raises(AIUnavailable, match="unknown field"):
            self._call(handler)

    def test_sends_the_key_and_targets_chat_completions(self) -> None:
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(200, json=completion(VALID_REPLY))

        self._call(handler)

        assert str(seen[0].url) == "https://ai.example.com/v1/chat/completions"
        assert seen[0].headers["Authorization"] == "Bearer k"
        body = json.loads(seen[0].content)
        assert body["response_format"]["type"] == "json_schema"


class TestPrompt:
    def test_includes_tree_samples_and_hint(self) -> None:
        prompt = ai.build_prompt(
            "Swisscom invoice text",
            ["/Documents", "/Documents/Finance"],
            ["2026-01-01_Acme_Rechnung.pdf"],
            "YYYY-MM-DD_Sender_Type",
        )

        assert "/Documents/Finance" in prompt
        assert "2026-01-01_Acme_Rechnung.pdf" in prompt
        assert "YYYY-MM-DD_Sender_Type" in prompt
        assert "Swisscom invoice text" in prompt

    def test_includes_instructions_before_the_document(self) -> None:
        prompt = ai.build_prompt("the document", ["/a"], [], None, "Receipts go to /a/Belege.")

        instructions_at = prompt.index(ai.INSTRUCTIONS_HEADING)
        assert prompt.index("Receipts go to /a/Belege.") > instructions_at
        assert prompt.index("Document text:") > instructions_at

    def test_omits_the_instructions_section_when_there_are_none(self) -> None:
        assert ai.INSTRUCTIONS_HEADING not in ai.build_prompt("t", ["/a"], [], None, None)

    def test_caps_tree_depth(self) -> None:
        deep = "/a/b/c/d/e/f"
        assert deep not in ai.build_prompt("t", ["/a", deep], [], None)

    def test_caps_the_number_of_folders(self) -> None:
        """An unbounded tree pushes the request past the model's context window, which the
        endpoint reports as an opaque 400."""
        tree = [f"/Documents/{i:04d}" for i in range(ai.MAX_TREE_FOLDERS + 50)]

        rendered = ai._render_tree(tree)

        assert len(rendered) == ai.MAX_TREE_FOLDERS + 1
        assert rendered[-1] == "(and 50 more folders, not shown)"

    def test_keeps_shallow_folders_when_the_cap_bites(self) -> None:
        deep = [f"/Documents/a/{i:04d}" for i in range(ai.MAX_TREE_FOLDERS)]

        prompt = ai.build_prompt("t", ["/Documents", "/Archive", *deep], [], None)

        assert "/Archive" in prompt

    def test_renders_the_tree_by_name_under_each_parent(self) -> None:
        """Full paths on every line spent most of the list's tokens on repeated prefixes."""
        tree = [
            "/Finanzen",
            "/Finanzen/Steuern",
            "/Finanzen/Steuern/2024",
            "/Finanzen/Steuern/2025",
            "/Finanzen/Versicherung",
        ]

        assert ai._render_tree(tree) == [
            "/Finanzen",
            "  Steuern",
            "    2024",
            "    2025",
            "  Versicherung",
        ]

    def test_keeps_each_folder_under_its_own_parent(self) -> None:
        """A string sort puts "/A B" between "/A" and "/A/B", which would hang B under the
        wrong line once only names are shown."""
        assert ai._render_tree(["/A", "/A B", "/A/B", "/A-x"]) == [
            "/A",
            "  B",
            "/A B",
            "/A-x",
        ]

    def test_a_folder_without_a_listed_parent_keeps_its_full_path(self) -> None:
        assert ai._render_tree(["/Archiv/2026", "/Archiv/2026/Belege", "/Privat"]) == [
            "/Archiv/2026",
            "  Belege",
            "/Privat",
        ]

    def test_a_root_of_slash_lists_its_children_by_name(self) -> None:
        assert ai._render_tree(["/", "/Finanzen", "/Finanzen/Steuern"]) == [
            "/",
            "  Finanzen",
            "    Steuern",
        ]

    def test_explains_the_tree_with_a_real_full_path(self) -> None:
        tree = ["/Finanzen", "/Finanzen/Steuern", "/Finanzen/Steuern/2024", "/Privat"]

        for prompt in (
            ai.build_prompt("t", tree, [], None),
            ai.build_folder_prompt("t", tree, None, naming.NameFields(sender="ZKB", title="R")),
        ):
            assert "indented tree" in prompt
            assert "e.g. /Finanzen/Steuern/2024" in prompt

    def test_an_empty_tree_has_no_explanation(self) -> None:
        prompt = ai.build_prompt("t", [], [], None)

        assert "(none)" in prompt
        assert "indented tree" not in prompt

    def test_caps_sample_filenames(self) -> None:
        names = [f"file-{i}.pdf" for i in range(20)]
        prompt = ai.build_prompt("t", ["/a"], names, None)

        assert prompt.count("file-") == ai.MAX_SAMPLE_FILENAMES


def models_response(payload: Any, status: int = 200) -> list[str]:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/models")
        assert request.headers["Authorization"] == "Bearer k"
        if isinstance(payload, str):
            return httpx.Response(status, text=payload)
        return httpx.Response(status, json=payload)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        return ai.list_models(endpoint_url="https://ai.example.com/v1", api_key="k", client=client)


def test_list_models_returns_sorted_unique_ids() -> None:
    models = models_response(
        {"data": [{"id": "gpt-4o"}, {"id": "claude"}, {"id": "gpt-4o"}, {"no_id": True}]}
    )

    assert models == ["claude", "gpt-4o"]


def test_list_models_accepts_an_endpoint_with_no_models() -> None:
    assert models_response({"data": []}) == []


def test_list_models_rejects_a_documentation_page() -> None:
    """The failure that prompted this: an endpoint URL pointing at HTML docs, not an API."""
    with pytest.raises(AIUnavailable, match="non-JSON"):
        models_response("<!doctype html><title>API docs</title>")


def test_list_models_reports_a_rejected_key_distinctly() -> None:
    with pytest.raises(AIUnavailable, match="rejected the API key"):
        models_response({"error": "nope"}, status=401)


def test_list_models_reports_an_http_error_with_the_status() -> None:
    with pytest.raises(AIUnavailable, match="404"):
        models_response({"error": "nope"}, status=404)


def test_list_models_rejects_a_reply_without_a_data_array() -> None:
    with pytest.raises(AIUnavailable, match="no 'data' array"):
        models_response({"models": ["gpt-4o"]})


def test_list_models_reports_an_unreachable_host() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("nope", request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(AIUnavailable, match="Couldn't reach"):
            ai.list_models(endpoint_url="https://ai.example.com/v1", api_key=None, client=client)


def test_list_models_keeps_the_api_base_hint_for_a_non_json_error() -> None:
    """A wrong URL answers with an HTML page; quoting the markup would bury the one
    sentence that tells the user what to change."""
    with pytest.raises(AIUnavailable, match="not a documentation page"):
        models_response("<!doctype html><title>Not found</title>", status=404)


def test_list_models_reports_the_reason_the_endpoint_gave() -> None:
    with pytest.raises(AIUnavailable, match="tier does not include models"):
        models_response({"error": {"message": "tier does not include models"}}, status=403)


class TestUsage:
    """Token counts are read off every reply and added up per analysis, per task."""

    @staticmethod
    def _proposal(body: dict[str, Any], meter: ai.UsageMeter, label: str = "Hosted · m") -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=body)

        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            request_proposal(
                endpoint_url="https://ai.example.com/v1",
                model_name="m",
                api_key=None,
                prompt="p",
                allowed_roots=ROOTS,
                client=client,
                usage=meter.scope("filing", label),
            )

    @pytest.mark.parametrize(
        "usage",
        [
            None,
            "lots",
            {"total_tokens": 120},
            {"prompt_tokens": 100},
            {"prompt_tokens": "100", "completion_tokens": 20},
            {"prompt_tokens": True, "completion_tokens": 20},
            {"prompt_tokens": -1, "completion_tokens": 20},
        ],
    )
    def test_unusable_usage_reads_as_unreported(self, usage: object) -> None:
        assert ai._extract_usage({"usage": usage}) is None

    def test_reads_prompt_and_completion_tokens(self) -> None:
        usage = ai._extract_usage({"usage": {"prompt_tokens": 100, "completion_tokens": 20}})

        assert usage == ai.TokenUsage(prompt_tokens=100, completion_tokens=20)
        assert usage.total_tokens == 120

    def test_a_rejected_reply_still_counts(self) -> None:
        """The model answered unusably, and that answer was paid for all the same."""
        meter = ai.UsageMeter()
        body = {
            **completion({**VALID_REPLY, "target_folder_path": "/Elsewhere"}),
            "usage": {"prompt_tokens": 900, "completion_tokens": 40},
        }

        with pytest.raises(ProposalRejected):
            self._proposal(body, meter)

        summary = meter.summary()
        assert summary is not None and summary.filing is not None
        assert summary.filing.total_tokens == 940
        assert summary.extraction is None

    def test_a_completion_call_is_recorded_under_its_task(self) -> None:
        meter = ai.UsageMeter()

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": "# Page"}}],
                    "usage": {"prompt_tokens": 1500, "completion_tokens": 300},
                },
            )

        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            ai.request_completion(
                endpoint_url="https://ai.example.com/v1",
                model_name="vl",
                api_key=None,
                system_prompt="s",
                prompt="p",
                client=client,
                usage=meter.scope("extraction", "Local · vl"),
            )

        summary = meter.summary()
        assert summary is not None and summary.extraction is not None
        assert summary.extraction.prompt_tokens == 1500
        assert summary.extraction.completion_tokens == 300

    def test_an_unreachable_endpoint_records_nothing(self) -> None:
        meter = ai.UsageMeter()

        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused")

        with (
            httpx.Client(transport=httpx.MockTransport(handler)) as client,
            pytest.raises(AIUnavailable),
        ):
            request_proposal(
                endpoint_url="https://ai.example.com/v1",
                model_name="m",
                api_key=None,
                prompt="p",
                allowed_roots=ROOTS,
                client=client,
                usage=meter.scope("filing", "Hosted · m"),
            )

        # No cost to the analysis, but the usage page counts the call as failed.
        assert meter.summary() is None
        (failed,) = meter.calls
        assert failed.failed is True

    def test_reads_cached_prompt_tokens_where_the_provider_reports_them(self) -> None:
        openai = {"prompt_tokens": 100, "completion_tokens": 5}
        openai["prompt_tokens_details"] = {"cached_tokens": 60}  # type: ignore[assignment]
        anthropic = {"prompt_tokens": 100, "completion_tokens": 5, "cache_read_input_tokens": 40}

        assert ai._extract_usage({"usage": openai}) == ai.TokenUsage(100, 5, 60)
        assert ai._extract_usage({"usage": anthropic}) == ai.TokenUsage(100, 5, 40)

    def test_the_summary_carries_the_cost_of_the_priced_calls(self) -> None:
        meter = ai.UsageMeter()
        meter.scope("extraction", "Local · vl").record(ai.TokenUsage(1000, 200), 10)
        priced = meter.scope("filing", "Hosted · gpt", price_input=2.0, price_output=8.0)
        priced.record(ai.TokenUsage(500_000, 100_000), 10)
        priced.record(ai.TokenUsage(500_000, 0), 10)

        summary = meter.summary()

        assert summary is not None and summary.extraction and summary.filing
        assert summary.extraction.cost is None
        assert summary.filing.cost == pytest.approx(2.8)
        assert summary.cost == pytest.approx(2.8)
        stored = summary.to_json()
        assert stored["cost"] == pytest.approx(2.8)
        assert UsageSummaryRead.model_validate(stored).filing.cost == pytest.approx(2.8)  # type: ignore[union-attr]

    def test_the_summary_names_one_currency_and_will_not_add_two(self) -> None:
        meter = ai.UsageMeter()
        reading = meter.scope("extraction", "A · v", price_output=1.0, currency="CHF")
        reading.record(ai.TokenUsage(0, 1_000_000), 10)
        filing = meter.scope("filing", "B · f", price_output=1.0, currency="CHF")
        filing.record(ai.TokenUsage(0, 1_000_000), 10)

        same = meter.summary()
        assert same is not None
        assert (same.cost, same.currency) == (pytest.approx(2.0), "CHF")

        meter.scope("filing", "C · g", price_output=1.0, currency="EUR").record(
            ai.TokenUsage(0, 1_000_000), 10
        )
        mixed = meter.summary()
        assert mixed is not None and mixed.extraction is not None
        assert (mixed.cost, mixed.currency) == (None, ai.MIXED)
        assert mixed.extraction.currency == "CHF"

    def test_usage_stored_before_costs_reads_as_unpriced(self) -> None:
        stored = {
            "extraction": None,
            "filing": {
                "model_label": "Hosted · gpt",
                "prompt_tokens": 1,
                "completion_tokens": 1,
                "total_tokens": 2,
                "calls": 1,
                "unreported_calls": 0,
            },
            "total_tokens": 2,
        }

        read = UsageSummaryRead.model_validate(stored)

        assert read.cost is None and read.filing is not None and read.filing.cost is None

    def test_the_summary_adds_up_calls_and_counts_the_silent_ones(self) -> None:
        meter = ai.UsageMeter()
        meter.scope("extraction", "Local · vl").record(ai.TokenUsage(1000, 200), 10)
        meter.scope("extraction", "Local · vl").record(None, 10)
        meter.scope("filing", "Hosted · gpt").record(ai.TokenUsage(800, 50), 10)

        summary = meter.summary()

        assert summary is not None
        assert summary.extraction == ai.StageUsage(
            model_label="Local · vl",
            prompt_tokens=1000,
            completion_tokens=200,
            total_tokens=1200,
            calls=2,
            unreported_calls=1,
        )
        assert summary.total_tokens == 2050
        assert summary.to_json()["total_tokens"] == 2050
        assert summary.describe() == (
            "extraction 1,200 tokens (Local · vl, 2 calls, 1 unreported) · "
            "filing 850 tokens (Hosted · gpt) · total 2,050"
        )
