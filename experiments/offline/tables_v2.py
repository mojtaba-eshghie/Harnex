"""Re-tabulations (corpus counts, session migration populations, exhaustive O1/O2, certificates): no experiment is re-run.

Writes results/tables/{corpus_counts.tex, rq3_strategies.tex, rq3_real.tex}, results/rq1/exhaustive_counts.md,
results/rq4/certificate_denominator.md, results/tables_v2.json; mirrored to <root>/results/ by run_all.
O1/O2 exhaustiveness flags are read from check_upgrade (deterministic; same call as RQ1's default check).
"""
from __future__ import annotations

import csv
import json
import random
from collections import Counter, defaultdict
from pathlib import Path

import common as C
from harnex.upgrade import check_upgrade

OUT = C.RESULTS
TAB = OUT / "tables"
ELIGIBLE = {"agentdojo_banking": "agentdojo_banking", "agentdojo_slack": "agentdojo_slack",
            "agentdojo_workspace": "agentdojo_workspace", "sopbench_bank": "sopbench_bank",
            "sopbench_hotel": "sopbench_hotel", "tau2_airline": "tau2_airline", "tau2_retail": "tau2_retail",
            "tau2_telecom": "tau2_telecom", "tau1_airline": "tau2_airline/v0_tau1", "tau1_retail": "tau2_retail/v0_tau1"}
AGENTDOJO_RUN_FILES = 36_679        # corpus INDEX.md: 34,813 parsed + 1,866 unreadable


def corpus_counts() -> dict:
    rq2 = defaultdict(int)
    for r in C.read_csv(OUT / "rq2a" / "rq2a_sessions.csv"):
        rq2[r["domain"]] += 1
    rows = []
    import gzip
    files = {g.name[:-len(".jsonl")]: g for g in C.CORPUS.glob("*.jsonl")}
    for g in C.CORPUS.glob("*.jsonl.gz"):
        files.setdefault(g.name[:-len(".jsonl.gz")], g)
    for name, f in sorted(files.items()):
        op = gzip.open if f.suffix == ".gz" else open
        n = sum(1 for line in op(f, "rt", encoding="utf-8") if line.strip())
        src = name.split("_")[0]
        elig = name in ELIGIBLE
        r = {"source": src, "domain": name, "collected": n, "eligible": n if elig else 0,
             "analysed_rq2a": rq2.get(name, 0), "rq3_sessions": 0, "rq3_cuts": 0, "rq3_accepted": 0}
        if elig:
            dom = ELIGIBLE[name]
            bdir = C.BENCH / "domains" / (dom.split("/")[0]) / (dom.split("/")[1] if "/" in dom else "v1")
            acc = C.v1_accepted(dom.split("/")[0], bdir, f)
            rng = random.Random(C.stable_seed("rq3", dom.split("/")[0], bdir.name))   # same sampling as rq3
            pick = sorted(rng.sample(acc, min(300, len(acc))))
            sess = C.load_corpus(str(f))
            r["rq3_accepted"] = len(acc)
            r["rq3_sessions"] = len(pick)
            r["rq3_cuts"] = sum(len(sess[k].actions) for k in pick)
        rows.append(r)
    tot = {"source": "total", "domain": "", **{k: sum(r[k] for r in rows) for k in
                                                ("collected", "eligible", "analysed_rq2a", "rq3_sessions", "rq3_cuts",
                                                 "rq3_accepted")}}
    ad = sum(r["collected"] for r in rows if r["source"] == "agentdojo")
    cap = (f"Trace corpus: sessions collected, eligible (mapped to a benchmark domain with a catalog), replayed through "
           f"the v1 monitor (all eligible sessions), v1-accepted, and used in RQ2 (seeded sample of at most 300 v1-accepted "
           f"sessions per domain; cuts $k=1..|w|$ per session, per upgrade pair). AgentDojo: {AGENTDOJO_RUN_FILES:,} run "
           f"files collected, {ad:,} parsed sessions (1,866 unreadable). The two applications without a corpus "
           f"(release, coding agent) use 300 generated random conformant runs in RQ2.").replace(",", "{,}")
    rows_t = rows + [{"_rule": True}, tot]
    (TAB / "corpus_counts.tex").write_text(C.tex_table(
        rows_t, ["source", "domain", "collected", "eligible", "analysed_rq2a", "rq3_accepted", "rq3_sessions", "rq3_cuts"],
        ["Source", "Corpus file", "Collected", "Eligible", "Replayed", "v1-accepted", "RQ2 sessions", "RQ2 cuts/pair"],
        cap, "tab:corpus", nd=0, star=True), encoding="utf-8")
    return {"rows": rows, "total": tot, "agentdojo_run_files": AGENTDOJO_RUN_FILES, "agentdojo_parsed": ad}


