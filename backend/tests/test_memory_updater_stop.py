"""Graph memory updater: stopping or restarting a simulation must not wait for the remainder to go
through the LLM, and the remainder is sent in BATCH_SIZE episodes (not one oversized episode)."""
import asyncio
import json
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


def _logged(updater, offsets, platform='twitter'):
    for i, off in enumerate(offsets):
        updater.add_activity_from_dict({'agent_id': i, 'agent_name': f'a{i}', 'action_type': 'CREATE_POST',
                                        'action_args': {'content': 'x'}, 'round': 1}, platform, log_offset=off)


def test_cursor_records_sent_and_skips_it_next_time(fake, tmp_path):
    M = mu.ZepGraphMemoryManager
    cursor = tmp_path / 'graph_cursor.json'
    u = M.create_updater('sim', 'g', cursor_path=str(cursor))
    _logged(u, [10, 20, 30, 40, 50, 60, 70])
    M.stop_all()
    assert sum(fake.episodes) == 7
    assert json.loads(cursor.read_text()) == {'twitter': 70}

    M._stop_all_done = False
    u = M.create_updater('sim', 'g', cursor_path=str(cursor))
    _logged(u, [10, 70, 80])  # a replay from the log's start: only 80 is new
    M.stop_all()
    assert sum(fake.episodes) == 8


def test_restart_with_cursor_abandons_old_and_resends_its_remainder(fake, tmp_path):
    M = mu.ZepGraphMemoryManager
    cursor = str(tmp_path / 'graph_cursor.json')
    old = M.create_updater('sim', 'g', cursor_path=cursor)
    _logged(old, list(range(1, 24)))
    time.sleep(0.1)
    new = M.create_updater('sim', 'g', cursor_path=cursor)
    old._worker_thread.join()
    _logged(new, list(range(1, 24)))  # the new run's monitor replays the log
    M.stop_all()
    assert sum(fake.episodes) - 23 <= mu.ZepGraphMemoryUpdater.BATCH_SIZE  # at most the old one's in-flight batch twice
    assert json.loads(open(cursor).read()) == {'twitter': 23}


def test_stop_all_without_drain_abandons_at_once(fake, tmp_path):
    M = mu.ZepGraphMemoryManager
    cursor = tmp_path / 'graph_cursor.json'
    u = M.create_updater('sim', 'g', cursor_path=str(cursor))
    _logged(u, list(range(1, 51)))
    t = time.monotonic()
    M.stop_all(drain=False)
    assert time.monotonic() - t < 0.5
    u._worker_thread.join()
    sent = json.loads(cursor.read_text()).get('twitter', 0) if cursor.exists() else 0
    assert sent < 50 and sum(fake.episodes) <= sent + mu.ZepGraphMemoryUpdater.BATCH_SIZE


def test_graph_memory_status_live_draining_done(fake):
    from backend.app.services import simulation_runner as sr
    M = mu.ZepGraphMemoryManager
    state = sr.SimulationRunState(simulation_id='sim', graph_memory_update=True)
    status = sr.SimulationRunner.get_graph_memory_status
    assert status(sr.SimulationRunState(simulation_id='other'))['state'] == 'off'

    u = M.create_updater('sim', 'g')
    _activities(u, 12)
    s = status(state)
    assert s['state'] == 'live' and s['total'] == 12

    M.stop_updater('sim')
    assert M.find_updater('sim') is u and M.find_updater('other') is None
    s = status(state)
    assert s['state'] == 'draining' and s['backlog'] + s['sent'] <= 12 and s['failed'] == 0

    u._worker_thread.join()
    assert M.find_updater('sim') is None
    assert status(state)['state'] == 'done'
    assert sum(fake.episodes) == 12
