"""Seam 3 (M3): the CI retrieval gate (PLAN.md §6.4). No Docker, no model: runs in plain `pytest`."""
import json

from kbgen.questions import generate_questions
from kbgen.sheet import load_sheet
from rag_eval.gate import BASELINE_PATH, METRIC, SHEET_PATH, build_lexical_index, check, lexical_report
from rag_eval.memory_index import LexicalMemoryIndex

SHEET = load_sheet(SHEET_PATH)
QUESTIONS = generate_questions(SHEET)


def test_the_shipped_kb_keeps_the_lexical_recall_at_5_of_the_committed_baseline():
    """This is the gate: if chunking, tokenization or the generator regress, CI fails here."""
    report = lexical_report(build_lexical_index(SHEET), QUESTIONS)
    baseline = json.loads(BASELINE_PATH.read_text())["lexical"][METRIC]

    result = check(report.overall[METRIC], baseline)

    assert result.passed, result.message


def test_the_gate_tolerates_a_drop_of_up_to_two_points_and_fails_beyond():
    assert check(0.80, 0.81).passed
    assert check(0.79, 0.81).passed
    assert not check(0.78, 0.81).passed
    assert check(0.95, 0.81).passed  # improving is never a failure


def test_the_gate_catches_a_broken_index():
    empty = LexicalMemoryIndex()

    report = lexical_report(empty, QUESTIONS)

    baseline = json.loads(BASELINE_PATH.read_text())["lexical"][METRIC]
    assert report.overall[METRIC] == 0.0
    assert not check(report.overall[METRIC], baseline).passed


def test_exact_terms_are_where_lexical_search_is_supposed_to_shine():
    report = lexical_report(build_lexical_index(SHEET), QUESTIONS)

    assert report.by_kind["exact_term"][METRIC] > 0.7


def test_the_whole_agent_keeps_its_shape_with_an_extractive_reader_instead_of_a_model():
    """CI cannot run an LLM, but it can run the pipeline: answers cite, nothing errors, abstention fires."""
    from rag_eval.gate import extractive_summary, shape_invariants

    summary = extractive_summary(SHEET)

    assert all(shape_invariants(summary).values()), shape_invariants(summary)
    baseline = json.loads(BASELINE_PATH.read_text())["extractive"]["answerable_correct_rate"]
    assert check(summary["answerable_correct_rate"], baseline, name="extractive").passed


def test_the_shape_check_notices_when_answers_stop_citing():
    from rag_eval.gate import shape_invariants

    broken = {"cite_rate": 0.7, "error_rate": 0.0, "abstention": {"recall": 1.0}}

    assert shape_invariants(broken)["every answer cites"] is False
