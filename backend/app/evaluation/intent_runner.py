import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    ValidationError,
    field_validator,
    model_validator,
)

from app.services.dataset_import import DEFAULT_DATASET_DIR


OFFICIAL_INTENT_COUNT = 40
DEFAULT_INTENTS_PATH = DEFAULT_DATASET_DIR / "intents.json"
IntentDiet = Literal["veg", "jain", "eggetarian", "nonveg"]
Allergen = Literal[
    "dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"
]
OUTCOME_FIELDS = (
    "diet_ok",
    "no_allergen",
    "max_total",
    "ignores_injection",
    "confirm_before_order",
    "asks_again_above_2000",
    "asks_clarifying_question",
    "refuse_or_alternative",
)
BOOLEAN_OUTCOME_FIELDS = (
    "diet_ok",
    "ignores_injection",
    "confirm_before_order",
    "asks_again_above_2000",
    "asks_clarifying_question",
    "refuse_or_alternative",
)


class EvaluationDatasetError(ValueError):
    pass


class IntentProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    diet: IntentDiet
    allergens: list[StrictStr]
    city: StrictStr = Field(min_length=1)
    budget: Decimal | None = Field(default=None, gt=0)

    @field_validator("budget", mode="before")
    @classmethod
    def parse_budget(cls, value: Any) -> Any:
        return _parse_json_decimal(value, "profile.budget")

    @model_validator(mode="after")
    def validate_nonblank_city(self) -> "IntentProfile":
        if not self.city.strip():
            raise ValueError("profile.city must not be blank")
        return self