POP = {"A": ("conformant",), "B": ("refused", "relaxation", "incomparable")}
STRAT_NAME = {"S0": "S0 reset", "S1": "S1 copy-by-name", "S3": "S3 unchecked replay",
              "S4": "S4 refuse unless identical", "S2": "S2 checked replay (ours)"}


def rq3_rows(rows: list[dict]) -> list[dict]:
    out = []
    for st in ("S0", "S1", "S3", "S4", "S2"):
        rs = [r for r in rows if r["strategy"] == st]
        g = lambda k: sum(int(r[k]) for r in rs)
        cuts, mig = g("cuts"), g("migrated")
        # migrated cuts without a reference marking delta(M0', u): the history does not translate
        # (new_side_unjudged) or u is not a run of G' (viol_history counts exactly the migrated cuts of that kind,
        # see cut_eval.judge).  Silent migration is its own counter: the strategy continued although checked
        # replay refuses the cut, for whatever reason.
        noref = g("new_side_unjudged") + g("viol_history")
        out.append({"strategy": STRAT_NAME[st], "cuts": cuts, "migrated": mig,
                    "violations_admitted": g("violations_admitted"), "obligations_lost": g("obligations_lost"),
                    "spurious_blocks": g("spurious_blocks"), "no_reference": noref,
                    "silent_migration": g("silent_migration"), "deadlock_introduced": g("not_live"),
                    "viol_old_side": g("viol_old_side"), "viol_new_side": g("viol_new_side"),
                    "refused": g("non_migratable"),
                    "refusal_rate": f"{g('non_migratable') / cuts:.3f} ({g('non_migratable')}/{cuts})" if cuts else "-"})
    return out


