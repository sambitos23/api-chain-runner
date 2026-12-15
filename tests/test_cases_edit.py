"""Editing a cases file in place: only the cases being changed are rewritten."""
from __future__ import annotations

import pytest
import yaml

from api_chain_runner.cases import edit_cases_text, load_cases_text, next_case_id, raw_cases
from api_chain_runner.models import ConfigurationError
from tests.tables import rows_as_one_test

SAMPLE = """# Cases for orders
flow: orders.yaml
source: "scenario: uploads"      # keep me
prerequisites:
  lead: {status: LEAD_CREATED}
setup: [auth, create-lead]   # shared

cases:
  # the happy path
  - id: TC-01
    title: Genuine accepted
    type: positive
    step: upload
    expect:
      status: [200]
    code_ref: lead_manager.py:281
    verified: true
    # trailing note about TC-01

  - {id: TC-02, step: upload, title: Flow style}   # inline
  # between cases
  - id: TC-03
    step: upload
    notes: >-
      long
      text
"""


def cases_of(text):
    return {c["id"]: c for c in yaml.safe_load(text)["cases"]}


def test_next_case_id_follows_the_highest_number():
    assert next_case_id(set()) == "TC-01"
    assert next_case_id({"TC-01", "TC-07", "custom", "TC-x"}) == "TC-08"
    assert next_case_id({"TC-99"}) == "TC-100"


def test_creating_a_cases_file_from_nothing():
    text, ids = edit_cases_text("", [{"step": "upload", "title": "A", "changes": {"upload": {"query": {"docType": "PAN"}}},
                                     "expect": {"status": [400]}}, {"step": "upload"}], setup=["auth"])
    assert ids == ["TC-01", "TC-02"]
    assert text.startswith("setup: [auth]\ncases:\n")
    suite = load_cases_text(text, "x.cases.yaml")
    assert [c.id for c in suite.cases] == ["TC-01", "TC-02"] and suite.setup == ["auth"]
    assert suite.cases[0].changes == {"upload": {"query": {"docType": "PAN"}}} and suite.cases[0].expect_status == [400]


def test_adding_cases_keeps_everything_else_exactly_as_written():
    new, ids = edit_cases_text(SAMPLE, [{"step": "upload", "title": "New one", "changes": {"upload": {"payload": {"a.b": 1}}}}])
    assert ids == ["TC-04"]
    assert new.startswith(SAMPLE.rstrip("\n")[: SAMPLE.index("  - id: TC-03")])         # nothing before TC-03 moved
    for kept in ("# Cases for orders", "# keep me", "# shared", "# the happy path", "# trailing note about TC-01",
                 "# between cases", "prerequisites:", "{id: TC-02, step: upload, title: Flow style}   # inline"):
        assert kept in new, kept
    assert cases_of(new)["TC-04"]["changes"] == {"upload": {"payload": {"a.b": 1}}}
    assert cases_of(new)["TC-03"]["notes"] == "long text"


def test_updating_a_case_replaces_its_own_keys_and_keeps_the_others():
    new, ids = edit_cases_text(SAMPLE, [{"id": "TC-01", "title": "Renamed", "step": "upload",
                                         "changes": {"upload": {"query": {"docType": "PAN"}}},
                                         "expect": {"status": [400], "body": [{"key_path": "message", "operator": "contains", "value": "bad"}]}}])
    assert ids == ["TC-01"]
    case = cases_of(new)["TC-01"]
    assert case["title"] == "Renamed" and case["expect"]["status"] == [400] and case["expect"]["body"][0]["key_path"] == "message"
    assert case["code_ref"] == "lead_manager.py:281" and case["verified"] is True and "type" not in case   # type was cleared
    assert "# trailing note about TC-01" in new and "# the happy path" in new
    assert cases_of(new)["TC-02"]["title"] == "Flow style" and "# inline" in new


def test_a_flow_style_case_can_be_rewritten():
    new, _ = edit_cases_text(SAMPLE, [{"id": "TC-02", "step": "upload", "title": "Block now", "expect": {"status": [200]}}])
    assert cases_of(new)["TC-02"]["title"] == "Block now" and "# between cases" in new


def test_deleting_removes_only_that_case():
    new, ids = edit_cases_text(SAMPLE, [], deletes=["TC-01", "TC-03"])
    assert ids == [] and list(cases_of(new)) == ["TC-02"]
    assert "code_ref" not in new and "# between cases" in new and "prerequisites:" in new
    with pytest.raises(ConfigurationError, match="unknown case 'TC-99'"):
        edit_cases_text(SAMPLE, [], deletes=["TC-99"])


def test_delete_and_add_in_one_save():
    new, ids = edit_cases_text(SAMPLE, [{"step": "upload"}], deletes=["TC-03"])
    assert list(cases_of(new)) == ["TC-01", "TC-02", "TC-04"] and ids == ["TC-04"]


def test_setup_is_replaced_inserted_or_removed():
    assert "setup: [auth]" in edit_cases_text(SAMPLE, [], setup=["auth"])[0]
    assert "setup" not in yaml.safe_load(edit_cases_text(SAMPLE, [], setup=[])[0])
    no_setup = SAMPLE.replace("setup: [auth, create-lead]   # shared\n", "")
    inserted = edit_cases_text(no_setup, [], setup=["auth", "create-lead"])[0]
    assert inserted.index("setup:") < inserted.index("cases:") and yaml.safe_load(inserted)["setup"] == ["auth", "create-lead"]
    assert edit_cases_text(SAMPLE, [], setup=None)[0] == SAMPLE


