"""Graph memory updater: stopping or restarting a simulation must not wait for the remainder to go
through the LLM, and the remainder is sent in BATCH_SIZE episodes (not one oversized episode)."""
import asyncio
import time

import pytest

from backend.app.services._backends.graphiti import memory_updater as mu


class _FakeGraphiti:
    def __init__(self, delay=0.2):
        self.delay = delay
        self.episodes = []

    async def add_episode(self, **kw):
        await asyncio.sleep(self.delay)
        self.episodes.append(kw['episode_body'].count('\n') + 1)


@pytest.fixture
def fake(monkeypatch):
    g = _FakeGraphiti()
    monkeypatch.setattr(mu.GraphitiClientFactory, 'get_client', staticmethod(lambda: g))
    M = mu.ZepGraphMemoryManager
    monkeypatch.setattr(M, '_updaters', {})
    monkeypatch.setattr(M, '_draining', [])
    monkeypatch.setattr(M, '_stop_all_done', False)
    return g


def _activities(updater, n):
    for i in range(n):
        updater.add_activity(mu.AgentActivity(
            platform='twitter', agent_id=i, agent_name=f'a{i}', action_type='CREATE_POST',
            action_args={'content': 'x'}, round_num=1, timestamp='t'))


def test_restart_does_not_wait_for_remainder(fake):
    M = mu.ZepGraphMemoryManager
    old = M.create_updater('sim', 'g')
    _activities(old, 23)
    t = time.monotonic()
    new = M.create_updater('sim', 'g')
    assert time.monotonic() - t < 0.5
    assert new is not old and old.is_draining()
    M.stop_all()  # waits for the drain
    assert sum(fake.episodes) == 23
    assert max(fake.episodes) <= mu.ZepGraphMemoryUpdater.BATCH_SIZE


def test_stop_updater_returns_at_once_and_drains(fake):
    M = mu.ZepGraphMemoryManager
    u = M.create_updater('sim', 'g')
    _activities(u, 12)
    t = time.monotonic()
    M.stop_updater('sim')
    assert time.monotonic() - t < 0.5
    assert M.get_updater('sim') is None
    M.stop_all()
    assert sum(fake.episodes) == 12
