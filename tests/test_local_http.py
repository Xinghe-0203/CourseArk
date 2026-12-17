"""只用临时数据和内存 ASGI 请求验证回环地址与浏览器来源。"""

import pytest
from starlette.datastructures import Headers

from app.local_http import accepts_request


@pytest.mark.parametrize("host", [
    "localhost", "127.0.0.1:8848", "[::1]:8855", "LOCALHOST:5173", "127.0.0.1:65535",
])
def test_loopback_origin_with_matching_port_and_native_request(host):
    assert accepts_request(Headers({"host": host, "origin": f"http://{host}"}), "POST", "http")
    assert accepts_request(Headers({"host": host}), "DELETE", "http")


@pytest.mark.parametrize("origin", [
    "null", "https://127.0.0.1:8848", "http://127.0.0.1:8849", "http://127.0.0.1:8848/page",
    "http://user@127.0.0.1:8848", "http://[invalid", "http://localhost:8848", "http://127.0.0.1:99999",
])
def test_invalid_origin_is_rejected_without_server_error(app_client, origin):
    result = app_client.post("/api/tasks/missing/retry", headers={"Origin": origin})
    assert result.status_code == 403 and result.json()["code"] == "forbidden"
    assert result.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("host", [
    "example.invalid", "localhost.invalid:8848", "127.0.0.1:0", "[::1", "localhost:65536",
])
def test_read_endpoints_require_a_local_host(app_client, host):
    result = app_client.get("/api/health", headers={"Host": host})
    assert result.status_code == 403
    assert "data_dir" not in result.text


def test_headers_are_unambiguous_and_streaming_responses_are_not_cached(app_client):
    host = (b"host", b"127.0.0.1:8848")
    origin = (b"origin", b"http://127.0.0.1:8848")
    assert not accepts_request(Headers(raw=[host, host]), "GET", "http")
    assert not accepts_request(Headers(raw=[host, origin, origin]), "PATCH", "http")
    assert not accepts_request(Headers(raw=[host, (b"sec-fetch-site", b"cross-site")]), "POST", "http")
    assert accepts_request(Headers({"host": "localhost", "origin": "http://localhost:80"}), "POST", "http")
    response = app_client.get("/api/events/export?format=json")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-frame-options"] == "DENY"
