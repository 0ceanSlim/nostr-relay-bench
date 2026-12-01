#!/usr/bin/env python3
"""Rebuild results/index.json from the raw files under results/runs/. Safe to rerun at any time;
the page reads only index.json. Scoring (indexes, ranks) happens in the page, not here, so a
change of method never needs the raw data rewritten."""
import json, sys, tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# relay-bench step -> metric family. "private" covers gift-wrap mailboxes (NIP-17 inboxes and
# Vector's community planes), which a relay may keep to the recipient by design.
FAMILY = {
    "ingest": "write", "ingest_burst": "write", "ingest_dup": "write", "forged_dup": "write",
    "latest_1": "read", "latest_100": "read", "latest_500": "read", "home_feed": "read", "mentions": "read",
    "author": "read", "kind": "read", "author_kind": "read", "tag": "read", "time_window": "read",
    "exact_id": "read", "exact_ids_100": "read", "miss": "read", "multi_filter": "read",
    "ingest_wraps": "private", "dm_inbox": "private", "dm_catchup": "private",
    "concord_page": "private", "concord_paging": "private", "dm_ids": "private", "count": "private",
    "neg_light_90": "sync", "neg_heavy_90": "sync",
    "fanout": "live", "fanout_p99": "live", "idle": "connections",
    "crash_probe": "integrity",
}


def status(r):
    if not r.get("supported", True):
        return "unsupported"
    d = r.get("detail", {})
    w = r.get("workload")
    if w == "forged_dup":
        if d.get("accepted_forged", 0) > 0:
            return "unverified"
        if d.get("unacked"):
            return "refused"
        if d.get("ok_false_refused", 0) > 0.01 * max(1, d.get("sent", 0)):
            return "refused"
        return "ok" if d.get("acked", 0) > 0 and r.get("errors", 0) == 0 else "wrong"
    if r["command"] == "load":
        if d.get("acked", 0) == 0:
            return "refused"
        # A handful of refusals (an odd reply prefix for a superseded replaceable, say) doesn't
        # make a throughput number meaningless; past 1% the relay isn't storing the load.
        refused = d.get("ok_false_refused", 0)
        if refused > 0.01 * max(1, d.get("sent", 0)) or d.get("unacked"):
            return "refused"
        return "ok"
    if r.get("errors") or r.get("mismatches") or d.get("missed") or d.get("subscribers_failed"):
        return "wrong"
    return "ok" if r.get("ok", True) else "wrong"


def private_giftwraps(rid):
    """relays/<id>/relay.toml says the relay serves kind 1059 only to its AUTHed recipient."""
    f = ROOT / "relays" / rid / "relay.toml"
    return f.exists() and bool(tomllib.loads(f.read_text(encoding="utf-8")).get("private_giftwraps"))


def relay_bench(path, private=False):
    out = {}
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
        d = r.get("detail", {})
        val = (d.get("server_ops_per_s") or r.get("ops_per_s")) if r["command"] == "query" else r.get("ops_per_s")
        m = {"v": val, "p50_us": lat.get("p50"), "p99_us": lat.get("p99"),
             "status": status(r), "errors": r.get("errors", 0), "mismatches": r.get("mismatches", 0)}
        if r["command"] == "query":
            m["loop_v"] = r.get("ops_per_s")
        if w == "fanout":
            m.update(missed=d.get("missed"), deliveries=d.get("deliveries"))
            p99 = lat.get("p99")
            out["fanout_p99"] = {
                "v": (p99 / 1000.0) if p99 else None,
                "p99_us": p99,
                "status": m["status"],
                "errors": m["errors"],
                "mismatches": m["mismatches"],
                "missed": d.get("missed"),
                "deliveries": d.get("deliveries"),
            }
        if w == "ingest_dup":
            m.update(refused=d.get("ok_false_refused"))
        if w == "forged_dup":
            m.update(accepted_forged=d.get("accepted_forged", 0), rejected=d.get("ok_false_duplicate_or_replaced", 0))
        if "auth_accepted" in d:
            m["auth"] = {k: d.get(f"auth_{k}", 0) for k in ("accepted", "unasked", "refused")}
        out[w] = m
    if loads:
        # First load is public bulk ingest; second (if present) is gift-wrap ingest.
        def load_entry(r):
            lat = r.get("lat_us") or {}
            return {"v": r.get("ops_per_s"), "p50_us": lat.get("p50"), "p99_us": lat.get("p99"),
                    "status": status(r), "errors": r.get("errors", 0), "mismatches": 0,
                    "ops": r.get("ops", 0), "refused": r.get("detail", {}).get("ok_false_refused", 0)}
        out["ingest"] = load_entry(loads[0])
        if len(loads) > 1:
            out["ingest_wraps"] = load_entry(loads[1])
    for w, m in out.items():
        m["family"] = FAMILY.get(w, "other")
        # Inbox reads and COUNT AUTH as the recipient; Concord reads can't (their p tags are random
        # keys). A relay that keeps gift wraps to their recipient refuses a read that wasn't AUTHed:
        # that's NIP-17 working, not a wrong answer. One that fails after AUTH really failed.
        if private and m["family"] == "private" and w != "ingest_wraps" and m["status"] != "ok" and not (m.get("auth") or {}).get("accepted"):
            m["raw_status"], m["status"] = m["status"], "private"
    return out


