#!/usr/bin/env python3
"""Rebuild results/index.json from the raw files under results/runs/. Safe to rerun at any time;
the page reads only index.json. Scoring (indexes, ranks) happens in the page, not here, so a
change of method never needs the raw data rewritten."""
import json, re, sys, tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# relay-bench step -> metric family. "private" covers gift-wrap mailboxes (NIP-17 inboxes and
# Vector's community planes), which a relay may keep to the recipient by design.
FAMILY = {
    "ingest": "write", "ingest_dup": "write",
    "latest_1": "read", "latest_100": "read", "latest_500": "read", "author": "read", "kind": "read",
    "author_kind": "read", "tag": "read", "time_window": "read", "exact_id": "read", "exact_ids_100": "read",
    "miss": "read", "multi_filter": "read",
    "dm_inbox": "private", "dm_catchup": "private", "concord_page": "private", "concord_paging": "private",
    "dm_ids": "private", "count": "private",
    "neg_light_90": "sync", "neg_heavy_90": "sync",
    "fanout": "live", "idle": "connections",
}
# run.py step -> the tests it produces, to say why one has no result
STEP_TESTS = {
    "query_classic": [t for t, f in FAMILY.items() if f == "read"],
    "query_vector": [t for t, f in FAMILY.items() if f == "private" and t != "count"],
    "query_count": ["count"], "neg_light": ["neg_light_90"], "neg_heavy": ["neg_heavy_90"],
    "ingest_dup": ["ingest_dup"], "fanout": ["fanout"], "idle": ["idle"], "write_roundtrip": ["write_roundtrip"],
}
# Requests that got no answer (dropped connection, no reply in 30 s) in up to 1% of a test are
# reported but don't void it, the same allowance the loads get. One wrong answer does.
LOST_OK = 0.01


def status(r):
    d = r.get("detail", {})
    if not r.get("supported", True):
        # A relay that asks for AUTH has the feature; it just won't use it with a stranger.
        return "private" if re.search(r"auth-required|restricted", r.get("unsupported_reason") or "") else "unsupported"
    if r["command"] == "load":
        # A handful of refusals (an odd reply prefix for a superseded replaceable, say) doesn't
        # make a throughput number meaningless; past 1% the relay isn't storing the load.
        refused = d.get("ok_false_refused", 0)
        sent = max(1, d.get("sent", 0))
        if not d.get("sent"):  # it never got as far as sending: the relay took no connections
            return "noanswer"
        if refused > 0.01 * sent:
            return "refused"
        if d.get("unacked", 0) > LOST_OK * sent:
            return "dropped"
        return "ok"
    lost, asked = r.get("errors", 0), r.get("ops", 0) + r.get("errors", 0)
    if lost and not r.get("ops"):
        return "noanswer"
    if r.get("mismatches") or d.get("missed") or d.get("subscribers_failed"):
        return "wrong"
    if r["command"] in ("query", "neg"):
        if lost <= LOST_OK * asked:
            return "ok"
        # Nothing it did answer was wrong: it turned some requests away, or dropped them.
        return "refused" if any(re.search(r"CLOSED (auth-required|restricted|blocked)", n) for n in r.get("notes") or []) else "dropped"
    return "wrong" if lost or not r.get("ok", True) else "ok"


def private_giftwraps(rid):
    """relays/<id>/relay.toml says the relay serves kind 1059 only to its AUTHed recipient."""
    f = ROOT / "relays" / rid / "relay.toml"
    return f.exists() and bool(tomllib.loads(f.read_text(encoding="utf-8")).get("private_giftwraps"))


