"""Seam 5 (M5): run tracking (numbers only, MLflow optional) and the judge validation maths (PLAN §6.3)."""
import csv
import json
from types import SimpleNamespace

import pytest

from rag_eval.judge import (
    JUDGE_KAPPA_MIN,
    cohen_kappa,
    judge_answer,
    kappa_verdict,
    read_labels,
    write_labeling_sheet,
)
from rag_eval.tracking import flatten_metrics, log_run
from ragcore.domain.chat import ChatChunk

pytestmark = pytest.mark.anyio

SUMMARY = {"n": 3, "correct_rate": 0.5, "abstention": {"f1": 0.8}, "ttft_ms": {"p95": 120.0},
           "by_kind": {"simple": {"correct_rate": 1.0, "n": 2}}}


def test_nested_summaries_flatten_to_dotted_numeric_metrics():
    assert flatten_metrics(SUMMARY) == {
        "n": 3.0, "correct_rate": 0.5, "abstention.f1": 0.8, "ttft_ms.p95": 120.0,
        "by_kind.simple.correct_rate": 1.0, "by_kind.simple.n": 2.0,
    }


def test_a_run_is_appended_to_a_jsonl_file_with_numbers_only(tmp_path):
    log_run("agent", {"k": 5, "grade": True}, SUMMARY, sink=tmp_path / "runs.jsonl", mlflow=None)
    log_run("basic", {"k": 5}, SUMMARY, sink=tmp_path / "runs.jsonl", mlflow=None)

    lines = [json.loads(line) for line in (tmp_path / "runs.jsonl").read_text().splitlines()]
    assert [r["name"] for r in lines] == ["agent", "basic"]
    assert lines[0]["params"] == {"k": 5, "grade": True} and lines[0]["metrics"]["abstention.f1"] == 0.8
    assert all(isinstance(v, float) for v in lines[0]["metrics"].values())


def test_text_never_reaches_the_log_even_if_it_sneaks_into_a_summary(tmp_path):
    leaky = {**SUMMARY, "sample_answer": "El límite es USD 5.000 (documento confidencial)"}

    log_run("agent", {}, leaky, sink=tmp_path / "runs.jsonl", mlflow=None)

    assert "confidencial" not in (tmp_path / "runs.jsonl").read_text()


def test_when_mlflow_is_available_the_same_numbers_are_logged_to_it(tmp_path):
    calls = []

    class Run:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    fake = SimpleNamespace(
        set_experiment=lambda name: calls.append(("experiment", name)),
        start_run=lambda run_name: calls.append(("run", run_name)) or Run(),
        log_params=lambda p: calls.append(("params", p)),
        log_metrics=lambda m: calls.append(("metrics", m)),
    )

    log_run("agent", {"k": 5}, SUMMARY, sink=tmp_path / "runs.jsonl", mlflow=fake)

    assert ("experiment", "live-rag") in calls and ("run", "agent") in calls and ("params", {"k": 5}) in calls
    assert next(c for c in calls if c[0] == "metrics")[1]["correct_rate"] == 0.5


def test_kappa_is_one_for_perfect_agreement_zero_for_chance_and_negative_against_chance():
    assert cohen_kappa(["y", "n", "y", "n"], ["y", "n", "y", "n"]) == 1.0
    assert cohen_kappa(["y", "y", "n", "n"], ["y", "n", "y", "n"]) == 0.0
    assert cohen_kappa(["y", "y", "n", "n"], ["n", "n", "y", "y"]) == -1.0


def test_kappa_with_a_single_label_on_both_sides_is_defined_as_full_agreement():
    assert cohen_kappa(["y", "y"], ["y", "y"]) == 1.0


def test_the_judge_only_counts_for_conclusions_at_or_above_the_threshold():
    assert JUDGE_KAPPA_MIN == 0.6
    assert kappa_verdict(0.6) == "counts" and kappa_verdict(0.59) == "signals only"


class JudgeChat:
    def __init__(self, reply):
        self.reply = reply

    async def stream(self, messages, *, max_tokens=None, tags=()):
        self.messages = list(messages)
        yield ChatChunk(text=self.reply)


async def test_the_judge_reads_yes_or_no_and_sees_the_sources_and_the_answer():
    chat = JudgeChat("Yes, it is supported.")

    verdict = await judge_answer(chat, "¿límite?", ["El límite es USD 5.000."], "USD 5.000 [1].")

    assert verdict == "yes"
    prompt = chat.messages[-1].content
    assert "USD 5.000" in prompt and "¿límite?" in prompt


async def test_citation_markers_are_not_shown_to_the_judge_because_they_number_other_sources():
    chat = JudgeChat("yes")

    answer = "El recargo es 0,3% [2] y la ventana 24 horas [4]."

    await judge_answer(chat, "q", ["fuente"], answer, max_tokens=512)

    prompt = chat.messages[-1].content
    assert "[2]" not in prompt.split("Answer:")[1] and "[4]" not in prompt.split("Answer:")[1]
    assert "[1] fuente" in prompt  # the sources keep their own numbering


async def test_full_width_citation_markers_are_not_shown_to_the_judge_either():
    chat = JudgeChat("yes")

    await judge_answer(chat, "q", ["fuente"], "El recargo es 0,3% 【2】 y la ventana 24 horas 【4†L1】.")

    assert "【" not in chat.messages[-1].content.split("Answer:")[1]


async def test_an_unreadable_judge_reply_is_not_counted_as_a_verdict():
    assert await judge_answer(JudgeChat("hmm hard to say"), "q", ["s"], "a") is None


def test_the_labeling_sheet_hides_the_judge_and_leaves_the_human_column_blank(tmp_path):
    rows = [{"qid": f"q{i}", "question": f"pregunta {i}", "answer": f"respuesta {i}", "sources": "fuente"}
            for i in range(10)]
    path = tmp_path / "to_label.csv"

    write_labeling_sheet(rows, path, n=4, seed=3)

    written = list(csv.DictReader(path.open(encoding="utf-8")))
    assert len(written) == 4 and set(written[0]) == {"qid", "question", "answer", "sources", "human_label"}
    assert all(r["human_label"] == "" for r in written)


def test_labels_are_read_back_as_yes_or_no_and_blank_rows_are_skipped(tmp_path):
    path = tmp_path / "labels.csv"
    path.write_text("qid,human_label\nq1,YES\nq2, no \nq3,\nq4,maybe\n", encoding="utf-8")

    assert read_labels(path) == {"q1": "yes", "q2": "no"}
