# Rehearse parallel changes

Two workers can each have a green PR and still conflict. Rehearsal tries the local commits together against
one pinned base. A conflict leaves that branch out of the trial so the remaining branches can still be checked.
No worker's checkout, branch, stash, plan or PR changes. To inspect two branches without a rack, run this
inside a checkout with Git 2.38 or later.

```sh
git fetch origin main
tldrack lead rehearse feat/layout feat/parser
```

The base defaults to the local `origin/main`, falling back to local `main` if the tracking ref is missing.
Use `--base integration` to change it. Local branch names only. A rehearsal never fetches. Refresh refs first.
It sees committed tips, including unpushed commits. Uncommitted work and changes only on a remote are invisible.
The limit is 24 distinct branches. A missing branch fails the run.

## During a LEAD run

Omit branch names to use the current run's repository, origin tracking base and change steps. Reports,
pending or failed starts, abandoned steps, out-of-scope work and verified merges are excluded. A closed worker
with an unmerged PR can still conflict. The lead needs its regular key and an updated bridge.

```sh
tldrack lead rehearse --json
tldrack lead rehearse --watch --notify
```

The first command takes one reading. The second follows this run on the rack event stream, including
heartbeats. Start one watcher in the background. It is independent of `lead wait` and never consumes news.
Use Ctrl+C to stop. A bridge disconnect ends the watcher. Watch mode never executes tests. It recalculates when the pinned batch changes.
Omit `--notify` for a report only. Explicit branch lists cannot send messages.

Notices go through the existing receipted tell route. Active workers on both sides learn about a conflict.
A combined test failure goes to participants with attribution marked unknown. The notice leaves test output
out and quotes only approved paths. A held run or parked worker receives nothing. A watcher suppresses repeated notices until they change or resolve. Rehearsals grant no
permission to fix another worker's branch. Pick one owner for a shared edit, then rehearse the new commits.

## Read the result

- **Clean order** lists a sequence actually tried, favoring changes that touch fewer shared files. It is
  one possible order. It does not check approvals, CI, product dependencies or the remote merge queue.
- **Included** means this commit is already reachable from the base or an earlier change.
- **Conflict** lists the paths. A conflict against the base alone means the worker needs the latest base.
  A named peer means a pairwise replay reproduced a conflict. A combined conflict can require several branches.
- **Stale** means a ref or the selected run changed while checking. Discard that result.
- `--json` includes full revisions, paths, peer comparisons and separate whitespace and test results.
  Watch mode emits one JSON object per changed batch. Single runs exit nonzero on conflict, failed checks,
  missing input or stale results. With no conflicts, the default check is Git's whitespace check.

## Run affected tests

```sh
tldrack lead rehearse --affected --timeout 600
```

Use `--affected` only with trusted branches. It executes code from the combined tree with your user permissions.
A temporary checkout isolates Git state. It is **not a security sandbox**. Dependency setup can use the network.
The default time limit is 20 minutes. The CLI keeps a short local log tail for the report. No tests run on a partial merge. Missing adapters, errors
and timeouts are reported separately from a pass. A test run with no matches says so.

The adapter is `scripts/rehearsal_tests.py`, run with Python in isolated mode from a detached checkout.
It receives the base commit as its sole argument and `TLDRACK_REHEARSAL_ROOT` as the absolute directory.
Exit 0 for success, 3 when no tests apply, any other status for failure. In this repository the adapter selects
unit suites using CI's project readers, Python dependency exclusions and parallel test splits, plus changed root tests and matching script tests. CI still owns browser
journeys, releases and the rest of its matrix.
