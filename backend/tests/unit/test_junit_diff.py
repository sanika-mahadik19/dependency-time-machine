from __future__ import annotations

from pathlib import Path

from app.sandbox_runner.junit_parser import diff_test_suites, parse_junit_xml
from app.sandbox_runner.traceback_parser import parse_pytest_traceback


def test_parse_junit_and_diff(tmp_path: Path) -> None:
    xml_path = tmp_path / "junit.xml"
    xml_path.write_text(
        """<?xml version="1.0" encoding="utf-8"?>
<testsuite tests="3" failures="1" errors="0" skipped="0">
  <testcase classname="tests.test_app" name="test_ok" time="0.012" />
  <testcase classname="tests.test_app" name="test_flaky" time="0.005">
    <failure type="AssertionError" message="preexisting">assert 1 == 2</failure>
  </testcase>
  <testcase classname="tests.test_app" name="test_pydantic" time="0.020">
    <failure type="AttributeError" message="'User' object has no attribute 'dict'">
File "/workspace/app/schemas.py", line 16, in serialize_user
AttributeError: 'UserSchema' object has no attribute 'dict'
    </failure>
  </testcase>
</testsuite>
""",
        encoding="utf-8",
    )

    upg = parse_junit_xml(xml_path)
    assert upg.total == 3
    assert upg.passed == 1
    assert upg.failed == 2

    baseline = [
        {"nodeid": "tests.test_app::test_ok", "status": "passed"},
        {"nodeid": "tests.test_app::test_flaky", "status": "failed"},
        {"nodeid": "tests.test_app::test_pydantic", "status": "passed"},
    ]
    upg_dicts = [c.__dict__ for c in upg.cases]
    diff = diff_test_suites(
        baseline,
        upg_dicts,
        all_collected_nodeids=[
            "tests.test_app::test_ok",
            "tests.test_app::test_flaky",
            "tests.test_app::test_pydantic",
            "tests.test_other::test_unrun",
        ],
    )
    assert [c.nodeid for c in diff.newly_failing] == ["tests.test_app::test_pydantic"]
    assert [c.nodeid for c in diff.preexisting_failures] == ["tests.test_app::test_flaky"]
    assert diff.still_passing_count == 1
    assert diff.unexecuted_tests == ["tests.test_other::test_unrun"]

    tb = parse_pytest_traceback(diff.newly_failing[0].traceback)
    assert tb.exception_type == "AttributeError"
    assert tb.innermost_file == "app/schemas.py"
    assert tb.innermost_line == 16
