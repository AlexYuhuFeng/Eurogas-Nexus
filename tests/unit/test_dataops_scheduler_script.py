"""CR-09 scheduler script tests (no live provider calls)."""

from __future__ import annotations

import json
import subprocess
from types import SimpleNamespace

import pytest

from eurogas_nexus.domain.dataops.contracts import FailureCategory
from eurogas_nexus.domain.dataops.registry import definition_for_source
from scripts.ops.run_dataops_scheduler import (
    _SCRIPT_COMMANDS,
    _SOURCE_ARGS,
    run_ingestor_attempt,
    run_loop,
)


def test_scheduler_maps_only_implemented_public_sources() -> None:
    assert set(_SOURCE_ARGS) == {"src-ecb", "src-entsog", "src-gie"}
    assert _SOURCE_ARGS["src-ecb"] == ("ecb",)


def test_ingestor_attempt_parses_success_report() -> None:
    def fake_runner(command, **kwargs):
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps({"ok": True, "sources": {"ECB": {"records": 12}}}),
            stderr="",
        )

    attempt = run_ingestor_attempt(fake_runner)
    result = attempt({"source_id": "src-ecb", "run_id": "run-1"}, 1)

    assert result.succeeded is True
    assert result.rows_received == 12
    assert result.lineage_refs == ["public-source-ingestor:src-ecb"]


def test_ingestor_attempt_classifies_unsupported_source_as_configuration() -> None:
    attempt = run_ingestor_attempt(subprocess.run)
    result = attempt({"source_id": "src-platts", "run_id": "run-1"}, 1)

    assert result.succeeded is False
    assert result.classification == FailureCategory.CONFIGURATION


def test_ingestor_attempt_classifies_bad_json_as_bad_response() -> None:
    def fake_runner(command, **kwargs):
        return SimpleNamespace(returncode=0, stdout="not-json", stderr="")

    result = run_ingestor_attempt(fake_runner)({"source_id": "src-ecb", "run_id": "run-1"}, 1)

    assert result.succeeded is False
    assert result.classification == FailureCategory.BAD_RESPONSE


def test_run_loop_blocks_without_database(monkeypatch, capsys) -> None:
    monkeypatch.delenv("RUNTIME_STORE_DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("EUROGAS_NEXUS_DB_DSN", raising=False)

    result = run_loop(
        interval_seconds=1,
        max_iterations=1,
        emit=lambda value: None,
    )

    assert result == 2
    captured = capsys.readouterr()
    assert "database_url_missing" not in captured.out  # emit was suppressed


def test_entsog_missing_window_is_configuration_failure_before_subprocess():
    attempt = run_ingestor_attempt(
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("Unbounded ENTSOG subprocess"))
    )
    result = attempt({"source_id": "src-entsog", "run_id": "run-one"}, 1)
    assert not result.succeeded and result.classification == FailureCategory.CONFIGURATION
    assert "entsog_window_required" in result.error_message


@pytest.mark.parametrize(
    "report",
    [
        [],
        {"ok": True, "sources": []},
        {"ok": True, "sources": {}},
        {"ok": False, "sources": {"ECB": {"records": 1}}},
        {"ok": True, "sources": {"ECB": None}},
        {"ok": True, "sources": {"ECB": {"records": True}}},
        {"ok": True, "sources": {"ECB": {"records": -1}}},
        {"ok": True, "sources": {"ECB": {"records": "1"}}},
    ],
)
def test_scheduler_refuses_invalid_report_shapes_and_counters(report):
    result = run_ingestor_attempt(
        lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout=json.dumps(report), stderr="")
    )({"source_id": "src-ecb"}, 1)
    assert not result.succeeded and result.classification == FailureCategory.BAD_RESPONSE


def _entsog_report(*, complete: bool) -> str:
    return json.dumps(
        {
            "ok": True,
            "sources": {
                "ENTSOG": {
                    "records": 3,
                    "received_records": 4,
                    "skipped_records": 1,
                    "inserted": 1,
                    "updated": 1,
                    "unchanged": 1,
                    "complete": complete,
                    "status": "SUCCEEDED_WITH_WARNINGS",
                },
                "ENTSOG-reference": {
                    "records": 0,
                    "status": "skipped_fresh",
                    "complete": None,
                },
            },
        }
    )


