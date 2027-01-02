# Measuring routine LEAD choices

Use shadow mode to see how often the first action proposed by `lead advance` agrees with what
a lead actually does after a merge. It starts off. The lead still receives every normal wake and
makes every decision. No extra model call, worker, plan update or PR action comes from measuring.

## Run a trial

In the lead's shell, use `tldrack lead whoami` to find the run id. Replace `RUN` with that exact id.

```sh
tldrack lead shadow start RUN
tldrack lead shadow --json
```

Continue using normal background waits or pane wakes and `tldrack lead status`. Use the regular
commands to act on NEXT. Previewing `tldrack lead advance` is fine. Stop measuring before applying
a batch or arming a wait with `--advance`.

```sh
tldrack lead shadow stop RUN
tldrack lead shadow
```

Only that run's lead can start or stop its observation. Starting twice keeps any open comparison.
News already present at start is excluded. Ending the run or restarting the bridge stops observation.
A lead can read the rack's cumulative counters with `tldrack lead shadow report --json`.
Take readings before and after the trial and subtract them for a window. Other participating runs
contribute to the same totals.

## Read the results

The bridge samples a merge before handing it to a background wait or marking the waking events
shown by status. A group of PRs in one wake counts once. Status following a wait does not count
that wake again. A wake containing other kinds of news can stop the proposal.

| Counter | Meaning |
|---|---|
| `merge_wakes` | All sampled batches with merge news. Equals `eligible` plus `stopped`. |
| `stopped` and `stop_reasons` | No routine action was proposed. The breakdown uses fixed categories such as `other_news`, `review` and `plan_gate`. |
| `eligible` | Wakes with a proposal. Equals `matched` + `diverged` + `no_action` + `pending`. |
| `matched` | The first successful lead action used the proposed verb and step, without an override. |
| `diverged` | The lead took a different action first. Reads, worker calls and refused requests never settle a comparison. |
| `no_action` | The lead reached another wake, re-armed, stopped observing, ended the run or lost the bridge before an action was recorded. |
| `pending` | A comparison still awaits the first action. |
| `recording_errors` | Errors since the last bridge start. Treat results as incomplete if this rises. |

For example, with 20 wakes, 12 eligible, 9 matched, 2 diverged and 1 without action, 9 of 20
wakes agreed with the proposal. Counting only the 11 turns where someone acted would hide most
of the stops. Review the most common stops before deciding whether to enable automatic batches.

For matched choices, `matched_status_bytes` sums the first status text's UTF-8 size, zero if the lead
acted without reading status. It measures the plain-text rendition even for a JSON read.
`matched_elapsed_ms` sums the time from preview to action completion, including pauses and the
action itself. These are workload indicators. They cannot establish saved time, tokens or cost.
An agreement on the first choice also tells you nothing about later choices in a batch.

Only fixed counters are written to `lead_shadow_counts` in the local rack database. The run opt-in,
cursor and pending choice live in memory. The measurement stores no transcript, question, plan,
PR address or individual observation. Normal LEAD history is unchanged.
