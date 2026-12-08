"""Check that the results-only side files give the same per-step results as the conversation side files.

Usage: py -3.11 experiments/corpus_build/check_results_side_files.py [stem ...] [--all]
(default stems: tau2_retail sopbench_bank agentdojo_workspace; --all = every corpus with both side files).

For each corpus stem with both experiments/corpus/text/<stem>.turns.jsonl[.gz] and <stem>.results.jsonl[.gz] (or
its parts), the per-step results are computed by both loaders twice, once from the turns file and once from the
results-only file, and compared string by string (equal str = byte-identical UTF-8):
  - offline: experiments/offline/common.py corpus_results (precedence turns > results > result_summary), with the
    side-file choice forced and the on-disk cache redirected to a temporary folder;
  - external: experiments/external/common.py step_results (turns vs results-only entry).
Prints one line per stem and exits 1 on any difference."""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "experiments" / "external"))
import common as X  # noqa: E402  (loads experiments/offline/common.py as X.OC)

OC = X.OC
DEFAULT = ["tau2_retail", "sopbench_bank", "agentdojo_workspace"]


def corpus_of(stem: str) -> Path:
    p = X.corpus_path(stem)
    if p is None:
        raise SystemExit(f"no corpus file for {stem}")
    return p


def offline_rows(corpus: Path, kind: str) -> tuple[list, dict]:
    stem = corpus.name.split(".jsonl")[0]
    if kind == "turns":
        fs = [p for p in (OC.TEXT / (stem + e) for e in (".turns.jsonl", ".turns.jsonl.gz")) if p.exists()][:1]
    else:
        fs = X.results_files(stem)
    if not fs:
        raise SystemExit(f"{stem}: no {kind} side file")
    saved = OC.side_files
    OC.side_files = lambda c, _k=kind, _f=fs: (_k, list(_f))
    OC._corpus_results_raw.cache_clear()
    try:
        return OC._corpus_results_raw(str(corpus))
    finally:
        OC.side_files = saved
        OC._corpus_results_raw.cache_clear()


def main(argv: list[str]) -> int:
    stems = [a for a in argv if not a.startswith("--")]
    if "--all" in argv:
        stems = sorted(p.name.split(".results")[0] for p in OC.TEXT.glob("*.results*.jsonl*")
                       if (OC.TEXT / (p.name.split(".results")[0] + ".turns.jsonl")).exists()
                       or (OC.TEXT / (p.name.split(".results")[0] + ".turns.jsonl.gz")).exists())
        stems = sorted(set(stems))
    stems = stems or DEFAULT
    OC.CACHE = Path(tempfile.mkdtemp(prefix="check_results_"))
    bad = 0
    for stem in stems:
        corpus = corpus_of(stem)
        (rt, st_t), (rr, st_r) = offline_rows(corpus, "turns"), offline_rows(corpus, "results")
        n_steps = sum(len(r) for r in rt)
        off_diff = sum(1 for a, b in zip(rt, rr) for x, y in zip(a, b) if x != y) + \
            sum(1 for a, b in zip(rt, rr) if len(a) != len(b)) + abs(len(rt) - len(rr))
        turns, results = X.load_turns(stem), X.load_results(stem)
        ext_diff = n_ext = 0
        with X._open(corpus) as f:
            import json
            for line in f:
                if not line.strip():
                    continue
                d = json.loads(line)
                sid = str(d["id"])
                a = X.step_results(d, turns.get(sid))
                b = X.step_results(d, None, results.get(sid))
                n_ext += len(a)
                ext_diff += sum(1 for x, y in zip(a, b) if (x is None) != (y is None) or
                                (x is not None and (x.value, x.error) != (y.value, y.error))) + abs(len(a) - len(b))
        ok = off_diff == 0 and ext_diff == 0 and st_t["id_mismatch"] == 0 and st_r["id_mismatch"] == 0 and \
            {k: st_t[k] for k in OC.RESULT_SOURCES} == {k: st_r[k] for k in OC.RESULT_SOURCES}
        bad += not ok
        print(f"{stem}: sessions {len(rt)}, steps {n_steps}; sources turns-file {[st_t[k] for k in OC.RESULT_SOURCES]} "
              f"results-file {[st_r[k] for k in OC.RESULT_SOURCES]} (full/summary/none); offline differing steps "
              f"{off_diff}, external differing steps {ext_diff} of {n_ext}; id mismatches {st_t['id_mismatch']}/"
              f"{st_r['id_mismatch']} -> {'IDENTICAL' if ok else 'DIFFERENT'}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