def test_entsog_window_pass_through_preserves_skip_warning_and_actual_counts():
    commands = []

    def runner(command, **kwargs):
        commands.append(command)
        return SimpleNamespace(returncode=0, stderr="", stdout=_entsog_report(complete=True))

    result = run_ingestor_attempt(runner, entsog_from="2026-10-10", entsog_to="2026-10-11")(
        {"source_id": "src-entsog"}, 1
    )
    command = commands[0]
    assert command[command.index("--entsog-from") + 1] == "2026-10-10"
    assert command[command.index("--entsog-to") + 1] == "2026-10-11"
    assert result.succeeded and result.rows_received == 4 and result.rows_accepted == 3
    assert result.rows_rejected == 1 and result.rows_inserted == 1 and result.duplicate_count == 1
    assert result.rows_updated == 1
    assert result.quality_issues[0].quality_code == "entsog_bounded_partial"


def test_entsog_read_that_reaches_its_bound_fails_and_is_not_retried():
    result = run_ingestor_attempt(
        lambda *a, **k: SimpleNamespace(
            returncode=0, stderr="", stdout=_entsog_report(complete=False)
        ),
        entsog_from="2026-10-10",
        entsog_to="2026-10-11",
    )({"source_id": "src-entsog"}, 1)
    assert not result.succeeded
    assert result.classification == FailureCategory.QUALITY_REJECTED
    assert [i.quality_code for i in result.quality_issues] == ["entsog_read_bound_reached"]
    assert "ENTSOG" in result.error_message and "ENTSOG-reference" not in result.error_message


def test_scheduled_public_reads_carry_complete_read_bounds() -> None:
    from eurogas_nexus.ingestion.entsog_transport import (
        ENTSOG_HARD_MAX_PAGES,
        ENTSOG_HARD_MAX_RECORDS,
        ENTSOG_MAX_PAGE_SIZE,
    )
    from scripts.ops.ingest_public_sources import _gie_plan
    from scripts.ops.run_dataops_scheduler import _SOURCE_BOUNDS

    commands = []

    def runner(command, **kwargs):
        commands.append(command)
        return SimpleNamespace(
            returncode=0,
            stderr="",
            stdout=json.dumps({"ok": True, "sources": {"x": {"records": 1}}}),
        )

    attempt = run_ingestor_attempt(runner, entsog_from="2026-10-10", entsog_to="2026-10-11")
    attempt({"source_id": "src-entsog"}, 1)
    attempt({"source_id": "src-gie"}, 1)
    entsog, gie = commands

    def value(command, flag):
        return command[command.index(flag) + 1]

    # Never the ingestor's sample default of 20 records.
    assert int(value(entsog, "--limit")) == ENTSOG_HARD_MAX_RECORDS
    assert int(value(entsog, "--entsog-page-size")) == ENTSOG_MAX_PAGE_SIZE
    assert int(value(entsog, "--entsog-max-pages")) == ENTSOG_HARD_MAX_PAGES
    # A reference read (~790 points, ~1,300 directions) fits many times over.
    assert ENTSOG_HARD_MAX_RECORDS > 10 * 1300
    assert float(value(entsog, "--entsog-reference-max-age-hours")) == 24
    # GIE runs the history driver: five years kept filled, the last week re-read, each window
    # through the gated ingestor (scripts/ops/backfill_gie_history.py).
    assert gie[1].endswith("backfill_gie_history.py")
    assert value(gie, "--years") == "5" and "--refresh" in gie and "--json" in gie
    assert int(value(gie, "--max-windows")) >= 1
    assert len(_gie_plan(["nwe"])) > 2
    assert set(_SOURCE_BOUNDS) <= set(_SOURCE_ARGS)


