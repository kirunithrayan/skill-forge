"""Qdrant-backed procedural memory for synthesized MCP tools.

Embeds each tool's description and the request it was built for with a local
ONNX model (fastembed, BAAI/bge-small-en-v1.5, 384-dim, CPU-only, no PyTorch)
so semantic lookup, warm-start reuse, and anti-bloat consolidation stay well
under the project's 2 GB local RAM budget. The embedder is a process-wide
singleton so multiple SkillRegistry instances share one loaded model.
"""

import itertools
import os
import threading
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

from skill_registry.intent import is_opposite

# Relative storage paths are resolved from here, not from the directory a
# program happens to be started in, so every entry point sees the same skills.
PROJECT_ROOT = Path(__file__).resolve().parent.parent

COLLECTION_NAME = "skill_forge_tools"
EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"
EMBEDDING_DIM = 384

# fastembed defaults to /tmp/fastembed_cache, which is wiped on reboot -- the
# model would then need re-downloading (internet!) before the app can start.
# Keep it in the project instead (gitignored). Override with FASTEMBED_CACHE_PATH.
EMBEDDING_CACHE_DIR = os.environ.get(
    "FASTEMBED_CACHE_PATH", str(PROJECT_ROOT / ".cache" / "fastembed")
)

_embedder_singleton: TextEmbedding | None = None


def _get_embedder() -> TextEmbedding:
    global _embedder_singleton
    if _embedder_singleton is None:
        _embedder_singleton = TextEmbedding(
            model_name=EMBEDDING_MODEL, threads=2, cache_dir=EMBEDDING_CACHE_DIR
        )
    return _embedder_singleton


def write_tool_file(path: Path, source_code: str) -> None:
    """Save a tool's source for people to read, leaving an unchanged file alone."""
    # Rewriting it on every start would make `uvicorn --reload` restart forever.
    if not path.exists() or path.read_text(encoding="utf-8") != source_code:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source_code, encoding="utf-8")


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
    description: str  # written by the LLM
    request: str = ""  # what the user typed when the tool was built
    source_code: str
    file_path: str
    capability_lease: Literal["pure_compute", "network_read"]
    approved: bool = False
    usage_count: int = 0


class SkillMatch(BaseModel):
    skill: SkillRecord
    score: float


