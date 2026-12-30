# What the speed-ups changed on a busy rack

One table, measured on 2026-12-29 on one Mac. The old product and the new one ran in turn, five rounds, under one harness.

- **Largest win for a single wait:** a merged pull request shows after 5 s instead of 37 s.
- **Largest win at the keyboard:** a press on an agent shows its screen after 115 ms instead of 348 ms, and the terminal of a freshly
  opened rack is there after 349 ms instead of 695 ms. A LEAD's question shows after 52 ms instead of 2.1 s.
- **Largest wait that is left:** the same merged pull request, 5.3 s at p50 and 9.5 s at p95. Of what is not a question to GitHub: the 3D view
  (599 ms), a turn's end on a quiet rack (558 ms) and a new worktree (462 ms).
- **Not shown to be faster:** a new agent, a new worktree, the rows of a freshly opened rack, PLAYBOOKS' first card, and the bridge's CPU with
  its commands. Their numbers moved less than the same product moves by itself.
- **Worse:** the 3D view comes 0.11 s later, and the rack is sent more frames, reads more often and starts more `gh` commands.

## The table

Before: `555881c7c0f7`. After: `3ea250170ab5`, whose bridge, plugins, schemas and page are those of main at `92710971`.<br>macos-arm64-12c, 5 rounds in turn, started 2026-12-30 04:56 UTC. Tabs: the rack in front with PLAYBOOKS behind it, 3D view on.

