# What still costs time on a busy Mac

A rack search retained 330 MiB more than a scan that discarded each row in the large-history test.
Try a byte budget first. Next, test spawning Git directly for background status reads.
Keep the four page refreshes concurrent. Delaying three made the full refresh slower.

## Replay

```sh
python3 scripts/speed.py --machine macos-arm64-12c --tldrack "uv run --project $PWD/bridge tldrack" --runs 5 --case audit
```

Both sides ran the product at `d40ed26c` (through PR 608) on mains with low power off,
Chrome 159.0.8154.113, 1600 × 1000. Each of five fresh sealed racks held 50 busy rows,
250 linked worktrees, 40 plans, an open LEAD and a running playbook. The registry verifies
the checkout, built page and server and keeps raw results private. No live rack measurements,
upstream requests or remote jobs.

Each trial reverses the preceding trial's order of control, identical repeat and isolation.
Compare medians within a trial. A signal requires lower values in at least four pairs and a median saving above
the p95 absolute difference between the two controls. The table pools p50 / p95 per side.
Savings and noise use five paired values. The primary measures are Git parent CPU,
retained RSS and time to a parsed snapshot. Timings are milliseconds unless marked.

| Question | Control | Repeat | Isolation | Median saving | Noise | Lower |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Git parent CPU | 0.95 / 1.13 | 0.96 / 1.26 | 0.35 / 0.48 | 0.60 | 0.11 | 5/5 |
| Git wall time | 7.24 / 8.32 | 7.52 / 8.54 | 6.05 / 7.28 | 1.12 | 1.04 | 5/5 |
| Retained RSS (MiB) | 342.81 / 342.84 | 342.81 / 342.82 | 12.53 / 12.56 | 330.28 | 0.02 | 5/5 |
| Second scan CPU | 2.36 / 2.83 | 2.06 / 3.16 | 328.61 / 335.65 | -326.58 | 1.01 | 0/5 |
| Parsed snapshot | 15.15 / 19.13 | 15.35 / 18.93 | 10.90 / 13.21 | 4.10 | 1.21 | 5/5 |
| All four reads | 15.80 / 20.61 | 16.10 / 20.33 | 23.75 / 29.61 | -7.60 | 2.33 | 0/5 |
| Before request | 0.40 / 0.60 | 0.40 / 0.50 | 0.40 / 0.41 | 0.10 | 0.09 | 4/5 |
| Body transfer | 0.20 / 0.41 | 0.20 / 0.30 | 0.20 / 0.30 | 0.00 | 0.05 | 1/5 |

Git and browser each have 20 samples per arm per trial. Memory and checkout have one,
so their p95 is sparse. The page replay used 289.83 / 300.07 ms of bridge CPU per second
and 94.05 / 95.21 MiB peak sampled bridge RSS (p50 / p95). Sampling cost
7.28 / 7.86 ms CPU/s. One short Python helper at a time, one Git child per status,
then one Node driver and headless Chrome. No process stays on.
All five trials passed with zero foreign writes, refused hooks or late bursts.

## Ranked findings

1. **Retained search text.** Bridge RSS grew by about 1.5 MiB in the one-minute mutation replay.
   A fresh process using the bridge's `LiveTails.messages` grew by 342.81 MiB with
   50 unindexed histories of 320 messages × 8 KiB, about 125 MiB of ASCII text. Each path
   gets a separate fold, even with identical synthetic bytes. The cache keeps original and
   lowercased text. RSS also includes Python allocation overhead. Entries can outlive the search box.
   An empty query never reaches the bridge. Another search trims absent rows and a changed
   ledger offset rebuilds the entry. This can account for a large gap **if** a search
   covered long unindexed histories. It establishes neither a leak over days nor the cause
   of any particular bridge's RSS.

   **Follow-up** in `bridge/tldrack/ledger/rack_search.py` — rerun the command above,
   watching `tail_rss` and `tail_cpu`. Try a total byte budget on retained folds,
   keeping the current search window and re-reading evicted rows. Dropping every row
   immediately saved 330.28 MiB but cost 326.58 ms more CPU on the second scan
   of the same 16,000 messages. Treat 330 MiB as an upper bound on savings for these histories.
   Compare hits, partial lines, concurrent searches and an index advance before shipping.

