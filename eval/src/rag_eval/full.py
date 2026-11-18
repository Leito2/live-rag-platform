"""`make eval-full`: the comparison table of PLAN.md §6.5 on the real stack (Qdrant + e5 + llm-gateway).

Runs a stratified sample of the generated questions through several configurations of the same system
(basic RAG, the agent, the agent without the figure check, the agent without grading), scores them without a
judge, optionally adds the LLM judge, and records numbers only (JSONL + MLflow if installed).

    uv run python -m rag_eval.full --n 60 --seed 7 --judge          (needs Qdrant, the model and a gateway)

Environment: QDRANT_URL, MODEL_DIR, GATEWAY_URL, GATEWAY_API_KEY, GATEWAY_ALIAS (answers), JUDGE_ALIAS.
With the gateway's `mock` model this only checks the plumbing; the numbers mean something with a real model.
"""
import argparse
import asyncio
import json
import os
from collections.abc import Callable
from pathlib import Path

from qdrant_client import QdrantClient

from kbgen.generator import generate_articles
from kbgen.questions import Question, generate_eval_questions, stratified_sample
from kbgen.sheet import load_sheet
from rag_eval.gate import SHEET_PATH
from rag_eval.generation import Answer, Score, diagnose, run_generation, summarize
from rag_eval.judge import judge_answer, write_labeling_sheet
from rag_eval.tracking import log_run
from ragcore.adapters.gateway_chat import GatewayChatModel
from ragcore.adapters.onnx_embedder import OnnxEmbedder
from ragcore.adapters.qdrant_index import QdrantIndex
from ragcore.application.agent import AgentConfig, ask_agent
from ragcore.application.rag import ask

CONFIGS: dict[str, AgentConfig | None] = {  # None = the basic one-retrieval-one-generation RAG
    "basic": None,
    "agent": AgentConfig(),
    "agent-noverify": AgentConfig(verify=False),
    "agent-nograde": AgentConfig(grade=False),
}
Results = list[tuple[Question, Answer, Score]]


def to_markdown(summaries: dict[str, dict]) -> str:
    head = ("| Config | Correct (answerable) | Abstention F1 | False abstention | Cites | Citation precision "
            "| Figure hallucination | Retracted | TTFT p95 | Total p95 |")
    lines = [head, "|" + "---|" * 10]
    for name, s in summaries.items():
        lines.append(
            f"| {name} | {s['answerable_correct_rate']:.2f} | {s['abstention']['f1']:.2f} | "
            f"{s['false_abstention_rate']:.2f} | {s['cite_rate']:.2f} | {s['citation_precision']:.2f} | "
            f"{s['figure_hallucination_rate']:.2f} | {s['retraction_rate']:.2f} | "
            f"{s['ttft_ms']['p95']:.0f} ms | {s['total_ms']['p95']:.0f} ms |"
        )
    return "\n".join(lines)


async def judge_results(chat, results: Results, corpus: dict[str, str]) -> dict[str, str | None]:
    """Judge only the answers that stayed on screen; abstentions have nothing to verify."""
    verdicts: dict[str, str | None] = {}
    for question, answer, _ in results:
        if answer.abstained or answer.error:
            continue
        sources = [corpus[c["doc_id"]] for c in answer.citations if c["doc_id"] in corpus]
        verdicts[question.qid] = await judge_answer(chat, question.text, sources, answer.text)
    return verdicts


def label_rows(results: Results, corpus: dict[str, str]) -> list[dict]:
    return [
        {"qid": q.qid, "question": q.text, "answer": a.text,
         "sources": " || ".join(corpus[c["doc_id"]] for c in a.citations if c["doc_id"] in corpus)}
        for q, a, _ in results
        if not a.abstained and not a.error
    ]


