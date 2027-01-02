"""Contract tests: the *real* webdav4 client against canned Nextcloud responses.

tests/test_webdav.py uses a hand-written fake, which can only ever confirm the assumptions
baked into it. These tests drive an actual `webdav4.Client` over an httpx MockTransport, so
webdav4's own PROPFIND XML parsing produces the dicts our converter consumes. If webdav4
ever changes the shape it returns -- or if our reading of it is simply wrong -- these fail
where the fake would happily stay green.

Still no network: MockTransport answers every request locally.
"""

import json

import httpx
import pytest
from webdav4.client import Client

from app.services.errors import (
    NotFoundError,
    OutsideAllowedRootsError,
    WebDAVConflict,
    WebDAVUnreachable,
)
from app.services.webdav import WebDAVError, WebDavService

BASE_URL = "https://cloud.example.com/remote.php/dav/files/jonas"
ROOTS = ["/Documents"]

MULTISTATUS_XML = """<?xml version="1.0"?>
<d:multistatus xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns">
  <d:response>
    <d:href>/remote.php/dav/files/jonas/Documents/</d:href>
    <d:propstat>
      <d:prop>
        <d:getlastmodified>Fri, 21 Aug 2026 12:00:00 GMT</d:getlastmodified>
        <d:resourcetype><d:collection/></d:resourcetype>
        <d:getetag>&quot;root-etag&quot;</d:getetag>
      </d:prop>
      <d:status>HTTP/1.1 200 OK</d:status>
    </d:propstat>
  </d:response>
  <d:response>
    <d:href>/remote.php/dav/files/jonas/Documents/invoice.pdf</d:href>
    <d:propstat>
      <d:prop>
        <d:getlastmodified>Fri, 21 Aug 2026 12:30:00 GMT</d:getlastmodified>
        <d:getcontentlength>54321</d:getcontentlength>
        <d:getcontenttype>application/pdf</d:getcontenttype>
        <d:resourcetype/>
        <d:getetag>&quot;file-etag&quot;</d:getetag>
      </d:prop>
      <d:status>HTTP/1.1 200 OK</d:status>
    </d:propstat>
  </d:response>
  <d:response>
    <d:href>/remote.php/dav/files/jonas/Documents/Finance/</d:href>
    <d:propstat>
      <d:prop>
        <d:getlastmodified>Fri, 21 Aug 2026 11:00:00 GMT</d:getlastmodified>
        <d:resourcetype><d:collection/></d:resourcetype>
        <d:getetag>&quot;dir-etag&quot;</d:getetag>
      </d:prop>
      <d:status>HTTP/1.1 200 OK</d:status>
    </d:propstat>
  </d:response>
</d:multistatus>
"""


SINGLE_FILE_XML = """<?xml version="1.0"?>
<d:multistatus xmlns:d="DAV:">
  <d:response>
    <d:href>/remote.php/dav/files/jonas/Documents/invoice.pdf</d:href>
    <d:propstat>
      <d:prop>
        <d:getlastmodified>Fri, 21 Aug 2026 12:30:00 GMT</d:getlastmodified>
        <d:getcontentlength>54321</d:getcontentlength>
        <d:getcontenttype>application/pdf</d:getcontenttype>
        <d:resourcetype/>
      </d:prop>
      <d:status>HTTP/1.1 200 OK</d:status>
    </d:propstat>
  </d:response>
</d:multistatus>
"""


def build_service(handler: object) -> WebDavService:
    http_client = httpx.Client(
        transport=httpx.MockTransport(handler),  # type: ignore[arg-type]
        auth=("jonas", "app-password"),
    )
    client = Client(base_url=BASE_URL, http_client=http_client)
    return WebDavService(client, ROOTS)


