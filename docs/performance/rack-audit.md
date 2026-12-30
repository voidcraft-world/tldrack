# What still costs time on a busy Mac

Long, unindexed chat histories accounted for the largest memory difference in the synthetic
tests. A full plan mirror also made updates more expensive. Keep the four
page refreshes concurrent. Staging the reads produced no reliable win.

S28 handles the bridge's frequent Git, ps and capture-pane launches and the temporary
file on terminal attach. These are outside the three comparisons here.

## Replay

```sh
python3 scripts/speed.py --machine macos-arm64-12c --tldrack "uv run --project $PWD/bridge tldrack" --runs 5 --case audit
```

Both sides ran the product at `f4275e86` (same product as `d40ed26c`) on mains with low power off,
Chrome 159.0.8154.113, 1600 × 1000. Each of five fresh sealed racks held 50 busy rows,
250 linked worktrees, 40 plans, an open LEAD and a running playbook. The registry verifies
the checkout, built page and server and keeps raw results private. No live rack measurements,
upstream requests or remote jobs.

Each trial reverses the preceding trial's order of control, identical repeat and isolation.
Compare medians within a trial. A signal requires lower values in at least four pairs and a median saving above
the p95 absolute difference between the two controls. The table pools p50 / p95 per side.
Savings and noise use five paired values. The primary measures are chat and mirror
RSS growth and time to a parsed snapshot. Timings are milliseconds unless marked.

| Question | Control | Repeat | Isolation | Median saving | Noise | Lower |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Search RSS (MiB) | 342.83 / 342.84 | 342.84 / 342.86 | 12.55 / 12.56 | 330.28 | 0.03 | 5/5 |
| Second scan CPU | 6.75 / 8.74 | 6.58 / 7.84 | 440.71 / 565.71 | -433.96 | 2.35 | 0/5 |
| Mirror after load (MiB) | 39.33 / 39.34 | 39.33 / 39.34 | 7.91 / 7.92 | 31.44 | 0.01 | 5/5 |
| Mirror after writes (MiB) | 85.56 / 85.71 | 85.69 / 85.85 | 12.06 / 12.14 | 73.44 | 1.31 | 5/5 |
| One update CPU | 50.08 / 64.19 | 47.05 / 56.61 | 10.71 / 13.40 | 39.75 | 13.17 | 5/5 |
| One update wall time | 60.36 / 82.82 | 58.57 / 99.01 | 11.27 / 14.77 | 48.25 | 13.51 | 5/5 |
| Index size (MiB) | 10.71 / 10.71 | 10.71 / 10.71 | 2.14 / 2.14 | 8.57 | 0.00 | 5/5 |
| Parsed snapshot | 20.30 / 34.83 | 20.75 / 41.76 | 14.25 / 25.02 | 5.95 | 8.48 | 5/5 |
| All four reads | 21.80 / 36.40 | 22.35 / 46.77 | 32.55 / 55.37 | -9.00 | 9.50 | 0/5 |
| Before request | 0.50 / 1.10 | 0.50 / 1.31 | 0.45 / 0.70 | 0.10 | 0.18 | 3/5 |
| Body transfer | 0.20 / 0.50 | 0.20 / 1.11 | 0.20 / 0.40 | 0.00 | 0.25 | 1/5 |

Each trial has 20 browser samples and three plan updates per arm. Memory and checkout
have one sample per arm or trial. Treat the p95 of sparse measures as descriptive only.
The page replay, including browser startup, used 272.39 / 293.43 ms of bridge CPU per second
and 78.41 / 83.23 MiB peak sampled bridge RSS (p50 / p95). Sampling cost
9.79 / 10.69 ms CPU/s. Helpers ran one at a time in fresh Python processes, followed by
a Node driver and headless Chrome. No process stays on.
All five trials passed with zero foreign writes, refused hooks or late bursts.
They took 355 s total, including fixture setup and a wait to start Chrome. An earlier
attempt exceeded the driver timeout. That block contributed no samples.

## Ranked findings