2. **Git launches.** The disposable parent held 433.9 MiB of RSS with one large
   allocation. The isolation resolved the executable and used the spawn settings from
   `bridge/tldrack/tmux_reader.py` for the same read of the same tree. Python's audit
   event confirmed the mechanism and stdout matched. The observed 0.60 ms of
   parent CPU per call would mean about 150 ms per 251 calls at that size.
   The cost of a fork depends on memory layout, and the actual sealed bridge was much smaller.
   This estimate excludes child CPU and says little about a press on the page.

   **Follow-up** in `plugins/worktree/worktree/branches.py` (`dirty_sweep`) and
   `plugins/worktree/worktree/create.py` (`run_bounded`) — try the spawn option for
   this read alone, then repeat the command above and time the real sweep. Keep the
   timeout, priority wrapper, status errors and unknown results. Verify descriptor
   inheritance and executable lookup on the fallback path. Leave other commands alone.

3. **Page return.** Chrome replayed the reads from
   `ui/src/agent-rack/rack-http-transport.ts` on a visible PLAYBOOKS page during hook
   bursts. The control starts snapshot, LEAD, conditional plan list and conditional
   worktree state together. Waiting for a parsed snapshot before the other three
   saved 4.10 ms on that response but added 7.60 ms to the full wait. The before-request interval includes connect and scheduling.
   Transfer measures first to last byte. Neither accounts for most of the wait. Drop staging
   and protocol changes. This measured request contention, without timing tab activation
   or paint.

## Where the launches came from

One separate 62.7 s window used the `speed_bridge.py` mutation replay after the first
sweep. On the sealed fixture, use `start_probed`, `first_sweep`, then `read_for(page, 60,
Changes(busy))` with `busy.bursts()` and the event stream open. Subtract the two
`Probed.totals()` with `between` and sum each context's `launches`. These are direct
launches observed in the bridge, including spawns. Rates below use the measured window
and are approximate because the probe flushes twice a second.

| Command | Count | Per minute |
| --- | ---: | ---: |
| tmux list-panes (already uses spawn on snapshot reads) | 611 | 585 |
| git status | 251 | 240 |
| git worktree, for-each-ref, merge-base, log (each) | 12 | 11.5 |
| tmux capture-pane | 12 | 11.5 |
| git patch-id, diff (each) | 6 | 5.7 |
| ps | 1 | 1.0 |

The snapshot publisher accounted for 491 listings. The dirty worker accounted for all
251 status reads. A sweep comes in a burst, so the next minute can differ. Neither repeated
process walks nor pane captures warrant a change at this frequency. The instrumented bridge went from
85.0 to 86.4 MiB RSS and used 4.48 CPU seconds, its children 7.70 and tmux 1.73.
The sampler used 0.43. No stale reads, refused hooks, missing probe targets or foreign writes.

## Discovery, checkout and correctness

- **PR 589.** The older PR 578 reading put 31.0 s of a 32.7 s median merge wait in
  discovery. The offline tests in `plugins/worktree/tests/test_open_look.py` exercise
  five interim looks per minute while watched. A changed list asks for a refresh.
  A 304 reuses the tag, refusal restores the minute watch, and Retry-After holds it.
  The ten-second interval describes the schedule. Network latency remains unmeasured. No evidence
  here for spending more calls.
- **PRs 599 and 604.** Local checkout including the repository guard took
  97.80 / 101.81 ms. This covers 120 synthetic files and excludes bootstrap and focus.
  `plugins/worktree/tests/test_state_reuse.py` checks four readers against invalidation
  and cached against fresh overlays. A listing overtaken by invalidation cannot refill
  the cache. `ui/tests/unit/rack-http-transport-island.test.ts` covers a late listing,
  manual selection, failed creation and the old peer's one-second poll. Keep the guards.
- **PRs 582 and 596.** Each trial skipped the plan event and raced a conditional read
  with a push. Either complete answer was legal during the write. The next snapshot
  had to advance its count and the old validator had to return the new title on the
  correct path. Separately, `bridge/tests/test_events.py` covers queue overflow and
  `ui/tests/unit/change-hints.test.ts` covers late hints, lost hints and new epochs.
- **PR 607.** `bridge/tests/test_tmux_reader.py` checks a single ordinary listing,
  fallback for missing client information, descriptor isolation, timeout and missing
  tmux. A failed listing cannot prove that all sessions ended.
