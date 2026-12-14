"""
Graph building service.
Builds a standalone knowledge graph from text using Graphiti.

Drop-in replacement for the former Zep-based GraphBuilderService.
"""

import asyncio
import json
import os
import re
import uuid
import time
import threading
from typing import Any, Callable, Dict, List, Optional, Set, Tuple
from dataclasses import dataclass
from datetime import datetime, timezone

from graphiti_core.nodes import EpisodeType

from ....config import Config
from ....utils.logger import get_logger
from ....utils.graphiti_cypher import fetch_all_nodes, fetch_all_edges, delete_group
from ....models.task import TaskManager, TaskStatus
from ...graphiti_client import GraphitiClientFactory, run_async
from ...text_processor import TextProcessor
from .ontology_types import build_entity_types

logger = get_logger('mirofish.graph_builder')

# Retry configuration for transient network/API failures
_RETRY_MAX = 5
_RETRY_BASE_DELAY = 2.0   # seconds
_RETRY_MAX_DELAY = 60.0   # seconds


class BuildPaused(Exception):
    """The build stopped at a user's request; the checkpoint holds every finished chunk."""


@dataclass
class GraphInfo:
    """Graph information."""
    graph_id: str
    node_count: int
    edge_count: int
    entity_types: List[str]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "graph_id": self.graph_id,
            "node_count": self.node_count,
            "edge_count": self.edge_count,
            "entity_types": self.entity_types,
        }


