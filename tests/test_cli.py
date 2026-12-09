import gzip
import json
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
import respx
from typer.testing import CliRunner

from jobbot.cli import app
from jobbot.sources import available
from jobbot.sources.remotive import API_URL
from jobbot.store import Store

REMOTIVE = Path(__file__).resolve().parent / "fixtures" / "remotive" / "sample.json"

runner = CliRunner()


def test_sources_lists_every_registered_connector() -> None:
    result = runner.invoke(app, ["sources"])
    assert result.exit_code == 0
    for name in available():
        assert name in result.output


@respx.mock
def test_crawl_all_hits_every_registered_source_even_if_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ADZUNA_APP_ID", "id")
    monkeypatch.setenv("ADZUNA_APP_KEY", "key")
    # Every query of every search runs against the empty mock; skip the polite delays.
    monkeypatch.setattr("time.sleep", lambda _: None)
    respx.route().mock(return_value=httpx.Response(200, json={"jobs": [], "data": []}))
    result = runner.invoke(app, ["crawl", "--dry-run", "--all", "--limit", "1"])
    assert result.exit_code == 0, result.output
    for name in available():
        # A source a search queries is labelled `source:search`.
        assert re.search(rf"^{name}(?::[\w-]+)?: ", result.output, re.MULTILINE), name
    assert respx.calls.call_count >= len(available())


@respx.mock
def test_crawl_dry_run_skips_keyed_sources_without_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ADZUNA_APP_ID", raising=False)
    monkeypatch.delenv("ADZUNA_APP_KEY", raising=False)
    result = runner.invoke(app, ["crawl", "--dry-run", "--source", "adzuna"])
    assert result.exit_code == 0, result.output
    assert "adzuna:it: skipped: missing ADZUNA_APP_ID, ADZUNA_APP_KEY" in result.output
    assert respx.calls.call_count == 0


def test_searches_lists_committed_searches() -> None:
    result = runner.invoke(app, ["searches"])
    assert result.exit_code == 0
    assert "impact-finance" in result.output
    assert "queries: adzuna, francetravail, jobicy, jobtech, reed" in result.output
    assert "Applied AI" in result.output


@respx.mock
def test_crawl_dry_run_one_search_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ADZUNA_APP_ID", raising=False)
    monkeypatch.delenv("ADZUNA_APP_KEY", raising=False)
    result = runner.invoke(
        app, ["crawl", "--dry-run", "--source", "adzuna", "--search", "impact-finance"]
    )
    assert result.exit_code == 0, result.output
    assert "adzuna:impact-finance: skipped" in result.output
    assert "adzuna:it" not in result.output


def _open_packed(gz: Path, tmp: Path) -> Store:
    raw = tmp / "unpacked.sqlite"
    with gzip.open(gz, "rb") as src, raw.open("wb") as dst:
        shutil.copyfileobj(src, dst)
    return Store(raw)


@respx.mock
def test_run_keeps_the_store_gzipped_and_migrates_a_raw_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for var in ("RESEND_API_KEY", "DIGEST_FROM", "DIGEST_TO"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr("time.sleep", lambda _: None)
    respx.get(API_URL).mock(return_value=httpx.Response(200, json=json.loads(REMOTIVE.read_text())))
    data = tmp_path / "data"
    with Store(data / "jobbot.sqlite") as legacy:  # a raw store from before ADR-0005
        legacy.start_run(since=None, now=datetime(2026, 10, 21, tzinfo=UTC))
    gz = data / "jobbot.sqlite.gz"
    args = ["run", "--db", str(gz), "--out-dir", str(data), "--source", "remotive"]
    args += ["--search", "it", "--since-days", "3650", "--no-send"]  # fixture dates are old

    first = runner.invoke(app, args)
    assert first.exit_code == 0, first.output
    assert sorted(p.name for p in data.iterdir()) == ["digests", "jobbot.sqlite.gz", "runs"]
    with _open_packed(gz, tmp_path) as store:
        assert store.count_jobs() == 2

    respx.get(API_URL).mock(return_value=httpx.Response(500))
    second = runner.invoke(app, args)
    assert second.exit_code == 1  # the only source failed; the store is still packed
    assert sorted(p.name for p in data.iterdir()) == ["digests", "jobbot.sqlite.gz", "runs"]
    with _open_packed(gz, tmp_path) as store:
        assert store.count_jobs() == 2
        last = store.last_successful_run()
        assert last is not None and last.started_at > datetime(2026, 10, 21, tzinfo=UTC)
