#!/usr/bin/env python3
"""Neutralize relay-bench inside tools/relay-bench Docker build:
1. generate.rs: 80% public (75% generic + 5% replaceable) / 20% wraps (15% DM wraps + 5% planes)
   plus deterministic public #p mentions and safe kind 7 reaction guard for g < 8.
2. data.rs: public_mentions() index helper.
3. workload.rs: add home_feed (50 authors) and mentions (public #p kinds 1, 7) to CLASSIC.
4. query.rs: record server_ops_per_s (pure REQ->EOSE throughput across worker concurrency).
5. main.rs & load.rs: add --forged (forged_dup crypto audit) and distinct ingest_burst label.
"""
from pathlib import Path

SRC = Path("crates/relay-bench/src")


def replace_once(path: Path, old: str, new: str, label: str) -> None:
    text = path.read_text(encoding="utf-8")
    count = text.count(old)
    if count != 1:
        raise AssertionError(f"{path}: expected 1 match for {label}, found {count}")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def patch_generate() -> None:
    p = SRC / "generate.rs"
    replace_once(
        p,
        """pub fn class_counts(events: u64) -> ClassCounts {
    let mut c = ClassCounts::default();
    let (full, rem) = (events / 20, events % 20);
    c.wraps = full * 14;
    c.planes = full * 3;
    c.generic = full * 2;
    c.replaceable = full;
    for m in 0..rem {
        match m {
            0..=13 => c.wraps += 1,
            14..=16 => c.planes += 1,
            17..=18 => c.generic += 1,
            _ => c.replaceable += 1,
        }
    }
    c
}""",
        """pub fn class_counts(events: u64) -> ClassCounts {
    let mut c = ClassCounts::default();
    let (full, rem) = (events / 20, events % 20);
    c.wraps = full * 3;
    c.planes = full;
    c.generic = full * 15;
    c.replaceable = full;
    for m in 0..rem {
        match m {
            0..=2 => c.wraps += 1,
            3 => c.planes += 1,
            4..=18 => c.generic += 1,
            _ => c.replaceable += 1,
        }
    }
    c
}""",
        "class_counts",
    )
    replace_once(
        p,
        """    /// (recipient index, created_at) of the wrap with ordinal `w`, ignoring cloning.
    fn wrap_attrs(&self, w: u64) -> (usize, u64) {
        let n = (w / 14) * 20 + w % 14;
        let mut r = Rng::for_item(self.p.seed, n, STREAM_ATTR);
        let recipient = self.zipf_recipient.sample(&mut r);
        (recipient, self.timeline(n).saturating_sub(r.below(WRAP_BACKDATE)))
    }

    fn wrap(&self, n: u64) -> SignedEvent {
        let w = (n / 20) * 14 + n % 20;""",
        """    /// (recipient index, created_at) of the wrap with ordinal `w`, ignoring cloning.
    fn wrap_attrs(&self, w: u64) -> (usize, u64) {
        let n = (w / 3) * 20 + w % 3;
        let mut r = Rng::for_item(self.p.seed, n, STREAM_ATTR);
        let recipient = self.zipf_recipient.sample(&mut r);
        (recipient, self.timeline(n).saturating_sub(r.below(WRAP_BACKDATE)))
    }

    fn wrap(&self, n: u64) -> SignedEvent {
        let w = (n / 20) * 3 + n % 20;""",
        "wrap_attrs_and_wrap",
    )
    replace_once(
        p,
        """    /// (plane index, created_at) of the plane event with ordinal `u`, ignoring cloning.
    fn plane_attrs(&self, u: u64) -> (usize, u64) {
        let n = (u / 3) * 20 + 14 + u % 3;
        let mut r = Rng::for_item(self.p.seed, n, STREAM_ATTR);
        let plane = self.zipf_plane.sample(&mut r);
        (plane, self.timeline(n).saturating_sub(r.below(3600)))
    }

    fn plane_event(&self, n: u64) -> SignedEvent {
        let u = (n / 20) * 3 + (n % 20 - 14);""",
        """    /// (plane index, created_at) of the plane event with ordinal `u`, ignoring cloning.
    fn plane_attrs(&self, u: u64) -> (usize, u64) {
        let n = u * 20 + 3;
        let mut r = Rng::for_item(self.p.seed, n, STREAM_ATTR);
        let plane = self.zipf_plane.sample(&mut r);
        (plane, self.timeline(n).saturating_sub(r.below(3600)))
    }

    fn plane_event(&self, n: u64) -> SignedEvent {
        let u = n / 20;""",
        "plane_attrs_and_plane_event",
    )
    replace_once(
        p,
        """    fn generic_fields(&self, n: u64) -> Generic {
        let g = (n / 20) * 2 + (n % 20 - 17);
        // Every 8th generic event is a plain note with no `e` tag; later events reference
        // these, so a referenced id always exists in the file and never needs recursion.
        let root = g % 8 == 0;
        let mut r = Rng::for_item(self.p.seed, n, STREAM_BODY);
        let kind_roll = r.below(100);
        let author = self.zipf_author.sample(&mut r);
        let jitter = r.below(3600);
        let second_tag = r.chance(1, 2);
        let (w1, w2) = (self.zipf_word.sample(&mut r), self.zipf_word.sample(&mut r));
        let e_roll = r.below(10);
        let e_pick = r.next_u64();
        let kind = match kind_roll {
            _ if root => 1,
            0..=59 => 1,
            60..=84 => 7,
            _ => 30023,
        };
        let mut tags = String::from("[");
        push_tag(&mut tags, &["t", WORDS[w1]]);
        if second_tag && w2 != w1 {
            push_tag(&mut tags, &["t", WORDS[w2]]);
        }
        if !root && g >= 8 && (kind == 7 || (kind == 1 && e_roll < 3)) {
            let target = self.root_id(8 * (e_pick % (g / 8)));
            push_tag(&mut tags, &["e", &hex::encode_string(&target)]);
        }""",
        """    fn generic_fields(&self, n: u64) -> Generic {
        let g = (n / 20) * 15 + (n % 20 - 4);
        // Every 8th generic event is a plain note with no `e` tag; later events reference
        // these, so a referenced id always exists in the file and never needs recursion.
        let root = g % 8 == 0;
        let mut r = Rng::for_item(self.p.seed, n, STREAM_BODY);
        let kind_roll = r.below(100);
        let author = self.zipf_author.sample(&mut r);
        let jitter = r.below(3600);
        let second_tag = r.chance(1, 2);
        let (w1, w2) = (self.zipf_word.sample(&mut r), self.zipf_word.sample(&mut r));
        let e_roll = r.below(10);
        let e_pick = r.next_u64();
        let p_roll = r.below(10);
        let p_target = self.zipf_author.sample(&mut r);
        let kind = match kind_roll {
            _ if root || g < 8 => 1,
            0..=59 => 1,
            60..=84 => 7,
            _ => 30023,
        };
        let mut tags = String::from("[");
        push_tag(&mut tags, &["t", WORDS[w1]]);
        if second_tag && w2 != w1 {
            push_tag(&mut tags, &["t", WORDS[w2]]);
        }
        if !root && g >= 8 && (kind == 7 || (kind == 1 && e_roll < 3)) {
            let target = self.root_id(8 * (e_pick % (g / 8)));
            push_tag(&mut tags, &["e", &hex::encode_string(&target)]);
        }
        if !root && (kind == 7 || (kind == 1 && p_roll < 4)) {
            push_tag(&mut tags, &["p", &self.author_hex[p_target]]);
        }""",
        "generic_fields",
    )
    replace_once(
        p,
        """    fn root_id(&self, j: u64) -> [u8; 32] {
        let n = (j / 2) * 20 + 17 + j % 2;""",
        """    fn root_id(&self, j: u64) -> [u8; 32] {
        let n = (j / 15) * 20 + 4 + j % 15;""",
        "root_id",
    )
    replace_once(
        p,
        """    pub fn event(&self, n: u64) -> SignedEvent {
        match n % 20 {
            0..=13 => self.wrap(n),
            14..=16 => self.plane_event(n),
            17 | 18 => self.generic(n),
            _ => self.replaceable(n),
        }
    }""",
        """    pub fn event(&self, n: u64) -> SignedEvent {
        match n % 20 {
            0..=2 => self.wrap(n),
            3 => self.plane_event(n),
            4..=18 => self.generic(n),
            _ => self.replaceable(n),
        }
    }""",
        "event",
    )


