"""Composition root of the query API: the only place that picks and wires adapters (ADR-0002).

    uvicorn rag_api.main:build_app --factory --port 8001
"""
import os
from pathlib import Path

from fastapi import FastAPI
from qdrant_client import QdrantClient

from rag_api.app import create_app
from ragcore.adapters.gateway_chat import GatewayChatModel
from ragcore.adapters.onnx_embedder import OnnxEmbedder
from ragcore.adapters.pgvector_index import PgVectorIndex
from ragcore.adapters.qdrant_index import QdrantIndex
from ragcore.application.agent import AgentConfig, ask_agent
from ragcore.application.rag import ask
from ragcore.domain.contracts import AskRequest

DEFAULTS = {
    "QDRANT_URL": "http://localhost:6333",
    "DATABASE_URL": "postgresql://rag:rag@localhost:5432/rag",
    "MODEL_DIR": "models/multilingual-e5-small",
    "MODEL_FILE": "model_qint8_avx512_vnni.onnx",
    "GATEWAY_URL": "http://localhost:8080",
    "GATEWAY_API_KEY": "",
    "GATEWAY_ALIAS": "fast",
    "INDEX": "qdrant",
    "RETRIEVAL_K": "5",
    "MAX_TOKENS": "256",
    "HEARTBEAT_S": "15",
    "AGENT": "graph",  # graph = LangGraph agent (grade, rewrite, check); basic = retrieve + generate
    "GRADE": "true",
    "VERIFY": "true",
    "MAX_REWRITES": "1",
}


def _flag(value: str) -> bool:
    return value.strip().lower() in ("1", "true", "yes", "on")


def build_app(env: dict[str, str] | None = None) -> FastAPI:
    cfg = {**DEFAULTS, **(env if env is not None else os.environ)}
    model_dir = Path(cfg["MODEL_DIR"])
    embedder = OnnxEmbedder(model_dir / cfg["MODEL_FILE"], model_dir / "tokenizer.json")
    embedder.embed_query("warm up")  # load the model now, not on the first user's request
    if cfg["INDEX"] == "pgvector":
        index = PgVectorIndex(cfg["DATABASE_URL"])
    else:
        client = QdrantClient(url=cfg["QDRANT_URL"], api_key=cfg.get("QDRANT_API_KEY") or None, timeout=30)
        index = QdrantIndex(client, "kb_live", embedder.dim)
    chat = GatewayChatModel(cfg["GATEWAY_URL"], cfg["GATEWAY_API_KEY"], cfg["GATEWAY_ALIAS"])
    k, max_tokens = int(cfg["RETRIEVAL_K"]), int(cfg["MAX_TOKENS"])

    config = AgentConfig(k=k, max_rewrites=int(cfg["MAX_REWRITES"]), grade=_flag(cfg["GRADE"]),
                         verify=_flag(cfg["VERIFY"]), max_tokens=max_tokens)

    def answer(request: AskRequest):
        if cfg["AGENT"] == "basic":
            return ask(request, embedder=embedder, index=index, chat=chat, k=k, max_tokens=max_tokens)
        return ask_agent(request, embedder=embedder, index=index, chat=chat, config=config)

    return create_app(answer, heartbeat_s=float(cfg["HEARTBEAT_S"]))
