from contextlib import contextmanager
from pathlib import Path
import subprocess
import sys
from unittest.mock import Mock

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

import app.core.rate_limit as rate_limit
import app.evaluate_intents as evaluation_cli
import app.evaluation.backend_probe as backend_probe
from app.core.config import Settings, settings
from app.core.database import create_database_schema
from app.evaluate_intents import (
    evaluation_process_lock,
    evaluation_rate_limit_scope,
)
from app.evaluation.backend_probe import (
    BackendPolicyProbe,
    EvaluationExecutionError,
    EvaluationRateLimitASGI,
    EvaluationRateLimitOverride,
    create_evaluation_test_client,
    rate_limit_schema_is_ready,
)
from app.models import Base, RateLimitBucket


def test_rate_limit_bucket_is_registered_in_application_metadata() -> None:
    assert Base.metadata.tables["rate_limit_buckets"] is RateLimitBucket.__table__
    assert set(
        RateLimitBucket.__table__.primary_key.columns.keys()
    ) == {"scope", "subject_hash"}


def test_schema_only_provisioning_creates_metadata_tables_without_legacy_updates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    create_all = Mock()
    engine = Mock()
    monkeypatch.setattr(Base.metadata, "create_all", create_all)

    create_database_schema(engine, apply_compatibility_updates=False)

    create_all.assert_called_once_with(bind=engine)
    engine.begin.assert_not_called()


class _SchemaInspector:
    def __init__(
        self,
        *,
        present: bool = True,
        columns: set[str] | None = None,
        primary_key: list[str] | None = None,
    ) -> None:
        self.present = present
        self.columns = columns or {
            "scope",
            "subject_hash",
            "request_count",
            "expires_at",
        }
        self.primary_key = primary_key or ["scope", "subject_hash"]

    def has_table(self, table_name: str) -> bool:
        assert table_name == "rate_limit_buckets"
        return self.present

    def get_columns(self, table_name: str) -> list[dict[str, str]]:
        assert table_name == "rate_limit_buckets"
        return [{"name": column} for column in self.columns]

    def get_pk_constraint(self, table_name: str) -> dict[str, list[str]]:
        assert table_name == "rate_limit_buckets"
        return {"constrained_columns": self.primary_key}


def test_rate_limit_schema_preflight_checks_table_columns_and_upsert_key() -> None:
    assert rate_limit_schema_is_ready(_SchemaInspector())
    assert not rate_limit_schema_is_ready(_SchemaInspector(present=False))
    assert not rate_limit_schema_is_ready(
        _SchemaInspector(columns={"scope", "subject_hash", "expires_at"})
    )
    assert not rate_limit_schema_is_ready(
        _SchemaInspector(primary_key=["scope"])
    )


def test_unavailable_rate_limit_storage_fails_closed_without_leaking_details(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    private_detail = "private database connection detail"

    class _UnavailableSession:
        def execute(self, statement: object) -> None:
            raise SQLAlchemyError(private_detail)

    @contextmanager
    def unavailable_session():
        yield _UnavailableSession()

    monkeypatch.setattr(rate_limit, "session_scope", unavailable_session)
    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/eval/token",
            "headers": [],
            "client": ("127.0.0.1", 54321),
        }
    )

    with pytest.raises(HTTPException) as error:
        rate_limit.enforce_rate_limits(
            request,
            (
                rate_limit.RateLimitPolicy(
                    scope="evaluation_ip",
                    subject=None,
                    limit=40,
                    window_seconds=900,
                ),
            ),
        )

    assert error.value.status_code == 503
    assert error.value.detail == "Request protection is temporarily unavailable."
    assert private_detail not in str(error.value.detail)
    assert private_detail not in caplog.text


def test_evaluation_rate_limit_is_finite_scoped_and_restored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "evaluation_rate_limit_requests", 10)
    configured_limit = settings.evaluation_rate_limit_requests
    override = EvaluationRateLimitOverride()

    with pytest.raises(RuntimeError, match="evaluation probe failed"):
        with evaluation_rate_limit_scope(41, override) as limit:
            assert limit == 41
            assert override.limit == 41
            assert settings.evaluation_rate_limit_requests == configured_limit
            raise RuntimeError("evaluation probe failed")

    assert override.limit is None
    assert settings.evaluation_rate_limit_requests == configured_limit