def patch_data() -> None:
    p = SRC / "data.rs"
    replace_once(
        p,
        """    pub fn wrap_mailboxes(&self) -> Vec<([u8; 32], u32)> {
        let mut out: Vec<([u8; 32], u32)> = Vec::new();
        let mut i = 0;
        while i < self.by_p.len() {
            let r = self.by_p[i].0;
            let mut n = 0;
            while i < self.by_p.len() && self.by_p[i].0 == r {
                if self.events[self.by_p[i].1 as usize].kind == GIFT_WRAP {
                    n += 1;
                }
                i += 1;
            }
            if n > 0 {
                out.push((self.recips[r as usize], n));
            }
        }
        out.sort_unstable_by(|a, b| b.1.cmp(&a.1).then(a.0.cmp(&b.0)));
        out
    }""",
        """    pub fn wrap_mailboxes(&self) -> Vec<([u8; 32], u32)> {
        let mut out: Vec<([u8; 32], u32)> = Vec::new();
        let mut i = 0;
        while i < self.by_p.len() {
            let r = self.by_p[i].0;
            let mut n = 0;
            while i < self.by_p.len() && self.by_p[i].0 == r {
                if self.events[self.by_p[i].1 as usize].kind == GIFT_WRAP {
                    n += 1;
                }
                i += 1;
            }
            if n > 0 {
                out.push((self.recips[r as usize], n));
            }
        }
        out.sort_unstable_by(|a, b| b.1.cmp(&a.1).then(a.0.cmp(&b.0)));
        out
    }

    pub fn public_mentions(&self) -> Vec<([u8; 32], u32)> {
        let mut out: Vec<([u8; 32], u32)> = Vec::new();
        let mut i = 0;
        while i < self.by_p.len() {
            let r = self.by_p[i].0;
            let mut n = 0;
            while i < self.by_p.len() && self.by_p[i].0 == r {
                if matches!(self.events[self.by_p[i].1 as usize].kind, 1 | 7) {
                    n += 1;
                }
                i += 1;
            }
            if n > 0 {
                out.push((self.recips[r as usize], n));
            }
        }
        out.sort_unstable_by(|a, b| b.1.cmp(&a.1).then(a.0.cmp(&b.0)));
        out
    }""",
        "public_mentions",
    )


