#!/usr/bin/env python3
"""Run-to-run headlines: what changed between each weekly run and the one before it. The page
shows them and bench/post.py turns the latest into a Nostr note.

The performance index here is the page's (site/app.js): each test against strfry in the same
run, geometric mean per area, overall = geometric mean of the four index areas. An area counts
once at least half its tests gave a valid result. Keep the two in step if the method changes.

It also holds the capability scores as the page and the headlines use them: the hand-written ones
in capability/relays/, with a floor of 1 for a feature the bench has measured working, and a note
of which scores are due for another look."""
import json, math, sys, tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASE = "strfry"
# area -> [(test, higher_is_better)]; mirrors AREAS in site/app.js
AREAS = {
    "Writing": [("ingest", 1), ("ingest_dup", 1), ("write_roundtrip", 1)],
    "Reading": [(t, 1) for t in ("latest_1", "latest_100", "latest_500", "author", "kind", "author_kind", "tag",
                                 "time_window", "exact_id", "exact_ids_100", "miss", "multi_filter")],
    "Live delivery": [("fanout", 0)],
    "Connections": [("idle", 1)],
}
NAMES = {"ingest": "bulk ingest", "ingest_dup": "duplicate resends", "write_roundtrip": "one-at-a-time writes",
         "latest_1": "newest event", "latest_100": "newest 100", "latest_500": "newest 500", "author": "by-author reads",
         "kind": "by-kind reads", "author_kind": "author+kind reads", "tag": "tag reads", "time_window": "time-window reads",
         "exact_id": "by-id reads", "exact_ids_100": "100-id reads", "miss": "no-match reads", "multi_filter": "multi-filter REQs",
         "fanout": "live fan-out", "idle": "idle connections", "dm_inbox": "gift-wrap inbox", "dm_catchup": "inbox catch-up",
         "dm_ids": "gift wraps by id", "concord_page": "community page", "concord_paging": "community paging", "count": "COUNT",
         "neg_light_90": "negentropy (small)", "neg_heavy_90": "negentropy (large)"}
# Runs where the bench itself changed, so a jump that day isn't all the relays' doing. The page
# marks these on its chart and the headlines lead with them.
BENCH_CHANGES = {
    "2026-12-28": "Bench changed: negentropy now AUTHs, limits that held back ditto-relay, ORLY and pyramid are lifted, "
                  "and correctness also counts checks that pass once a closed relay is opened.",
}
MOVE = 0.10        # a relay's overall index moving more than this is a headline
TEST_MOVE = 0.50   # so is a single test moving more than this
BAD = {"dropped": "dropped requests", "wrong": "wrong answers", "refused": "refused", "timeout": "timed out", "failed": "failed", "noanswer": "no answers"}
# NIPs a relay can advertise that say something about a capability criterion
NIPS = {42: ("auth", "AUTH"), 45: ("count", "COUNT"), 50: ("search", "search"), 62: ("protected_vanish", "request to vanish"),
        70: ("protected_vanish", "protected events"), 77: ("negentropy", "negentropy sync"), 29: ("groups", "groups"),
        43: ("groups", "relay membership"), 86: ("moderation", "management API")}
# criterion -> tests that prove a relay has at least the basics of it
PROOF = {"negentropy": ("neg_light_90", "neg_heavy_90"), "count": ("count",)}


def value(r, tid):
    m = (r.get("metrics") or {}).get(tid)
    if not m:
        return None, "missing"
    if tid == "fanout":
        return (m.get("p50_us") or 0) / 1000 or None, m.get("status", "missing")
    return m.get("v"), m.get("status", "missing")


def ratio(r, base, tid, up):
    a, sa = value(r, tid)
    b, sb = value(base, tid)
    if sa == "ok" and sb == "ok" and a and b:
        return a / b if up else b / a
    return None


def geo(xs):
    return math.exp(sum(math.log(x) for x in xs) / len(xs)) if xs else None


def index(r, base):
    if not base or r.get("perf_skipped"):
        return None
    areas = {}
    for name, tests in AREAS.items():
        xs = [x for t, up in tests if (x := ratio(r, base, t, up)) is not None]
        areas[name] = geo(xs) if 2 * len(xs) >= len(tests) else None
    parts = [v for v in areas.values() if v]
    return {"overall": 100 * geo(parts) if parts else None, **{k: v and 100 * v for k, v in areas.items()}}


