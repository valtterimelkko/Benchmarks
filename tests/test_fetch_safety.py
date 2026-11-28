"""Tests for untrusted-input hardening of the fetchers.

Audit findings benchmarks#1 (unbounded third-party responses) and benchmarks#4
(discovered Parquet URL followed without host checks).
"""

import json
from unittest.mock import MagicMock, patch

import pytest

from benchmark_dashboard import sources
from benchmark_dashboard.sources import (
    FetchDeadlineExceeded,
    FetchTooLarge,
    _fetch_with_retry,
    _read_hf_parquet_metadata,
    _validate_hf_parquet_url,
    fetch_bytes,
    fetch_deadline,
    fetch_hf_parquet,
    fetch_text,
)


class FakeResponse:
    """Minimal stand-in for requests.Response with streaming semantics."""

    def __init__(self, body: bytes = b"", *, headers=None, status_code=200, chunks=None, encoding="utf-8"):
        self._body = body
        self._chunks = chunks
        self.headers = headers or {}
        self.status_code = status_code
        self.encoding = encoding
        self.closed = False

    # context manager protocol
    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.closed = True
        return False

    @property
    def is_redirect(self) -> bool:
        return 300 <= self.status_code < 400

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def iter_content(self, chunk_size=1):
        if self._chunks is not None:
            yield from self._chunks
            return
        for start in range(0, len(self._body), chunk_size):
            yield self._body[start : start + chunk_size]


def _get_returning(*responses):
    return patch.object(sources.requests, "get", side_effect=list(responses))


# ── benchmarks#1: byte caps ─────────────────────────────────────────────────


def test_fetch_text_streams_and_enforces_the_byte_cap():
    oversized = FakeResponse(chunks=[b"x" * 4096] * 8)
    with _get_returning(oversized) as mocked:
        with pytest.raises(FetchTooLarge):
            fetch_text("https://example.invalid/big.html", max_bytes=8192)
    assert mocked.call_args.kwargs["stream"] is True


def test_fetch_text_refuses_a_declared_oversize_content_length_before_reading():
    response = FakeResponse(b"tiny", headers={"Content-Length": "999999999"})
    with _get_returning(response):
        with pytest.raises(FetchTooLarge):
            fetch_text("https://example.invalid/big.html", max_bytes=1024)
    assert response.closed is True


def test_fetch_text_returns_decoded_text_on_the_normal_path():
    with _get_returning(FakeResponse(b"<html>ok</html>")):
        assert fetch_text("https://example.invalid/ok.html") == "<html>ok</html>"


def test_fetch_bytes_enforces_the_binary_cap():
    with _get_returning(FakeResponse(chunks=[b"y" * 2048] * 4)):
        with pytest.raises(FetchTooLarge):
            fetch_bytes("https://example.invalid/data.parquet", max_bytes=4096)


def test_fetch_bytes_returns_content_on_the_normal_path():
    with _get_returning(FakeResponse(b"PAR1data")):
        assert fetch_bytes("https://example.invalid/data.parquet") == b"PAR1data"


# ── benchmarks#1: deadlines ─────────────────────────────────────────────────


def test_fetch_refuses_to_start_after_the_deadline_has_passed():
    with fetch_deadline(0):
        with _get_returning(FakeResponse(b"never read")):
            with pytest.raises(FetchDeadlineExceeded):
                fetch_text("https://example.invalid/late.html")


def test_fetch_deadline_restores_the_previous_window():
    with fetch_deadline(60):
        with fetch_deadline(30):
            inner = sources._remaining_seconds()
        outer = sources._remaining_seconds()
    assert inner is not None and outer is not None and inner < outer
    assert sources._remaining_seconds() is None


def test_retry_loop_stops_when_the_deadline_is_exhausted():
    calls = {"n": 0}

    def fetcher():
        calls["n"] += 1
        raise ValueError("upstream down")

    with fetch_deadline(0):
        with pytest.raises(FetchDeadlineExceeded):
            _fetch_with_retry(fetcher, delays=(60.0, 60.0))
    assert calls["n"] == 1


# ── benchmarks#4: Parquet URL validation ────────────────────────────────────


@pytest.mark.parametrize(
    "url",
    [
        "https://huggingface.co/datasets/open-llm-leaderboard/contents/resolve/main/x.parquet",
        "https://datasets-server.huggingface.co/parquet?dataset=x",
        "https://us.aws.cdn.hf.co/xet-bridge-us/abc?signature=xyz",
    ],
)
def test_validate_hf_parquet_url_accepts_huggingface_hosts(url):
    assert _validate_hf_parquet_url(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "http://huggingface.co/datasets/x.parquet",  # not HTTPS
        "https://evil.example.com/x.parquet",  # unexpected host
        "https://huggingface.co.evil.example.com/x.parquet",  # suffix spoof
        "https://not-hf.co/x.parquet",  # near-miss domain
        "file:///etc/passwd",  # not a web URL
        "https://user:pass@evil.example.com/x.parquet",
    ],
)
def test_validate_hf_parquet_url_rejects_unexpected_targets(url):
    with pytest.raises(ValueError):
        _validate_hf_parquet_url(url)


def test_validate_hf_parquet_url_rejects_credentials_in_the_url():
    with pytest.raises(ValueError):
        _validate_hf_parquet_url("https://user:secret@huggingface.co/x.parquet")