def patch_workload() -> None:
    p = SRC / "workload.rs"
    replace_once(
        p,
        """/// fastr's names, in its order.
pub const CLASSIC: [&str; 12] =
    ["latest_1", "latest_100", "latest_500", "author", "kind", "author_kind", "tag", "time_window", "exact_id", "exact_ids_100", "miss", "multi_filter"];""",
        """/// Public social/generic workloads.
pub const CLASSIC: [&str; 14] = [
    "latest_1", "latest_100", "latest_500", "home_feed", "mentions",
    "author", "kind", "author_kind", "tag", "time_window",
    "exact_id", "exact_ids_100", "miss", "multi_filter",
];""",
        "CLASSIC",
    )
    replace_once(
        p,
        """        "latest_1" | "latest_100" | "latest_500" => {
            let n: usize = name.rsplit('_').next().unwrap().parse().unwrap();
            ops.push(req_op(ds, vec![FilterSpec { limit: Some(n), ..generic() }]));
        }""",
        """        "latest_1" | "latest_100" | "latest_500" => {
            let n: usize = name.rsplit('_').next().unwrap().parse().unwrap();
            ops.push(req_op(ds, vec![FilterSpec { limit: Some(n), ..generic() }]));
        }
        "home_feed" => {
            for _ in 0..o.distinct {
                let mut seen = HashSet::new();
                let authors: Vec<[u8; 32]> = sample_events(ds, &mut rng, 200, non_wrap)
                    .into_iter()
                    .map(|i| ds.events[i as usize].pk)
                    .filter(|pk| seen.insert(*pk))
                    .take(50)
                    .collect();
                if !authors.is_empty() {
                    ops.push(req_op(ds, vec![FilterSpec { authors, limit: Some(limit_or(o, 100)), ..generic() }]));
                }
            }
        }
        "mentions" => {
            for pk in pick_mixed(&ds.public_mentions(), &mut rng, o.distinct, 2) {
                ops.push(req_op(ds, vec![FilterSpec { kinds: vec![1, 7], p: vec![pk], limit: Some(limit_or(o, 100)), ..Default::default() }]));
            }
        }""",
        "home_feed_and_mentions",
    )