def test_evaluation_rate_limit_override_is_local_to_its_asgi_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "evaluation_rate_limit_requests", 10)
    app = FastAPI()

    @app.get("/limit")
    def get_limit(request: Request) -> dict[str, int | None]:
        return {
            "limit": getattr(request.state, "evaluation_rate_limit_override", None)
        }

    override = EvaluationRateLimitOverride()
    client = TestClient(EvaluationRateLimitASGI(app, override))

    with evaluation_rate_limit_scope(41, override):
        assert client.get("/limit").json() == {"limit": 41}

    assert client.get("/limit").json() == {"limit": None}
    assert settings.evaluation_rate_limit_requests == 10


def test_evaluator_clients_have_independent_run_allowances() -> None:
    app = FastAPI()
    request_counts: dict[tuple[str, str], int] = {}

    @app.get("/limited")
    def limited(request: Request) -> dict[str, int | str]:
        client_host = request.client.host
        bucket_identity = (
            "evaluation_ip",
            rate_limit._subject_hash(
                "client_ip",
                client_host.strip().lower(),
            ),
        )
        count = request_counts.get(bucket_identity, 0) + 1
        request_counts[bucket_identity] = count
        limit = request.state.evaluation_rate_limit_override
        if count > limit:
            raise HTTPException(status_code=429)
        return {"count": count, "host": client_host}

    first_override = EvaluationRateLimitOverride()
    second_override = EvaluationRateLimitOverride()
    first_engine = Mock()
    second_engine = Mock()
    first_probe = create_evaluation_test_client(app, first_override, first_engine)
    second_probe = create_evaluation_test_client(app, second_override, second_engine)
    first_client = first_probe.client
    second_client = second_probe.client

    try:
        with first_override.scope(2, 1), second_override.scope(2, 1):
            first_response = first_client.get("/limited").json()
            assert first_response["count"] == 1
            assert first_client.get("/limited").json()["count"] == 2
            assert first_client.get("/limited").status_code == 429
            second_response = second_client.get("/limited").json()
            assert second_response["count"] == 1
            assert second_response["host"] != first_response["host"]
    finally:
        first_client.close()
        second_client.close()
        first_engine.dispose()
        second_engine.dispose()


def test_evaluator_client_setup_closes_client_and_engine_without_masking_error(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = Mock()
    client.close.side_effect = RuntimeError("client close failure")
    engine = Mock()
    engine.dispose.side_effect = RuntimeError("engine dispose failure")

    def fail_probe_construction(*_args, **_kwargs):
        raise ValueError("probe setup failure")

    monkeypatch.setattr(backend_probe, "TestClient", lambda *_args, **_kwargs: client)
    monkeypatch.setattr(backend_probe, "BackendPolicyProbe", fail_probe_construction)

    with pytest.raises(ValueError, match="probe setup failure"):
        create_evaluation_test_client(
            FastAPI(),
            EvaluationRateLimitOverride(),
            engine,
        )

    client.close.assert_called_once_with()
    engine.dispose.assert_called_once_with()
    assert "client close failure" in caplog.text
    assert "engine dispose failure" in caplog.text


def test_evaluator_cleanup_deletes_only_its_hashed_evaluation_bucket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client_host = "evaluation-unit-test-host"
    expected_hash = rate_limit._subject_hash(
        "client_ip", client_host.strip().lower()
    )
    executed: list[object] = []

    class _Session:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

        def execute(self, statement: object) -> None:
            executed.append(statement)

        def commit(self) -> None:
            pass

    engine = Mock()
    client = Mock()
    monkeypatch.setattr(backend_probe, "Session", lambda _: _Session())
    probe = BackendPolicyProbe(
        client,
        engine,
        evaluation_client_host=client_host,
    )

    probe.close()

    assert len(executed) == 1
    sql = str(executed[0].compile(compile_kwargs={"literal_binds": True}))
    assert "scope = 'evaluation_ip'" in sql
    assert f"subject_hash = '{expected_hash}'" in sql
    assert "signup_ip" not in sql
    assert "login_ip" not in sql
    client.close.assert_called_once_with()
    engine.dispose.assert_called_once_with()


def test_evaluation_process_lock_rejects_an_overlapping_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        evaluation_cli, "EVALUATION_LOCK_PATH", tmp_path / "evaluation.lock"
    )

    with evaluation_process_lock():
        with pytest.raises(EvaluationExecutionError, match="already running"):
            with evaluation_process_lock():
                pytest.fail("overlapping evaluation unexpectedly acquired the lock")


