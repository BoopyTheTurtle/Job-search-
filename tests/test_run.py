import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
import respx

from jobbot.config import Search, SourceConfig, load_searches
from jobbot.digest.send import RESEND_URL
from jobbot.models import RoleFamily
from jobbot.run import run_all
from jobbot.sources.jobicy import API_URL as JOBICY_URL
from jobbot.sources.remotive import API_URL
from jobbot.store import Store

FIXTURES = Path(__file__).resolve().parent / "fixtures"
FIXTURE = FIXTURES / "remotive" / "sample.json"
NOW = datetime(2026, 10, 7, 6, 17, tzinfo=UTC)
CONFIGS = {"remotive": SourceConfig(terms="https://example.com")}
IT = Search(name="it", title="IT", home_country="LV", languages=["en", "fr", "lv", "es"])
IMPACT = Search(
    name="impact",
    title="Impact",
    home_country="LV",
    role_families=[RoleFamily.FINANCE_INVESTMENT, RoleFamily.INTL_DEVELOPMENT],
)


@respx.mock
def test_run_all_writes_one_digest_per_search_and_sends(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    respx.get(API_URL).mock(return_value=httpx.Response(200, json=json.loads(FIXTURE.read_text())))
    resend = respx.post(RESEND_URL).mock(return_value=httpx.Response(200, json={"id": "msg_42"}))
    monkeypatch.setenv("RESEND_API_KEY", "re_x")
    monkeypatch.setenv("DIGEST_FROM", "Bot <bot@example.com>")
    monkeypatch.setenv("DIGEST_TO", "me@example.com")

    with Store(tmp_path / "db.sqlite") as store:
        result = run_all(
            store,
            [IT, IMPACT],
            ["remotive"],
            CONFIGS,
            out_dir=tmp_path / "out",
            since_days=60,
            now=NOW,
        )
        assert result.status == "ok"
        assert result.new_jobs == 2
        it, impact = result.digests
        assert (it.search, it.strong, it.dropped) == ("it", 1, 1)  # junior Europe job kept
        assert it.email == "sent:msg_42"
        assert (impact.search, impact.shown, impact.dropped) == ("impact", 0, 2)
        assert impact.email == "skipped:nothing to show"
        assert resend.call_count == 1
        assert "IT job digest" in json.loads(resend.calls[0].request.content)["subject"]
        scored = store.get_job(store.jobs_first_seen_in(result.run_id)[0].id)
        assert scored is not None and scored.score_reasons[0] in {"[it]", "[impact]"}
        last = store.last_successful_run()
        assert last is not None and last.digest_path == f"{it.digest_path};{impact.digest_path}"

    it_md = Path(it.digest_path)
    assert it_md == tmp_path / "out" / "digests" / "it" / "2026-10-07.md"
    assert "Junior Python Developer" in it_md.read_text(encoding="utf-8")
    assert (
        Path(impact.digest_path)
        .read_text(encoding="utf-8")
        .startswith("# Impact job digest 2026-10-07")
    )
    run_json = json.loads((tmp_path / "out" / "runs" / "2026-10-07.json").read_text())
    assert [d["search"] for d in run_json["digests"]] == ["it", "impact"]
    assert run_json["digests"][0]["email"] == "sent:msg_42"
    assert run_json["sources"][0]["source"] == "remotive"


@respx.mock
def test_run_all_without_email_config_skips(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    respx.get(API_URL).mock(return_value=httpx.Response(200, json=json.loads(FIXTURE.read_text())))
    for var in ("RESEND_API_KEY", "DIGEST_FROM", "DIGEST_TO"):
        monkeypatch.delenv(var, raising=False)
    with Store(tmp_path / "db.sqlite") as store:
        result = run_all(
            store, [IT], ["remotive"], CONFIGS, out_dir=tmp_path / "out", since_days=60, now=NOW
        )
    assert result.digests[0].email.startswith("skipped:no RESEND")
    assert not result.email_failed

    with Store(tmp_path / "db2.sqlite") as store:
        result = run_all(
            store,
            [IT],
            ["remotive"],
            CONFIGS,
            out_dir=tmp_path / "out2",
            send=False,
            since_days=60,
            now=NOW,
        )
    assert result.digests[0].email == "skipped:disabled"


@respx.mock
def test_failed_email_marks_the_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    respx.get(API_URL).mock(return_value=httpx.Response(200, json=json.loads(FIXTURE.read_text())))
    respx.post(RESEND_URL).mock(return_value=httpx.Response(500, text="boom"))
    monkeypatch.setenv("RESEND_API_KEY", "re_x")
    monkeypatch.setenv("DIGEST_FROM", "Bot <bot@example.com>")
    monkeypatch.setenv("DIGEST_TO", "me@example.com")
    with Store(tmp_path / "db.sqlite") as store:
        result = run_all(
            store, [IT], ["remotive"], CONFIGS, out_dir=tmp_path / "out", since_days=60, now=NOW
        )
    assert result.email_failed


@respx.mock
def test_postings_that_reached_no_digest_lose_their_description_after_14_days(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    respx.get(API_URL).mock(return_value=httpx.Response(200, json=json.loads(FIXTURE.read_text())))
    for var in ("RESEND_API_KEY", "DIGEST_FROM", "DIGEST_TO"):
        monkeypatch.delenv(var, raising=False)

    def run(store: Store, now: datetime) -> list[str]:
        result = run_all(
            store, [IT], ["remotive"], CONFIGS, out_dir=tmp_path / "out", since_days=60, now=now
        )
        return [j.title for j in store.jobs_first_seen_in(result.run_id)]

    with Store(tmp_path / "db.sqlite") as store:
        assert sorted(run(store, NOW)) == ["Junior Python Developer", "Senior Frontend Engineer"]
        jobs = {j.title: j for j in store.iter_jobs()}
        shown, dropped = jobs["Junior Python Developer"], jobs["Senior Frontend Engineer"]
        assert dropped.description_text  # younger than 14 days: kept

        # Both postings are still listed two weeks later; neither counts as new again.
        assert run(store, NOW + timedelta(days=15)) == []
        assert store.count_jobs() == 2

        kept, pruned = store.get_job(shown.id), store.get_job(dropped.id)
        assert kept is not None and kept.description_text == shown.description_text
        assert pruned is not None and pruned.description_text == ""
        assert (pruned.title, pruned.url) == (dropped.title, dropped.url)


@respx.mock
def test_run_all_footer_shows_source_yield_per_digest(tmp_path: Path) -> None:
    respx.get(API_URL).mock(return_value=httpx.Response(200, json=json.loads(FIXTURE.read_text())))
    with Store(tmp_path / "db.sqlite") as store:
        result = run_all(
            store,
            [IT, IMPACT],
            ["remotive"],
            CONFIGS,
            out_dir=tmp_path / "out",
            send=False,
            since_days=60,
            now=NOW,
        )
    it, impact = (Path(d.digest_path).read_text(encoding="utf-8") for d in result.digests)
    assert "| Source | Fetched | New | In digest | Yield | Status |" in it
    assert "| remotive | 2 | 2 | 1 | 50% | ok" in it
    assert "| remotive | 2 | 2 | 0 | 50% | ok" in impact


@respx.mock
def test_run_all_footer_has_one_row_per_source_and_yield_within_100(tmp_path: Path) -> None:
    respx.get(API_URL).mock(return_value=httpx.Response(200, json=json.loads(FIXTURE.read_text())))
    it = IT.model_copy(update={"queries": {"remotive": {}}})
    impact = IMPACT.model_copy(update={"queries": {"remotive": {}}})
    with Store(tmp_path / "db.sqlite") as store:
        result = run_all(
            store,
            [it, impact],
            ["remotive"],
            CONFIGS,
            out_dir=tmp_path / "out",
            send=False,
            since_days=60,
            now=NOW,
        )
    it_md, impact_md = (Path(d.digest_path).read_text(encoding="utf-8") for d in result.digests)
    for text in (it_md, impact_md):
        assert text.count("| remotive") == 1
    assert "| remotive | 4 | 2 | 1 | 50% | ok" in it_md
    assert "| remotive | 4 | 2 | 0 | 50% | ok" in impact_md


@respx.mock
def test_run_all_writes_an_applied_ai_digest_beside_the_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = json.loads((FIXTURES / "jobicy" / "applied_ai.json").read_text(encoding="utf-8"))
    jobicy = respx.get(JOBICY_URL).mock(return_value=httpx.Response(200, json=payload))
    for var in ("RESEND_API_KEY", "DIGEST_FROM", "DIGEST_TO"):
        monkeypatch.delenv(var, raising=False)
    configs = {"jobicy": SourceConfig(terms="https://example.com", params={"geo": "europe"})}

    with Store(tmp_path / "db.sqlite") as store:
        result = run_all(
            store,
            load_searches(),  # the committed search files
            ["jobicy"],
            configs,
            out_dir=tmp_path / "out",
            send=False,
            since_days=60,
            now=NOW,
        )

    digests = {d.search: Path(d.digest_path).read_text(encoding="utf-8") for d in result.digests}
    assert set(digests) == {"applied-ai", "impact-finance", "it"}
    applied = digests["applied-ai"]
    assert applied.startswith("# Applied AI job digest 2026-10-07")
    assert "Applied AI Engineer" in applied
    assert "Junior AI Automation Specialist" in applied
    assert "Data Scientist" not in applied, "data science stays out of Applied AI"
    assert "Applied AI Engineer" in digests["it"], "IT keeps AI engineering jobs"
    assert "Applied AI Engineer" not in digests["impact-finance"]

    tags = [call.request.url.params.get("tag") for call in jobicy.calls]
    assert len(tags) == 2, "one Jobicy call per querying search, in one weekly pass"
    assert None in tags, "the IT search keeps the untagged Europe feed"
    assert any(t and "ai engineer" in t for t in tags), "Applied AI queries Jobicy by AI tags"
