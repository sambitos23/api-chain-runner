"""Expected Values are stored as typed: 1 is the number 1, and '1' (in quotes) is the text 1."""
import yaml

from api_chain_runner.cases import edit_cases_text, editor_text, load_cases_text, raw_cases, typed_value
from api_chain_runner.runner import ChainRunner
from api_chain_runner.ui import server
from tests.tables import check_table
from tests.test_ui_condition_backend import update, write_flow


def test_what_typing_means():
    """A number is stored as a number only when it prints back exactly as typed; quotes force text; the rest is text."""
    def check(typed, stored):
        result = typed_value(typed)
        assert result == stored and type(result) is type(stored), f"got {result!r}"

    check_table([
        ("1", 1), ("0", 0), ("-3", -3), ("1.5", 1.5), ("-2.25", -2.25), ("100.0", 100.0),                      # numbers
        ("'1'", "1"), ('"1.5"', "1.5"), ("'-3'", "-3"),                                                        # quotes: text
        ("+7", "+7"), (".5", ".5"), ("1.50", "1.50"), ("-0", "-0"), ("007", "007"), ("1e5", "1e5"),             # not how a number prints
        ("1,000", "1,000"), ("12abc", "12abc"), ("1.", "1."), ("\u0663", "\u0663"),
        ("0 ", "0 "), (" 1", " 1"), ("1\n", "1\n"),                                                            # padding is never trimmed away
        ("APPROVED", "APPROVED"), ("true", "true"), ("null", "null"), ("", ""),                                 # words stay text
        ("'abc'", "'abc'"), ("'+1'", "'+1'"), ("''", "''"), ("'1 '", "'1 '"),                                   # quotes only wrap a number
        (5, 5), (1.5, 1.5), (True, True), (None, None),                                                        # not text: left alone
    ], check)


def test_the_editor_shows_what_saves_back_to_the_same_value():
    """A text that looks like a number is shown in quotes; whatever the editor shows saves back unchanged."""
    shown = [(1, "1"), (1.5, "1.5"), ("1", "'1'"), ("1.5", "'1.5'"), ("APPROVED", "APPROVED"), ("007", "007"),
             ("+1", "+1"), ("1.50", "1.50"), ("0 ", "0 "), ("true", "true"), (True, "True"), (None, "")]
    def check_shown(stored, text):
        assert editor_text(stored) == text, f"shown as {editor_text(stored)!r}"

    check_table(shown, check_shown)

    def round_trip(value):
        back = typed_value(editor_text(value))
        assert back == value and type(back) is type(value), f"came back as {back!r}"

    check_table([1, 1.5, "1", "200", "1.5", "APPROVED", "007", "true", "-3", "+1", "1.50", ".5", "0 ", "-0", "'abc'", "100.0"], round_trip)


FILE = "setup: []\ncases:\n  - id: TC-01\n    step: auth\n"


def _body(text):
    return yaml.safe_load(text)["cases"][-1]["expect"]["body"]


def test_the_cases_file_keeps_typed_numbers_and_quoted_text(tmp_path):
    checks = [{"key_path": k, "operator": "equals", "value": v}
              for k, v in (("a", "1"), ("b", "'1'"), ("c", "1.5"), ("d", "007"), ("e", "APPROVED"), ("f", "true"))]
    text, _ = edit_cases_text(FILE, [{"step": "auth", "expect": {"body": checks}}])
    assert [(c["key_path"], c["value"], type(c["value"]).__name__) for c in _body(text)] == [
        ("a", 1, "int"), ("b", "1", "str"), ("c", 1.5, "float"), ("d", "007", "str"), ("e", "APPROVED", "str"), ("f", "true", "str")]
    assert "value: 1\n" in text and "value: '1'\n" in text and "value: 1.5\n" in text and "value: '1.5'" not in text
    # the runner reads a stored number and a stored text the same way: as text
    path = tmp_path / "flow.cases.yaml"
    path.write_text(text, encoding="utf-8")
    assert [c.expected_value for c in load_cases_text(text, str(path)).cases[-1].expect_body] == ["1", "1", "1.5", "007", "APPROVED", "true"]


def test_the_editor_gets_values_back_and_saves_them_unchanged():
    text = ("cases:\n  - id: TC-01\n    step: auth\n    expect:\n      body:\n"
            "        - {key_path: a, operator: equals, value: 1}\n"
            "        - {key_path: b, operator: equals, value: '1'}\n"
            "        - {key_path: c, operator: equals, value: APPROVED}\n"
            "        - {key_path: d, operator: equals, expected_value: 2.5}\n")
    shown = [(c["key_path"], c["value"]) for c in raw_cases(text)[0]["expect"]["body"]]
    assert shown == [("a", "1"), ("b", "'1'"), ("c", "APPROVED"), ("d", "2.5")]
    again, _ = edit_cases_text(text, [{"id": "TC-01", "step": "auth", "expect": {"body": [
        {"key_path": k, "operator": "equals", "value": v} for k, v in shown]}}])
    assert [(c["key_path"], c["value"]) for c in _body(again)] == [("a", 1), ("b", "1"), ("c", "APPROVED"), ("d", 2.5)]


def test_condition_values_are_stored_as_typed_and_shown_back_quoted(tmp_path, monkeypatch):
    flow = write_flow(tmp_path)
    monkeypatch.setattr(server, "_flow_dir", str(tmp_path))
    client = server.app.test_client()
    sent = [{"step": "s", "key_path": k, "operator": op, "expected_value": v}
            for k, op, v in (("n", "equals", "1"), ("t", "equals", "'1'"), ("f", "greater_than", "0.5"), ("w", "equals", "READY"))]
    assert update(client, {"condition": sent}).status_code == 200
    stored = yaml.safe_load(flow.read_text(encoding="utf-8"))["chain"][0]["condition"]
    assert [c["expected_value"] for c in stored] == [1, "1", 0.5, "READY"]
    assert '"expected_value": 1\n' in flow.read_text(encoding="utf-8")                    # a bare number in the file, not "1"
    assert [c.expected_value for c in ChainRunner(str(flow)).steps[0].condition] == ["1", "1", "0.5", "READY"]
    assert [c["expected_value"] for c in server._parse_chain(str(flow))["steps"][0]["condition"]] == ["1", "'1'", "0.5", "READY"]


def test_the_flow_editor_writes_numbers_and_booleans_plain_and_text_in_double_quotes(tmp_path, monkeypatch):
    flow = write_flow(tmp_path)
    monkeypatch.setattr(server, "_flow_dir", str(tmp_path))
    body = {"delay": 5, "continue_on_error": False, "payload": {"amount": 100, "rate": 1.5, "ok": True, "name": "x", "code": "007"}}
    assert update(server.app.test_client(), body).status_code == 200
    text = flow.read_text(encoding="utf-8")
    assert "!!" not in text                                                                 # no !!int / !!bool tags
    for plain in ('"delay": 5\n', '"continue_on_error": false\n', '"amount": 100\n', '"rate": 1.5\n', '"ok": true\n',
                  '"name": "x"\n', '"code": "007"\n'):
        assert plain in text, plain
    step = yaml.safe_load(text)["chain"][0]
    assert step["delay"] == 5 and step["continue_on_error"] is False
    assert step["payload"] == {"amount": 100, "rate": 1.5, "ok": True, "name": "x", "code": "007"}