def relay_bench(path, private=False, steps=None, nips=()):
    out, steps = {}, steps or {}
    if not path.exists():
        return out
    loads = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.startswith("{"):
            continue
        r = json.loads(line)
        w = r["workload"]
        if r["command"] == "load" and w == "ingest":
            loads.append(r)
            continue
        lat = r.get("lat_us") or {}
        m = {"v": r.get("ops_per_s"), "p50_us": lat.get("p50"), "p99_us": lat.get("p99"),
             "status": status(r), "errors": r.get("errors", 0), "mismatches": r.get("mismatches", 0)}
        why = r.get("unsupported_reason") or next(iter(r.get("notes") or []), None)
        if why and m["status"] != "ok":
            m["why"] = why[:200]
        d = r.get("detail", {})
        if w == "fanout":
            m.update(missed=d.get("missed"), deliveries=d.get("deliveries"))
        if w == "ingest_dup":
            m.update(refused=d.get("ok_false_refused"), unacked=d.get("unacked", 0), sent=d.get("sent", 0))
        if "auth_accepted" in d:
            m["auth"] = {k: d.get(f"auth_{k}", 0) for k in ("accepted", "unasked", "refused")}
        out[w] = m
    # A relay that stored the load and then turns the same events away is right to, whatever its OK
    # says. One that refused some of them the first time never had them to recognise.
    dup = out.get("ingest_dup")
    if loads and dup and dup["status"] == "refused" and status(loads[0]) == "ok" and dup["unacked"] <= LOST_OK * max(1, dup["sent"]):
        dup["status"] = "ok"
        dup.pop("why", None)
    if dup:
        dup.pop("unacked"), dup.pop("sent")
    if loads:
        # Events a relay wouldn't take are then missing from its answers: say so beside them.
        d = loads[0].get("detail", {})
        share = d.get("ok_false_refused", 0) / max(1, d.get("sent", 0))
        if share > 0.01:
            for w, m in out.items():
                if m["status"] == "wrong" and FAMILY.get(w) == "read":
                    m["why"] = f"The relay refused {share:.0%} of the public events when they were loaded, so answers that include them come up short."
        # Public events then gift wraps, two loads on one database: report both and the total.
        ops = sum(r["ops"] for r in loads)
        secs = sum(r["duration_s"] for r in loads)
        sts = [status(r) for r in loads]
        out["ingest"] = {"v": ops / secs if secs else None, "status": "ok" if all(s == "ok" for s in sts) else
                         next(s for s in sts if s != "ok"),
                         "parts": [{"ops": r["ops"], "v": r["ops_per_s"], "status": status(r),
                                    "refused": r.get("detail", {}).get("ok_false_refused", 0)} for r in loads]}
    # Steps that never finished leave no row: say so instead of leaving a gap.
    def dead(step):
        rc = (steps.get(step) or {}).get("rc", 0)
        return "timeout" if rc is None else "failed" if rc not in (0, 2) else None
    for step, tests in STEP_TESTS.items():
        st, slow = dead(step), (steps.get(step) or {}).get("timed_out")
        for t in slow if slow is not None else tests if st else ():
            tail = (steps[step].get("tail") or "").strip().splitlines()
            out.setdefault(t, {"v": None, "status": "timeout" if slow is not None else st, "errors": 0, "mismatches": 0,
                               **({"why": tail[-1][:200]} if st == "failed" and tail else {})})
    unloaded = dead("ingest_wraps") or dead("ingest_public")
    if unloaded and "ingest" in out:
        out["ingest"]["status"] = unloaded
    elif unloaded:
        out["ingest"] = {"v": None, "status": unloaded, "parts": []}
    for w, m in out.items():
        m["family"] = FAMILY.get(w, "other")
        # Inbox reads and COUNT AUTH as the recipient; Concord reads can't (their p tags are random
        # keys). A relay that keeps gift wraps to their recipient refuses a read that wasn't AUTHed:
        # that's NIP-17 working, not a wrong answer. One that fails after AUTH really failed.
        if private and m["family"] == "private" and m["status"] != "ok" and not (m.get("auth") or {}).get("accepted"):
            m["raw_status"], m["status"] = m["status"], "private"
        # Until 28 Dec 2026 the negentropy test didn't AUTH, so a relay that has NIP-77 and keeps
        # gift wraps to their recipient refused it, and the reason wasn't recorded.
        elif private and m["family"] == "sync" and m["status"] == "unsupported" and "why" not in m and 77 in nips:
            m["raw_status"], m["status"] = m["status"], "private"
        # Wrong answers here say nothing when the gift wraps never finished loading.
        elif unloaded and m["family"] in ("private", "sync") and m["status"] in ("wrong", "noanswer", "dropped"):
            m["raw_status"], m["status"] = m["status"], "unloaded"
    return out


