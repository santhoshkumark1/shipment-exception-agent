"""Detection precision/recall per exception type, and policy pass rate of drafted messages."""
from __future__ import annotations

from collections import Counter

from .detect import detect
from .policy import check
from .synth import NOW, generate

EVAL_SEEDS = range(100, 105)  # seeds 0-4 were used while building the detectors


def evaluate(drafter=None, seeds=EVAL_SEEDS, n: int = 300) -> dict:
    per: dict[str, Counter] = {}
    drafts = passed = 0
    failures: Counter = Counter()
    remedies: Counter = Counter()
    for seed in seeds:
        for s in generate(n, seed=seed):
            findings = detect(s, NOW)
            pred, gold = {f.type for f in findings}, set(s.labels)
            for t in pred | gold:
                c = per.setdefault(t, Counter())
                c["tp" if t in pred and t in gold else "fp" if t in pred else "fn"] += 1
            if drafter is None:
                continue
            for f in findings:
                m = drafter.draft(s, f)
                results = check(m, f, s.tracking)
                drafts += 1
                remedies[(f.type, m.offered_remedy)] += 1
                if all(r["passed"] for r in results):
                    passed += 1
                failures.update(r["check"] for r in results if not r["passed"])

    def prf(c):
        p = c["tp"] / (c["tp"] + c["fp"]) if c["tp"] + c["fp"] else 1.0
        r = c["tp"] / (c["tp"] + c["fn"]) if c["tp"] + c["fn"] else 1.0
        return {"precision": round(p, 3), "recall": round(r, 3), **c}

    out = {"shipments": n * len(seeds), "detection": {t: prf(c) for t, c in sorted(per.items())}}
    if drafter is not None:
        out["drafts"] = {"drafter": drafter.name, "count": drafts, "pass_all_checks": passed,
                         "failed_checks": dict(failures), "remedies": {f"{k[0]}->{k[1]}": v for k, v in sorted(remedies.items())}}
    return out
