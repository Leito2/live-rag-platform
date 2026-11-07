"""Seam 3 (M2): the real e5-small ONNX embedder. Skipped when the model is not downloaded (CI)."""
import math
from pathlib import Path

import pytest

pytest.importorskip("onnxruntime")
pytest.importorskip("tokenizers")

from ragcore.adapters.onnx_embedder import OnnxEmbedder  # noqa: E402

MODEL_DIR = Path(__file__).resolve().parents[3] / "models" / "multilingual-e5-small"
MODEL = MODEL_DIR / "model_qint8_avx512_vnni.onnx"
TOKENIZER = MODEL_DIR / "tokenizer.json"

pytestmark = pytest.mark.skipif(not MODEL.exists(), reason="model not downloaded (see README)")


@pytest.fixture(scope="module")
def embedder():
    return OnnxEmbedder(MODEL, TOKENIZER)


def cos(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True))


def test_vectors_have_384_dimensions_and_unit_norm(embedder):
    [v] = embedder.embed_passages(["Comisión por transferencia internacional: 2%"])

    assert len(v) == embedder.dim == 384
    assert math.isclose(math.sqrt(sum(x * x for x in v)), 1.0, rel_tol=1e-4)


def test_related_sentences_are_closer_than_unrelated_ones_across_languages(embedder):
    query = embedder.embed_query("¿Cuánto cuesta enviar dinero al exterior?")
    related, unrelated = embedder.embed_passages([
        "International transfer fee: 2% of the amount sent abroad.",
        "El horario de atención telefónica es de 8 a 20 horas.",
    ])

    assert cos(query, related) > cos(query, unrelated) + 0.02


def test_query_and_passage_prefixes_make_the_vectors_differ(embedder):
    text = "límite diario de retiro"

    assert cos(embedder.embed_query(text), embedder.embed_passages([text])[0]) < 0.999


def test_batching_barely_changes_the_vectors(embedder):
    # int8 dynamic quantisation picks scales per batch, so tiny differences are expected (cosine ~0.995).
    texts = ["corto", "un texto bastante más largo que el anterior, con varias palabras más"]

    together = embedder.embed_passages(texts)
    alone = [embedder.embed_passages([t])[0] for t in texts]

    for a, b in zip(together, alone, strict=True):
        assert cos(a, b) > 0.99
