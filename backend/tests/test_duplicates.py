"""Finding a document that was scanned before (SPEC 6.2c)."""

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from app import db
from app.deps import get_webdav
from app.main import app
from app.models import (
    Document,
    DocumentStatus,
    HistoryAction,
    HistoryEntry,
    Reading,
    ReadingMethod,
)
from app.services.duplicates import fingerprint, same_name, same_text
from tests.conftest import signed_in_settings, signed_in_user_id
from tests.test_folders_history_api import ROOT, FakeWebDav, file_entry


def statement(date: str = "18.01.2026", start: str = "17.12.2025", total: str = "1'453.20") -> str:
    return (
        "TopCard Service AG Coop Kreditkarte Kartennummer 5412 XXXX XXXX 8831\n"
        f"Abrechnung vom {date}\nPeriode {start} - {date}\n"
        f"Total zu Ihren Lasten CHF {total}\n"
        "Bitte überprüfen Sie die Abrechnung und melden Sie Unstimmigkeiten innert 30 Tagen."
    )


PAYSLIP = (
    "Muster AG Lohnabrechnung {month} 2026 Personalnummer 10482 Monatslohn 7'850.00 "
    "AHV 416.05 Pensionskasse 512.40 Nettolohn 7'006.30 Bei Fragen wenden Sie sich an uns"
)

INVOICE = (
    "Invoice\nInvoice number JONVJOLF-0012\nDate of issue October 30, 2026\n"
    "Date due October 30, 2026\nExample Software, PBC 548 Market Street San Francisco\n"
    "Bill to Jane Doe Bahnhofstrasse 12 6430 Schwyz Switzerland VAT CHE-123.456.789\n"
    "Monthly plan Oct 30 - Nov 30, 2026 Qty 1 Unit price CHF 20.00 Amount CHF 20.00\n"
    "Subtotal CHF 20.00 Total CHF 20.00 Amount due CHF 20.00"
)
RECEIPT = (
    INVOICE.replace("Invoice\n", "Receipt\n", 1).replace("Date due", "Date paid")
    + "\nReceipt number 2431-9635 Payment history Visa 4242"
)


def same(a: str, b: str) -> bool:
    return same_text(fingerprint(a), fingerprint(b))


class TestSameText:
    def test_a_rescan_with_misread_words_is_the_same(self) -> None:
        rescan = statement().replace("Service", "Servlce").replace("innert", "lnnert")
        assert same(statement(), rescan)

    def test_another_periods_statement_is_not(self) -> None:
        assert not same(statement(), statement("16.03.2026", "17.02.2026"))

    def test_a_month_written_out_tells_payslips_apart(self) -> None:
        assert not same(PAYSLIP.format(month="Januar"), PAYSLIP.format(month="Februar"))
        assert same(PAYSLIP.format(month="Januar"), PAYSLIP.format(month="Januar"))

    def test_another_long_number_is_another_document(self) -> None:
        assert not same(statement(total="1'453.20"), statement(total="2'870.95"))

    def test_one_misread_digit_in_a_long_number_is_forgiven(self) -> None:
        assert same(statement(total="1'453.20"), statement(total="1'458.20"))

    def test_a_line_the_scan_lost_is_not_a_difference(self) -> None:
        assert same(statement(), statement().replace("Total zu Ihren Lasten CHF 1'453.20\n", ""))

    def test_the_same_dates_written_differently_agree(self) -> None:
        assert same(statement(), statement("18.1.26"))

    def test_a_receipt_is_not_its_invoice(self) -> None:
        # The receipt has all the invoice has, so nothing in it contradicts the invoice.
        assert not same(INVOICE, RECEIPT)
        assert same(RECEIPT, RECEIPT.replace("Example", "Examp1e"))

    def test_a_lost_heading_does_not_make_it_another_kind(self) -> None:
        body = INVOICE.replace("Invoice", "Document").replace("invoice", "document")
        filler = " ".join(f"clause{n}" for n in range(60))
        whole = f"Invoice\n{body}\n{filler}\nWithout payment we send a reminder."
        assert same(whole, whole.removeprefix("Invoice\n"))

    def test_a_heading_below_a_long_letterhead_counts(self) -> None:
        letterhead = " ".join(f"line{n}" for n in range(45))
        assert not same(f"{letterhead}\n{INVOICE}", f"{letterhead}\n{RECEIPT}")

    def test_a_kind_on_one_side_only_decides_nothing(self) -> None:
        body = INVOICE.replace("Invoice", "Document").replace("invoice", "document")
        assert same(f"Invoice\n{body}", body)

    def test_invoices_of_two_months_with_english_dates(self) -> None:
        other = INVOICE.replace("October", "September").replace("0012", "0011")
        assert not same(INVOICE, other)

    @pytest.mark.parametrize(
        "text",
        [
            "October 30, 2026",
            "Oct 30 2026",
            "30 October 2026",
            "30th October 2026",
            "30. Oktober 2026",
            "30.10.2026",
            "30. 10. 2026",
            "30/10/26",
            "30-10-2026",
            "2026-10-30",
        ],
    )
    def test_one_date_however_it_is_printed(self, text: str) -> None:
        assert fingerprint(f"Date {text} CHF 20.00").dates == {"2026-10-30"}

    def test_a_form_without_a_common_date_needs_nearly_all_its_words(self) -> None:
        form = "Quittung Nummer 4711882 " + " ".join(f"feld{n}" for n in range(30))
        other = form.replace("feld1 ", "anders ").replace("feld2 ", "neu ")
        assert same(form, other)
        assert not same(form, form.replace("feld1", "a").replace("feld2", "b"))

    def test_the_same_words_without_any_date_or_number_say_nothing(self) -> None:
        letter = "Sehr geehrte Damen und Herren vielen Dank für Ihr Schreiben mit besten Grüssen"
        assert not same(letter, letter)

    def test_too_little_text_says_nothing(self) -> None:
        assert not same("Quittung Danke", "Quittung Danke")


