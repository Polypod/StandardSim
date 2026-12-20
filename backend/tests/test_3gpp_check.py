"""The pre-commit check that keeps 3GPP text out of the repo (.githooks/check_3gpp_text.py)."""
import importlib.util
import pathlib
import subprocess

ROOT = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("check_3gpp_text", ROOT / ".githooks" / "check_3gpp_text.py")
C = importlib.util.module_from_spec(spec)
spec.loader.exec_module(C)

AGREED = ("Invented agreement for this test only: the purple widget layer forwards every banana token to the "
          "orbital scheduler, and the scheduler acknowledges each token within seven fortnights unless the "
          "chairperson of the imaginary working group declares a recess for tea.")


def _repo(tmp_path, monkeypatch):
    corpus = tmp_path / "corpus"; corpus.mkdir()
    (corpus / "chair_notes.md").write_text("# Notes\n\nAgreements:\n" + AGREED + "\n")
    repo = tmp_path / "repo"; repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    monkeypatch.chdir(repo)
    monkeypatch.setenv("STANDARDSIM_3GPP_CORPUS", str(corpus))
    monkeypatch.setattr(C, "CACHE", tmp_path / "cache.bin")
    return repo


def _stage(repo, path, text):
    f = repo / path; f.parent.mkdir(parents=True, exist_ok=True); f.write_text(text)
    subprocess.run(["git", "add", "-f", path], cwd=repo, check=True)


def test_clean_change_passes(tmp_path, monkeypatch):
    repo = _repo(tmp_path, monkeypatch)
    _stage(repo, "notes.md", "The simulated delegates argue for a single SN; see R2-2608247.\n")
    assert C.main() == 0


def test_verbatim_corpus_text_is_blocked(tmp_path, monkeypatch, capsys):
    repo = _repo(tmp_path, monkeypatch)
    _stage(repo, "data.md", "Decision:\n" + AGREED + "\n")
    assert C.main() == 1 and "match the 3GPP corpus" in capsys.readouterr().err
    assert C.main() == 1                                                  # second run reads the cached index


def test_private_folder_and_tdoc_dump_are_blocked(tmp_path, monkeypatch, capsys):
    repo = _repo(tmp_path, monkeypatch)
    _stage(repo, "backtest/truth/x.json", "{}\n")
    _stage(repo, "dump.txt", "\n".join(f"R2-26{i:05d} agreed" for i in range(25)))
    assert C.main() == 1
    err = capsys.readouterr().err
    assert "private data folder" in err and "25 Tdoc numbers" in err