def test_ingestor_attempt_forwards_canonical_point_scope_only_to_entsog():
    commands = []

    def runner(command, **kwargs):
        commands.append(command)
        return SimpleNamespace(
            returncode=0,
            stderr="",
            stdout=json.dumps({"ok": True, "sources": {"ENTSOG": {"records": 1}}}),
        )

    attempt = run_ingestor_attempt(
        runner,
        entsog_from="2026-10-10",
        entsog_to="2026-10-11",
        entsog_point_directions=["B-EXIT", "a-entry,a-EXIT"],
    )
    assert attempt({"source_id": "src-entsog", "run_id": "run-one"}, 1).succeeded is True
    command = commands[0]
    assert [
        command[index + 1]
        for index, argument in enumerate(command)
        if argument == "--entsog-point-direction"
    ] == ["a-entry", "a-exit", "b-exit"]
    assert command[command.index("--entsog-from") + 1] == "2026-10-10"
    assert command[command.index("--entsog-to") + 1] == "2026-10-11"

    ecb_attempt = run_ingestor_attempt(runner, entsog_point_directions=["c-entry"])
    ecb_result = ecb_attempt({"source_id": "src-ecb", "run_id": "run-two"}, 1)
    assert ecb_result.succeeded is True
    assert "--entsog-point-direction" not in commands[-1]


def test_invalid_point_scope_refuses_before_runner_factory_runs():
    commands = []

    def runner(command, **kwargs):
        commands.append(command)
        return SimpleNamespace(returncode=0, stdout="{}", stderr="")

    with pytest.raises(ValueError, match="must end with 'entry' or 'exit'"):
        run_ingestor_attempt(runner, entsog_point_directions=["not-a-direction"])

    assert commands == []


def test_run_loop_passes_canonical_point_scope_to_attempt_factory(monkeypatch):
    from contextlib import nullcontext

    from scripts.ops import run_dataops_scheduler as scheduler

    monkeypatch.setattr(scheduler, "resolve_database_url", lambda: "configured")
    monkeypatch.setattr(
        scheduler,
        "get_session_factory",
        lambda: lambda: nullcontext(SimpleNamespace(commit=lambda: None)),
    )
    monkeypatch.setattr(scheduler, "scan_scheduler", lambda *args, **kwargs: {})
    monkeypatch.setattr(
        scheduler,
        "execute_claimed_runs",
        lambda *args, **kwargs: {"outcomes": []},
    )
    captured = {}

    def fake_factory(runner, **kwargs):
        captured.update(kwargs)
        return lambda payload, attempt: None

    monkeypatch.setattr(scheduler, "run_ingestor_attempt", fake_factory)
    result = scheduler.run_loop(
        interval_seconds=60,
        max_iterations=1,
        emit=lambda value: None,
        entsog_from="2026-10-10",
        entsog_to="2026-10-11",
        entsog_point_directions=["B-EXIT", "a-entry,a-EXIT"],
    )

    assert result == 0
    assert captured["entsog_point_directions"] == ("a-entry", "a-exit", "b-exit")


def test_main_rejects_invalid_point_scope_before_run_loop(monkeypatch):
    from scripts.ops import run_dataops_scheduler as scheduler

    monkeypatch.setattr(
        scheduler,
        "run_loop",
        lambda **kwargs: (_ for _ in ()).throw(
            AssertionError("run loop must not start with invalid point scope")
        ),
    )
    with pytest.raises(SystemExit) as exc:
        scheduler.main(["--once", "--entsog-point-direction", "not-a-direction"])

    assert exc.value.code == 2


def test_scheduler_loop_does_not_label_failed_configuration_as_ok(monkeypatch):
    from contextlib import nullcontext

    from scripts.ops import run_dataops_scheduler as scheduler

    monkeypatch.setattr(scheduler, "resolve_database_url", lambda: "configured")
    monkeypatch.setattr(
        scheduler,
        "get_session_factory",
        lambda: lambda: nullcontext(SimpleNamespace(commit=lambda: None)),
    )
    monkeypatch.setattr(scheduler, "scan_scheduler", lambda *args, **kwargs: {})
    monkeypatch.setattr(
        scheduler,
        "execute_claimed_runs",
        lambda *args, **kwargs: {
            "outcomes": [
                {"source_id": "src-entsog", "status": "FAILED", "error_category": "CONFIGURATION"}
            ]
        },
    )
    reports = []
    assert scheduler.run_loop(interval_seconds=60, max_iterations=1, emit=reports.append) == 2
    assert json.loads(reports[0])["status"] == "degraded"
    assert json.loads(reports[0])["configuration_blocks"] == {
        "src-entsog": "entsog_window_required"
    }


