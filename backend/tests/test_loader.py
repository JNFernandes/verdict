import json

import pytest

from core.loader import LoadError, resolve_suite_paths


def _suite(path, name):
    path.write_text(json.dumps({"suite": name, "cases": [{"id": "a", "input": {}}]}), encoding="utf-8")
    return path


def test_file_outside_test_suites(tmp_path):
    f = _suite(tmp_path / "s.json", "s")
    assert resolve_suite_paths(str(f)) == [f]


def test_directory_returns_sorted_json_files(tmp_path):
    b = _suite(tmp_path / "b.json", "b")
    a = _suite(tmp_path / "a.json", "a")
    (tmp_path / "notes.txt").write_text("x")
    assert resolve_suite_paths(str(tmp_path)) == [a, b]


def test_empty_directory_errors(tmp_path):
    with pytest.raises(LoadError, match="No \\*.json"):
        resolve_suite_paths(str(tmp_path))


def test_bare_name_resolves_in_suites_dir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)   # bare name must not depend on cwd
    suites = tmp_path / "suites"
    suites.mkdir()
    f = _suite(suites / "smoke.json", "smoke")
    assert resolve_suite_paths("smoke", suites_dir=suites) == [f]
    assert resolve_suite_paths("smoke.json", suites_dir=suites) == [f]


def test_bundled_bare_name():
    assert resolve_suite_paths("example")[0].name == "example.json"


def test_missing_errors(tmp_path):
    with pytest.raises(LoadError, match="not found"):
        resolve_suite_paths(str(tmp_path / "nope.json"))
    with pytest.raises(LoadError, match="not found"):
        resolve_suite_paths("nope", suites_dir=tmp_path)
