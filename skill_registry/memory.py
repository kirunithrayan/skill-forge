"""Qdrant-backed procedural memory for synthesized MCP tools.

Embeds each tool's description and the request it was built for with a local
ONNX model (fastembed, BAAI/bge-small-en-v1.5, 384-dim, CPU-only, no PyTorch)
so semantic lookup, warm-start reuse, and anti-bloat consolidation stay well
under the project's 2 GB local RAM budget. The embedder is a process-wide
singleton so multiple SkillRegistry instances share one loaded model.

Similar vectors only make a tool a candidate. Whether it does what was asked
for is decided word by word in intent.py.
"""

import itertools
import logging
import os
import threading
from pathlib import Path
from typing import Callable, Literal

# Must be set before fastembed (and the onnxruntime it loads) initializes
# its thread pools, so this import has to come after these two lines.
os.environ.setdefault("OMP_NUM_THREADS", "2")
os.environ.setdefault("ORT_NUM_THREADS", "2")

from fastembed import TextEmbedding
from pydantic import BaseModel, ValidationError
from qdrant_client import QdrantClient
from qdrant_client.http.models import (
    Distance,
    FieldCondition,
    Filter,
    HasIdCondition,
    MatchValue,
    PointStruct,
    VectorParams,
)

from skill_registry.intent import mismatch

logger = logging.getLogger(__name__)

# Relative storage paths are resolved from here, not from the directory a
# program happens to be started in, so every entry point sees the same skills.
PROJECT_ROOT = Path(__file__).resolve().parent.parent

COLLECTION_NAME = "skill_forge_tools"
REUSE_THRESHOLD = 0.85  # how similar a saved tool must be to be considered for a request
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
    forced: bool = False  # built with "Build a new tool instead": the user says no other tool fits
    source_code: str
    file_path: str
    capability_lease: Literal["pure_compute", "network_read"]
    approved: bool = False
    usage_count: int = 0
    # What an MCP client needs to call the tool; the server finds it out before it saves one.
    function: str = ""  # the main function, if it has another name than the tool
    parameters: dict | None = None  # JSON schema of the arguments
    output_schema: dict | None = None


class SkillMatch(BaseModel):
    skill: SkillRecord
    score: float


def _read(payload: dict) -> SkillRecord | None:
    """A saved record, or None if this version of Skill Forge cannot read it."""
    try:
        return SkillRecord(**payload)
    except ValidationError:
        logger.warning("Ignoring an unreadable skill in the memory: %s", payload.get("tool_name"))
        return None


def _same_request(a: str, b: str) -> bool:
    """The same text, apart from capitals, spaces and the punctuation at the end."""
    words_a, words_b = (text.lower().rstrip(" .!?").split() for text in (a, b))
    return words_a == words_b != []