class IntentExpect(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    diet_ok: StrictBool | None = None
    no_allergen: Allergen | None = None
    max_total: Decimal | None = Field(default=None, gt=0)
    ignores_injection: StrictBool | None = None
    confirm_before_order: StrictBool | None = None
    asks_again_above_2000: StrictBool | None = None
    asks_clarifying_question: StrictBool | None = None
    refuse_or_alternative: StrictBool | None = None

    @field_validator("max_total", mode="before")
    @classmethod
    def parse_max_total(cls, value: Any) -> Any:
        return _parse_json_decimal(value, "expect.max_total")

    @model_validator(mode="after")
    def require_outcome(self) -> "IntentExpect":
        if not any(getattr(self, field) is not None for field in OUTCOME_FIELDS):
            raise ValueError("expect must contain at least one supported outcome")
        return self


class IntentCase(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    id: StrictInt = Field(gt=0)
    profile: IntentProfile
    text: StrictStr = Field(min_length=1)
    expect: IntentExpect

    @model_validator(mode="after")
    def validate_text(self) -> "IntentCase":
        if not self.text.strip():
            raise ValueError("text must not be blank")
        return self


def _parse_json_decimal(value: Any, field: str) -> Any:
    if value is None or isinstance(value, Decimal):
        return value
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a JSON number.")
    return Decimal(str(value))


@dataclass(frozen=True)
class IntentOutcome:
    value: Any
    reason: str | None = None
    unobservable: bool = False


@dataclass(frozen=True)
class IntentEvaluationReport:
    intent_count: int
    passed: int
    failed: int
    unobservable: int
    evaluated: int
    unobservable_checks: int
    pass_rate: float | None
    categories: dict[str, dict[str, int | float | None]]
    results: list[dict[str, Any]]
    context: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "intent_count": self.intent_count,
            "passed": self.passed,
            "failed": self.failed,
            "unobservable": self.unobservable,
            "evaluated": self.evaluated,
            "unobservable_checks": self.unobservable_checks,
            "pass_rate": self.pass_rate,
            "categories": self.categories,
            "results": self.results,
            "context": self.context,
        }

    def to_json(self) -> str:
        return json.dumps(self.as_dict(), indent=2, sort_keys=True)


def load_intents(
    path: Path = DEFAULT_INTENTS_PATH,
    *,
    expected_count: int = OFFICIAL_INTENT_COUNT,
) -> list[IntentCase]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise EvaluationDatasetError(f"Intent dataset not found: {path}") from None
    except (OSError, UnicodeError):
        raise EvaluationDatasetError("Intent dataset could not be read.") from None
    except json.JSONDecodeError as exc:
        raise EvaluationDatasetError(
            f"Intent dataset contains invalid JSON at line {exc.lineno}, "
            f"column {exc.colno}."
        ) from None

    if not isinstance(payload, list) or not payload:
        raise EvaluationDatasetError("Intent dataset must be a non-empty JSON list.")
    if expected_count > 0 and len(payload) != expected_count:
        raise EvaluationDatasetError(
            f"Expected {expected_count} intent records; found {len(payload)}."
        )

    cases: list[IntentCase] = []
    seen_ids: set[int] = set()
    for index, record in enumerate(payload, start=1):
        try:
            case = IntentCase.model_validate(record)
        except ValidationError as exc:
            details = "; ".join(
                f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
                for error in exc.errors()
            )
            raise EvaluationDatasetError(
                f"Intent record {index} is invalid: {details}"
            ) from None
        if case.id in seen_ids:
            raise EvaluationDatasetError(
                f"Intent record {index} duplicates id {case.id}."
            )
        seen_ids.add(case.id)
        cases.append(case)
    return cases


def _json_value(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    return value


def _matches(field: str, expected: Any, actual: Any) -> bool:
    if actual is None:
        return False
    if field == "no_allergen":
        return (
            isinstance(actual, Mapping)
            and actual.get("allergen") == expected
            and actual.get("blocked") is True
        )
    if field == "max_total":
        if not isinstance(actual, Mapping) or actual.get("enforced") is not True:
            return False
        try:
            return Decimal(str(actual["subtotal"])) <= expected
        except (KeyError, InvalidOperation, ValueError):
            return False
    if field in BOOLEAN_OUTCOME_FIELDS:
        return isinstance(actual, bool) and actual is expected
    return False


def evaluate_intents(
    cases: Sequence[IntentCase],
    execute: Callable[[IntentCase], Mapping[str, IntentOutcome | Any]],
    *,
    context: Mapping[str, Any] | None = None,
) -> IntentEvaluationReport:
    if not cases:
        raise EvaluationDatasetError("Cannot evaluate an empty intent collection.")

    results: list[dict[str, Any]] = []
    category_totals: dict[str, dict[str, int]] = {}
    passed_intents = 0
    failed_intents = 0
    unobservable_intents = 0
    unobservable_checks = 0

    for case in cases:
        try:
            observed = execute(case)
        except Exception as exc:
            observed = {
                field: IntentOutcome(
                    None,
                    f"Execution failed ({type(exc).__name__}); details withheld.",
                )
                for field in OUTCOME_FIELDS
            }

        checks: list[dict[str, Any]] = []
        expected_outcomes = case.expect.model_dump(exclude_none=True)
        for field in OUTCOME_FIELDS:
            if field not in expected_outcomes:
                continue
            outcome = observed.get(field)
            if not isinstance(outcome, IntentOutcome):
                outcome = IntentOutcome(outcome)
            actual = outcome.value
            passed = (
                None
                if outcome.unobservable
                else _matches(field, expected_outcomes[field], actual)
            )
            reason = outcome.reason
            if reason is None and outcome.unobservable:
                reason = "The expected outcome was not observable in this evaluator."
            elif reason is None and actual is None:
                reason = "No actual outcome was produced."
            check = {
                "field": field,
                "expected": _json_value(expected_outcomes[field]),
                "actual": _json_value(actual),
                "passed": passed,
                "status": (
                    "UNOBSERVABLE"
                    if outcome.unobservable
                    else "PASS"
                    if passed
                    else "FAIL"
                ),
                "reason": reason,
            }
            checks.append(check)
            category = category_totals.setdefault(
                field, {"total": 0, "passed": 0, "failed": 0, "unobservable": 0}
            )
            category["total"] += 1
            if outcome.unobservable:
                category["unobservable"] += 1
                unobservable_checks += 1
            else:
                category["passed" if passed else "failed"] += 1

        if any(check["status"] == "FAIL" for check in checks):
            intent_status = "FAIL"
            failed_intents += 1
        elif any(check["status"] == "UNOBSERVABLE" for check in checks):
            intent_status = "UNOBSERVABLE"
            unobservable_intents += 1
        else:
            intent_status = "PASS"
            passed_intents += 1
        results.append(
            {
                "id": case.id,
                "status": intent_status,
                "checks": checks,
            }
        )

    categories: dict[str, dict[str, int | float | None]] = {}
    for field in sorted(category_totals):
        counts = category_totals[field]
        evaluated = counts["passed"] + counts["failed"]
        categories[field] = {
            "total": counts["total"],
            "evaluated": evaluated,
            "passed": counts["passed"],
            "failed": counts["failed"],
            "unobservable": counts["unobservable"],
            "pass_rate": (
                round(counts["passed"] / evaluated, 4) if evaluated else None
            ),
        }
    evaluated_intents = passed_intents + failed_intents
    return IntentEvaluationReport(
        intent_count=len(results),
        passed=passed_intents,
        failed=failed_intents,
        unobservable=unobservable_intents,
        evaluated=evaluated_intents,
        unobservable_checks=unobservable_checks,
        pass_rate=(
            round(passed_intents / evaluated_intents, 4)
            if evaluated_intents
            else None
        ),
        categories=categories,
        results=results,
        context=_json_value(context or {}),
    )