class TestRealListingParse:
    def test_parses_a_nextcloud_propfind_into_entries(self) -> None:
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(207, text=MULTISTATUS_XML)

        entries = build_service(handler).list_dir("/Documents")

        # The listed collection itself is excluded; its children come through in order.
        assert [(e.path, e.name, e.is_dir) for e in entries] == [
            ("/Documents/invoice.pdf", "invoice.pdf", False),
            ("/Documents/Finance", "Finance", True),
        ]

    def test_file_metadata_survives_the_round_trip(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(207, text=MULTISTATUS_XML)

        entries = build_service(handler).list_dir("/Documents")
        invoice = next(e for e in entries if e.name == "invoice.pdf")

        assert invoice.size_bytes == 54321
        assert invoice.content_type == "application/pdf"
        assert invoice.modified is not None
        assert invoice.modified.year == 2026
        assert invoice.etag is not None

    def test_directories_report_no_size(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(207, text=MULTISTATUS_XML)

        entries = build_service(handler).list_dir("/Documents")
        finance = next(e for e in entries if e.name == "Finance")

        assert finance.is_dir is True
        assert finance.size_bytes is None

    def test_request_targets_the_right_url_under_the_base_path(self) -> None:
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(207, text=MULTISTATUS_XML)

        build_service(handler).list_dir("/Documents")

        assert seen[0].method == "PROPFIND"
        assert str(seen[0].url).startswith(f"{BASE_URL}/Documents")


class TestRealReplace:
    """The first content-write in this codebase, checked on the wire rather than on a fake.

    A PUT is the one operation where getting the request wrong silently damages a document
    rather than raising, so what actually leaves the process matters more here than usual.
    """

    def test_sends_a_put_with_the_bytes_to_the_right_url(self) -> None:
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            # webdav4 answers `exists` with a PROPFIND, not a HEAD.
            if request.method == "PROPFIND":
                return httpx.Response(207, text=SINGLE_FILE_XML)
            return httpx.Response(204)

        build_service(handler).replace(
            "/Documents/invoice.pdf", b"%PDF-1.7 ocred", "application/pdf"
        )

        put = next(request for request in seen if request.method == "PUT")
        assert str(put.url) == f"{BASE_URL}/Documents/invoice.pdf"
        assert put.content == b"%PDF-1.7 ocred"
        assert put.headers["content-type"] == "application/pdf"

    def test_does_not_put_when_the_file_is_not_there(self) -> None:
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(404)

        with pytest.raises(NotFoundError):
            build_service(handler).replace("/Documents/gone.pdf", b"bytes")

        assert [request.method for request in seen] == ["PROPFIND"]


class TestRealErrorMapping:
    def test_404_becomes_not_found(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(404)

        with pytest.raises(NotFoundError):
            build_service(handler).list_dir("/Documents")

    def test_connection_failure_becomes_unreachable(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("connection refused")

        with pytest.raises(WebDAVUnreachable):
            build_service(handler).list_dir("/Documents")

    def test_412_on_move_becomes_a_conflict(self) -> None:
        """Overwrite: F plus an occupied destination is exactly the collision case."""

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(412)

        with pytest.raises(WebDAVConflict):
            build_service(handler).move("/Documents/a.pdf", "/Documents/b.pdf")

    def test_405_on_mkdir_becomes_a_conflict(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if request.method == "MKCOL":
                return httpx.Response(405)
            return httpx.Response(404)

        with pytest.raises(WebDAVConflict):
            build_service(handler).mkdir("/Documents/Existing")


class TestRealMoveSemantics:
    def test_move_sends_overwrite_false_and_an_absolute_destination(self) -> None:
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(201)

        build_service(handler).move("/Documents/a.pdf", "/Documents/Filed/a.pdf")

        request = seen[0]
        assert request.method == "MOVE"
        # This header is what actually stops the server clobbering a file.
        assert request.headers["Overwrite"] == "F"
        assert request.headers["Destination"].endswith("/Documents/Filed/a.pdf")


FILE_PROPFIND_XML = """<?xml version="1.0"?>
<d:multistatus xmlns:d="DAV:">
  <d:response>
    <d:href>/remote.php/dav/files/jonas/Documents/a.pdf</d:href>
    <d:propstat>
      <d:prop>
        <d:getcontentlength>19</d:getcontentlength>
        <d:getcontenttype>application/pdf</d:getcontenttype>
        <d:resourcetype/>
      </d:prop>
      <d:status>HTTP/1.1 200 OK</d:status>
    </d:propstat>
  </d:response>
</d:multistatus>
"""


class TestRealStreaming:
    def test_read_stream_yields_the_body(self) -> None:
        """Note: webdav4's open() probes with a PROPFIND before issuing the GET, so a file
        read costs two round trips. The hand-written fake could not have shown this."""
        seen: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request.method)
            if request.method == "PROPFIND":
                return httpx.Response(207, text=FILE_PROPFIND_XML)
            return httpx.Response(200, content=b"%PDF-1.7 body bytes")

        chunks = list(build_service(handler).read_stream("/Documents/a.pdf", chunk_size=8))

        assert b"".join(chunks) == b"%PDF-1.7 body bytes"
        assert seen == ["PROPFIND", "GET"]

    def test_read_stream_maps_a_missing_file_to_not_found(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(404)

        with pytest.raises(NotFoundError):
            list(build_service(handler).read_stream("/Documents/gone.pdf"))


FILEID_XML = """<?xml version="1.0"?>
<d:multistatus xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns">
  <d:response>
    <d:href>/remote.php/dav/files/jonas/Documents/invoice.pdf</d:href>
    <d:propstat>
      <d:prop><oc:fileid>4711</oc:fileid></d:prop>
      <d:status>HTTP/1.1 200 OK</d:status>
    </d:propstat>
  </d:response>
</d:multistatus>
"""


class TestFileId:
    def test_asks_for_oc_fileid_on_the_file_alone(self) -> None:
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(207, text=FILEID_XML)

        assert build_service(handler).file_id("/Documents/invoice.pdf") == "4711"
        assert seen[0].method == "PROPFIND"
        assert seen[0].headers["Depth"] == "0"
        assert b"oc:fileid" in seen[0].content

    def test_a_server_without_file_ids_answers_none(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(207, text=SINGLE_FILE_XML)

        assert build_service(handler).file_id("/Documents/invoice.pdf") is None

    def test_a_missing_file_is_not_found(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(404)

        with pytest.raises(NotFoundError):
            build_service(handler).file_id("/Documents/gone.pdf")


SEARCH_XML = """<?xml version="1.0"?>
<d:multistatus xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns">
  <d:response>
    <d:href>/remote.php/dav/files/jonas/Documents/b%26%c3%bc%20x.pdf</d:href>
    <d:propstat>
      <d:prop><oc:fileid>42</oc:fileid></d:prop>
      <d:status>HTTP/1.1 200 OK</d:status>
    </d:propstat>
  </d:response>
</d:multistatus>
"""


class TestFindByIds:
    """The reply above is what a Nextcloud 31 answered."""

    def test_one_search_returns_where_each_file_is(self) -> None:
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(207, text=SEARCH_XML)

        found = build_service(handler).find_by_ids(["42", "43"])

        assert found == {"42": "/Documents/b&ü x.pdf"}
        assert len(seen) == 1
        assert seen[0].method == "SEARCH"
        assert str(seen[0].url) == f"{BASE_URL.split('/files/')[0]}/"
        body = seen[0].content.decode()
        assert "<d:href>/files/jonas</d:href>" in body
        assert body.count("<d:literal>") == 2

    def test_asks_nothing_without_a_usable_id(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise AssertionError("no request expected")

        assert build_service(handler).find_by_ids(["<x/>"]) == {}

    def test_a_server_without_search_is_a_readable_error(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(501)

        with pytest.raises(WebDAVError):
            build_service(handler).find_by_ids(["42"])


class TestLocalOpenUrl:
    def test_asks_nextcloud_for_a_token_and_builds_the_clients_link(self) -> None:
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(200, json={"ocs": {"data": {"userId": "jonas", "token": "T0k"}}})

        url = build_service(handler).local_open_url("/Documents/a b#ü.pdf")

        assert url == ("nc://open/jonas@cloud.example.com/Documents/a%20b%23%C3%BC.pdf?token=T0k")
        assert seen[0].method == "POST"
        assert seen[0].url.path == "/ocs/v2.php/apps/files/api/v1/openlocaleditor"
        assert seen[0].headers["OCS-APIRequest"] == "true"
        assert json.loads(seen[0].content) == {"path": "/Documents/a b#ü.pdf"}

    def test_counts_from_the_users_root_when_the_connection_points_below_it(self) -> None:
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(200, json={"ocs": {"data": {"userId": "jonas", "token": "T0k"}}})

        http_client = httpx.Client(transport=httpx.MockTransport(handler))
        client = Client(base_url=f"{BASE_URL}/My%20Files/", http_client=http_client)
        url = WebDavService(client, ROOTS).local_open_url("/Documents/a.pdf")

        assert json.loads(seen[0].content) == {"path": "/My Files/Documents/a.pdf"}
        assert url == "nc://open/jonas@cloud.example.com/My%20Files/Documents/a.pdf?token=T0k"

    @pytest.mark.parametrize("status", [200, 401, 429, 500])
    def test_an_answer_without_a_token_is_a_readable_error(self, status: int) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(status, json={"ocs": {"data": []}})

        with pytest.raises(WebDAVError):
            build_service(handler).local_open_url("/Documents/a.pdf")

    def test_refuses_a_path_outside_the_permitted_roots(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise AssertionError("no request expected")

        with pytest.raises(OutsideAllowedRootsError):
            build_service(handler).local_open_url("/Private/a.pdf")