def rq3_tables(src: Path | None = None, tdir: Path | None = None) -> dict:
    """rq3_strategies.tex and rq3_real.tex from <src>/rq3/rq3_pairs.csv alone (default: the fresh results)."""
    src = OUT if src is None else src
    tdir = TAB if tdir is None else tdir
    rows = C.read_csv(src / "rq3" / "rq3_pairs.csv")
    res = {}
    lines_all = []
    cols = ["strategy", "migrated", "violations_admitted", "obligations_lost", "spurious_blocks", "no_reference",
            "silent_migration", "deadlock_introduced", "refusal_rate"]
    hdr = ["Strategy", "Migrated", "Viol. admitted", "Oblig. lost", "Spur. blocks", "No reference", "Silent migr.",
           "Deadlock intr.", "Refusal rate (refused/cuts)"]
    body = []
    for pop, classes in POP.items():
        rs = [r for r in rows if r["classification"] in classes]
        s2 = [r for r in rs if r["strategy"] == "S2"]
        info = {"pairs": len(s2), "pair_sessions": sum(int(r["sessions"]) for r in s2),
                "cuts": sum(int(r["cuts"]) for r in s2)}
        tab = rq3_rows(rs)
        res[pop] = {"info": info, "rows": tab}
        label = ("(A) conformant upgrades" if pop == "A" else "(B) rejected upgrades (diagnostic)")
        body.append({"strategy": f"{label}: {info['pairs']} pairs, {info['pair_sessions']} pair-sessions, "
                                 f"{info['cuts']} cuts", "_span": True})
        body += tab
        body.append({"_rule": True})
    body = body[:-1]
    # custom table with spanning population rows
    L = ["\\begin{table*}[t]", "\\centering",
         "\\caption{Migration of in-flight sessions (RQ2) in two populations. Unit: cuts (prefix positions $k=1..|w|$ of "
         "sampled v1-accepted sessions, $\\leq$300 per domain, per upgrade pair). Violations admitted: cuts with at least "
         "one admitted continuation (own suffix up to its first denial, or the random 5-step continuation) that is "
         "outside $R(G')$/$L(G')$ after the translated history $u$, or whose $\\eta$-projection is outside $R(G)$/$L(G)$ "
         "after the session's real history under the old interpretation. Obligations lost and spurious "
         "blocks: cuts, relative to $\\delta(M_0',u)$; undefined when the history does not translate or $u$ does not "
         "replay (column No reference). Silent "
         "migration: cuts migrated although checked replay refuses them. Deadlock introduced: migrated marking with no "
         f"reachable accepting marking. (A): {res['A']['info']['pairs']} pairs, {res['A']['info']['pair_sessions']} "
         f"pair-sessions, {res['A']['info']['cuts']} cuts; (B): {res['B']['info']['pairs']} pairs, "
         f"{res['B']['info']['pair_sessions']} pair-sessions, {res['B']['info']['cuts']} cuts.}}",
         "\\label{tab:rq3}", "\\small", "\\setlength{\\tabcolsep}{3pt}", "\\begin{tabular}{lrrrrrrrr}", "\\toprule",
         " & ".join(hdr) + " \\\\", "\\midrule"]
    for r in body:
        if r.get("_rule"):
            L.append("\\midrule")
        elif r.get("_span"):
            L.append(f"\\multicolumn{{{len(cols)}}}{{l}}{{\\emph{{{C.tex_escape(r['strategy'])}}}}} \\\\")
        else:
            L.append(" & ".join(C.tex_escape(C.fmt(r.get(c), 0)) for c in cols) + " \\\\")
    L += ["\\bottomrule", "\\end{tabular}", "\\end{table*}"]
    (tdir / "rq3_strategies.tex").write_text("\n".join(L) + "\n", encoding="utf-8")
    # real upgrades
    real = sorted({r["pair"] for r in rows if "/real:" in r["pair"]})
    rr = []
    res["real"] = {}
    for p in real:
        sub = [r for r in rows if r["pair"] == p]
        t = rq3_rows(sub)
        s2 = [r for r in sub if r["strategy"] == "S2"][0]
        res["real"][p] = {"sessions": int(s2["sessions"]), "cuts": int(s2["cuts"]), "source": s2["session_source"],
                          "rows": t}
        rr.append({"strategy": f"{p} ({s2['sessions']} sessions, {s2['cuts']} cuts, {s2['session_source']})",
                   "_span": True})
        rr += t
        rr.append({"_rule": True})
    rr = rr[:-1]
    L = ["\\begin{table*}[t]", "\\centering",
         "\\caption{Session migration (RQ2) on the three real upgrades (units as in Table~\\ref{tab:rq3}).}", "\\label{tab:rq3real}",
         "\\small", "\\setlength{\\tabcolsep}{3pt}", "\\begin{tabular}{lrrrrrrrr}", "\\toprule",
         " & ".join(hdr) + " \\\\", "\\midrule"]
    for r in rr:
        if r.get("_rule"):
            L.append("\\midrule")
        elif r.get("_span"):
            L.append(f"\\multicolumn{{{len(cols)}}}{{l}}{{\\emph{{{C.tex_escape(r['strategy'])}}}}} \\\\")
        else:
            L.append(" & ".join(C.tex_escape(C.fmt(r.get(c), 0)) for c in cols) + " \\\\")
    L += ["\\bottomrule", "\\end{tabular}", "\\end{table*}"]
    (tdir / "rq3_real.tex").write_text("\n".join(L) + "\n", encoding="utf-8")
    return res


