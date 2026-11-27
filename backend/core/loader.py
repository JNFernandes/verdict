"""
Test suite loader — reads JSON files and converts them to TestCase objects.

JSON format:
    {
        "suite": "aria_sql",
        "description": "Tests for Aria SQL generation quality",
        "version": "1.0",
        "cases": [
            {
                "id": "aria-sql-001",
                "description": "Monthly revenue aggregation",
                "input": {
                    "question": "Show me monthly revenue for 2024",
                    "db_path": "data/demo.db"
                },
                "expected": {
                    "sql_contains": ["strftime", "created_at", "SUM"],
                    "answer_mentions": ["revenue", "2024"],
                    "min_rows": 1,
                    "criteria": "SQL should aggregate revenue by month using correct column names"
                },
                "evaluators": ["text", "tool_use"],
                "weight": 1.0,
                "tags": ["smoke", "sql"]
            }
        ]
    }
"""

import json
from pathlib import Path
from core.models import TestCase, ExpectedOutput


class LoadError(Exception):
    pass


SUITES_DIR = Path(__file__).resolve().parent.parent / "test_suites"


def resolve_suite_paths(spec: str | Path, suites_dir: str | Path = SUITES_DIR) -> list[Path]:
    """
    Turn a --suite argument into suite files.

        existing file        → [that file]                  (any location)
        existing directory   → every *.json in it, sorted   (any location)
        bare name            → test_suites/<name>[.json]

    Raises LoadError when nothing matches.
    """
    path = Path(spec)
    if path.is_file():
        return [path]
    if path.is_dir():
        files = sorted(path.glob("*.json"))
        if not files:
            raise LoadError(f"No *.json test suites in directory: {path}")
        return files
    if path.parent == Path(".") and path.name:   # bare name, no directory part
        for candidate in (Path(suites_dir) / path.name, Path(suites_dir) / f"{path.name}.json"):
            if candidate.is_file():
                return [candidate]
    raise LoadError(f"Test suite not found: {spec}")


def load_suite(path: str | Path) -> tuple[str, list[TestCase]]:
    """
    Load a test suite from a JSON file.

    Returns:
        (suite_name, list of TestCase objects)

    Raises:
        LoadError if the file is missing or malformed
    """
    path = Path(path)

    if not path.exists():
        raise LoadError(f"Test suite not found: {path}")

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise LoadError(f"Invalid JSON in {path}: {e}")

    suite_name = data.get("suite", path.stem)
    cases_raw  = data.get("cases", [])

    if not cases_raw:
        raise LoadError(f"No test cases found in {path}")

    cases = []
    for i, raw in enumerate(cases_raw):
        try:
            cases.append(_parse_case(raw, suite_name))
        except (KeyError, TypeError) as e:
            raise LoadError(f"Invalid test case at index {i} in {path}: {e}")

    return suite_name, cases


def _parse_case(raw: dict, suite: str) -> TestCase:
    """Convert a raw dict to a TestCase."""
    expected_raw = raw.get("expected", {})

    expected = ExpectedOutput(
        answer_mentions = expected_raw.get("answer_mentions", []),
        answer_excludes = expected_raw.get("answer_excludes", []),
        min_length      = expected_raw.get("min_length", 0),
        sql_contains    = expected_raw.get("sql_contains", []),
        min_rows        = expected_raw.get("min_rows", 0),
        tool_calls      = expected_raw.get("tool_calls", []),
        forbidden_tools = expected_raw.get("forbidden_tools", []),
        criteria        = expected_raw.get("criteria", ""),
        truth_sql       = expected_raw.get("truth_sql", ""),
        truth_db        = expected_raw.get("truth_db", ""),
    )

    return TestCase(
        id          = raw["id"],
        suite       = suite,
        description = raw.get("description", ""),
        input       = raw["input"],
        expected    = expected,
        evaluators  = raw.get("evaluators", ["text"]),
        weight      = float(raw.get("weight", 1.0)),
        tags        = raw.get("tags", []),
    )


def load_all_suites(directory: str | Path) -> dict[str, list[TestCase]]:
    """
    Load all JSON test suites from a directory.

    Returns:
        dict mapping suite_name → list of TestCase
    """
    directory = Path(directory)
    suites = {}

    for json_file in sorted(directory.glob("*.json")):
        try:
            suite_name, cases = load_suite(json_file)
            suites[suite_name] = cases
            print(f"  Loaded {len(cases)} cases from {json_file.name}")
        except LoadError as e:
            print(f"  Warning: skipped {json_file.name} — {e}")

    return suites


def filter_cases(
    cases: list[TestCase],
    tags:  list[str] | None = None,
    ids:   list[str] | None = None,
) -> list[TestCase]:
    """
    Filter test cases by tag or ID.

    Args:
        cases: full list of test cases
        tags:  only include cases with at least one matching tag
        ids:   only include cases with matching IDs

    Returns:
        filtered list
    """
    result = cases

    if tags:
        result = [c for c in result if any(t in c.tags for t in tags)]

    if ids:
        result = [c for c in result if c.id in ids]

    return result