def moved(a, b, ba, bb):
    """How much b is faster than a on what both runs measured: the areas and tests valid in both."""
    ia, ib = index(a, ba), index(b, bb)
    areas = []
    for name, tests in AREAS.items():
        if ia and ib and ia[name] and ib[name]:
            areas.append(geo([y / x for t, up in tests if (x := ratio(a, ba, t, up)) and (y := ratio(b, bb, t, up))] or [1]))
    return geo(areas)


def why_missing(r, area):
    """The commonest reason an area's tests didn't count."""
    st = [s for t, _ in AREAS[area] if (s := value(r, t)[1]) != "ok"]
    return BAD.get(max(set(st), key=st.count), "not measured") if st else "not measured"


def latest(index_json=None):
    """Each relay's result from the newest run it was in."""
    if index_json is None:
        p = ROOT / "results" / "index.json"
        index_json = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"runs": []}
    out = {}
    for run in sorted(index_json["runs"], key=lambda r: r["date"]):
        out.update(run["relays"])
    return out


def capability(index_json=None):
    """capability/relays/*.toml, checked against the newest results. Adds to each relay:
    detected  criteria scored 0 by hand that the bench measured working; counted as 1 until reviewed
    review    why its scores are due for another look"""
    now, out = latest(index_json), {}
    for f in sorted((ROOT / "capability" / "relays").glob("*.toml")):
        d = tomllib.loads(f.read_text(encoding="utf-8"))
        s, r = d.setdefault("scores", {}), now.get(f.stem) or {}
        d["detected"], d["review"] = [], []
        for crit, tests in PROOF.items():
            if not s.get(crit) and any(value(r, t)[1] == "ok" for t in tests):
                s[crit] = 1
                d["detected"].append(crit)
                d.setdefault("evidence", {})[crit] = "Measured working by the bench; not reviewed yet, so it counts as 1."
        if r.get("version") and d.get("version") != r["version"]:
            d["review"].append(f"scored at {d.get('version') or d.get('scored') or 'an earlier version'}, now {r['version']}")
        for nip in sorted((r.get("nip11") or {}).get("supported_nips") or [], key=str):
            if nip in NIPS and not s.get(NIPS[nip][0]):
                d["review"].append(f"advertises NIP-{nip:02d} ({NIPS[nip][1]}), scored 0")
        out[f.stem] = d
    return out


def cap_scores():
    crit = tomllib.loads((ROOT / "capability" / "criteria.toml").read_text(encoding="utf-8"))["criterion"]
    total = 3 * sum(c["weight"] for c in crit)
    return {k: round(100 * sum(c["weight"] * d["scores"].get(c["id"], 0) for c in crit) / total) for k, d in capability().items()}


def some(xs, k=4):
    return ", ".join(xs) if len(xs) <= k + 1 else f"{', '.join(xs[:k])} and {len(xs) - k} more"


def pct(a, b):
    if b >= 10 * a:
        return f"{b / a:,.0f}×"
    return f"{'+' if b >= a else '−'}{abs(b / a - 1) * 100:.0f}%"


def n(v):
    return f"{v:,.0f}" if v >= 100 else f"{v:.3g}"