def test_evaluation_process_lock_rejects_another_process(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    lock_path = tmp_path / "evaluation.lock"
    monkeypatch.setattr(evaluation_cli, "EVALUATION_LOCK_PATH", lock_path)
    child_script = (
        "import sys\n"
        "from pathlib import Path\n"
        "import app.evaluate_intents as cli\n"
        "from app.evaluation.backend_probe import EvaluationExecutionError\n"
        "cli.EVALUATION_LOCK_PATH = Path(sys.argv[1])\n"
        "try:\n"
        "    with cli.evaluation_process_lock():\n"
        "        pass\n"
        "except EvaluationExecutionError:\n"
        "    raise SystemExit(23)\n"
        "raise SystemExit(0)\n"
    )

    with evaluation_process_lock():
        result = subprocess.run(
            [sys.executable, "-c", child_script, str(lock_path)],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )

    assert result.returncode == 23


def test_evaluator_main_uses_local_limit_without_running_real_evaluation(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    monkeypatch.setattr(settings, "evaluation_rate_limit_requests", 10)
    configured_limit = settings.evaluation_rate_limit_requests
    override = EvaluationRateLimitOverride()
    probe = type(
        "FakeProbe",
        (),
        {
            "evaluation_rate_limit_override": override,
            "close": Mock(),
        },
    )()
    cases = [object() for _ in range(40)]

    class FakeReport:
        failed = 0

        def to_json(self) -> str:
            return "{}"

    monkeypatch.setattr(
        evaluation_cli, "EVALUATION_LOCK_PATH", tmp_path / "evaluation.lock"
    )
    monkeypatch.setattr(
        evaluation_cli, "resolve_intents_path", lambda path, dataset_dir: Path("unused")
    )
    monkeypatch.setattr(evaluation_cli, "load_intents", lambda path: cases)
    monkeypatch.setattr(
        evaluation_cli, "prepare_guarded_evaluation_client", lambda: probe
    )

    def fake_evaluate_intents(actual_cases, actual_probe, *, context):
        assert actual_cases is cases
        assert actual_probe is probe
        assert override.limit == 41
        assert context["evaluation_rate_limit_requests"] == 41
        assert settings.evaluation_rate_limit_requests == configured_limit
        return FakeReport()

    monkeypatch.setattr(
        evaluation_cli, "evaluate_intents", fake_evaluate_intents
    )

    assert evaluation_cli.main([]) == 0
    assert override.limit is None
    probe.close.assert_called_once_with()
    assert capsys.readouterr().out == "{}\n"


def test_evaluator_main_closes_probe_and_preserves_evaluation_error(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
) -> None:
    override = EvaluationRateLimitOverride()
    cleanup_attempted = Mock()
    client = Mock()
    engine = Mock()

    class _FailedCleanupSession:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

        def execute(self, _statement: object) -> None:
            cleanup_attempted()
            raise RuntimeError("cleanup failure")

    monkeypatch.setattr(
        backend_probe, "Session", lambda _engine: _FailedCleanupSession()
    )
    probe = BackendPolicyProbe(
        client,
        engine,
        evaluation_rate_limit_override=override,
        evaluation_client_host="evaluation-exception-path",
    )
    monkeypatch.setattr(
        evaluation_cli, "EVALUATION_LOCK_PATH", tmp_path / "evaluation.lock"
    )
    monkeypatch.setattr(
        evaluation_cli, "resolve_intents_path", lambda path, dataset_dir: Path("unused")
    )
    monkeypatch.setattr(evaluation_cli, "load_intents", lambda path: [object()])
    monkeypatch.setattr(
        evaluation_cli, "prepare_guarded_evaluation_client", lambda: probe
    )

    def fail_evaluation(*_args, **_kwargs):
        raise ValueError("original evaluation failure")

    monkeypatch.setattr(evaluation_cli, "evaluate_intents", fail_evaluation)

    assert evaluation_cli.main([]) == 2
    cleanup_attempted.assert_called_once_with()
    client.close.assert_called_once_with()
    engine.dispose.assert_called_once_with()
    captured = capsys.readouterr()
    assert "Evaluation setup failed (ValueError)" in captured.err
    assert "original evaluation failure" not in captured.err
    assert "cleanup failure" in caplog.text


def test_evaluation_rate_limit_scope_rejects_nonpositive_request_count() -> None:
    override = EvaluationRateLimitOverride()

    with pytest.raises(ValueError, match="must be positive"):
        with evaluation_rate_limit_scope(0, override):
            pytest.fail("invalid evaluation request count unexpectedly accepted")

    assert override.limit is None


def test_production_rate_limit_defaults_remain_unchanged() -> None:
    defaults = Settings.model_fields

    assert defaults["evaluation_rate_limit_requests"].default == 10
    assert defaults["signup_rate_limit_requests"].default == 10
    assert defaults["signup_identity_rate_limit_requests"].default == 3
    assert defaults["login_rate_limit_requests"].default == 60
    assert defaults["login_identity_rate_limit_requests"].default == 5
    assert defaults["rate_limit_window_seconds"].default == 900