def tester(path):
    if not path.exists():
        return None
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.startswith("{")]
    if not rows:
        return None
    req = [r for r in rows if r.get("required")]
    opt = [r for r in rows if not r.get("required")]
    # pass is null where the check couldn't be made: AUTH checks on a relay that never asks for
    # AUTH, or lookups of an event the relay wouldn't take.
    return {"required_pass": sum(r["pass"] is True for r in req), "required_total": len(req),
            "required_untested": sum(r["pass"] is None for r in req),
            "optional_pass": sum(r["pass"] is True for r in opt), "optional_total": len(opt),
            "passed": [r["test"] for r in req if r["pass"] is True],
            "failed": [r["test"] for r in req if r["pass"] is False],
            "untested": [r["test"] for r in req if r["pass"] is None]}


def tester_best(shipped, opened):
    """Each required check over both profiles: passed if either passes, failed if neither passes and
    one could make it. The profiles are the same code with different settings, so a check that
    only fails as shipped is the relay's policy at work."""
    if not shipped or not opened:
        return None
    ps, fs, us = (set(shipped[k]) for k in ("passed", "failed", "untested"))
    po, fo, uo = (set(opened[k]) for k in ("passed", "failed", "untested"))
    ok = ps | po
    failed, untested = (fs | fo) - ok, (us | uo) - ok - fs - fo
    return {"required_pass": len(ok), "required_total": len(ok | failed | untested), "required_untested": len(untested),
            "optional_pass": max(shipped["optional_pass"], opened["optional_pass"]), "optional_total": shipped["optional_total"],
            "failed": sorted(failed), "untested": sorted(untested), "policy": sorted((fs | us) & po)}


def roundtrip(path):
    if not path.exists():
        return None
    r = json.loads(path.read_text(encoding="utf-8"))["results"][0]
    return {"v": r["events_per_second"], "p50_ms": r["p50_latency_ms"], "p99_ms": r["p99_latency_ms"],
            "status": "ok" if r["errors"] == 0 and r["success_rate"] >= 99.9 else "wrong", "family": "write"}


def first_line(s):
    lines = (s or "").strip().splitlines()
    return lines[0][:300] if lines else None


def nip11(d):
    d = d or {}
    return {k: d.get(k) for k in ("software", "version", "supported_nips")}


def main():
    # bench/summarize.py [quick]: the quick runs go to results/quick/index.json instead
    quick = sys.argv[1:] == ["quick"]
    runs = []
    base = ROOT / "results" / ("quick" if quick else "runs")
    for rd in sorted(p for p in base.iterdir() if (p / "run.json").exists()) if base.exists() else []:
        meta = json.loads((rd / "run.json").read_text(encoding="utf-8"))
        relays = {}
        # Read the directories, not run.json's list: runs of single relays on the same day share run.json.
        for rid in sorted(p.name for p in rd.iterdir() if (p / "result.json").exists()):
            f = rd / rid / "result.json"
            if not f.exists():
                continue
            res = json.loads(f.read_text(encoding="utf-8"))
            info = nip11(res.get("nip11_default") or res.get("nip11"))
            metrics = relay_bench(rd / rid / "relay-bench.jsonl", private_giftwraps(rid), res.get("steps"), info["supported_nips"] or ())
            rt = roundtrip(rd / rid / "nostr-bench-peak.json")
            if rt:
                metrics["write_roundtrip"] = rt
            shipped, opened = tester(rd / rid / "relay-tester.jsonl"), tester(rd / rid / "relay-tester-open.jsonl")
            best = tester_best(shipped, opened)
            for t in (shipped, opened):
                if t:
                    del t["passed"]
            relays[rid] = {"name": res.get("name", rid), "version": res.get("version"), "commit": res.get("commit"),
                           "activity": res.get("activity"), "nip11": info,
                           "footprint": res.get("footprint"), "metrics": metrics, "perf_skipped": res.get("perf_skipped", False),
                           "tester": shipped, **({"tester_best": best} if best else {}),
                           "error": first_line(res.get("error")), "error_default": first_line(res.get("error_default"))}
        runs.append({"date": meta["date"], "host": meta.get("host"), "tools": meta.get("tools"),
                     "settings": meta.get("settings"), "capability": meta.get("capability"), "relays": relays})
    out = (base if quick else ROOT / "results") / "index.json"
    out.write_text(json.dumps({"runs": runs}, separators=(",", ":")), encoding="utf-8")
    print(f"index.json: {len(runs)} runs", file=sys.stderr)


if __name__ == "__main__":
    main()