class SkillRegistry:
    def __init__(
        self,
        storage_path: str | None = "qdrant_storage",
        tools_dir: Path | str = "synthesized_tools",
    ) -> None:
        self.storage_path = storage_path
        self.tools_dir = PROJECT_ROOT / tools_dir
        # The dashboard reads skills while a forge writes one from another thread,
        # and the embedded Qdrant client does no locking of its own.
        self._lock = threading.RLock()

        if self._is_persistent():
            path = PROJECT_ROOT / storage_path
            path.mkdir(parents=True, exist_ok=True)
            try:
                self._client = QdrantClient(path=str(path))
            except RuntimeError as exc:
                if "already accessed" not in str(exc):
                    raise
                raise RuntimeError(
                    f"The skill memory in {path} is in use by another Skill Forge process "
                    "(dashboard backend or MCP server). Only one can run at a time: stop the other one first."
                ) from exc
        else:
            self._client = QdrantClient(":memory:")

        self._embedder = _get_embedder()

        if not self._client.collection_exists(COLLECTION_NAME):
            self._client.create_collection(
                collection_name=COLLECTION_NAME,
                vectors_config=VectorParams(size=EMBEDDING_DIM, distance=Distance.COSINE),
            )

    def _embed(self, text: str) -> list[float]:
        return list(self._embedder.embed([text]))[0].tolist()

    def _skill_vector(self, record: SkillRecord) -> list[float]:
        """The average of the tool's description and the request it was built for.

        People word things differently from the LLM: "I need the emi for a loan" became
        "Calculate the Equated Monthly Installment ...". With the description alone, typing
        the same request again missed the tool in 6 of 22 tries with Gemini; now in none.
        """
        vectors = [self._embed(f"{record.tool_name}: {record.description}")]
        if record.request:
            vectors.append(self._embed(record.request))
        return [sum(values) / len(vectors) for values in zip(*vectors)]

    @staticmethod
    def _named(tool_name: str) -> Filter:
        return Filter(must=[FieldCondition(key="tool_name", match=MatchValue(value=tool_name))])

    def _is_persistent(self) -> bool:
        return bool(self.storage_path) and self.storage_path != ":memory:"

    def register_skill(self, record: SkillRecord) -> str:
        """Save a skill. MCP tool names are unique, so it replaces any skill with the same name."""
        if not record.tool_name.isidentifier():  # it becomes a file name, so it must not be a path
            raise ValueError(f"'{record.tool_name}' is not a valid tool name")
        vector = self._skill_vector(record)

        with self._lock:
            if self._is_persistent():
                write_tool_file(self.tools_dir / f"{record.tool_name}.py", record.source_code)

            self._client.delete(COLLECTION_NAME, points_selector=self._named(record.tool_name))
            self._client.upsert(
                collection_name=COLLECTION_NAME,
                points=[PointStruct(id=record.skill_id, vector=vector, payload=record.model_dump())],
            )
        return record.skill_id

    def free_name(self, tool_name: str, description: str) -> str:
        """The name to save a new tool under.

        A newer version of a tool replaces the old one. If the name belongs to a tool
        that does something else, the new one becomes tool_name_2 so neither is lost.
        """
        vector = self._embed(description)
        names = itertools.chain([tool_name], (f"{tool_name}_{n}" for n in itertools.count(2)))
        for name in names:
            holder = self.get_skill(name)
            if holder is None or (
                _cosine_similarity(vector, self._embed(holder.description)) >= 0.85
                and not is_opposite(description, holder.tool_name, holder.description)
            ):
                return name

    def lookup_skill(
        self,
        task_query: str,
        threshold: float = 0.85,
        require_approved: bool = False,
    ) -> SkillMatch | None:
        """The most similar skill, skipping any that does the opposite of the request."""
        vector = self._embed(task_query)

        query_filter = None
        if require_approved:
            query_filter = Filter(
                must=[FieldCondition(key="approved", match=MatchValue(value=True))]
            )

        with self._lock:
            candidates = self._client.query_points(
                collection_name=COLLECTION_NAME,
                query=vector,
                query_filter=query_filter,
                limit=10,
                score_threshold=threshold,
                with_payload=True,
            ).points

            for point in candidates:
                record = SkillRecord(**point.payload)
                if is_opposite(task_query, record.tool_name, record.description):
                    continue
                record.usage_count += 1
                self._client.set_payload(
                    collection_name=COLLECTION_NAME,
                    payload={"usage_count": record.usage_count},
                    points=[point.id],
                )
                return SkillMatch(skill=record, score=point.score)
        return None

    def list_skills(self) -> list[SkillRecord]:
        return sorted(
            (SkillRecord(**p.payload) for p in self._all_points()), key=lambda r: r.tool_name
        )

    def get_skill(self, tool_name: str) -> SkillRecord | None:
        return next((s for s in self.list_skills() if s.tool_name == tool_name), None)

    def approve_skill(self, tool_name: str) -> bool:
        with self._lock:
            if self.get_skill(tool_name) is None:
                return False
            self._client.set_payload(
                collection_name=COLLECTION_NAME,
                payload={"approved": True},
                points=self._named(tool_name),
            )
        return True

    def _all_points(self, with_vectors: bool = False) -> list:
        points, offset = [], None
        with self._lock:
            while True:
                page, offset = self._client.scroll(
                    collection_name=COLLECTION_NAME,
                    limit=100,
                    offset=offset,
                    with_payload=True,
                    with_vectors=with_vectors,
                )
                points.extend(page)
                if offset is None:
                    return points

    def _near_duplicates(self, similarity_threshold: float) -> list[tuple]:
        """Pairs of points that are about the same thing and do not do the opposite."""
        pairs = []
        for a, b in itertools.combinations(self._all_points(with_vectors=True), 2):
            score = _cosine_similarity(a.vector, b.vector)
            if score >= similarity_threshold and not is_opposite(
                a.payload["description"], b.payload["tool_name"], b.payload["description"]
            ):
                pairs.append((a, b, score))
        return pairs

    def find_duplicates(self, similarity_threshold: float = 0.90) -> list[tuple[str, str, float]]:
        return [
            (a.payload["tool_name"], b.payload["tool_name"], score)
            for a, b, score in self._near_duplicates(similarity_threshold)
        ]

    def consolidate_bloat(self, similarity_threshold: float = 0.90) -> list[str]:
        to_remove: dict[str, str] = {}
        with self._lock:
            for a, b, _ in self._near_duplicates(similarity_threshold):
                if a.id in to_remove or b.id in to_remove:
                    continue
                # Keep what a human approved, then what is used most.
                loser = min(a, b, key=lambda p: (p.payload["approved"], p.payload["usage_count"]))
                to_remove[loser.id] = loser.payload["tool_name"]

            if to_remove:
                self._client.delete(collection_name=COLLECTION_NAME, points_selector=list(to_remove))
        return list(to_remove.values())