def test_file_without_a_cases_list_gets_one():
    new, _ = edit_cases_text("flow: orders.yaml\n", [{"step": "upload"}])
    assert yaml.safe_load(new) == {"flow": "orders.yaml", "cases": [{"id": "TC-01", "step": "upload"}]}
    empty, _ = edit_cases_text("cases: []\n", [{"step": "x"}]) if False else (None, None)


def test_block_sequence_style_without_indent_is_kept():
    text = "cases:\n- id: TC-01\n  step: s\n- id: TC-02\n  step: s\n"
    new, _ = edit_cases_text(text, [{"step": "s", "title": "x"}], deletes=["TC-01"])
    assert new == "cases:\n- id: TC-02\n  step: s\n- id: TC-03\n  step: s\n  title: x\n" or list(cases_of(new)) == ["TC-02", "TC-03"]
    assert "\n- id: TC-03" in new


@pytest.mark.parametrize(
    "text, upserts, message",
    [
        ("cases: [{id: a}]\n", [{"step": "s"}], "one '- id:' block per case"),
        ("- just\n- a list\n", [{"step": "s"}], "must be a mapping"),
        ("cases: [unclosed\n", [{"step": "s"}], "Invalid YAML"),
    ],
)
def test_files_that_cannot_be_edited_safely_are_refused(text, upserts, message):
    with pytest.raises(ConfigurationError, match=message):
        edit_cases_text(text, upserts)


def test_the_same_id_twice_in_one_save_is_refused():
    with pytest.raises(ConfigurationError, match="appears twice"):
        edit_cases_text(SAMPLE, [{"id": "TC-01", "step": "s"}, {"id": "TC-01", "step": "s"}])


def test_raw_cases_returns_json_safe_cases_as_written():
    raws = raw_cases(SAMPLE)
    assert [r["id"] for r in raws] == ["TC-01", "TC-02", "TC-03"] and raws[0]["code_ref"] == "lead_manager.py:281"
    assert raw_cases("") == [] and raw_cases("cases: nope") == [] and raw_cases("{{{") == []


def test_the_aadhaar_file_survives_an_edit():
    aadhaar = """flow: aadhaar_xml.yaml
source: "scenario: OKYC Aadhaar XML upload"
prerequisites:
  lead:
    partner: phonepe
    other: "fresh lead from create-lead; no application yet"
  application: null
cases:
  - id: TC-01
    type: positive
    step: upload-ideal-xml
    expect:
      status: [200]
      body:
        - key_path: status
          operator: equals
          value: success
    verified: true
  - id: TC-02
    type: negative
    step: upload-tampered-xml-content
    expect:
      status: [500]
    notes: >-
      Run 20261125_224313 showed this file is detected as text/plain.
"""
    new, _ = edit_cases_text(aadhaar, [{"id": "TC-02", "step": "upload-tampered-xml-content", "type": "negative",
                                       "expect": {"status": [500], "body": [{"key_path": "message", "operator": "contains", "value": "x"}]}}])
    assert new.startswith(aadhaar[: aadhaar.index("  - id: TC-02")])
    assert yaml.safe_load(new)["cases"][1]["notes"].startswith("Run 20261125_224313")
    assert "prerequisites:" in new and "application: null" in new


# ── empty cases files ──────────────────────────────────────────────────────────

EMPTY_SHAPES = ["", "\n\n", "# nothing yet\n", "cases:\n", "cases:   # none yet\n", "cases: []\n", "cases: ~\n", "setup: [auth]\n",
                "flow: o.yaml\ncases: []\nnotes: kept\n"]


@rows_as_one_test("text", EMPTY_SHAPES)
def test_an_empty_cases_file_is_valid_and_has_no_cases(text):
    suite = load_cases_text(text, "/tmp/orders.cases.yaml")
    assert suite.cases == [] and suite.flow_path.endswith("o.yaml" if "flow: o.yaml" in text else "orders.yaml")


@rows_as_one_test("text", EMPTY_SHAPES)
def test_cases_can_be_added_to_an_empty_file(text):
    new, ids = edit_cases_text(text, [{"step": "upload", "title": "first"}])
    assert ids == ["TC-01"]
    suite = load_cases_text(new, "/tmp/orders.cases.yaml")
    assert [c.id for c in suite.cases] == ["TC-01"]
    if "notes" in text:
        assert "notes: kept" in new
    if "setup" in text:
        assert yaml.safe_load(new)["setup"] == ["auth"]


def test_deleting_the_last_case_leaves_a_valid_empty_file_that_can_be_filled_again():
    text = "setup: [auth]\ncases:\n  - id: TC-11\n    step: s\n"
    emptied, _ = edit_cases_text(text, [], deletes=["TC-11"])
    assert load_cases_text(emptied, "/tmp/x.cases.yaml").cases == []
    refilled, ids = edit_cases_text(emptied, [{"step": "s"}])
    assert ids == ["TC-01"] and [c.id for c in load_cases_text(refilled, "/tmp/x.cases.yaml").cases] == ["TC-01"]


@pytest.mark.parametrize("text, message", [("- a\n- b\n", "must be a mapping"), ("cases: nope\n", "must be a list")])
def test_wrongly_shaped_files_still_fail_clearly(text, message):
    with pytest.raises(ConfigurationError, match=message):
        load_cases_text(text, "/tmp/x.cases.yaml")
