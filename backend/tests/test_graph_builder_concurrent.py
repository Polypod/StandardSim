"""Unit tests for the concurrent, pausable chunk ingestion of the Graphiti GraphBuilderService."""
import asyncio
import json

import pytest
from unittest.mock import patch

from backend.app.services._backends.graphiti import graph_builder as gb
from backend.app.services.graphiti_client import run_async


class FakeGraphiti:
    """Records the order in which add_episode calls start; optionally fails or delays chunks."""

    def __init__(self, fail_bodies=(), delay=0.01):
        self.started = []
        self.fail_bodies = set(fail_bodies)
        self.delay = delay

    async def add_episode(self, *, episode_body, **kwargs):
        self.started.append(episode_body)
        await asyncio.sleep(self.delay)
        if episode_body in self.fail_bodies:
            raise RuntimeError(f"boom {episode_body}")


def make_service(tmp_path, fake, window=3):
    svc = gb.GraphBuilderService.__new__(gb.GraphBuilderService)
    svc._graphiti = fake
    svc._entity_types = {}
    svc.CHECKPOINT_DIR = str(tmp_path)
    patcher = patch.object(gb.Config, "GRAPHITI_INGEST_WINDOW", window)
    patcher.start()
    return svc, patcher


def checkpoint(tmp_path, graph_id):
    return set(json.load(open(tmp_path / f"{graph_id}.json"))["completed_indices"])


def test_chunks_start_in_document_order_and_are_checkpointed(tmp_path):
    fake = FakeGraphiti()
    svc, p = make_service(tmp_path, fake)
    try:
        chunks = [f"chunk {i}" for i in range(20)]
        svc.add_text_batches("g1", chunks)
        assert fake.started == chunks
        assert checkpoint(tmp_path, "g1") == set(range(20))
    finally:
        p.stop()


def test_resume_skips_completed_chunks(tmp_path):
    fake = FakeGraphiti()
    svc, p = make_service(tmp_path, fake)
    try:
        chunks = [f"chunk {i}" for i in range(10)]
        svc.add_text_batches("g2", chunks, skip_indices={0, 1, 2, 5})
        assert fake.started == [chunks[i] for i in (3, 4, 6, 7, 8, 9)]
        assert checkpoint(tmp_path, "g2") == set(range(10))
    finally:
        p.stop()


def test_pause_finishes_running_chunks_and_raises(tmp_path):
    fake = FakeGraphiti(delay=0.02)
    svc, p = make_service(tmp_path, fake, window=2)
    try:
        chunks = [f"chunk {i}" for i in range(30)]
        with pytest.raises(gb.BuildPaused):
            svc.add_text_batches("g3", chunks, should_pause=lambda: len(fake.started) >= 6)
        done = checkpoint(tmp_path, "g3")
        # Every started chunk finished and is in the checkpoint; nothing beyond them ran.
        assert done == {int(b.split()[1]) for b in fake.started}
        assert 6 <= len(done) < 30
    finally:
        p.stop()


def test_failure_stops_new_chunks_keeps_finished_ones(tmp_path, monkeypatch):
    monkeypatch.setattr(gb, "_RETRY_MAX", 0)
    fake = FakeGraphiti(fail_bodies={"chunk 4"})
    svc, p = make_service(tmp_path, fake, window=2)
    try:
        chunks = [f"chunk {i}" for i in range(30)]
        with pytest.raises(RuntimeError, match="boom chunk 4"):
            svc.add_text_batches("g4", chunks)
        done = checkpoint(tmp_path, "g4")
        assert 4 not in done
        assert {0, 1, 2, 3} <= done
        assert len(fake.started) < 30
    finally:
        p.stop()


def test_trivial_chunks_are_skipped(tmp_path):
    fake = FakeGraphiti()
    svc, p = make_service(tmp_path, fake)
    try:
        svc.add_text_batches("g5", ["real text", "  ", "| --- | --- |", "more text"])
        assert fake.started == ["real text", "more text"]
        assert checkpoint(tmp_path, "g5") == {0, 1, 2, 3}
    finally:
        p.stop()
