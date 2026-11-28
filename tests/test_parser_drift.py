"""Regression tests for the three drifted collectors (audit finding benchmarks#3).

Each fixture under `tests/fixtures/` is a trimmed capture of the real current
upstream markup. Before the fix each parser returned an empty row list for that
shape, so the collectors reported `No parseable leaderboard rows found`.
"""

import json
import re
from pathlib import Path

import pytest

from benchmark_dashboard import sources
from benchmark_dashboard.sources import (
    parse_aa_agentic_index_ldjson,
    parse_aa_intelligence_index_ldjson,
    parse_next_flight_payload,
    parse_terminal_html,
)

FIXTURES = Path(__file__).parent / "fixtures"


def _fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


# ── Next.js flight payload decoding ─────────────────────────────────────────


def test_parse_next_flight_payload_joins_chunks_and_skips_partial_entries():
    html = (
        '<script>self.__next_f.push([1,"1a:[\\"$\\",\\"$L1b\\",null,{\\"initialData\\":"])</script>'
        '<script>self.__next_f.push([1,"[{\\"name\\":\\"Model A\\",\\"intelligenceIndex\\":42.5}]}"])</script>'
        '<script>self.__next_f.push([1,"1b:HL[\\"/x.css\\",\\"style\\"]\\n"])</script>'
    )
    payload = parse_next_flight_payload(html)
    assert "initialData" in payload
    assert "Model A" in payload


def test_parse_next_flight_payload_returns_empty_string_without_flight_data():
    assert parse_next_flight_payload("<html><body>nothing</body></html>") == ""


# ── AA Intelligence Index: schema.org JSON-LD no longer carries the data ─────


def test_aa_intelligence_index_reads_the_next_flight_models_array():
    rows = parse_aa_intelligence_index_ldjson(_fixture("aa_homepage_models.html"))
    assert len(rows) >= 10
    assert rows[0].rank == 1
    assert rows[0].score >= rows[-1].score
    assert rows[0].score_unit == "index points"
    assert rows[0].model
    assert rows[0].organization


def test_aa_intelligence_index_reads_the_leaderboards_models_shape():
    rows = parse_aa_intelligence_index_ldjson(_fixture("aa_leaderboards_models.html"))
    assert len(rows) >= 10
    assert all(row.score > 0 for row in rows)


def test_aa_intelligence_index_still_parses_the_legacy_ldjson_block():
    legacy = json.dumps(
        {
            "@type": "Dataset",
            "name": "Artificial Analysis Intelligence Index",
            "description": "Artificial Analysis Intelligence Index v5.0.2",
            "data": [
                {"label": "Model A", "intelligenceIndex": 40.0, "detailsUrl": "/x"},
                {"label": "Model B", "intelligenceIndex": 30.0},
            ],
        }
    )
    rows = parse_aa_intelligence_index_ldjson(f'<script type="application/ld+json">{legacy}</script>')
    assert [row.model for row in rows] == ["Model A", "Model B"]
    assert rows[0].score == 40.0


def test_aa_intelligence_index_returns_empty_for_unrelated_markup():
    assert parse_aa_intelligence_index_ldjson("<html><body>no data here</body></html>") == []


# ── AA Agentic Index: AA no longer publishes one ────────────────────────────


def test_aa_agentic_index_collector_states_the_index_was_withdrawn(monkeypatch):
    # The current AA page carries no Agentic Index dataset; no network in tests.
    monkeypatch.setattr(sources, "fetch_text", lambda url, **kwargs: _fixture("aa_leaderboards_models.html"))
    snapshot = sources.collect_aa_agentic_index()
    assert snapshot.id == "aa_agentic_index"
    assert snapshot.status == "failed"
    assert "no longer published" in (snapshot.error or "").lower()
    assert snapshot.rows == []


def test_aa_agentic_index_collector_recovers_when_aa_republishes_the_dataset(monkeypatch):
    legacy = json.dumps(
        {
            "@type": "Dataset",
            "name": "Artificial Analysis Agentic Index",
            "data": [{"label": f"Model {i}", "score": 60 - i} for i in range(12)],
        }
    )
    monkeypatch.setattr(
        sources, "fetch_text", lambda url, **kwargs: f'<script type="application/ld+json">{legacy}</script>'
    )
    snapshot = sources.collect_aa_agentic_index()
    assert snapshot.status == "ok"
    assert len(snapshot.rows) == 12


def test_aa_agentic_index_parser_keeps_working_if_aa_republishes_the_dataset():
    legacy = json.dumps(
        {
            "@type": "Dataset",
            "name": "Artificial Analysis Agentic Index",
            "data": [
                {"label": "Model A", "score": 55.0},
                {"label": "Model B", "score": 44.0},
            ],
        }
    )
    rows = parse_aa_agentic_index_ldjson(f'<script type="application/ld+json">{legacy}</script>')
    assert [row.model for row in rows] == ["Model A", "Model B"]


# ── Terminal-Bench: table data moved into the flight payload ────────────────


def test_terminal_html_reads_rows_from_the_next_flight_payload():
    rows = parse_terminal_html(_fixture("tbench_leaderboard.html"))
    assert len(rows) >= 3
    assert rows[0].rank == 1
    assert rows[0].score_unit == "% accuracy"
    assert rows[0].score > 0
    assert rows[0].model
    assert rows[0].metadata.get("agent")


def test_terminal_html_keeps_working_for_a_server_rendered_table():
    html = """
    <table><thead><tr><th>Rank</th><th>Agent</th><th>Model</th><th>Date</th><th>Accuracy</th></tr></thead>
    <tbody><tr><td>1</td><td>vix</td><td>Claude Opus 4.7</td><td>2026-05-15</td><td>90.2 %</td></tr></tbody></table>
    """
    rows = parse_terminal_html(html)
    assert rows[0].model == "Claude Opus 4.7"
    assert rows[0].score == 90.2


def test_terminal_html_returns_empty_when_neither_shape_is_present():
    assert parse_terminal_html("<html><body><p>maintenance</p></body></html>") == []