@pytest.mark.parametrize(
    ("source_id", "script", "flag"),
    [
        ("src-entsoe", "ingest_power.py", "--commit"),
        ("src-elexon", "ingest_power_gb.py", "--commit"),
        ("src-national-gas-supply", "ingest_national_gas_supply.py", "--commit"),
        ("src-national-gas-demand", "ingest_national_gas_demand.py", "--days"),
        ("src-remit-umm", "ingest_remit_iip.py", "--commit"),
        ("src-entsog-umm", "ingest_remit_entsog.py", "--commit"),
        ("src-gassco-umm", "ingest_remit_web_feed.py", "GASSCO_UMM"),
        ("src-gassco-nominations", "ingest_gassco_nominations.py", "--commit"),
        ("src-boe", "ingest_interest_rates.py", "SONIA"),
        ("src-ecb-estr", "ingest_interest_rates.py", "ESTR"),
        ("src-nyfed", "ingest_interest_rates.py", "SOFR"),
    ],
)
def test_script_sources_run_their_own_ingestor(source_id, script, flag) -> None:
    seen = []

    def fake_runner(command, **kwargs):
        seen.append(command)
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps({"ok": True, "sources": {"x": {"records": 3, "inserted": 1}}}),
            stderr="",
        )

    result = run_ingestor_attempt(fake_runner)({"source_id": source_id, "run_id": "r"}, 1)

    assert result.succeeded is True and result.rows_accepted == 3
    assert seen[0][1].endswith(script) and "--json" in seen[0] and flag in seen[0]
    definition = definition_for_source(source_id)
    assert definition is not None and definition.schedulable


def test_every_schedulable_source_has_a_runner() -> None:
    from eurogas_nexus.domain.dataops.registry import source_definitions

    schedulable = {d.source_id for d in source_definitions() if d.schedulable}
    assert schedulable <= set(_SOURCE_ARGS) | set(_SCRIPT_COMMANDS)


ENTSOG_OK = json.dumps({"ok": True, "sources": {"ENTSOG": {"records": 5}}})


def test_entsog_landing_history_runs_only_after_a_successful_entsog_read():
    from scripts.ops.run_dataops_scheduler import ENTSOG_HISTORY_COMMAND

    commands = []
    window = "ENTSOG 2025-10-01..2025-12-31"
    history_report = {"ok": True, "done": ["2025-10-01..2025-12-31"],
                      "sources": {window: {"records": 920, "inserted": 920}}}

    def runner(command, **kwargs):
        commands.append(command)
        if command[1].endswith(ENTSOG_HISTORY_COMMAND[0]):
            return SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(history_report))
        return SimpleNamespace(returncode=0, stderr="",
                               stdout=ENTSOG_OK)

    attempt = run_ingestor_attempt(runner, entsog_from="2026-10-10", entsog_to="2026-10-11",
                                   entsog_history=True)
    result = attempt({"source_id": "src-entsog"}, 1)
    assert result.succeeded and result.rows_accepted == 925 and result.rows_inserted == 925
    assert commands[1][1].endswith("backfill_entsog_landings.py")
    assert "entsog-landing-history" in result.lineage_refs
    # Another source never runs it; nor does a failed ENTSOG read.
    commands.clear()
    attempt({"source_id": "src-ecb"}, 1)
    assert len(commands) == 1


def test_a_failed_landing_history_step_is_a_warning_not_a_failed_attempt():
    def runner(command, **kwargs):
        if command[1].endswith("backfill_entsog_landings.py"):
            return SimpleNamespace(returncode=1, stderr="", stdout=json.dumps(
                {"ok": False, "failed": [{"codes": ["source_gate_blocked"]}], "sources": {}}))
        return SimpleNamespace(returncode=0, stderr="",
                               stdout=ENTSOG_OK)

    attempt = run_ingestor_attempt(runner, entsog_from="2026-10-10", entsog_to="2026-10-11",
                                   entsog_history=True)
    result = attempt({"source_id": "src-entsog"}, 1)
    assert result.succeeded and result.rows_accepted == 5
    assert [i.quality_code for i in result.quality_issues] == ["entsog_landing_history_incomplete"]