def crash_probe_metric(rd_relay):
    lf, qf, mf = rd_relay / "crash-load.jsonl", rd_relay / "crash-query.jsonl", rd_relay / "crash-meta.json"
    if not lf.exists() and not mf.exists():
        return None
    load_rows = [json.loads(l) for l in lf.read_text(encoding="utf-8").splitlines() if l.startswith("{")] if lf.exists() else []
    query_rows = [json.loads(l) for l in qf.read_text(encoding="utf-8").splitlines() if l.startswith("{")] if qf.exists() else []
    meta = json.loads(mf.read_text(encoding="utf-8")) if mf.exists() else {}
    lr = load_rows[-1] if load_rows else None
    qr = query_rows[-1] if query_rows else None
    sent_ok = (lr or {}).get("detail", {}).get("ok_true", 0)
    if sent_ok == 0:
        return {"v": None, "status": "refused", "family": "integrity", "sent": 0, "survived": 0}
    if not qr or qr.get("errors", 0) > 0:
        return {"v": None, "status": "failed", "family": "integrity", "sent": sent_ok, "survived": 0}
    survived = qr.get("detail", {}).get("events_returned", 0)
    set_mis = qr.get("detail", {}).get("set_mismatch", 0)
    if set_mis > 0 or survived < sent_ok:
        return {"v": None, "status": "data_loss", "family": "integrity", "sent": sent_ok, "survived": survived,
                "lost": max(0, sent_ok - survived), "recovery_ms": meta.get("recovery_ms")}
    if qr.get("mismatches", 0) > 0:
        return {"v": meta.get("recovery_ms"), "status": "wrong", "family": "integrity", "sent": sent_ok,
                "survived": survived, "lost": 0, "order_mismatch": qr["mismatches"], "recovery_ms": meta.get("recovery_ms")}
    return {"v": meta.get("recovery_ms"), "status": "ok", "family": "integrity",
            "sent": sent_ok, "survived": survived, "recovery_ms": meta.get("recovery_ms")}


def tester(path):
    if not path.exists():
        return None
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.startswith("{")]
    if not rows:
        return None
    req = [r for r in rows if r.get("required")]
    opt = [r for r in rows if not r.get("required")]
    return {"required_pass": sum(r["pass"] is True for r in req), "required_total": len(req),
            "optional_pass": sum(r["pass"] is True for r in opt), "optional_total": len(opt),
            "failed": [r["test"] for r in req if r["pass"] is not True]}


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
            metrics = relay_bench(rd / rid / "relay-bench.jsonl", private_giftwraps(rid))
            rt = roundtrip(rd / rid / "nostr-bench-peak.json")
            if rt:
                metrics["write_roundtrip"] = rt
            cp = crash_probe_metric(rd / rid)
            if cp:
                metrics["crash_probe"] = cp
            relays[rid] = {"name": res.get("name", rid), "version": res.get("version"), "commit": res.get("commit"),
                           "activity": res.get("activity"), "nip11": nip11(res.get("nip11_default") or res.get("nip11")),
                           "footprint": res.get("footprint"), "metrics": metrics, "perf_skipped": res.get("perf_skipped", False),
                           "tester": tester(rd / rid / "relay-tester.jsonl"),
                           "error": first_line(res.get("error")), "error_default": first_line(res.get("error_default"))}
        runs.append({"date": meta["date"], "host": meta.get("host"), "tools": meta.get("tools"),
                     "settings": meta.get("settings"), "capability": meta.get("capability"), "relays": relays})
    out = (base if quick else ROOT / "results") / "index.json"
    out.write_text(json.dumps({"runs": runs}, separators=(",", ":")), encoding="utf-8")
    print(f"index.json: {len(runs)} runs", file=sys.stderr)


if __name__ == "__main__":
    main()