class TestSameName:
    NAME = "2026.01.18 TopCard Coop Kreditkarte Abrechnung 17.12.2025 - 18.01.2026"

    @pytest.mark.parametrize(
        "other",
        [
            "2026.01.18 TopCard Kreditkartenabrechnung",
            "2026-01-18 TopCard Monatsrechnung 17.12.2025 - 18.01.2026",
        ],
    )
    def test_the_same_date_and_sender_with_something_in_common(self, other: str) -> None:
        assert same_name(self.NAME, "TopCard", other)

    @pytest.mark.parametrize(
        "other",
        [
            # The pair this must never confuse, as Jonas gave it.
            "2026.08.18 TopCard Coop Kreditkarte Abrechnung 17.02.2025 - 16.03.2026",
            "2026.01.18 TopCard Coop Kreditkarte Abrechnung 17.02.2025 - 16.03.2026",
            "2026.01.18 Swisscom Abrechnung",
            "2026.01.18 TopCard Vertrag",
            "TopCard Coop Kreditkarte Abrechnung",
        ],
    )
    def test_not_another_date_period_sender_or_kind(self, other: str) -> None:
        assert not same_name(self.NAME, "TopCard", other)


def add_document(
    path: str,
    text: str | None,
    *,
    user_id: str | None = None,
    status: DocumentStatus = DocumentStatus.pending,
    filed_at: datetime | None = None,
) -> str:
    owner = user_id or signed_in_user_id()
    with Session(db.engine) as session:
        document = Document(
            user_id=owner,
            webdav_path=path,
            original_filename="scan.pdf",
            mime_type="application/pdf",
            file_size_bytes=1,
            content_hash=path,
            scanned_at=datetime(2026, 1, 20),
            discovered_at=datetime(2026, 1, 20, 8),
            status=status,
        )
        session.add(document)
        if text is not None:
            reading = Reading(
                user_id=owner,
                document_id=document.id,
                setup_key="k",
                method=ReadingMethod.tesseract,
                label="Tesseract",
                text=text,
                created_at=datetime(2026, 1, 20),
            )
            session.add(reading)
            document.reading_id = reading.id
        if filed_at is not None:
            session.add(
                HistoryEntry(
                    document_id=document.id,
                    original_filename="scan.pdf",
                    final_filename=path.rsplit("/", 1)[-1],
                    final_folder_path=path.rsplit("/", 1)[0],
                    source_folder_path="/Test-Inbox",
                    action=HistoryAction.moved,
                    was_overridden=False,
                    suggestion_snapshot={},
                    processed_at=filed_at,
                    revertible=True,
                )
            )
        session.commit()
        return document.id


