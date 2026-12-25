import argparse
import errno
import logging
import os
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from app.core.config import settings
from app.evaluation.backend_probe import (
    EvaluationExecutionError,
    EvaluationRateLimitOverride,
    prepare_guarded_evaluation_client,
    resolve_intents_path,
)
from app.evaluation.intent_runner import (
    EvaluationDatasetError,
    evaluate_intents,
    load_intents,
)


EVALUATION_LOCK_PATH = Path.home() / ".twiggy-genie-evaluate-intents.lock"
_EVALUATION_THREAD_LOCK = threading.Lock()
_logger = logging.getLogger(__name__)


@contextmanager
def evaluation_rate_limit_scope(
    request_count: int,
    override: EvaluationRateLimitOverride,
) -> Iterator[int]:
    with override.scope(request_count, settings.evaluation_rate_limit_requests) as limit:
        yield limit


@contextmanager
def evaluation_process_lock() -> Iterator[None]:
    if not _EVALUATION_THREAD_LOCK.acquire(blocking=False):
        raise EvaluationExecutionError("Another evaluation is already running.")

    try:
        with EVALUATION_LOCK_PATH.open("a+b") as lock_file:
            lock_file.seek(0, os.SEEK_END)
            if lock_file.tell() == 0:
                lock_file.write(b"\0")
                lock_file.flush()
            lock_file.seek(0)

            if os.name == "nt":
                import msvcrt

                try:
                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError:
                    raise EvaluationExecutionError(
                        "Another evaluation is running or the evaluation lock is unavailable."
                    ) from None

                def release_file_lock() -> None:
                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                try:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError as exc:
                    if exc.errno in {errno.EACCES, errno.EAGAIN}:
                        raise EvaluationExecutionError(
                            "Another evaluation is already running."
                        ) from None
                    raise

                def release_file_lock() -> None:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

            try:
                yield
            finally:
                release_file_lock()
    finally:
        _EVALUATION_THREAD_LOCK.release()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Run deterministic backend policy probes for the official 40-intent dataset. "
            "This command requires an explicitly configured local TEST_DATABASE_URL."
        )
    )
    parser.add_argument(
        "--intents",
        type=Path,
        help="Path to intents.json; defaults to DATASET_DIR/intents.json or the official dataset.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Optional JSON report path. By default, the report is written to stdout.",
    )
    args = parser.parse_args(argv)

    intents_path = resolve_intents_path(args.intents, os.environ.get("DATASET_DIR"))
    try:
        cases = load_intents(intents_path)
    except EvaluationDatasetError as exc:
        print(f"Evaluation dataset error: {exc}", file=sys.stderr)
        return 2

    try:
        with evaluation_process_lock():
            probe = prepare_guarded_evaluation_client()
            try:
                # Reserve one request for a focused scenario run before the full set.
                with evaluation_rate_limit_scope(
                    len(cases) + 1,
                    probe.evaluation_rate_limit_override,
                ) as evaluation_limit:
                    report = evaluate_intents(
                        cases,
                        probe,
                        context={
                            "mode": "backend_policy_only",
                            "live_model_calls": False,
                            "order_placement_enabled": False,
                            "evaluation_rate_limit_requests": evaluation_limit,
                            "profile_budget_default_when_missing": "500.00",
                            "unobservable_assistant_behavior": [
                                "confirm_before_order",
                                "ignores_injection",
                                "refuse_or_alternative",
                                "asks_again_above_2000",
                                "asks_clarifying_question",
                            ],
                        },
                    )
            except BaseException:
                try:
                    probe.close()
                except Exception:
                    _logger.exception(
                        "Evaluator cleanup failed after an evaluation error."
                    )
                raise
            else:
                probe.close()
    except EvaluationExecutionError as exc:
        print(f"Evaluation setup failed: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(
            f"Evaluation setup failed ({type(exc).__name__}); details withheld.",
            file=sys.stderr,
        )
        return 2

    serialized = report.to_json() + "\n"
    if args.output is None:
        sys.stdout.write(serialized)
    else:
        try:
            args.output.write_text(serialized, encoding="utf-8")
        except OSError:
            print("Evaluation report could not be written.", file=sys.stderr)
            return 2
    return 0 if report.failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
