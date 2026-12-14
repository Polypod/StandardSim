"""/api/simulation/start: a second start of the same simulation while one is in progress gets 409
(two concurrent starts launched two processes on the same SQLite databases)."""
import threading
import time

from flask import Flask, jsonify

from backend.app.api import simulation_bp
from backend.app.api import simulation as sim_api


def _client(monkeypatch, entered: threading.Event, release: threading.Event):
    def slow_start():
        entered.set()
        release.wait(5)
        return jsonify({"success": True})

    monkeypatch.setattr(sim_api, '_start_simulation', slow_start)
    app = Flask(__name__)
    app.register_blueprint(simulation_bp, url_prefix='/api/simulation')
    return app.test_client()


def test_concurrent_start_same_simulation_refused(monkeypatch):
    entered, release = threading.Event(), threading.Event()
    client = _client(monkeypatch, entered, release)
    first = {}
    t = threading.Thread(target=lambda: first.setdefault(
        'r', client.post('/api/simulation/start', json={'simulation_id': 'sim_a'})))
    t.start()
    assert entered.wait(5)
    second = client.post('/api/simulation/start', json={'simulation_id': 'sim_a'})
    release.set()
    t.join(5)
    assert second.status_code == 409
    assert first['r'].status_code == 200
    # the lock is released afterwards: a later start goes through
    release.set()
    assert client.post('/api/simulation/start', json={'simulation_id': 'sim_a'}).status_code == 200


def test_other_simulation_not_blocked(monkeypatch):
    entered, release = threading.Event(), threading.Event()
    client = _client(monkeypatch, entered, release)
    t = threading.Thread(target=lambda: client.post('/api/simulation/start', json={'simulation_id': 'sim_a'}))
    t.start()
    assert entered.wait(5)
    release.set()  # sim_b's start (same fake) returns at once
    assert client.post('/api/simulation/start', json={'simulation_id': 'sim_b'}).status_code == 200
    t.join(5)