def test_hf_parquet_metadata_accepts_the_expected_shape():
    payload = json.dumps(
        {
            "parquet_files": [
                {
                    "dataset": "open-llm-leaderboard/contents",
                    "config": "default",
                    "split": "train",
                    "url": "https://huggingface.co/datasets/open-llm-leaderboard/contents/resolve/refs%2Fconvert%2Fparquet/default/train/0000.parquet",
                    "size": 1109997,
                }
            ]
        }
    )
    url, size = _read_hf_parquet_metadata(payload, "open-llm-leaderboard/contents")
    assert url.startswith("https://huggingface.co/")
    assert size == 1109997


def test_hf_parquet_metadata_fails_closed_on_multiple_train_files():
    payload = json.dumps(
        {
            "parquet_files": [
                {"split": "train", "url": "https://huggingface.co/a.parquet"},
                {"split": "train", "url": "https://huggingface.co/b.parquet"},
            ]
        }
    )
    with pytest.raises(ValueError):
        _read_hf_parquet_metadata(payload, "open-llm-leaderboard/contents")


@pytest.mark.parametrize(
    "payload",
    [
        "not json at all",
        "[]",
        "{}",
        '{"parquet_files": "nope"}',
        '{"parquet_files": []}',
        '{"parquet_files": [{"split": "train"}]}',
        '{"parquet_files": [{"split": "train", "url": 42}]}',
        '{"parquet_files": [{"split": "test", "url": "https://huggingface.co/a.parquet"}]}',
    ],
)
def test_hf_parquet_metadata_fails_closed_on_unexpected_shapes(payload):
    with pytest.raises(ValueError):
        _read_hf_parquet_metadata(payload, "open-llm-leaderboard/contents")


def test_hf_parquet_metadata_rejects_a_declared_oversize_file():
    payload = json.dumps(
        {"parquet_files": [{"split": "train", "url": "https://huggingface.co/a.parquet", "size": 10**12}]}
    )
    with pytest.raises(FetchTooLarge):
        _read_hf_parquet_metadata(payload, "open-llm-leaderboard/contents", max_bytes=1024)


def test_hf_parquet_metadata_rejects_an_off_host_download_url():
    payload = json.dumps({"parquet_files": [{"split": "train", "url": "https://evil.example.com/a.parquet"}]})
    with pytest.raises(ValueError):
        _read_hf_parquet_metadata(payload, "open-llm-leaderboard/contents")


def test_fetch_hf_parquet_follows_a_validated_cdn_redirect():
    meta = json.dumps(
        {
            "parquet_files": [
                {
                    "split": "train",
                    "url": "https://huggingface.co/datasets/x/resolve/main/0000.parquet",
                    "size": 8,
                }
            ]
        }
    )
    redirect = FakeResponse(
        status_code=302,
        headers={"Location": "https://us.aws.cdn.hf.co/xet-bridge-us/abc?signature=xyz"},
    )
    payload = FakeResponse(b"PAR1data")
    with _get_returning(FakeResponse(meta.encode()), redirect, payload) as mocked:
        assert fetch_hf_parquet(sources._HF_LLB2_PARQUET_API, "open-llm-leaderboard/contents") == b"PAR1data"
    download_calls = [call for call in mocked.call_args_list if "cdn" in str(call.args[0]) or "resolve" in str(call.args[0])]
    assert download_calls, "the discovered URL was not downloaded"
    for call in download_calls:
        assert call.kwargs["allow_redirects"] is False


def test_fetch_hf_parquet_refuses_a_redirect_to_an_unexpected_host():
    meta = json.dumps(
        {"parquet_files": [{"split": "train", "url": "https://huggingface.co/datasets/x/resolve/main/0000.parquet"}]}
    )
    redirect = FakeResponse(status_code=302, headers={"Location": "https://evil.example.com/x.parquet"})
    with _get_returning(FakeResponse(meta.encode()), redirect):
        with pytest.raises(ValueError):
            fetch_hf_parquet(sources._HF_LLB2_PARQUET_API, "open-llm-leaderboard/contents")


def test_fetch_hf_parquet_enforces_the_binary_cap_while_streaming():
    meta = json.dumps(
        {"parquet_files": [{"split": "train", "url": "https://huggingface.co/datasets/x/resolve/main/0000.parquet"}]}
    )
    with _get_returning(FakeResponse(meta.encode()), FakeResponse(chunks=[b"z" * 4096] * 4)):
        with pytest.raises(FetchTooLarge):
            fetch_hf_parquet(sources._HF_LLB2_PARQUET_API, "open-llm-leaderboard/contents", max_bytes=4096)


def test_collect_all_wraps_the_run_in_a_deadline(monkeypatch):
    seen: list[float | None] = []

    def fake_collector():
        seen.append(sources._remaining_seconds())
        raise AssertionError("the collectors below are not under test")

    monkeypatch.setattr(sources, "collect_deepswe", fake_collector)
    assert sources.RUN_DEADLINE_SECONDS > 0
    with pytest.raises(AssertionError):
        sources.collect_all()
    assert seen and seen[0] is not None, "collect_all ran the collectors outside a deadline window"
    assert sources._remaining_seconds() is None