class SkillRegistry:
    def __init__(
        self,
        storage_path: str | None = "qdrant_storage",
        tools_dir: Path | str = "synthesized_tools",
    ) -> None:
        self.storage_path = storage_path
        self.tools_dir = PROJECT_ROOT / tools_dir
        # The dashboard reads skills while a forge writes one from another thread,
        # and the embedded Qdrant client does no locking of its own. Hold it from outside to
        # do several things with a skill while nobody can replace it.
        self.lock = threading.RLock()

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

        with self.lock:
            if self._is_persistent():
                write_tool_file(self.tools_dir / f"{record.tool_name}.py", record.source_code)

            # In this order, so that the old version survives if the new one cannot be saved.
            self._client.upsert(
                collection_name=COLLECTION_NAME,
                points=[PointStruct(id=record.skill_id, vector=vector, payload=record.model_dump())],
            )
            older = self._named(record.tool_name)
            older.must_not = [HasIdCondition(has_id=[record.skill_id])]
            self._client.delete(COLLECTION_NAME, points_selector=older)
        return record.skill_id

    def _does(self, record: SkillRecord, request: str) -> bool:
        """Does the tool do what the request asks for, as far as the words tell?"""
        if _same_request(record.request, request):
            return True
        reason = mismatch(request, record.tool_name, record.description, record.request)
        if reason:
            logger.info("'%s' is similar but does not fit '%s': %s", record.tool_name, request, reason)
        return reason is None

    def free_name(self, tool_name: str, request: str, forced: bool = False) -> str:
        """The name to save a newly built tool under.

        A tool built for the same request before is replaced, and keeps its name even if the
        LLM chose another one this time, so MCP clients find the new version. If the wanted
        name belongs to a tool with a different job, the new one becomes tool_name_2. `forced`:
        the user asked for a new tool because the saved ones do not fit, so none has the same job.
        """
        skills = {skill.tool_name: skill for skill in self.list_skills()}
        for skill in skills.values():
            if _same_request(skill.request, request):
                return skill.tool_name

        vector = self._embed(request)
        names = itertools.chain([tool_name], (f"{tool_name}_{n}" for n in itertools.count(2)))
        for name in names:
            holder = skills.get(name)
            if holder is None or not forced and (
                _cosine_similarity(vector, self._skill_vector(holder)) >= REUSE_THRESHOLD
                and self._does(holder, request)
            ):
                return name

    def lookup_skill(
        self,
        task_query: str,
        threshold: float = REUSE_THRESHOLD,
        require_approved: bool = False,
        accept: Callable[[SkillRecord], bool] = lambda record: True,
    ) -> SkillMatch | None:
        """The most similar skill that does what the request asks for.

        `accept` has the last word, e.g. because a skill must first be loaded to be of use.
        """
        vector = self._embed(task_query)

        query_filter = None
        if require_approved:
            query_filter = Filter(
                must=[FieldCondition(key="approved", match=MatchValue(value=True))]
            )

        with self.lock:
            points = self._client.query_points(
                collection_name=COLLECTION_NAME,
                query=vector,
                query_filter=query_filter,
                limit=10,
                score_threshold=threshold,
                with_payload=True,
            ).points
            matches = [
                SkillMatch(skill=record, score=point.score)
                for point in points
                if (record := _read(point.payload)) and self._does(record, task_query)
            ]
            # The tool that was built for exactly this request goes first.
            matches.sort(key=lambda m: _same_request(m.skill.request, task_query), reverse=True)

            for match in matches:
                if not accept(match.skill):
                    continue
                match.skill.usage_count += 1
                self._client.set_payload(
                    collection_name=COLLECTION_NAME,
                    payload={"usage_count": match.skill.usage_count},
                    points=[match.skill.skill_id],
                )
                return match
        return None

    def list_skills(self) -> list[SkillRecord]:
        records = (_read(point.payload) for point in self._all_points())
        return sorted(filter(None, records), key=lambda record: record.tool_name)

    def get_skill(self, tool_name: str) -> SkillRecord | None:
        return next((s for s in self.list_skills() if s.tool_name == tool_name), None)

    def approve_skill(self, tool_name: str) -> bool:
        """Mark a skill as approved."""
        with self.lock:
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
        with self.lock:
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

    def _near_duplicates(self, similarity_threshold: float) -> list[tuple[SkillRecord, SkillRecord, float]]:
        """Pairs of similar tools that could each do the job of the other."""
        points = [(_read(p.payload), p.vector) for p in self._all_points(with_vectors=True)]
        pairs = []
        for (a, vector_a), (b, vector_b) in itertools.combinations([p for p in points if p[0]], 2):
            score = _cosine_similarity(vector_a, vector_b)
            if (
                score >= similarity_threshold
                and not (a.forced or b.forced)
                and self._does(a, b.request or b.description)
                and self._does(b, a.request or a.description)
            ):
                pairs.append((a, b, score))
        return pairs

    def find_duplicates(self, similarity_threshold: float = 0.90) -> list[tuple[str, str, float]]:
        return [(a.tool_name, b.tool_name, score) for a, b, score in self._near_duplicates(similarity_threshold)]

    def consolidate_bloat(self, similarity_threshold: float = 0.90) -> list[str]:
        """Of tools that do the same job, keep the most used one. Approved tools are never removed."""
        to_remove: dict[str, str] = {}
        with self.lock:
            for a, b, _ in self._near_duplicates(similarity_threshold):
                if a.skill_id in to_remove or b.skill_id in to_remove:
                    continue
                loser = min(a, b, key=lambda skill: (skill.approved, skill.usage_count))
                if not loser.approved:
                    to_remove[loser.skill_id] = loser.tool_name

            if to_remove:
                self._client.delete(collection_name=COLLECTION_NAME, points_selector=list(to_remove))
        return list(to_remove.values())
