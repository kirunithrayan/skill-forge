"""Qdrant-backed procedural memory for synthesized MCP tools.

Embeds "tool_name: description" with a local ONNX model (fastembed,
BAAI/bge-small-en-v1.5, 384-dim, CPU-only, no PyTorch) so semantic
lookup, warm-start reuse, and anti-bloat consolidation stay well under
the project's 2 GB local RAM budget. The embedder is a process-wide
singleton so multiple SkillRegistry instances share one loaded model.
"""

import itertools
import os
from pathlib import Path
from typing import Literal

# Must be set before fastembed (and the onnxruntime it loads) initializes
# its thread pools, so this import has to come after these two lines.
os.environ.setdefault("OMP_NUM_THREADS", "2")
os.environ.setdefault("ORT_NUM_THREADS", "2")

from fastembed import TextEmbedding
from pydantic import BaseModel
from qdrant_client import QdrantClient
from qdrant_client.http.models import (
    Distance,
    FieldCondition,
    Filter,
    MatchValue,
    PointStruct,
    VectorParams,
)

COLLECTION_NAME = "skill_forge_tools"
EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"
EMBEDDING_DIM = 384

# fastembed defaults to /tmp/fastembed_cache, which is wiped on reboot -- the
# model would then need re-downloading (internet!) before the app can start.
# Keep it in the project instead (gitignored). Override with FASTEMBED_CACHE_PATH.
EMBEDDING_CACHE_DIR = os.environ.get(
    "FASTEMBED_CACHE_PATH", str(Path(__file__).resolve().parent.parent / ".cache" / "fastembed")
)

_embedder_singleton: TextEmbedding | None = None


def _get_embedder() -> TextEmbedding:
    global _embedder_singleton
    if _embedder_singleton is None:
        _embedder_singleton = TextEmbedding(
            model_name=EMBEDDING_MODEL, threads=2, cache_dir=EMBEDDING_CACHE_DIR
        )
    return _embedder_singleton


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = sum(x * x for x in a) ** 0.5
    norm_b = sum(y * y for y in b) ** 0.5
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


class SkillRecord(BaseModel):
    skill_id: str
    tool_name: str
    description: str
    source_code: str
    file_path: str
    capability_lease: Literal["pure_compute", "network_read"]
    approved: bool = False
    usage_count: int = 0


class SkillMatch(BaseModel):
    skill: SkillRecord
    score: float


class SkillRegistry:
    def __init__(self, storage_path: str | None = "qdrant_storage") -> None:
        self.storage_path = storage_path
        if storage_path is None or storage_path == ":memory:":
            self._client = QdrantClient(":memory:")
        else:
            Path(storage_path).mkdir(parents=True, exist_ok=True)
            self._client = QdrantClient(path=storage_path)

        self._embedder = _get_embedder()

        if not self._client.collection_exists(COLLECTION_NAME):
            self._client.create_collection(
                collection_name=COLLECTION_NAME,
                vectors_config=VectorParams(size=EMBEDDING_DIM, distance=Distance.COSINE),
            )

    def _embed(self, text: str) -> list[float]:
        return list(self._embedder.embed([text]))[0].tolist()

    @staticmethod
    def _embedding_text(tool_name: str, description: str) -> str:
        return f"{tool_name}: {description}"

    def _is_persistent(self) -> bool:
        return bool(self.storage_path) and self.storage_path != ":memory:"

    def register_skill(self, record: SkillRecord) -> str:
        vector = self._embed(self._embedding_text(record.tool_name, record.description))

        if self._is_persistent():
            tools_dir = Path("synthesized_tools")
            tools_dir.mkdir(parents=True, exist_ok=True)
            (tools_dir / f"{record.tool_name}.py").write_text(record.source_code)

        self._client.upsert(
            collection_name=COLLECTION_NAME,
            points=[
                PointStruct(
                    id=record.skill_id,
                    vector=vector,
                    payload=record.model_dump(),
                )
            ],
        )
        return record.skill_id

    def lookup_skill(
        self,
        task_query: str,
        threshold: float = 0.85,
        require_approved: bool = False,
    ) -> SkillMatch | None:
        vector = self._embed(task_query)

        query_filter = None
        if require_approved:
            query_filter = Filter(
                must=[FieldCondition(key="approved", match=MatchValue(value=True))]
            )

        results = self._client.query_points(
            collection_name=COLLECTION_NAME,
            query=vector,
            query_filter=query_filter,
            limit=1,
            with_payload=True,
        ).points

        if not results or results[0].score < threshold:
            return None

        top = results[0]
        record = SkillRecord(**top.payload)
        record.usage_count += 1
        self._client.set_payload(
            collection_name=COLLECTION_NAME,
            payload={"usage_count": record.usage_count},
            points=[top.id],
        )
        return SkillMatch(skill=record, score=top.score)

    def list_skills(self) -> list[SkillRecord]:
        records: list[SkillRecord] = []
        offset = None
        while True:
            points, offset = self._client.scroll(
                collection_name=COLLECTION_NAME,
                limit=100,
                offset=offset,
                with_payload=True,
            )
            records.extend(SkillRecord(**p.payload) for p in points)
            if offset is None:
                break
        return records

    def approve_skill(self, tool_name: str) -> bool:
        points, _ = self._client.scroll(
            collection_name=COLLECTION_NAME,
            scroll_filter=Filter(
                must=[FieldCondition(key="tool_name", match=MatchValue(value=tool_name))]
            ),
            limit=1,
        )
        if not points:
            return False
        self._client.set_payload(
            collection_name=COLLECTION_NAME,
            payload={"approved": True},
            points=[points[0].id],
        )
        return True

    def _all_points_with_vectors(self):
        points, _ = self._client.scroll(
            collection_name=COLLECTION_NAME,
            limit=10_000,
            with_payload=True,
            with_vectors=True,
        )
        return points

    def find_duplicates(self, similarity_threshold: float = 0.90) -> list[tuple[str, str, float]]:
        points = self._all_points_with_vectors()
        duplicates = []
        for a, b in itertools.combinations(points, 2):
            score = _cosine_similarity(a.vector, b.vector)
            if score >= similarity_threshold:
                duplicates.append((a.payload["tool_name"], b.payload["tool_name"], score))
        return duplicates

    def consolidate_bloat(self, similarity_threshold: float = 0.90) -> list[str]:
        points = self._all_points_with_vectors()
        to_remove: set[str] = set()
        removed_names: list[str] = []

        for a, b in itertools.combinations(points, 2):
            if a.id in to_remove or b.id in to_remove:
                continue
            score = _cosine_similarity(a.vector, b.vector)
            if score >= similarity_threshold:
                loser = a if a.payload["usage_count"] <= b.payload["usage_count"] else b
                to_remove.add(loser.id)
                removed_names.append(loser.payload["tool_name"])

        if to_remove:
            self._client.delete(collection_name=COLLECTION_NAME, points_selector=list(to_remove))
        return removed_names