class TestSimilarEndpoint:
    @pytest.fixture(autouse=True)
    def folders(self, client: TestClient) -> None:
        with Session(db.engine) as session:
            settings = signed_in_settings(session)
            settings.allowed_root_folders = [ROOT]
            settings.trash_folder_path = "/Trash"
            settings.watch_folder_path = "/Test-Inbox"
            session.add(settings)
            session.commit()

    def test_leaves_out_documents_outside_todays_folders(self, client: TestClient) -> None:
        """One removed from a former watch folder's queue was named, with a link that failed."""
        add_document("/Old-Inbox/a.pdf", statement(), status=DocumentStatus.dismissed)
        add_document("/Old-Inbox/b.pdf", statement())
        add_document("/Old-Archive/c.pdf", statement(), status=DocumentStatus.moved)
        trashed = add_document("/Trash/d.pdf", statement(), status=DocumentStatus.trashed)
        waiting = add_document("/Test-Inbox/e.pdf", statement())
        document = add_document("/Test-Inbox/new.pdf", statement())

        found = client.get(f"/api/v1/documents/{document}/similar").json()
        assert {item["id"] for item in found} == {trashed, waiting}

    def test_lists_the_filed_document_and_not_another_months(self, client: TestClient) -> None:
        filed = add_document(
            f"{ROOT}/a.pdf",
            statement(),
            status=DocumentStatus.moved,
            filed_at=datetime(2026, 1, 21),
        )
        add_document(f"{ROOT}/b.pdf", statement("16.03.2026", "17.02.2026"))
        document = add_document("/Test-Inbox/new.pdf", statement())

        assert client.get(f"/api/v1/documents/{document}/similar").json() == [
            {
                "id": filed,
                "path": f"{ROOT}/a.pdf",
                "status": "moved",
                "discovered_at": "2026-01-20T08:00:00+00:00",
                "filed_at": "2026-01-21T00:00:00+00:00",
                "gone": False,
            }
        ]

    def test_never_names_another_accounts_document(self, client: TestClient) -> None:
        theirs = add_document("/Test-Inbox/theirs.pdf", statement(), user_id="someone-else")
        document = add_document("/Test-Inbox/new.pdf", statement())

        assert client.get(f"/api/v1/documents/{document}/similar").json() == []
        assert client.get(f"/api/v1/documents/{theirs}/similar").status_code == 404

    def test_the_same_bytes_count_however_they_were_read(self, client: TestClient) -> None:
        earlier = add_document(f"{ROOT}/a.pdf", "read one way")
        document = add_document("/Test-Inbox/new.pdf", statement())
        with Session(db.engine) as session:
            row = session.get(Document, document)
            assert row is not None
            row.original_hash = f"{ROOT}/a.pdf"
            session.add(row)
            session.commit()

        found = client.get(f"/api/v1/documents/{document}/similar").json()
        assert [item["id"] for item in found] == [earlier]

    def test_leaves_out_the_same_file_already_named(self, client: TestClient) -> None:
        earlier = add_document(f"{ROOT}/a.pdf", statement())
        document = add_document("/Test-Inbox/new.pdf", statement())
        with Session(db.engine) as session:
            row = session.get(Document, document)
            assert row is not None
            row.same_file_as_id = earlier
            session.add(row)
            session.commit()

        assert client.get(f"/api/v1/documents/{document}/similar").json() == []


@pytest.fixture
def folder_files(client: TestClient) -> Iterator[FakeWebDav]:
    with Session(db.engine) as session:
        settings = signed_in_settings(session)
        settings.allowed_root_folders = [ROOT]
        session.add(settings)
        session.commit()
    fake = FakeWebDav()
    app.dependency_overrides[get_webdav] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_webdav, None)


OLD = f"{ROOT}/2026.01.18 TopCard Kreditkartenabrechnung.pdf"


class TestSimilarNamesEndpoint:
    def ask(self, client: TestClient, document: str, folder: str = ROOT) -> list[dict[str, object]]:
        response = client.get(
            f"/api/v1/documents/{document}/similar-names",
            params={"folder_path": folder, "name": TestSameName.NAME, "sender": "TopCard"},
        )
        assert response.status_code == 200
        found: list[dict[str, object]] = response.json()
        return found

    def test_finds_an_older_file_the_app_never_read(
        self, client: TestClient, folder_files: FakeWebDav
    ) -> None:
        when = datetime(2026, 1, 1, tzinfo=UTC)
        folder_files.listings[ROOT] = [
            file_entry(path, modified=when) for path in (OLD, f"{ROOT}/2026.02.18 TopCard.pdf")
        ]
        document = add_document("/Test-Inbox/new.pdf", statement())

        [found] = self.ask(client, document)
        assert (found["id"], found["path"]) == (None, OLD)

    def test_leaves_a_file_whose_text_is_known_to_the_text_check(
        self, client: TestClient, folder_files: FakeWebDav
    ) -> None:
        folder_files.listings[ROOT] = [file_entry(OLD)]
        add_document(OLD, "another text", status=DocumentStatus.moved)
        document = add_document("/Test-Inbox/new.pdf", statement())

        assert self.ask(client, document) == []

    @pytest.mark.parametrize("folder", ["/Private", f"{ROOT}/../Private", "x", f"{ROOT}/Missing"])
    def test_says_nothing_about_a_folder_outside_the_roots_or_missing(
        self, client: TestClient, folder_files: FakeWebDav, folder: str
    ) -> None:
        folder_files.listings["/Private"] = [file_entry(OLD.replace(ROOT, "/Private"))]
        document = add_document("/Test-Inbox/new.pdf", statement())

        assert self.ask(client, document, folder) == []


class TestOpenFile:
    @pytest.fixture(autouse=True)
    def readable(self, folder_files: FakeWebDav, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            folder_files, "read_stream", lambda path: iter([b"%PDF"]), raising=False
        )

    def test_shows_a_file_inside_the_roots(self, client: TestClient) -> None:
        response = client.get("/api/v1/folders/file", params={"path": OLD})
        assert response.content == b"%PDF"
        assert response.headers["content-type"] == "application/pdf"
        assert response.headers["content-disposition"].startswith("inline")
        assert response.headers["x-content-type-options"] == "nosniff"

    @pytest.mark.parametrize(
        ("path", "status"),
        [
            ("/Private/a.pdf", 403),
            (f"{ROOT}/../Private/a.pdf", 422),
            # Served from the app's own address, these could run scripts as the person.
            (f"{ROOT}/page.html", 422),
            (f"{ROOT}/drawing.svg", 422),
        ],
    )
    def test_refuses_other_places_and_types(
        self, client: TestClient, path: str, status: int
    ) -> None:
        assert client.get("/api/v1/folders/file", params={"path": path}).status_code == status
