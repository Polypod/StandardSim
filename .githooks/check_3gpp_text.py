#!/usr/bin/env python3
"""Pre-commit check: keep 3GPP text out of this public repository.

3GPP's terms of use forbid redistributing Tdocs and chair notes. Blocks a commit when a staged file
1. lies in a private data folder (force-added past .gitignore),
2. cites many Tdoc numbers (looks like extracted data), or
3. adds text found word for word in the local 3GPP corpus (markdown of the Tdocs and chair notes).

Check 3 hashes 8-word shingles of the corpus (a 1-in-4 sample, cached under ~/.cache/standardsim) and
counts sampled shingles of the added lines that occur in it. Corpus: $STANDARDSIM_3GPP_CORPUS (folders
separated by ':'), default ~/data/3gpp/md_files; without it only checks 1 and 2 run.
Bypass for a reviewed false positive: git commit --no-verify.
"""
import array
import bisect
import hashlib
import os
import pathlib
import re
import subprocess
import sys

PRIVATE = ("backtest/truth/", "backtest/issue_map/", "backtest/actors/", "backtest/runs/",
           "backtest/predictions/", "backtest/judge_cache.json", "backend/uploads/")
TDOC = re.compile(r"\b[RSC][1-6P]-\d{6,7}\b")
MAX_TDOCS = 20          # per staged file; the most in a tracked file today is 7 (a test)
N, SAMPLE, MIN_HITS = 8, 4, 3
CACHE = pathlib.Path.home() / ".cache" / "standardsim" / "3gpp-shingles.bin"


def words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def shingles(ws: list[str]):
    """Hashes of the sampled 8-word shingles (the same sample on both sides, so hits stay comparable)."""
    for i in range(len(ws) - N + 1):
        h = int.from_bytes(hashlib.blake2b(" ".join(ws[i:i + N]).encode(), digest_size=8).digest(), "big")
        if h % SAMPLE == 0:
            yield h


def corpus_dirs() -> list[pathlib.Path]:
    env = os.environ.get("STANDARDSIM_3GPP_CORPUS")
    dirs = env.split(":") if env else [str(pathlib.Path.home() / "data" / "3gpp" / "md_files")]
    return [pathlib.Path(d).expanduser() for d in dirs if d and pathlib.Path(d).expanduser().is_dir()]


def corpus_index(dirs: list[pathlib.Path]) -> array.array:
    cache = CACHE
    files = sorted(p for d in dirs for p in d.rglob("*") if p.is_file() and p.suffix in (".md", ".txt"))
    sig = hashlib.blake2b(repr([(str(p), p.stat().st_size, p.stat().st_mtime_ns) for p in files]).encode(),
                          digest_size=16).digest()
    if cache.exists() and cache.read_bytes()[:16] == sig:
        idx = array.array("Q"); idx.frombytes(cache.read_bytes()[16:]); return idx
    print(f"3gpp-check: indexing {len(files)} corpus files (once per corpus change) ...", file=sys.stderr)
    hs = set()
    for p in files:
        hs.update(shingles(words(p.read_text(errors="ignore"))))
    idx = array.array("Q", sorted(hs))
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(sig + idx.tobytes())
    return idx


def hits(text: str, idx: array.array) -> int:
    n = 0
    for h in shingles(words(text)):
        i = bisect.bisect_left(idx, h)
        n += i < len(idx) and idx[i] == h
    return n


def git(*args) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout


def staged_added(path: str) -> str:
    diff = git("diff", "--cached", "--unified=0", "--no-color", "--", path)
    return "\n".join(l[1:] for l in diff.splitlines() if l.startswith("+") and not l.startswith("+++"))


def main() -> int:
    paths = [p for p in git("diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z").split("\0") if p]
    dirs = corpus_dirs()
    idx = corpus_index(dirs) if dirs else None
    problems = []
    for p in paths:
        if p.startswith(PRIVATE):
            problems.append(f"{p}: private data folder (3GPP-derived), keep it out of git")
            continue
        added = staged_added(p)
        if not added:                       # binary or no added lines
            continue
        if len(TDOC.findall(added)) > MAX_TDOCS:
            problems.append(f"{p}: {len(TDOC.findall(added))} Tdoc numbers added, looks like extracted data")
        if idx is not None and (n := hits(added, idx)) >= MIN_HITS:
            problems.append(f"{p}: {n} passages match the 3GPP corpus word for word")
    if idx is None:
        print("3gpp-check: no 3GPP corpus found (set STANDARDSIM_3GPP_CORPUS); verbatim check skipped",
              file=sys.stderr)
    if problems:
        print("3gpp-check: commit blocked, 3GPP text may not be redistributed (DISCLAIMER.md, backtest/README.md):",
              *problems, "Fix it, or after review: git commit --no-verify", sep="\n  ", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