| What is waited for | Before p50 / p95 | After p50 / p95 | Change | % | Noise | Better in | Verdict | PR |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |
| **Agents and terminals** | | | | | | | | |
| Switch to an agent, first time: its screen, ms | 348 / 433 | 115 / 149 | -235 | -67 % | 50.6 | 5 of 5 | better | #593, #611 |
| … first key it reads, ms | 291 / 371 | 90.5 / 118 | -215 | -69 % | 50.0 | 5 of 5 | better | #593, #611 |
| Switch back to it: its screen, ms | 285 / 366 | 131 / 166 | -152 | -55 % | 35.7 | 5 of 5 | better | #593, #611 |
| … first key it reads, ms | 227 / 280 | 99.9 / 135 | -115 | -56 % | 44.9 | 5 of 5 | better | #593, #611 |
| New agent HERE: its screen, ms | 332 / 542* | 249 / 423* | -107 | -30 % | 198 | 5 of 5 | inconclusive | #592, #593, #611 |
| … first key it reads, ms | 284 / 460* | 216 / 390* | -83.0 | -29 % | 171 | 4 of 5 | inconclusive | #592, #593, #611 |
| … presses that end on another agent, % | 33.3 / 60.0* | 0.0 / 0.0* | -33.3 | n/a | 66.7 | 3 of 5 | inconclusive | #592, #601 |
| New worktree: its screen, ms | 531 / 940* | 462 / 782* | -16.6 | -3 % | 231 | 3 of 5 | inconclusive | #599, #593, #611 |
| … first key it reads, ms | 452 / 887* | 435 / 755* | 4.2 | +1 % | 223 | 2 of 5 | inconclusive | #599, #593, #611 |
| **The page** | | | | | | | | |
| Open the rack: every row, ms | 206 / 263* | 169 / 212* | -27.1 | -14 % | 39.2 | 5 of 5 | inconclusive | #602 |
| … its terminal, ms | 695 / 783* | 349 / 427* | -343 | -49 % | 92.1 | 5 of 5 | better | #602, #611 |
| … the 3D view, ms | 509 / 562* | 599 / 684* | 113 | +24 % | 94.4 | 0 of 5 | worse | #602 |
| Open PLANS: the whole list, ms | 125 / 160* | 49.8 / 69.2* | -66.6 | -55 % | 18.2 | 5 of 5 | better | #594, #596 |
| Open PLAYBOOKS: its first card, ms | 96.3 / 120* | 82.0 / 147* | -16.8 | -17 % | 48.6 | 3 of 5 | inconclusive | #608 |
| Type: a key to its character, ms | 46.5 / 59.8 | 39.1 / 50.0 | -8.4 | -18 % | 4.3 | 4 of 5 | better | #584, #595, #605 |
| Scroll the rows: between two frames, ms | 16.7 / 16.8 | 16.7 / 16.8 | 0 | +0 % | 0.0 | 0 of 5 | unchanged | #584, #595, #605 |
| Scroll a terminal: a turn to its text, ms | 77.1 / 85.6 | 60.3 / 67.3 | -17.0 | -22 % | 3.5 | 5 of 5 | better | #584, #595, #605 |
| Main thread, rack in front, ms/s | 256 / 265* | 115 / 121* | -144 | -54 % | 20.5 | 5 of 5 | better | #584, #595, #605 |
| Main thread, PLAYBOOKS in front, ms/s | 133 / 151* | 46.4 / 50.9* | -82.4 | -63 % | 20.7 | 5 of 5 | better | #608 |
| GPU process, rack in front, ms/s | 93.4 / 99.2* | 69.5 / 73.3* | -23.9 | -26 % | 11.5 | 5 of 5 | better | #584 |
| Chrome's memory, MB | 1,096 / 1,141* | 1,017 / 1,021* | -78.7 | -7 % | 61.1 | 5 of 5 | better | none |
| **News on the rack** | | | | | | | | |
| A turn ends, busy rack, ms | 240 / 397 | 187 / 265 | -49.7 | -21 % | 43.0 | 5 of 5 | better | #597 |
| A turn ends, quiet rack, ms | 1,555 / 2,723 | 558 / 579 | -737 | -57 % | 724 | 5 of 5 | better | #597 |
| A plan changes, ms | 2,593 / 4,150 | 256 / 725 | -2,299 | -90 % | 756 | 5 of 5 | better | #582, #596 |
| A LEAD asks, ms | 2,068 / 3,873 | 52.2 / 84.6 | -1,844 | -97 % | 664 | 5 of 5 | better | #603 |
| A playbook step is done, ms | 468 / 964 | 36.0 / 58.1 | -462 | -93 % | 208 | 5 of 5 | better | #608 |
| A pull request is merged, ms | 37,114 / 61,364 | 5,291 / 9,508 | -30,651 | -85 % | 2,823 | 5 of 5 | better | #589 |
| Frames pushed to the rack, /min | 410 / 419* | 479 / 480* | 69.2 | +17 % | 57.7 | 0 of 5 | worse | #607 |
| Reads by the rack, /min | 60.9 / 64.0* | 137 / 139* | 73.9 | +121 % | 3.9 | 0 of 5 | worse | #591, #596 |
| Reads by PLAYBOOKS, /min | 149 / 150* | 61.5 / 63.3* | -87.2 | -58 % | 5.0 | 5 of 5 | better | #608 |
| Data to the rack, unpacked, KB/min | 57,319 / 59,416* | 30,657 / 30,749* | -26,640 | -46 % | 2,642 | 5 of 5 | better | #591, #596 |
| Data to PLAYBOOKS, unpacked, KB/min | 22,893 / 23,418* | 25,812 / 25,871* | 2,933 | +13 % | 3,075 | 0 of 5 | inconclusive | #608 |
| **The bridge, one busy minute** | | | | | | | | |
| CPU, with its commands and tmux, ms/s | 337 / 388* | 292 / 308* | -44.7 | -14 % | 67.0 | 5 of 5 | inconclusive | #588, #604, #607, #611 |
| … the bridge itself, ms/s | 114 / 134* | 68.0 / 83.8* | -42.9 | -39 % | 23.9 | 5 of 5 | better | #604, #607, #611 |
| … its commands, ms/s | 196 / 218* | 182 / 204* | -11.4 | -6 % | 35.8 | 4 of 5 | inconclusive | #588, #607, #611 |
| … tmux, ms/s | 29.6 / 36.6* | 32.1 / 40.8* | 2.5 | +8 % | 9.5 | 1 of 5 | inconclusive | #607 |
| Memory, MB | 93.8 / 94.7* | 91.3 / 93.6* | -2.2 | -2 % | 2.9 | 4 of 5 | unchanged | none |
| Commands started, /min | 1,490 / 1,510* | 1,096 / 1,547* | -249 | -19 % | 268 | 4 of 5 | inconclusive | #588, #607 |
| … git, /min | 274 / 276* | 294 / 739* | 64.3 | +28 % | 253 | 0 of 5 | inconclusive, p95 up | #588, #604 |
| … tmux, /min | 1,210 / 1,230* | 782 / 786* | -426 | -35 % | 129 | 5 of 5 | better | #607 |
| … ps, /min | 0.98 / 0.99* | 0.98 / 0.99* | -0.00 | -0 % | 0.01 | 3 of 5 | unchanged | none |
| … any other, /min | 3.9 / 4.0* | 20.8 / 24.4* | 16.9 | +430 % | 3.9 | 0 of 5 | worse | #589 |

`*` fewer than 20 samples a side: read the p95 as the worst of a few.
Load average as a run began: old 4 to 10, new 3 to 15.
Rounds made again: 0.
Wrong results, old: 0 stale, 0 misdirected, 58 wrong-pane, 4 lost press.
Wrong results, new: 0 stale, 0 misdirected, 0 wrong-pane, 0 lost press.

1 table, 4 groups, 5 paired runs, 42 rows (22 better, 12 inconclusive, 4 worse, 3 unchanged, 1 inconclusive, p95 up), 0 missing rows, 0 unresolved stale results

## How to read it