def test_without_the_flag_the_entsog_attempt_is_unchanged():
    commands = []

    def runner(command, **kwargs):
        commands.append(command)
        return SimpleNamespace(returncode=0, stderr="",
                               stdout=ENTSOG_OK)

    run_ingestor_attempt(runner, entsog_from="2026-10-10", entsog_to="2026-10-11")(
        {"source_id": "src-entsog"}, 1)
    assert len(commands) == 1


def test_a_bank_feed_that_is_not_connected_is_a_configuration_refusal() -> None:
    """TAR-2: src-bank-socgen runs fetch_bank_rates.py; without the firm's agreement, endpoint
    configuration or credential the script exits 3 and the attempt is CONFIGURATION."""

    seen = []

    def fake_runner(command, **kwargs):
        seen.append(command)
        return SimpleNamespace(
            returncode=3,
            stdout=json.dumps({
                "ok": False, "connected": False, "code": "credential_missing",
                "message": "the firm's own credential is not configured",
                "configuration_code": "not_connected:credential_missing",
            }),
            stderr="",
        )

    result = run_ingestor_attempt(fake_runner)({"source_id": "src-bank-socgen", "run_id": "r"}, 1)
    assert seen[0][1].endswith("fetch_bank_rates.py")
    assert seen[0][2:] == ["--institution", "SOCGEN", "--commit", "--json"]
    assert result.succeeded is False
    assert result.classification == FailureCategory.CONFIGURATION
    assert "not_connected:credential_missing" in result.error_message
    assert definition_for_source("src-bank-socgen").enabled_default is False


@pytest.mark.parametrize(
    ("source_id", "report", "category", "stored"),
    [
        # GIE IIP stopped by the platform's rate limit after storing the newest pages.
        (
            "src-remit-umm",
            {"ok": False, "failures": [{"code": "iip_upstream_refused", "partial": True}],
             "sources": {"gie_iip": {"records": 481, "inserted": 481, "updated": 0}}},
            FailureCategory.RATE_LIMITED,
            481,
        ),
        # EIA's gateway answering 502 during its own outage.
        (
            "src-eia",
            {"ok": False, "failures": [{"code": "eia_http_502"}], "sources": {}},
            FailureCategory.PROVIDER_UNAVAILABLE,
            0,
        ),
        ("src-remit-umm", {"ok": False, "failures": [{"code": "iip_timeout"}], "sources": {}},
         FailureCategory.NETWORK_TRANSIENT, 0),
    ],
)
def test_a_failed_script_is_classified_by_its_own_report(source_id, report, category, stored):
    """A script that exited non-zero used to be INTERNAL whatever its report said."""

    def fake_runner(command, **kwargs):
        return SimpleNamespace(returncode=1, stdout=json.dumps(report), stderr="refused")

    result = run_ingestor_attempt(fake_runner)({"source_id": source_id, "run_id": "r"}, 1)
    assert result.succeeded is False
    assert result.classification == category
    assert result.rows_accepted == stored
    assert result.error_message.startswith(report["failures"][0]["code"])


def test_a_failed_script_with_no_report_is_still_internal() -> None:
    def fake_runner(command, **kwargs):
        return SimpleNamespace(returncode=1, stdout="", stderr="Traceback ...")

    result = run_ingestor_attempt(fake_runner)({"source_id": "src-eia", "run_id": "r"}, 1)
    assert result.classification == FailureCategory.INTERNAL


class _Lease:
    """A scheduler lock another process holds (``held=False``) or this one holds."""

    def __init__(self, *, held: bool) -> None:
        import threading

        self.held = held
        self.lost = threading.Event()
        self.postgresql = False

    def acquire(self) -> bool:
        return self.held

    def release(self) -> None:
        self.held = False