1. **Retained search text.** Bridge RSS grew by about 1.5 MiB in a separate one-minute mutation replay.
   A fresh process using the bridge's `LiveTails.messages` grew by 342.83 MiB with
   50 unindexed histories of 320 messages × 8 KiB, about 125 MiB of ASCII text. Each path
   gets a separate fold, even with identical synthetic bytes. The cache keeps original and
   lowercased text plus Python allocation overhead. Entries can outlive the search box.
   An empty query never reaches the bridge. Another search trims absent rows and a changed
   ledger offset rebuilds the entry. This can account for a large gap **if** a search
   covered long unindexed histories. It establishes neither a leak over days nor the cause
   of any particular bridge's RSS.

   **Follow-up** in `bridge/tldrack/ledger/rack_search.py` — rerun the command above,
   watching `tail_rss` and `tail_cpu`. Try a total byte budget on retained folds,
   keeping the current search window and re-reading evicted rows. Dropping every row
   immediately saved 330.28 MiB but cost 433.96 ms more CPU on the second scan
   of the same 16,000 messages. Treat 330.28 MiB as an upper bound for this workload.
   Compare hits, partial lines, concurrent searches and an index advance before shipping.

   **Changed on 2026-12-29.** The text goes 45 s after the last search, and lies in mapped memory, because
   dropping the message strings alone gave the system almost nothing back. Owned by
   `bridge/tldrack/ledger/rack_search.py` — see the note there. The readings above are from before.

2. **Plan mirror.** The store keeps up to 200 plans. For 200 ordinary 24-step plans
   compared with 40, the extra RSS was 31.44 MiB after loading and 73.44 MiB
   after three updates. These numbers include allocator effects. Neither measurement
   explains hundreds of MiB by itself at this plan size.

   One title update rewrote a 10.71 MiB index instead of 2.14 MiB and took
   48.25 ms longer. Each helper loaded an invented index, updated the same plan
   three times through `PlanStore.put` and verified the count and last title by reopening
   the store. Only the number of untouched rows varied. The difference estimates the
   cost of a larger library. No change to the retention limit is proposed.

   **Follow-up** in `bridge/tldrack/plans.py` — try storing each changed body separately
   from a small index. Rerun the command above with the same 200 plans, watching
   `mirror_wall` and `mirror_cpu`. This adds file reads on restart and needs a safe
   transition for existing indexes. Keep follower moves, completion marks, write
   failures and recovery consistent across a crash. The measured size difference is
   an upper bound on avoidable writes for the 160 extra plans.

3. **Page return.** Chrome replayed the reads from
   `ui/src/agent-rack/rack-http-transport.ts` on a visible PLAYBOOKS page during hook
   bursts. The control starts snapshot, LEAD, conditional plan list and conditional
   worktree state together. Waiting for a parsed snapshot before the other three
   reduced the snapshot median by 5.95 ms but added 9.00 ms to the full wait.
   Both differences fell inside the noise bounds. The earlier five-pair page replay
   also favored concurrent reads overall (7.60 ms faster against 2.33 ms noise).
   The exact benefit under load is inconclusive. The before-request interval includes connect and scheduling.
   Transfer is first to last byte. Neither accounts for most of the wait. Drop staging
   and protocol changes. This measured request contention, without timing tab activation
   or paint.

## Independent bridge replay

One separate 62.7 s window used the `speed_bridge.py` mutation replay after the first
sweep, with hook bursts and the event stream open. The instrumented bridge went from
85.0 to 86.4 MiB RSS and used 4.48 CPU seconds, its children 7.70 and tmux 1.73.
The sampler used 0.43. No stale reads, refused hooks, missing probe targets or foreign writes.
This run exercised ordinary mutations without searching chat or filling the mirror.

## Discovery, checkout and correctness

- **PR 589.** The older PR 578 reading put 31.0 s of a 32.7 s median merge wait in
  discovery. The offline tests in `plugins/worktree/tests/test_open_look.py` exercise
  five interim looks per minute while watched. A changed list asks for a refresh.
  A 304 reuses the tag, refusal restores the minute watch, and Retry-After holds it.
  The ten-second interval describes the schedule. Network latency remains unmeasured. No evidence
  here for spending more calls.
- **PRs 599 and 604.** Local checkout including the repository guard took
  119.23 / 235.89 ms. This covers 120 synthetic files and excludes bootstrap and focus.
  `plugins/worktree/tests/test_state_reuse.py` checks four readers against invalidation
  and cached against fresh overlays. A listing overtaken by invalidation cannot refill
  the cache. `ui/tests/unit/rack-http-transport-island.test.ts` covers a late listing,
  manual selection, failed creation and the old peer's one-second poll. Keep the guards.
- **PRs 582 and 596.** Each trial skipped the plan event and raced a conditional read
  with a push. Either complete answer was legal during the write. The next snapshot
  had to advance its count and the old validator had to return the new title on the
  correct path. Separately, `bridge/tests/test_events.py` covers queue overflow and
  `ui/tests/unit/change-hints.test.ts` covers late hints, lost hints and new epochs.
