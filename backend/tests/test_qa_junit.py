import pytest

from qa.junit import JUnitError, parse_junit

SAMPLE = """<?xml version="1.0" encoding="UTF-8"?>
<testsuites name="pytest" time="1.5" timestamp="2026-12-01T10:00:00">
  <testsuite name="tests.test_api" tests="4" failures="1" errors="1" skipped="1" time="1.25">
    <testcase classname="tests.test_api" name="test_ok" file="tests/test_api.py" time="0.010"/>
    <testcase classname="tests.test_api" name="test_bad" time="0.5">
      <failure message="assert 1 == 2" type="AssertionError">Traceback line</failure>
      <system-out>secret output</system-out>
    </testcase>
    <testcase classname="tests.test_api" name="test_err"><error message="boom"/></testcase>
    <testcase classname="tests.test_api" name="test_skip"><skipped message="not today"/></testcase>
  </testsuite>
  <testsuite name="tests.empty" tests="0"/>
</testsuites>"""


def test_parses_statuses_durations_and_messages():
    out = parse_junit(SAMPLE)
    assert out["duration_ms"] == 1500 and out["started_at"] == "2026-12-01T10:00:00"
    suite = out["suites"][0]
    assert suite["name"] == "tests.test_api" and suite["duration_ms"] == 1250
    statuses = [r["status"] for r in suite["results"]]
    assert statuses == ["passed", "failed", "error", "skipped"]
    ok, bad = suite["results"][0], suite["results"][1]
    assert ok == {
        "name": "test_ok",
        "classname": "tests.test_api",
        "file": "tests/test_api.py",
        "status": "passed",
        "duration_ms": 10,
    }
    assert "assert 1 == 2" in bad["message"]
    assert "secret output" not in str(out)  # system-out is dropped
    assert out["suites"][1] == {"name": "tests.empty", "results": []}


def test_single_testsuite_root_and_nested_suites():
    xml = (
        '<testsuite name="outer"><testsuite name="inner"><testcase name="a"/></testsuite>'
        '<testcase name="b"/></testsuite>'
    )
    out = parse_junit(xml)
    assert [s["name"] for s in out["suites"]] == ["outer", "inner"]


@pytest.mark.parametrize(
    "xml",
    [
        '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><testsuite name="&a;"/>',
        '<!doctype testsuite SYSTEM "file:///etc/passwd"><testsuite/>',
        '<testsuite><!ENTITY x SYSTEM "http://evil"></testsuite>',
        '<?xml version="1.0"?>\n<!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;">]><t>&lol2;</t>',
    ],
)
def test_doctype_and_entities_rejected(xml):
    with pytest.raises(JUnitError, match="DOCTYPE"):
        parse_junit(xml)


@pytest.mark.parametrize("xml", ["<testsuite>", "not xml", "<html/>", ""])
def test_malformed_or_wrong_root(xml):
    with pytest.raises(JUnitError):
        parse_junit(xml)


def test_size_and_element_caps():
    with pytest.raises(JUnitError, match="exceeds"):
        parse_junit("<testsuite>" + " " * 2000 + "</testsuite>", max_bytes=1000)
    many = "<testsuite>" + '<testcase name="x"/>' * 50 + "</testsuite>"
    with pytest.raises(JUnitError, match="elements"):
        parse_junit(many, max_elements=10)


def test_message_clipped_and_bad_time_ignored():
    xml = f'<testsuite name="s"><testcase name="t" time="abc"><failure>{"x" * 9000}</failure></testcase></testsuite>'
    result = parse_junit(xml)["suites"][0]["results"][0]
    assert len(result["message"]) == 4000 and "duration_ms" not in result