@pytest.mark.parametrize(("held", "runs"), [(True, 1), (False, 0)])
def test_the_retention_pass_runs_only_under_the_scheduler_lock(monkeypatch, held, runs):
    """Retention by data class (application/retention.py) is part of the locked iteration: a
    standby scheduler never prunes, so two schedulers never prune at once."""

    from contextlib import nullcontext

    from scripts.ops import run_dataops_scheduler as scheduler

    monkeypatch.setattr(scheduler, "resolve_database_url", lambda: "configured")
    monkeypatch.setattr(
        scheduler,
        "get_session_factory",
        lambda: lambda: nullcontext(SimpleNamespace(commit=lambda: None)),
    )
    monkeypatch.setattr(scheduler, "scan_scheduler", lambda *args, **kwargs: {})
    monkeypatch.setattr(scheduler, "execute_claimed_runs", lambda *a, **k: {"outcomes": []})
    for name in ("evaluate_opportunities_if_due", "deliver_market_events"):
        monkeypatch.setattr(scheduler, name, lambda *a, **k: {"status": "ok"})
    calls = []
    monkeypatch.setattr(
        scheduler,
        "run_retention_if_due",
        lambda *a, **k: calls.append(1) or {"status": "not_due"},
    )
    reports = []
    scheduler.run_loop(
        interval_seconds=60,
        max_iterations=1,
        emit=reports.append,
        entsog_lookback_gas_days=7,
        lease_factory=lambda _factory: _Lease(held=held),
        sleeper=lambda _seconds: None,
    )
    assert len(calls) == runs
    if held:
        assert json.loads(reports[-1])["execution"]["retention"] == {"status": "not_due"}


def test_market_events_are_delivered_before_ingestion_starts_and_again_after_it(monkeypatch):
    """Ingestion and back-fills can take hours: the plan the desk reads must not wait for them."""

    from contextlib import nullcontext

    from scripts.ops import run_dataops_scheduler as scheduler

    monkeypatch.setattr(scheduler, "resolve_database_url", lambda: "configured")
    monkeypatch.setattr(
        scheduler,
        "get_session_factory",
        lambda: lambda: nullcontext(SimpleNamespace(commit=lambda: None)),
    )
    order = []
    monkeypatch.setattr(
        scheduler, "scan_scheduler", lambda *a, **k: order.append("ingestion") or {}
    )
    monkeypatch.setattr(scheduler, "execute_claimed_runs", lambda *a, **k: {"outcomes": []})
    monkeypatch.setattr(
        scheduler, "evaluate_opportunities_if_due", lambda *a, **k: {"status": "ok"}
    )
    monkeypatch.setattr(
        scheduler,
        "deliver_market_events",
        lambda *a, **k: order.append("events") or {"status": "ok"},
    )
    scheduler.run_loop(
        interval_seconds=60,
        max_iterations=1,
        emit=lambda _line: None,
        entsog_lookback_gas_days=7,
        lease_factory=lambda _factory: _Lease(held=True),
        sleeper=lambda _seconds: None,
    )
    assert order == ["events", "ingestion", "events"]


def test_a_lock_connection_dropped_by_a_suspend_is_taken_again_without_a_second_holder() -> None:
    """The scheduler's lock is a connection-bound advisory lock, not a timed lease: a frozen
    holder keeps it, and nothing expires while the machine is suspended. If the resume found
    the connection gone, the heartbeat thread marks it lost; the loop is a standby until the
    database has released the old session, then takes the lock once ("reacquired")."""

    import threading

    from scripts.ops.run_dataops_scheduler import _hold_lease

    class Lease:
        held = False

        def __init__(self) -> None:
            self.lost = threading.Event()
            self.free_after = 2  # the old backend lingers for two attempts
            self.attempts = 0

        def acquire(self) -> bool:
            self.attempts += 1
            if self.attempts <= self.free_after:
                return False
            self.held = True
            self.lost.clear()
            return True

    lease = Lease()
    lease.held = True
    lease.lost.set()  # the heartbeat thread saw the dropped connection after the resume
    lease.held = False
    said: list[str] = []
    assert _hold_lease(lease, None, said.append) is False
    assert _hold_lease(lease, None, said.append) is False
    assert "standby" in said[0]
    assert _hold_lease(lease, None, said.append) is True
    assert lease.held and not lease.lost.is_set()
    assert _hold_lease(lease, None, said.append) is True  # holding it: nothing is retaken
    assert lease.attempts == 3