async def run_full(
    env: dict[str, str], *, n: int, seed: int, configs: list[str], out: Path, judge: bool = False,
    make_label_sheet: bool = False, between_passes: Callable[[], None] | None = None, pause_s: float = 0.0,
    before_each: Callable[[], None] | None = None, retries: int = 0, retry_pause_s: float = 0.0,
    on_done: Callable[[int, int, Answer], None] | None = None,
) -> dict[str, dict]:
    """Pass 1 answers every configuration; pass 2 judges the agent's answers. ``between_passes`` runs in
    between so a small machine can unload the answering model before the judge model is loaded."""
    model_dir = Path(env.get("MODEL_DIR", "models/multilingual-e5-small"))
    embedder = OnnxEmbedder(model_dir / "model_qint8_avx512_vnni.onnx", model_dir / "tokenizer.json")
    index = QdrantIndex(QdrantClient(url=env["QDRANT_URL"], timeout=60), "kb_live", embedder.dim)
    base, key = env["GATEWAY_URL"], env["GATEWAY_API_KEY"]
    chat = GatewayChatModel(base, key, env.get("GATEWAY_ALIAS", "fast"))
    sheet = load_sheet(SHEET_PATH)
    corpus = {a.doc_id: a.body_md for a in generate_articles(sheet)}
    questions = stratified_sample(generate_eval_questions(sheet), n, seed)

    def answer_for(config: AgentConfig | None) -> Callable:
        if config is None:
            return lambda request: ask(request, embedder=embedder, index=index, chat=chat)
        return lambda request: ask_agent(request, embedder=embedder, index=index, chat=chat, config=config)

    summaries: dict[str, dict] = {}
    judged: dict[str, str | None] = {}
    agent_results: Results | None = None
    try:
        for name in configs:
            results = await run_generation(questions, answer_for(CONFIGS[name]), corpus, pause_s=pause_s,
                                         before_each=before_each, retries=retries,
                                         retry_pause_s=retry_pause_s, on_done=on_done)
            summaries[name] = summarize(results)
            out.mkdir(parents=True, exist_ok=True)
            with (out / "diagnosis.jsonl").open("a", encoding="utf-8") as sink:  # labels and figures only
                for q, a, _ in results:
                    sink.write(json.dumps({"config": name, "seed": seed, **diagnose(q, a, corpus)}) + "\n")
            log_run(name, {"n": n, "seed": seed, "alias": env.get("GATEWAY_ALIAS", "fast")}, summaries[name],
                    sink=out / "runs.jsonl")
            if name == "agent":
                agent_results = results
                if make_label_sheet:
                    write_labeling_sheet(label_rows(results, corpus), out / "to_label.csv", n=60, seed=seed)
        if judge and agent_results is not None:
            if between_passes:
                between_passes()
            judge_chat = GatewayChatModel(base, key, env.get("JUDGE_ALIAS", "judge"))
            try:
                judged = await judge_results(judge_chat, agent_results, corpus)
            finally:
                await judge_chat.aclose()
    finally:
        await chat.aclose()
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps(summaries, indent=2), encoding="utf-8")
    (out / "summary.md").write_text(to_markdown(summaries) + "\n", encoding="utf-8")
    if judged:
        (out / "judged.json").write_text(json.dumps(judged, indent=2), encoding="utf-8")
    return summaries


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluation on the real stack (PLAN.md §6.5)")
    parser.add_argument("--n", type=int, default=60)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--configs", default=",".join(CONFIGS))
    parser.add_argument("--out", type=Path, default=Path("docs/results/m5"))
    parser.add_argument("--judge", action="store_true", help="also run the LLM judge on the agent's answers")
    parser.add_argument("--label-sheet", action="store_true", help="write 60 answers for a human to label")
    args = parser.parse_args()
    env = {"QDRANT_URL": "http://localhost:6333", "GATEWAY_URL": "http://localhost:8080",
           "GATEWAY_API_KEY": "", **os.environ}
    summaries = asyncio.run(run_full(env, n=args.n, seed=args.seed, configs=args.configs.split(","),
                                     out=args.out, judge=args.judge, make_label_sheet=args.label_sheet))
    print(to_markdown(summaries))


if __name__ == "__main__":
    main()
