# nostr-relay-bench

A weekly benchmark of Nostr relay implementations. Each week every actively developed relay is
built from its latest release, loaded with the same million events on the same machine, and
checked against the protocol. Capability is scored from each relay's code and docs, with the
evidence for each score kept beside it. The page reads the raw results and computes every index
in the browser.

**Results:** https://0ceanslim.github.io/nostr-relay-bench/

Your relay is configured unfairly, scored wrong, or missing? Send a PR. Everything that decides
a number is in this repo.

## Layout

| Path | What it is |
|---|---|
| `relays/<id>/` | One benchmarked relay: `relay.toml`, `compose.yaml`, its perf profile, optional `compose.<profile>.yaml` overlays |
| `capability/criteria.toml` | The 18 capability criteria and their weights |
| `capability/relays/<id>.toml` | One relay's capability scores (0–3) with evidence, the version they were scored at and the date |
| `catalog.toml` | Every relay implementation we know of, benchmarked or not |
| `tools/` | Pinned Dockerfiles for relay-bench, relay-tester and nostr-bench, plus nak for the weekly note |
| `bench/run.py` | The weekly run |
| `bench/summarize.py` | Raw results → `results/index.json` |
| `bench/changes.py` | Run-to-run headlines, for the page and the note |
| `bench/post.py` | The weekly Nostr note |
| `bench/build_site.py` | Data files for the page |
| `results/runs/<date>/<id>/` | Raw output of every run: tool JSON, relay logs, `result.json` |
| `site/` | The page |
| `deploy/` | systemd units for the weekly run |

## Running it

Needs Linux, Docker with the compose plugin, git and Python 3.11+.

```sh
python3 bench/run.py --quick grain        # smoke test one relay: 50k events, short tests
python3 bench/run.py                      # everything enabled, full size (several hours)
python3 bench/run.py --publish            # ...then commit and push results/
```

`bench.toml` sets the CPU split: the relay's containers are pinned to `relay_cpus`, the load tools
to `load_cpus`. Keep them disjoint and the same from week to week. `deploy/` has a systemd timer
that runs `--publish` weekly.

## What a run does

For each relay, one at a time, on fresh volumes:

1. Resolve the version: the newest tag matching `tag_pattern` (`track = "tag"`), or a branch head
   (`track = "branch:main"`). Count its commits in the last 90 days.
2. **Perf profile** (limits raised so the load generator is what's measured):
   load the public events → duplicate resends → classic queries → load the gift wraps →
   gift-wrap and COUNT queries → negentropy → memory and disk → live fan-out → 10k idle
   connections → one-event-at-a-time writes.
3. **Default profile** (the relay as shipped): relay-tester.
4. relay-tester again, on a fresh copy of the perf profile. A relay that ships closed turns the
   tester away, which says nothing about how it handles the protocol. A required check counts as
   passed if it passes on either, and the page lists the ones only the policy was blocking.

Inbox reads, COUNT and negentropy AUTH (NIP-42) as the recipient whose gift wraps they ask for.
Each step has the same time limit for every relay. A test that runs out of time is recorded as
timed out, and the rest of the step still runs. An area counts towards the performance index once
at least half its tests gave a valid result.

After the last relay: catalog activity, `summarize.py`, and with `--publish` a commit and push of
`results/`, then `post.py`.

## Capability scores

People score these from the code and docs, so they go stale when a relay ships something new. The
site build lists the ones due for another look: a newer version was benchmarked since the score,
or the relay's NIP-11 lists a NIP whose criterion is scored 0. The page marks them too. If a run
measures a feature working (negentropy or COUNT) that is scored 0, it shows as 1 until someone
reviews it. To re-score, edit the scores and evidence in `capability/relays/<id>.toml` and set
`version` and `scored`.

## The weekly note

`bench/changes.py` compares each run with the one before it: new versions, relays added or
missing, performance index moves over 10% (on the tests both runs measured), areas that dropped
out of an index or came back, NIPs newly advertised, single tests moving over 50%, tests that flipped
between right and wrong, required checks gained or lost, capability re-scores, a new leader, and
first of all any move in strfry itself, since every index is relative to it. The page shows the
list; `bench/post.py` posts the top of it as a kind-1 note from the bench's own key, tagging the
maintainers of the relays it names. `python3 bench/post.py --dry-run` prints the note.

Posting is off until `[bot] post = true` in `bench.toml`. The key is read from
`NOSTR_SECRET_KEY` or `~/.config/nostr-relay-bench/bot.env` on the machine that runs the bench,
never from the repo.

## Adding a relay

Create `relays/<id>/`, where `<id>` matches `capability/relays/<id>.toml` and the catalog entry.

**relay.toml**

```toml
name = "strfry"
repo = "https://github.com/hoytech/strfry"   # used for versions and activity; add git = "..." if the clone URL differs
track = "tag"                                 # or "branch:main"
tag_pattern = '^\d+\.\d+\.\d+$'
port = 7777
path = "/"                                    # WebSocket and NIP-11 path, default "/"
private_giftwraps = false                     # true if kind 1059 is only ever served to its recipient
heavy = false                                 # true skips it unless --heavy (big memory needs)
disabled = false
notes = ""                                    # anything a reader should know about this setup
maintainers = ["npub1..."]                    # tagged in the weekly note when this relay is in it
no_tag = false                                # true to never be tagged
```

**compose.yaml** rules:

- The relay service joins the external network `relaybench` (declared `external: true, name: "${RB_NET:-relaybench}"`) with the alias `relay`, so the tools reach it
  at `ws://relay:<port><path>`.
- Every service sets `cpuset: "${RELAY_CPUS}"`, including databases. The whole stack shares the
  relay's cores.
- Build at `${REF}` (the resolved tag or commit). Prefer the project's own release artifact or
  Dockerfile. Write your own only when theirs can't be built at a ref.
- `${MODE}` is `perf` or `default`. Either branch on it in the entrypoint, or put the perf changes in
  `compose.perf.yaml`, which is layered on in perf mode only.
- Data lives in named volumes. The run measures their size and removes them afterwards.
- The relay must answer NIP-11 (`Accept: application/nostr+json`) on `http://relay:<port><path>`.

**Perf profile:** raise per-IP, per-connection and per-pubkey limits. All load comes from one
container IP. Limits can arrive with a new release, so check again when a result drops for no
clear reason. Accept every kind, allow filter limits up to 5000, and open gift-wrap reads if the
relay allows that. Turn on NIP-77 if it ships switched off. Change nothing else, and say what you changed in a comment at the top of the
file.

**Default profile:** the shipped config with only what's needed to run in a container
(bind address, data path). Say what you changed.

Check it with `python3 bench/run.py --quick <id>` and look at `results/quick/<date>/<id>/`.

Every key, secret and pubkey under `relays/` is a throwaway value made for this bench, never
used anywhere else.
