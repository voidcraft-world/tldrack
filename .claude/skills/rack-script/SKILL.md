---
name: rack-script
description: Use the rack's script runner (`tldrack run`) — EXPERIMENTAL and off by default — to make several rack calls in one Node script and get back only what they add up to. Use only when your prompt carries the line "Script runner (experimental, on for this session)", for a fan-out over sessions, workers or memory whose raw outputs you would otherwise read one by one. Skip it in every other session: there the runner refuses and prints nothing.
---

# Rack scripts — many rack calls, one small answer

**Experimental, optional and off by default.** The runner answers a session only while BOTH hold:

1. the operator's rack-wide switch: Settings → FEATURES → **Script runner** (`script_runner` in
   `bridge/tldrack/features.py`, off on every install);
2. the session's own opt-in, chosen when it was launched: **RUNNER** (a session) or **LEAD+RUNNER**
   (a LEAD) on the launch fork, Claude or Codex sessions. A LEAD's workers are never opted in: who may, and
   why, is owned by `bridge/tldrack/rack_script/trial.py`.

Both are read at every call, so neither can be assumed from an earlier turn. Your prompt says so when
both hold. Without that line, do not try the runner: it refuses with exit 3 and prints nothing.
Design and every limit's why: `bridge/tldrack/rack_script/` (the package docstring maps it) and
`bridge/CLAUDE.md` § `/snapshot`, `/events`, `/activity`.

## Why it exists

Every `tldrack …` call or bridge read you make puts its whole output in your context, including the parts
you only needed in order to get to the next call. A script makes those calls itself, in Node, and returns
only its result. The intermediate output stays on this machine: in the script's memory, in its scratch
directory and in the run's logs. Reach for it when three or more rack calls would each print more than you
keep; a single call is cheaper as itself.

## Find the API first

```bash
tldrack run --api
```

prints `rack.d.ts`, the one documented surface: every method a script holds, its types and its refusals
(`RackError.code`). Read it before the first script of a conversation; nothing outside it is reachable.
The groups: this session and the rack (`me`, `sessions`, `status`, `capture`, `wait`, `wait_any`), shared
memory (`rack.memory`, which refuses with code `off` unless Shared memory is on as well), checklists
(`rack.plan`), a LEAD's reads and tells (`rack.lead`), missions, a mounted plugin's GET routes, and
`scratch_dir`.

## Run a script

```bash
tldrack run FILE [ARGS…]            # a file, or
tldrack run - [ARGS…] <<'JS'        # a body on stdin
return (await rack.sessions()).length;
JS
```

- A script is a **body** that `return`s its result (`rack`, `args` and `scratch_dir` in scope; no static
  `import`, use `await import()`) or an **ES module** that `export default`s a value or a function of
  `{ rack, args, scratch_dir }`.
- What comes back is ONE JSON envelope: `outcome` (`ok`, `error`, `timeout`, `killed`), the `result`
  inline when it is at most 8 KiB, else `result_path` to read what you need from, and on a failure the
  error and the tail of stderr. Exit 0 is a run that returned; exit 1 one that did not.
- `--timeout` is whole seconds, default 100, under 600. Every wait inside is clamped to the time left.
- **Return what you need, trimmed.** The envelope is what enters your context; a script that returns
  every row it read has saved nothing. `console.log` goes to the run's log, not to you.

## Where it runs, and what it may do

`tldrack run` starts Node **in your own shell, as your user, with your environment and working
directory**. There is no sandbox: the script may read and write files and start processes exactly as
your Bash tool can, so hold it to the same rules as any command you run (house rule 1, a worker's
worktree, a LEAD's "never edit"). Only its RACK access is held to the API: every rack call goes through
one function in `rack.mjs`, checked against a closed table of routes, as your own pane.

Each run keeps `script.mjs`, `stdout.log`, `stderr.log` and its result under
`<state>/script-runs/<run id>/`, readable by this account only; the newest runs are kept, nothing is sent
off this machine. The bridge records each run's metadata and traces each rack call (the verb, its target
names, time, bytes and outcome, never a value). The operator watches both on the rack, under the session
list: **SCRIPT RUNS** (every run, live, and its timeline of calls) and **TRIAL** (the trial's two arms
compared, beside MEMORY). Assume the operator reads what your script did.

## One fan-out: which of my sessions need me

The sessions this one started, those waiting on an answer, and the last lines each shows. Without a
script that is one `/snapshot` read plus one capture per session, all of it in your context; with one it
is a short list.

```bash
tldrack run - <<'JS'
const me = await rack.me();
const mine = (await rack.sessions()).filter((row) => row.live && row.parent && row.parent === me?.lineage);
const waiting = mine.filter((row) => row.state === 'attention' || row.stuck);
const screens = await Promise.all(waiting.map((row) => rack.capture(row.name, 40)));
return {
    mine: mine.length,
    waiting: screens.map(({ session, lines }) => ({
        session,
        last: lines.map((line) => line.trimEnd()).filter(Boolean).slice(-3),
    })),
};
JS
```

It never waits, so it is safe in a LEAD too. To act on the answer, run the CLI as usual (or, as a LEAD,
`rack.lead.call('tell', …)` in a second script).

## As a LEAD

The LEAD skill's rules hold inside a script. **A LEAD never waits**: `rack.wait`, `rack.wait_any` and
`rack.lead.call('wait')` throw `lead_never_waits` at once, so a script cannot become a poll. Your one
background `tldrack lead wait` stays your wake. What a LEAD may do in a script:

- **reads**: `rack.lead.workers()` (your run's steps joined with their live rows), `rack.lead.state()`,
  `rack.lead.call('peek', { step })`, `rack.lead.call('receipt', { tell })`, `rack.lead.call('question', { question })`,
  `rack.lead.call('whoami')`;
- **tells**: `rack.lead.call('tell', { step, text })`, receipted like `tldrack lead tell`.

Everything else (`lead status`, which marks news read, `spawn`, `merge`, `close`, `escalate`, `hold`,
`end`, `wait`) stays in `tldrack lead`. Your key never reaches the script: `tldrack run` relays the LEAD
calls and adds it itself. A LEAD never edits, so feed scripts on stdin, never by writing a file.

The worker sweep, on a wake, after `tldrack lead status`:

```bash
tldrack run - <<'JS'
const open = (await rack.lead.workers()).filter((w) => !['closed', 'abandoned'].includes(w.state));
const quiet = open.filter((w) => w.row && (w.row.state === 'attention' || w.row.stuck));
const peeks = await Promise.all(quiet.map((w) => rack.lead.call('peek', { step: w.step_id })));
return {
    open: open.map((w) => ({ step: w.step_id, state: w.state, row: w.row?.state ?? null, ci: w.ci, pr: w.pr_url, context_left: w.row?.context_left ?? null })),
    quiet: peeks.map((p) => ({ step: p.step, said: String(p.evidence ?? '').slice(-600) })),
};
JS
```

Then act on NEXT as always, keep your background wait armed, and end your turn.
