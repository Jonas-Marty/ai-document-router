"""Output limits beside the connection's window, and the suggested raise (SPEC 6.3d)."""

from datetime import timedelta
from itertools import count
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app import db
from app.models import AiCall, AiConfiguration, AuditAction, AuditEvent
from app.services import reply_limits
from app.services.times import to_storage, utc_now
from tests.conftest import signed_in_user_id
from tests.test_configurations import BASE, create

LIMITS = f"{BASE}/reply-limits"
_runs = count()


def connection(client: TestClient, context_limit: int | None = 16_384, name: str = "Hosted") -> str:
    response = client.post(
        "/api/v1/ai/endpoints",
        json={
            "name": name,
            "base_url": f"https://{name.lower()}.example.com/v1",
            "context_limit": context_limit,
        },
    )
    assert response.status_code == 200, response.text
    return str(response.json()["id"])


def calls(
    configuration_id: str,
    endpoint_id: str,
    *,
    prompts: list[int],
    completion: int = 300,
    feature: str = "filing",
    days_ago: int = 0,
    user_id: str | None = None,
    failed: int = 0,
) -> None:
    with Session(db.engine) as session:
        for prompt in prompts:
            session.add(
                AiCall(
                    user_id=user_id or signed_in_user_id(),
                    occurred_at=to_storage(utc_now() - timedelta(days=days_ago)),
                    run_id=f"run-{next(_runs)}",
                    feature=feature,
                    endpoint_id=endpoint_id,
                    connection="Hosted",
                    model="qwen3",
                    prompt_tokens=prompt,
                    completion_tokens=completion,
                    failed=failed,
                    configuration_id=configuration_id,
                )
            )
        session.commit()


def only(client: TestClient) -> dict[str, Any]:
    rows = client.get(LIMITS).json()
    assert len(rows) == 1, rows
    return dict(rows[0])


class TestSuggestion:
    @pytest.mark.parametrize(
        ("output", "context", "prompt", "calls", "ran_out", "expected"),
        [
            # The case that started this: 16,384 window, ~6,000 prompt, 2,048 used up.
            (2048, 16_384, 6000, 9, 9, 8192),
            # Exactly the room left is still a fit.
            (2048, 16_384, 8192, 9, 1, 8192),
            (2048, 16_384, 8193, 9, 1, 4096),
            (2048, 131_072, 6000, 9, 1, 32_768),
            # Nothing ran out: the limit is fine as it is.
            (2048, 16_384, 6000, 9, 0, None),
            # Too few calls to call it a pattern.
            (2048, 16_384, 6000, 4, 4, None),
            # No window to measure against.
            (2048, None, 6000, 9, 9, None),
            (2048, 16_384, None, 0, 0, None),
            # Already at what fits, or above it: raising would not help.
            (8192, 16_384, 6000, 9, 9, None),
            (16_000, 16_384, 6000, 9, 9, None),
            # The window leaves less than the smallest step.
            (2048, 8192, 6000, 9, 9, None),
        ],
    )
    def test_the_largest_round_limit_that_fits(
        self,
        output: int,
        context: int | None,
        prompt: int | None,
        calls: int,
        ran_out: int,
        expected: int | None,
    ) -> None:
        assert reply_limits.suggestion(output, context, prompt, calls, ran_out) == expected