def patch_query() -> None:
    p = SRC / "query.rs"
    replace_once(
        p,
        """    tie_order: u64,
    tie_pick: u64,
    events: u64,
}""",
        """    tie_order: u64,
    tie_pick: u64,
    events: u64,
    server_ns: u128,
}""",
        "Stats_field",
    )
    replace_once(
        p,
        """        self.tie_pick += o.tie_pick;
        self.events += o.events;
    }""",
        """        self.tie_pick += o.tie_pick;
        self.events += o.events;
        self.server_ns += o.server_ns;
    }""",
        "Stats_add",
    )
    replace_once(
        p,
        """                    st.ops += 1;
                    st.events += done.events as u64;
                    hist.record(done.dt.as_nanos().min(u128::from(u64::MAX)) as u64);""",
        """                    st.ops += 1;
                    st.events += done.events as u64;
                    let dt_ns = done.dt.as_nanos();
                    st.server_ns += dt_ns;
                    hist.record(dt_ns.min(u128::from(u64::MAX)) as u64);""",
        "worker_server_ns",
    )
    replace_once(
        p,
        """        let workers = o.conns.min(o.queries as usize).max(1);
        let sh = shared(o, &target, name, pool, o.queries, workers, mailboxes.clone());
        open_mailboxes(&sh).await;
        let (hist, st, elapsed) = run_phase(&sh, workers).await;""",
        """        let workers = o.conns.min(o.queries as usize).max(1);
        let sh = shared(o, &target, name, pool, o.queries, workers, mailboxes.clone());
        open_mailboxes(&sh).await;
        let (hist, st, elapsed) = run_phase(&sh, workers).await;
        let server_qps = if st.server_ns > 0 {
            (st.ops as f64 * workers as f64) / (st.server_ns as f64 / 1e9)
        } else {
            0.0
        };
        r.detail("server_ops_per_s", server_qps);""",
        "server_ops_per_s",
    )