class GraphBuilderService:
    """
    Graphiti-backed graph building service.
    Interface identical to the former Zep-based implementation.
    """

    # Checkpoint files live here so progress survives server restarts.
    CHECKPOINT_DIR = os.path.join(
        os.path.dirname(__file__),
        '../../../../uploads/graph_checkpoints'
    )

    def __init__(self, api_key: Optional[str] = None):
        # api_key kept for interface compatibility; unused.
        self._graphiti = GraphitiClientFactory.get_client()
        self.task_manager = TaskManager()
        # graph_id -> Graphiti entity types built from the project's ontology
        self._entity_types: Dict[str, Dict[str, Any]] = {}
        os.makedirs(self.CHECKPOINT_DIR, exist_ok=True)

    # ------------------------------------------------------------------
    # Checkpoint helpers
    # ------------------------------------------------------------------

    def _checkpoint_path(self, graph_id: str) -> str:
        return os.path.join(self.CHECKPOINT_DIR, f"{graph_id}.json")

    def _save_checkpoint(self, graph_id: str, completed: Set[int], total: int, graph_name: str):
        """Persist which chunks have been ingested so a retry can skip them."""
        data = {
            "graph_id": graph_id,
            "graph_name": graph_name,
            "total_chunks": total,
            "completed_indices": sorted(completed),
            "updated_at": datetime.now().isoformat(),
        }
        path = self._checkpoint_path(graph_id)
        with open(path + '.part', 'w') as f:
            json.dump(data, f)
        os.replace(path + '.part', path)  # a crash mid-write never leaves a broken checkpoint

    def _load_checkpoint(self, graph_id: str) -> Optional[Dict[str, Any]]:
        """Return checkpoint data or None if no checkpoint exists."""
        path = self._checkpoint_path(graph_id)
        if not os.path.exists(path):
            return None
        with open(path) as f:
            return json.load(f)

    def _clear_checkpoint(self, graph_id: str):
        path = self._checkpoint_path(graph_id)
        if os.path.exists(path):
            os.remove(path)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def build_graph_async(
        self,
        text: str,
        ontology: Dict[str, Any],
        graph_name: str = "MiroFish Graph",
        chunk_size: int = 500,
        chunk_overlap: int = 50,
        batch_size: int = 3,
        resume_graph_id: Optional[str] = None,
    ) -> str:
        """
        Start an async graph build.

        Pass ``resume_graph_id`` to continue a previously interrupted build:
        the worker will load the saved checkpoint and skip chunks that already
        succeeded, picking up from where the last run stopped.
        """
        task_id = self.task_manager.create_task(
            task_type="graph_build",
            metadata={
                "graph_name": graph_name,
                "chunk_size": chunk_size,
                "text_length": len(text),
                "resume_graph_id": resume_graph_id,
            },
        )
        thread = threading.Thread(
            target=self._build_graph_worker,
            args=(task_id, text, ontology, graph_name, chunk_size, chunk_overlap, batch_size, resume_graph_id),
        )
        thread.daemon = True
        thread.start()
        return task_id

    def _build_graph_worker(
        self,
        task_id: str,
        text: str,
        ontology: Dict[str, Any],
        graph_name: str,
        chunk_size: int,
        chunk_overlap: int,
        batch_size: int,
        resume_graph_id: Optional[str] = None,
    ):
        graph_id = None
        try:
            self.task_manager.update_task(task_id, status=TaskStatus.PROCESSING,
                                          progress=5, message="Starting graph build...")

            # Reuse existing graph_id when resuming, otherwise mint a new one.
            if resume_graph_id:
                graph_id = resume_graph_id
                self.task_manager.update_task(task_id, progress=8,
                                              message=f"Resuming graph: {graph_id}")
            else:
                graph_id = self.create_graph(graph_name)
                self.task_manager.update_task(task_id, progress=10,
                                              message=f"Graph ID assigned: {graph_id}")

            self.set_ontology(graph_id, ontology)
            self.task_manager.update_task(task_id, progress=15, message="Ontology entity types set")

            chunks = TextProcessor.split_text(text, chunk_size, chunk_overlap)
            total_chunks = len(chunks)
            self.task_manager.update_task(task_id, progress=20,
                                          message=f"Text split into {total_chunks} chunks")

            # Load checkpoint — find out which chunks already succeeded.
            checkpoint = self._load_checkpoint(graph_id)
            skip_indices: Set[int] = set(checkpoint["completed_indices"]) if checkpoint else set()
            if skip_indices:
                self.task_manager.update_task(
                    task_id, progress=20,
                    message=f"Resuming: {len(skip_indices)}/{total_chunks} chunks already done"
                )

            self.add_text_batches(
                graph_id, chunks, batch_size,
                lambda msg, prog: self.task_manager.update_task(
                    task_id, progress=20 + int(prog * 0.6), message=msg
                ),
                skip_indices=skip_indices,
                graph_name=graph_name,
                chunk_sources=TextProcessor.chunk_sources(text, chunks),
            )

            self.task_manager.update_task(task_id, progress=85,
                                          message="Fetching graph statistics...")
            graph_info = self._get_graph_info(graph_id)

            self._clear_checkpoint(graph_id)
            self.task_manager.complete_task(task_id, {
                "graph_id": graph_id,
                "graph_info": graph_info.to_dict(),
                "chunks_processed": total_chunks,
            })

        except Exception as e:
            import traceback
            tb = traceback.format_exc()
            logger.error(f"Graph build failed (task={task_id}, graph={graph_id}): {e}\n{tb}")
            # Surface the graph_id in the failure result so the caller can offer resume.
            self.task_manager.update_task(task_id, result={
                "graph_id": graph_id,
                "resumable": graph_id is not None,
            })
            self.task_manager.fail_task(task_id, f"{e}\n{tb}")

    def create_graph(self, name: str) -> str:
        """
        Generate a group_id for this graph partition.
        Graphiti has no graph-creation API — groups are implicit.
        """
        graph_id = f"mirofish_{uuid.uuid4().hex[:16]}"
        logger.info(f"Graph ID assigned: {graph_id} (name='{name}')")
        return graph_id

    def set_ontology(self, graph_id: str, ontology: Dict[str, Any]):
        """
        Remember the ontology's entity types for this graph.
        Graphiti has no stored ontology: the types go with every add_episode call,
        where they label extracted nodes and define their attributes.
        """
        entity_types = build_entity_types(ontology)
        if entity_types:
            self._entity_types[graph_id] = entity_types
            logger.info(f"Graph {graph_id}: {len(entity_types)} entity types: {', '.join(entity_types)}")
        else:
            self._entity_types.pop(graph_id, None)
            logger.warning(f"Graph {graph_id}: ontology has no usable entity types; nodes stay untyped")

    @staticmethod
    def _is_trivial_chunk(chunk: str) -> bool:
        """Return True if chunk is whitespace-only or a markdown/table separator with no meaningful text."""
        stripped = chunk.strip()
        if not stripped:
            return True
        meaningful = [
            line for line in stripped.splitlines()
            if not re.match(r'^[\s|:+\-=*_~`#]+$', line)
        ]
        return len(meaningful) == 0

    async def _add_episode_async(
        self,
        graph_id: str,
        chunk: str,
        index: int,
        total_chunks: int,
        progress_callback: Optional[Callable],
        sources: Optional[List[str]] = None,
    ) -> Optional[Exception]:
        """
        Ingest one chunk with exponential-backoff retry.
        Returns None on success, the Exception on permanent failure.
        Uses asyncio.sleep so concurrent chunks can retry independently.
        """
        last_exc: Optional[Exception] = None
        for attempt in range(_RETRY_MAX + 1):
            try:
                await self._graphiti.add_episode(
                    name=f"doc_chunk_{index:04d}_{int(datetime.now().timestamp())}",
                    episode_body=chunk,
                    source_description="uploaded document",
                    # Submission time: chunks are submitted in document order, so the
                    # previous-episode context of a chunk is the chunks before it.
                    reference_time=datetime.now(timezone.utc),
                    source=EpisodeType.text,
                    group_id=graph_id,
                    entity_types=self._entity_types.get(graph_id),
                    custom_extraction_instructions=self._source_instructions(sources),
                )
                return None  # success
            except Exception as e:
                last_exc = e
                if attempt < _RETRY_MAX:
                    delay = min(_RETRY_BASE_DELAY * (2 ** attempt), _RETRY_MAX_DELAY)
                    logger.warning(
                        f"Chunk {index+1}/{total_chunks} failed "
                        f"(attempt {attempt+1}/{_RETRY_MAX}), retrying in {delay:.1f}s: {e}"
                    )
                    await asyncio.sleep(delay)
        logger.error(f"Chunk {index+1}/{total_chunks} permanently failed: {last_exc}")
        return last_exc

    @staticmethod
    def _source_instructions(sources: Optional[List[str]]) -> Optional[str]:
        """Tell extraction which document a chunk comes from, so per-document items
        (Proposal 1, Observation 2) are named with their document identifier."""
        if not sources:
            return None
        if len(sources) == 1:
            return (f"This TEXT is from document {sources[0]}. Name per-document items such as proposals "
                    f"and observations with it (e.g. \"{sources[0]} Proposal 1\").")
        listed = ", ".join(sources)
        return (f"This TEXT spans documents {listed} (in this order; each part starts after its "
                f"\"=== <document> ===\" line). Name per-document items such as proposals and "
                f"observations with their document identifier.")

    def add_text_batches(
        self,
        graph_id: str,
        chunks: List[str],
        batch_size: int = 3,
        progress_callback: Optional[Callable] = None,
        skip_indices: Optional[Set[int]] = None,
        graph_name: str = "MiroFish Graph",
        concurrent_episodes: int = 1,
        should_pause: Optional[Callable[[], bool]] = None,
        chunk_sources: Optional[List[List[str]]] = None,
    ) -> List[str]:
        """
        Add text chunks to the graph.

        Chunks are submitted in document order and up to GRAPHITI_INGEST_WINDOW of them
        run at the same time (Graphiti concurrent ingestion: parallel extraction and
        resolution, commits in submission order with a repair of what an earlier chunk
        changed, so no duplicate entities). With GRAPHITI_INGEST_WINDOW=1 Graphiti runs
        them one by one. ``batch_size``/``concurrent_episodes`` are kept for interface
        compatibility; the window comes from the configuration.

        Each finished chunk is checkpointed, so an interrupted or paused build resumes
        where it stopped. ``should_pause`` is polled between submissions: when it returns
        True, no new chunk starts, the running ones finish, and BuildPaused is raised.
        ``chunk_sources`` (TextProcessor.chunk_sources) names each chunk's source documents
        for the extraction prompts; the chunks themselves are unchanged.
        """
        total_chunks = len(chunks)
        completed: Set[int] = set(skip_indices or [])

        # Pre-filter trivial chunks (whitespace, markdown separators) so we never
        # waste an LLM call on content that produces zero entities anyway.
        trivial_count = 0
        for i, chunk in enumerate(chunks):
            if i not in completed and self._is_trivial_chunk(chunk):
                completed.add(i)
                trivial_count += 1
        if trivial_count:
            logger.info(f"Skipping {trivial_count} trivial chunks (whitespace/separators)")
            self._save_checkpoint(graph_id, completed, total_chunks, graph_name)

        pending = [i for i in range(total_chunks) if i not in completed]
        # Submitted ahead of the running window so a slot never waits for the next submission.
        in_flight_max = max(1, Config.GRAPHITI_INGEST_WINDOW) * 2
        started = time.monotonic()
        done_at_start = len(completed)

        def report(label: str):
            if not progress_callback:
                return
            done = len(completed) - done_at_start
            rate = done / max(time.monotonic() - started, 1e-6)
            eta = ""
            if done >= 3 and rate > 0:
                left = (total_chunks - len(completed)) / rate
                eta = f", ~{left / 3600:.1f} h left" if left >= 3600 else f", ~{left / 60:.0f} min left"
            progress_callback(f"{label} {len(completed)}/{total_chunks} chunks{eta}", len(completed) / total_chunks)

        async def run() -> Tuple[List[Tuple[int, Exception]], bool]:
            failures: List[Tuple[int, Exception]] = []
            paused = False
            running: Dict[asyncio.Task, int] = {}
            queue = list(pending)

            def collect(finished):
                for task in finished:
                    index = running.pop(task)
                    error = task.result()
                    if error is None:
                        completed.add(index)
                    else:
                        failures.append((index, error))
                self._save_checkpoint(graph_id, completed, total_chunks, graph_name)
                report("Ingested")

            while queue or running:
                stop = failures or paused or (should_pause is not None and should_pause())
                if stop and not paused and not failures:
                    paused = True
                    logger.info(f"Graph {graph_id}: pause requested, finishing {len(running)} running chunks")
                    if progress_callback:
                        progress_callback(f"Pausing: finishing {len(running)} running chunks...",
                                          len(completed) / total_chunks)
                while queue and not stop and len(running) < in_flight_max:
                    index = queue.pop(0)
                    task = asyncio.create_task(self._add_episode_async(
                        graph_id, chunks[index], index, total_chunks, progress_callback,
                        chunk_sources[index] if chunk_sources else None))
                    running[task] = index
                    # Let the task reach Graphiti's window queue before the next one is made:
                    # the queue is FIFO, so chunks get their sequence numbers in document order.
                    await asyncio.sleep(0)
                if stop:
                    queue = []
                if not running:
                    break
                finished, _ = await asyncio.wait(running.keys(), return_when=asyncio.FIRST_COMPLETED)
                collect(finished)
            return failures, paused

        failures, paused = run_async(run())
        if failures:
            for index, error in failures[1:]:
                logger.error(f"Chunk {index+1} also failed: {error}")
            raise failures[0][1]
        if paused:
            raise BuildPaused(f"Paused at {len(completed)}/{total_chunks} chunks")
        return []

    def _wait_for_episodes(
        self,
        episode_uuids: List[str],
        progress_callback: Optional[Callable] = None,
        timeout: int = 600,
    ):
        """
        No-op — Graphiti's add_episode processes synchronously before returning.
        """
        if progress_callback:
            progress_callback("Processing complete (Graphiti processes episodes synchronously)", 1.0)

    def _get_graph_info(self, graph_id: str) -> GraphInfo:
        nodes = fetch_all_nodes(self._graphiti.driver, graph_id)
        edges = fetch_all_edges(self._graphiti.driver, graph_id)
        entity_types = set()
        for node in nodes:
            for label in node.get("labels_list", []):
                if label not in {"Entity", "Node"}:
                    entity_types.add(label)
        return GraphInfo(
            graph_id=graph_id,
            node_count=len(nodes),
            edge_count=len(edges),
            entity_types=list(entity_types),
        )

    def get_graph_data(self, graph_id: str) -> Dict[str, Any]:
        nodes_raw = fetch_all_nodes(self._graphiti.driver, graph_id)
        edges_raw = fetch_all_edges(self._graphiti.driver, graph_id)
        node_map = {n["uuid"]: n.get("name", "") for n in nodes_raw}

        nodes_data = [
            {
                "uuid": n.get("uuid", ""),
                "name": n.get("name", ""),
                "labels": n.get("labels_list", []),
                "summary": n.get("summary", ""),
                "attributes": {},
                "created_at": str(n["created_at"]) if n.get("created_at") else None,
            }
            for n in nodes_raw
        ]

        edges_data = [
            {
                "uuid": e.get("uuid", ""),
                "name": e.get("name", ""),
                "fact": e.get("fact", ""),
                "fact_type": e.get("name", ""),
                "source_node_uuid": e.get("source_node_uuid", ""),
                "target_node_uuid": e.get("target_node_uuid", ""),
                "source_node_name": node_map.get(e.get("source_node_uuid", ""), ""),
                "target_node_name": node_map.get(e.get("target_node_uuid", ""), ""),
                "attributes": {},
                "created_at": str(e["created_at"]) if e.get("created_at") else None,
                "valid_at": str(e["valid_at"]) if e.get("valid_at") else None,
                "invalid_at": str(e["invalid_at"]) if e.get("invalid_at") else None,
                "expired_at": str(e["expired_at"]) if e.get("expired_at") else None,
                "episodes": [],
            }
            for e in edges_raw
            # only edges the client can draw: both ends among the returned nodes (fetch_all_nodes caps the
            # nodes at _MAX_NODES; a 9k-entity graph sent 38k edges / 23 MB, of which 2k were drawable)
            if e.get("source_node_uuid") in node_map and e.get("target_node_uuid") in node_map
        ]

        return {
            "graph_id": graph_id,
            "nodes": nodes_data,
            "edges": edges_data,
            "node_count": len(nodes_data),
            "edge_count": len(edges_raw),  # all edges of the graph; "edges" holds the drawable ones
        }

    def delete_graph(self, graph_id: str):
        """Delete all nodes and edges for this graph partition."""
        delete_group(self._graphiti.driver, graph_id)
        logger.info(f"Deleted graph partition: {graph_id}")