def diff(prev, cur, caps_prev, caps_cur):
    """Headlines between two runs. Each item: relay, kind, text, weight (for ordering), good (up/down/None)."""
    items = []
    bp, bc = prev["relays"].get(BASE), cur["relays"].get(BASE)
    idx_p = {k: index(r, bp) for k, r in prev["relays"].items()}
    idx_c = {k: index(r, bc) for k, r in cur["relays"].items()}
    names = {k: r.get("name", k) for k, r in {**prev["relays"], **cur["relays"]}.items()}

    for rid in sorted(set(cur["relays"]) - set(prev["relays"])):
        items.append({"relay": rid, "kind": "new", "good": None, "weight": 50,
                      "text": f"{names[rid]} joins the bench" + (f" at {n(idx_c[rid]['overall'])}" if idx_c[rid] and idx_c[rid]["overall"] else "")})
    for rid in sorted(set(prev["relays"]) - set(cur["relays"])):
        items.append({"relay": rid, "kind": "gone", "good": None, "weight": 20, "text": f"{names[rid]} wasn't in this run"})

    for rid in sorted(set(cur["relays"]) & set(prev["relays"])):
        a, b = prev["relays"][rid], cur["relays"][rid]
        name = names[rid]
        # The same release twice: a test that starts working is the bench's doing or luck, not a fix.
        same = a.get("version") == b.get("version") and a.get("commit") == b.get("commit")
        if a.get("version") != b.get("version") and b.get("version"):
            items.append({"relay": rid, "kind": "version", "good": None, "weight": 40,
                          "text": f"{name} {a.get('version') or '?'} → {b['version']}"})
        if b.get("error") and not a.get("error"):
            items.append({"relay": rid, "kind": "broke", "good": False, "weight": 90, "text": f"{name}'s perf run failed: {b['error'][:120]}"})
        elif a.get("error") and not b.get("error"):
            items.append({"relay": rid, "kind": "fixed", "good": True, "weight": 60, "text": f"{name} runs again"})
        ia, ib = idx_p.get(rid), idx_c.get(rid)
        # The index is a mean over the areas that counted, so it also jumps when an area drops out or
        # comes back. Say that, and compare speed only on what both runs measured.
        lost = [k for k in AREAS if ia and ib and ia[k] and not ib[k]]
        back = [k for k in AREAS if ia and ib and ib[k] and not ia[k]]
        g = moved(a, b, bp, bc)
        big = bool(g and abs(g - 1) >= MOVE)
        if big:
            area = max((k for k in AREAS if ia[k] and ib[k]), key=lambda k: abs(math.log(ib[k] / ia[k])), default=None)
            items.append({"relay": rid, "kind": "perf", "good": g > 1, "weight": 70 + 20 * abs(math.log(g)),
                          "text": (f"{name} is {abs(g - 1) * 100:.0f}% {'faster' if g > 1 else 'slower'} on the areas both runs measured" if lost or back
                                   else f"{name} performance {n(ia['overall'])} → {n(ib['overall'])} ({pct(ia['overall'], ib['overall'])})")
                                  + (f", mostly {area.lower()}" if area else "")})
        if lost and not b.get("error"):
            items.append({"relay": rid, "kind": "coverage", "good": False, "weight": 78,
                          "text": f"{name}'s index no longer counts {', '.join(f'{k.lower()} ({why_missing(b, k)})' for k in lost)}"})
        if back and not a.get("error"):
            items.append({"relay": rid, "kind": "coverage", "good": True, "weight": 74,
                          "text": f"{name}'s index now counts {', '.join(k.lower() for k in back)}"})
        na, nb = (set((r.get("nip11") or {}).get("supported_nips") or []) & set(NIPS) for r in (a, b))
        if na and nb - na:
            items.append({"relay": rid, "kind": "feature", "good": True, "weight": 72,
                          "text": f"{name} now advertises {some([f'NIP-{x:02d} ({NIPS[x][1]})' for x in sorted(nb - na)])}"})
        if nb and na - nb:
            items.append({"relay": rid, "kind": "feature", "good": None, "weight": 42,
                          "text": f"{name} no longer advertises {some([f'NIP-{x:02d} ({NIPS[x][1]})' for x in sorted(na - nb)])}"})
        # single tests that flipped between right and wrong, or moved a lot on their own
        broke, fixed, gained = [], [], []
        for tid, label in NAMES.items():
            va, sa = value(a, tid)
            vb, sb = value(b, tid)
            if sa == "ok" and sb in BAD:
                broke.append(label)
            elif sa in BAD and sb == "ok":
                fixed.append(label)
            elif sa == "unsupported" and sb == "ok":
                gained.append(label)
            elif sa == sb == "ok" and va and vb and tid != "fanout" and abs(vb / va - 1) >= TEST_MOVE and not big:
                items.append({"relay": rid, "kind": "test", "good": vb > va, "weight": 30, "text": f"{name}: {label} {n(va)} → {n(vb)} ({pct(va, vb)})"})
        if broke:
            items.append({"relay": rid, "kind": "test", "good": False, "weight": 80,
                          "text": f"{name} now fails {len(broke)} test{'s' if len(broke) > 1 else ''}: {some(broke)}"})
        if gained:
            items.append({"relay": rid, "kind": "feature", "good": True, "weight": 76, "text": f"{name} now supports {some(gained)}"})
        if fixed:
            items.append({"relay": rid, "kind": "test", "good": True, "weight": 75,
                          "text": (f"{name}, same release, now has valid results for" if same else f"{name} fixed")
                                  + f" {len(fixed)} {'more ' if same else ''}test{'s' if len(fixed) > 1 else ''}: {some(fixed)}"})
        ta, tb = a.get("tester") or {}, b.get("tester") or {}
        if ta.get("required_total") and tb.get("required_total") and ta["required_pass"] != tb["required_pass"]:
            d = tb["required_pass"] - ta["required_pass"]
            items.append({"relay": rid, "kind": "correct", "good": d > 0, "weight": 85,
                          "text": f"{name} {'passes' if d > 0 else 'fails'} {abs(d)} more required check{'s' if abs(d) > 1 else ''} ({tb['required_pass']}/{tb['required_total']})"})
        if caps_prev and caps_cur and rid in caps_prev and rid in caps_cur and caps_prev[rid] != caps_cur[rid]:
            items.append({"relay": rid, "kind": "capability", "good": caps_cur[rid] > caps_prev[rid], "weight": 45,
                          "text": f"{name} capability {caps_prev[rid]} → {caps_cur[rid]}"})

    if cur["date"] in BENCH_CHANGES:
        items.append({"relay": None, "kind": "bench", "good": None, "weight": 99, "text": BENCH_CHANGES[cur["date"]]})

    # Every index is relative to strfry, so when strfry itself moves, say so before anything else.
    if bp and bc:
        moves = [x for tests in AREAS.values() for t, up in tests if (x := ratio(bc, bp, t, up)) is not None]
        g = geo(moves)
        if g and abs(g - 1) >= MOVE:
            items.append({"relay": BASE, "kind": "baseline", "good": None, "weight": 96,
                          "text": f"strfry itself measured {pct(1, g)} against last run, so every index shifts the other way"})

    whole = lambda v: v and all(v[k] for k in AREAS)  # only a relay with all four areas can lead
    lead = lambda idx: max((k for k, v in idx.items() if whole(v)), key=lambda k: idx[k]["overall"], default=None)
    lp, lc = lead(idx_p), lead(idx_c)
    if lc and lp != lc:
        items.append({"relay": lc, "kind": "lead", "good": True, "weight": 95, "text": f"{names[lc]} takes the top performance index from {names.get(lp, lp)}"})
    return sorted(items, key=lambda i: -i["weight"])