def patch_main_and_load() -> None:
    pm = SRC / "main.rs"
    replace_once(
        pm,
        'let mut a = Args::parse(&argv, &["batch-ack", "duplicates", "strict-ties", "nip44"])?;',
        'let mut a = Args::parse(&argv, &["batch-ack", "duplicates", "forged", "strict-ties", "nip44"])?;',
        "Args::parse",
    )
    replace_once(
        pm,
        """                batch_ack: a.flag("batch-ack"),
                duplicates: a.flag("duplicates"),""",
        """                batch_ack: a.flag("batch-ack"),
                duplicates: a.flag("duplicates"),
                forged: a.flag("forged"),""",
        "LoadOpts_forged",
    )

    pl = SRC / "load.rs"
    replace_once(
        pl,
        """    pub batch_ack: bool,
    pub duplicates: bool,""",
        """    pub batch_ack: bool,
    pub duplicates: bool,
    pub forged: bool,""",
        "LoadOpts_field",
    )
    replace_once(
        pl,
        """struct Shared {
    target: Target,
    src: Mutex<Source>,
    window: usize,
    batch_ack: bool,
    duplicates: bool,""",
        """fn corrupt_sig(line: &str) -> String {
    if let Some(pos) = line.find("\\"sig\\":\\"") {
        let idx = pos + 7;
        let bytes = line.as_bytes();
        if idx < bytes.len() {
            let flipped = if bytes[idx] == b'0' { '1' } else { '0' };
            let mut out = String::with_capacity(line.len());
            out.push_str(&line[..idx]);
            out.push(flipped);
            out.push_str(&line[idx + 1..]);
            return out;
        }
    }
    line.to_owned()
}

struct Shared {
    target: Target,
    src: Mutex<Source>,
    window: usize,
    batch_ack: bool,
    duplicates: bool,
    forged: bool,""",
        "corrupt_sig_and_Shared",
    )
    replace_once(
        pl,
        """                match event_id(&line) {
                    Some(id) => queue.push_back((id, line)),
                    None => {""",
        """                match event_id(&line) {
                    Some(id) => {
                        let send_line = if sh.forged { corrupt_sig(&line) } else { line };
                        queue.push_back((id, send_line));
                    }
                    None => {""",
        "queue_corrupt_sig",
    )
    replace_once(
        pl,
        """                if accepted {
                    st.ok_true += 1;
                    if sh.duplicates && prefix != "duplicate" && !msg.contains("duplicate") {
                        st.stored_again += 1;
                    }
                } else if prefix == "duplicate" || prefix == "replaced" {
                    st.ok_false_benign += 1;
                } else {
                    st.ok_false_error += 1;
                    sh.note(format!("refused: {}", crate::report::clip(&msg, 160)));
                }""",
        """                if sh.forged {
                    if accepted {
                        st.ok_true += 1;
                        sh.note(format!("ACCEPTED FORGED SIG: {}", crate::report::clip(&msg, 120)));
                    } else {
                        st.ok_false_benign += 1;
                    }
                } else if accepted {
                    st.ok_true += 1;
                    if sh.duplicates && prefix != "duplicate" && !msg.contains("duplicate") {
                        st.stored_again += 1;
                    }
                } else if prefix == "duplicate" || prefix == "replaced" {
                    st.ok_false_benign += 1;
                } else {
                    st.ok_false_error += 1;
                    sh.note(format!("refused: {}", crate::report::clip(&msg, 160)));
                }""",
        "forged_ok_handling",
    )
    replace_once(
        pl,
        """        batch_ack: o.batch_ack,
        duplicates: o.duplicates,
        timeout: o.timeout,
        src_ips: o.src_ips,
        notes: Mutex::new(Vec::new()),
    });
    let workload = if o.duplicates { "ingest_dup" } else { "ingest" };""",
        """        batch_ack: o.batch_ack,
        duplicates: o.duplicates,
        forged: o.forged,
        timeout: o.timeout,
        src_ips: o.src_ips,
        notes: Mutex::new(Vec::new()),
    });
    let workload = if o.forged {
        "forged_dup"
    } else if o.duplicates {
        "ingest_dup"
    } else if o.batch_ack {
        "ingest_burst"
    } else {
        "ingest"
    };""",
        "workload_name",
    )
    replace_once(
        pl,
        """    // An event the relay never answered, a hard refusal, or a line we could not send.
    r.errors = st.ok_false_error + st.unacked + st.bad_lines;""",
        """    // An event the relay never answered, a hard refusal, a line we could not send, or an accepted forged signature.
    r.errors = if o.forged {
        st.ok_true + st.unacked + st.bad_lines
    } else {
        st.ok_false_error + st.unacked + st.bad_lines
    };
    r.detail("accepted_forged", if o.forged { st.ok_true } else { 0 });""",
        "forged_errors_detail",
    )


def main() -> None:
    patch_generate()
    patch_data()
    patch_workload()
    patch_query()
    patch_main_and_load()
    print("neutralize.py applied cleanly")


if __name__ == "__main__":
    main()