def exhaustive_counts() -> dict:
    rows = []
    for p in C.discover_pairs():
        old, new, up = p.load()
        rep = check_upgrade(old, new, up)
        rows.append({"pair": p.pid, "real": p.real, "classification": rep.classification,
                     "o1_exhaustive": rep.o1.exhaustive, "o2_exhaustive": rep.o2.exhaustive})
    def summ(rs):
        ex = [r for r in rs if r["o1_exhaustive"] and r["o2_exhaustive"]]
        conf = [r for r in rs if r["classification"] in ("conformant", "conformant_sampled")]
        return {"cases": len(rs), "o1_exhaustive": sum(r["o1_exhaustive"] for r in rs),
                "o2_exhaustive": sum(r["o2_exhaustive"] for r in rs), "both_exhaustive": len(ex),
                "conformant": len(conf),
                "conformant_exhaustive": sum(1 for r in conf if r["o1_exhaustive"] and r["o2_exhaustive"]),
                "conformant_sampled": sum(1 for r in conf if not (r["o1_exhaustive"] and r["o2_exhaustive"])),
                "engine_conformant_sampled": sum(1 for r in conf if r["classification"] == "conformant_sampled")}
    gen, real = [r for r in rows if not r["real"]], [r for r in rows if r["real"]]
    S = {"generated": summ(gen), "real": summ(real),
         "real_detail": rows and [r for r in real],
         "sampled_conformant_pairs": [r["pair"] for r in rows if r["classification"] in ("conformant", "conformant_sampled")
                                      and not (r["o1_exhaustive"] and r["o2_exhaustive"])]}
    L = ["# RQ1: exhaustive vs sampled O1/O2", "",
         "Flags from `check_upgrade` (O1 coverage / O2 consistency `exhaustive`). A conformant verdict with a "
         "non-exhaustive O1 or O2 is *conformant (sampled)*. The engine and the deployment gate use the class "
         "`conformant_sampled` (column engine_conformant_sampled). RQ1 and RQ2 count these "
         "cases as conformant (= accept), so they are inside population (A) of session migration (RQ2).", "",
         C.md_table([dict(S["generated"], population=f"{S['generated']['cases']} generated pairs"),
                     dict(S["real"], population=f"{S['real']['cases']} real upgrades")],
                    ["population", "cases", "o1_exhaustive", "o2_exhaustive", "both_exhaustive", "conformant",
                     "conformant_exhaustive", "conformant_sampled", "engine_conformant_sampled"]), "",
         "Real upgrades:", ""]
    L += [f"- {r['pair']}: {r['classification']}, O1 exhaustive={r['o1_exhaustive']}, O2 exhaustive={r['o2_exhaustive']}"
          for r in real]
    L += ["", f"Conformant (sampled) cases ({len(S['sampled_conformant_pairs'])}): "
          + (", ".join(S["sampled_conformant_pairs"]) or "none")]
    (OUT / "rq1" / "exhaustive_counts.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    return S


def cert_denominator() -> dict:
    rows = C.read_csv(OUT / "rq4" / "rq4_certificates.csv")
    with_c = [r for r in rows if r.get("cert_pairs")]
    by = Counter(r["classification"] for r in with_c)
    o3 = [r for r in rows if r.get("o3") in ("1", "True")]
    real = [r for r in with_c if "/real:" in r["pair"]]
    S = {"cases": len(rows), "o3_holds": len(o3), "with_certificate": len(with_c),
         "every_o3_case_has_certificate": len(o3) == len(with_c),
         "by_classification": dict(by), "real_with_certificate": len(real),
         "generated_conformant_with_certificate": sum(1 for r in with_c if r["classification"] in ("conformant", "conformant_sampled")
                                                      and "/real:" not in r["pair"])}
    L = ["# Certificate Denominator (Overhead Experiment)", "",
         f"Certificates are produced for every case where O3 (G' refines G under eta) holds: {S['with_certificate']} of "
         f"{S['cases']} cases ({S['cases'] - sum(1 for r in rows if '/real:' in r['pair'])} generated pairs + "
         f"{sum(1 for r in rows if '/real:' in r['pair'])} real upgrades); O3 holds in {S['o3_holds']} cases "
         f"(every such case has a certificate: {S['every_o3_case_has_certificate']}).", "",
         f"By final classification: {', '.join(f'{k}: {v}' for k, v in sorted(by.items()))} "
         f"(conformant = {S['generated_conformant_with_certificate']} generated + {S['real_with_certificate']} real). "
         "Non-conformant cases with a certificate are refused for O1/O2 or O4 reasons although O3 holds."]
    (OUT / "rq4" / "certificate_denominator.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    return S


def main() -> None:
    TAB.mkdir(parents=True, exist_ok=True)
    S = {"corpus": corpus_counts(), "rq3": rq3_tables(), "exhaustive": exhaustive_counts(), "certs": cert_denominator()}
    C.write_json(OUT / "tables_v2.json", S)
    print(json.dumps({"exhaustive": {k: S["exhaustive"][k] for k in ("generated", "real")}, "certs": S["certs"],
                      "corpus_total": S["corpus"]["total"],
                      "rq3": {k: S["rq3"][k]["info"] for k in ("A", "B")}}, indent=1, default=str))


if __name__ == "__main__":
    main()
