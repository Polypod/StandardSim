"""The service entry point imports (run.py is what systemd starts; create_app alone does not cover it)."""
import importlib.util
import pathlib


def test_run_py_imports():
    spec = importlib.util.spec_from_file_location("run", pathlib.Path(__file__).parents[1] / "run.py")
    spec.loader.exec_module(importlib.util.module_from_spec(spec))