- **Before and after** pool every sample of the five runs. **Change** is the median of the five rounds' own changes.
- **Noise** is the control: the largest move of one product from one of its runs to its next. A row is `better` or `worse` only when its change is
  above that and at least 4 of 5 rounds agree. The rules are owned by `scripts/speed_compare.py`.
- **PR** names the changes that were to move the row. The table measures all of them together, so it does not say what one of them gave.
- The Mac was on mains, with low power mode off and in normal use. Chrome 159.0.8154.113, headless.

## What the rows do not say by themselves

- **A new agent could end on another one.** On the old page, 4 of 15 presses on HERE turned to the new agent and then back to the first row, and
  58 typed letters went to other sessions. On the new product it was 0 of 15 and 0. The bridge listed the new session all the while. The verdict
  is `inconclusive` because it comes and goes between runs of the old product. The times beside it are of the presses that landed.
- **A new worktree** is no faster as a rule. #599 removed a wait of up to a second that a launch meets only when it falls badly:
  it happened in 1 of 15 launches on the old side and in none of 15 on the new one.
- **More frames and reads** are the price of the news: a change is pushed or hinted and read at once, not at the next poll. The rack still gets 46 %
  less data.
- **`any other` command** is `gh`: the new product asks every ten seconds whether an open pull request changed (#589). Here a stand-in answered.
- **Git commands:** a look at all 250 trees starts 251 git commands, and a minute held one, two or three looks. That is the design: after a look
  the bridge rests for nine times what it took, and for 20 s at least. At 2 s a look they come every 25 s, at 5 s every 50 s. In a recording
  on a sealed rack all 10 repeats began because the rest was over, none because of the 37 merges in it. The runs above kept counts and no times, so
  for them this is inferred. The older product has the same rule. #612 starts git without a fork, which makes a look a fifth shorter,
  so more of them fit. They are needed: only a look finds an edited file. On a daily rack they leave out the trees that nothing touched for 30 minutes
  (#588), and here all are minutes old.
- **Memory** is the resident size after minutes, not days, and without a chat search. #613 is about that search and is not measured here.
- **A "finished" mark can be wrong for a moment** (#597): the page confirms a turn's end after half a second, so an agent that starts again just after
  that was shown as finished in between. No agent here did that, so 0 were seen in 120 turns a side. That is no measure of how often it happens.

## Checks

- **Against the raw samples:** a separate script that uses nothing of the harness rebuilt 312 values of the table, and compared the times of all
  changes with the log of each run. None differed.
- **Against the original control:** the bridge's own CPU on a busy rack was 112 and 108 ms/s in the two blocks of one product taken earlier that day,
  and moved by up to 20 from run to run. The old side here reads 114 and moves by up to 24. The other waits have no original control of five runs.
- **Faults:** one `--case freshness` run on the final product made 148 changes, 18 of them around a restart, a lost or dropped hint and a page in
  the background. 0 were stale, missing or on the wrong row, and the planted stale result was caught. **That run, of 2026-12-29, counts as failed:**
  it asked that changes fall evenly between two timed reads, and four of the five sources now arrive by a push or a hint. The rule was replaced
  the day after: a change is judged by the way it came in, and a source that no longer comes by its push or hint fails. One run under the new rule,
  on the product of 0.14.0, was whole: 148 changes, 0 stale, missing or on the wrong row, all three planted wrong results caught. With the hints kept from the
  pages, the same run failed for each of the four hinted sources.
- **Traces:** one `--case browser` run on the final product was whole, with 18 readable traces. With PLAYBOOKS behind it, the rack's main thread was busy
  for 131 ms/s while nobody touched it. That run also read a PLANS refresh at 1.5 s, which was not looked into.

## Limits

- **The agent is a stand-in.** It prints at once and runs nothing. A real CLI adds its own start to a new agent and a new worktree, and
  that is not in the table.
- **GitHub is a stand-in too,** and answers at once.
- **The browser is headless.** What a hidden tab does was told to the page, not caused by the browser.
- **One rack:** 50 rows, 250 linked worktrees, 40 plans, an open LEAD and a running playbook, on one machine.
- **One layout.** The flat rack and the rack without PLAYBOOKS were left out to keep the run near half an hour. It took 34 minutes.
- Also left out: a second load from the cache, the cards that open in the rack, and a refresh of PLANS.

## Replay

`<old>` is a clone at `555881c7c0f7` with `npm ci --ignore-scripts` run in its `ui/` and `schemas/`.

```sh
python3 scripts/speed.py --machine macos-arm64-12c --tldrack "uv run --project $PWD/bridge tldrack" --runs 5 --case waits --base <old>
python3 scripts/speed.py --machine macos-arm64-12c --tldrack "uv run --project $PWD/bridge tldrack" --runs 5 --case compare
```