class TestList:
    def test_measures_the_prompt_and_counts_replies_that_used_the_whole_limit(
        self, client: TestClient
    ) -> None:
        hosted = connection(client)
        configuration = create(client, hosted)
        # Nine replies used all 2,048 (thinking ran out), one did not.
        calls(configuration["id"], hosted, prompts=[5000] * 8 + [6000], completion=2048)
        calls(configuration["id"], hosted, prompts=[7000], completion=300)

        row = only(client)

        assert row["step"] == "filing"
        assert row["endpoint_id"] == hosted
        assert row["output_limit"] == 2048
        assert row["context_limit"] == 16_384
        # The 90th percentile of ten, nearest rank: the ninth-smallest.
        assert row["typical_prompt"] == 6000
        assert row["calls"] == 10
        assert row["ran_out"] == 9
        assert row["suggested"] == 8192

    def test_old_cut_offs_count_for_the_prompt_but_not_as_recent(self, client: TestClient) -> None:
        hosted = connection(client)
        configuration = create(client, hosted)
        calls(configuration["id"], hosted, prompts=[6000] * 6, completion=2048, days_ago=10)

        row = only(client)

        assert row["calls"] == 6
        assert row["ran_out"] == 0
        assert row["suggested"] is None

    def test_failed_calls_other_steps_and_other_connections_are_left_out(
        self, client: TestClient
    ) -> None:
        hosted = connection(client)
        other = connection(client, name="Other")
        configuration = create(client, hosted)
        calls(configuration["id"], hosted, prompts=[6000], failed=1)
        calls(configuration["id"], hosted, prompts=[6000], feature="extraction")
        calls(configuration["id"], other, prompts=[6000])

        row = only(client)

        assert row["calls"] == 0
        assert row["typical_prompt"] is None

    def test_a_vision_reading_is_a_step_of_its_own(self, client: TestClient) -> None:
        hosted = connection(client)
        create(
            client,
            hosted,
            reading_method="vision",
            reading={
                "endpoint_id": hosted,
                "model_name": "eyes",
                "temperature": 0.1,
                "max_tokens": 4096,
            },
        )

        rows = client.get(LIMITS).json()

        assert [(row["step"], row["model_name"]) for row in rows] == [
            ("reading", "eyes"),
            ("filing", "qwen3"),
        ]

    def test_the_default_comes_first(self, client: TestClient) -> None:
        hosted = connection(client)
        create(client, hosted, "Zebra")
        create(client, hosted, "Alpha")

        names = [row["configuration_name"] for row in client.get(LIMITS).json()]

        assert names == ["Zebra", "Alpha"]

    def test_someone_elses_calls_are_not_measured(self, client: TestClient) -> None:
        hosted = connection(client)
        configuration = create(client, hosted)
        calls(configuration["id"], hosted, prompts=[6000] * 6, user_id="someone-else")

        assert only(client)["calls"] == 0


class TestRaise:
    def test_sets_one_steps_limit_and_records_it(self, client: TestClient) -> None:
        hosted = connection(client)
        configuration = create(client, hosted)

        response = client.post(
            f"{BASE}/{configuration['id']}/output-limit",
            json={"step": "filing", "max_tokens": 8192},
        )

        assert response.status_code == 200, response.text
        assert response.json()["filing"]["max_tokens"] == 8192
        assert response.json()["reading"]["max_tokens"] == 4096
        with Session(db.engine) as session:
            event = session.exec(
                select(AuditEvent).where(
                    AuditEvent.action == AuditAction.configuration_updated.value
                )
            ).one()
        assert event.details["changed"] == {"filing_max_tokens": {"from": 2048, "to": 8192}}

    def test_a_limit_past_the_window_is_kept(self, client: TestClient) -> None:
        # Replies are shrunk to the window when sent, so the setting need not fit it.
        configuration = create(client, connection(client, context_limit=16_384))

        response = client.post(
            f"{BASE}/{configuration['id']}/output-limit",
            json={"step": "filing", "max_tokens": 65_536},
        )

        assert response.status_code == 200, response.text
        assert response.json()["filing"]["max_tokens"] == 65_536

    @pytest.mark.parametrize("max_tokens", [255, 2_000_001])
    def test_out_of_range_is_refused(self, client: TestClient, max_tokens: int) -> None:
        configuration = create(client, connection(client))

        response = client.post(
            f"{BASE}/{configuration['id']}/output-limit",
            json={"step": "filing", "max_tokens": max_tokens},
        )

        assert response.status_code == 422

    def test_someone_elses_configuration_is_missing(self, client: TestClient) -> None:
        hosted = connection(client)
        configuration = create(client, hosted)
        with Session(db.engine) as session:
            row = session.get(AiConfiguration, configuration["id"])
            assert row is not None
            row.user_id = "someone-else"
            session.add(row)
            session.commit()

        response = client.post(
            f"{BASE}/{configuration['id']}/output-limit",
            json={"step": "filing", "max_tokens": 8192},
        )

        assert response.status_code == 404