def first_run(cur, caps):
    """No previous run: lead with who's on top."""
    base = cur["relays"].get(BASE)
    idx = {k: index(r, base) for k, r in cur["relays"].items()}
    top = sorted((k for k, v in idx.items() if v and v["overall"]), key=lambda k: -idx[k]["overall"])[:3]
    names = {k: r.get("name", k) for k, r in cur["relays"].items()}
    items = [{"relay": k, "kind": "lead", "good": True, "weight": 100 - i,
              "text": f"#{i + 1} on performance: {names[k]} at {n(idx[k]['overall'])} (strfry = 100)"} for i, k in enumerate(top)]
    full = [k for k, r in cur["relays"].items() if (t := r.get("tester") or {}).get("required_total") and t["required_pass"] == t["required_total"]]
    if full:
        items.append({"relay": None, "kind": "correct", "good": True, "weight": 60,
                      "text": f"All required checks pass: {', '.join(sorted(names[k] for k in full))}"})
    return items


def compute(index_json):
    runs = sorted(index_json["runs"], key=lambda r: r["date"])
    caps_now = cap_scores()
    out = []
    for i, cur in enumerate(runs):
        caps_cur = cur.get("capability") or (caps_now if i == len(runs) - 1 else None)
        if i == 0:
            items = first_run(cur, caps_cur)
            prev_date = None
        else:
            prev = runs[i - 1]
            items = diff(prev, cur, prev.get("capability"), caps_cur)
            prev_date = prev["date"]
        out.append({"date": cur["date"], "prev": prev_date, "relays": len(cur["relays"]), "items": items})
    return {"runs": out[::-1], "bench": sorted(BENCH_CHANGES.items())}


def main():
    quick = sys.argv[1:] == ["quick"]
    idx = ROOT / "results" / ("quick/index.json" if quick else "index.json")
    data = compute(json.loads(idx.read_text(encoding="utf-8")) if idx.exists() else {"runs": []})
    print(json.dumps(data, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
