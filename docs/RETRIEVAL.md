# Search the rack

Start with the source that owns the answer. A result shows where to look and what matched.
Read the cited record or current file before acting. A search result never grants approval.

| Question | Command |
|---|---|
| What did we try in this project? | `tldrack map search 'terminal reconnect' --budget 1200` |
| Which choices are recorded? | `tldrack map ask 'What did we decide about phone access?'` |
| Where is this function declared? | `tldrack code search match_near --definition` |
| What did this run save? | `tldrack memory search 'flaky tests' --scope run` |
| Which conversation mentioned this? | `tldrack ledger recall 'stale response' --budget 800` |
| Where did agents use the most tools? | `tldrack ledger ask 'Which sessions made the most tool calls?'` |

## Reading the results

The default budget is 2,048 UTF-8 bytes. Set `--budget` from 384 to 16,384. The limit includes citations,
headings and newlines. A long quotation can be shortened. Increase the budget if the first citation cannot fit.
This counts bytes. Actual token use depends on the model.

Search splits identifiers into words, takes up to 16 distinct terms and allows partial matches.
All the literal terms together come first. Then come matches on more terms, with extra weight for exact words.
SQLite FTS5 ranks ties by BM25 with more weight on titles. Without FTS5, ties keep the input order.
A **related** hit used a local word group, such as “flaky” and “intermittent”.
A **context** hint shares at least two words repeatedly associated with the topic in the visible material.
Both can be wrong. Add `--literal` to turn off both expansions. This still matches individual words.
The word groups and scoring rules live in [retrieval.py](../bridge/tldrack/retrieval.py).
No model is downloaded. Ranking runs in memory and creates no persistent search database.

## Project and memory

In a rack pane, [Project map](PROJECT_MAP.md) must be on and the repository enrolled.
Use `--kind decision`, `--kind result` or `--kind idea` on `map search` to narrow the results.
`map ask` recognizes “What did we decide about …?” and “Which” or “How many” followed by decisions,
results, changes or ideas and a topic. Other phrasings search for the words in the question.

Counts describe matching records in the same visible window as `map near`. Up to 20 records return.
A decision may still be open. A result names its proof type, which can be a claim.
A confirmed contradiction points to the other record. No matches leaves the question open.
Keep using `map near PATH` for nearby assignments and checks.

`memory search` needs Shared memory. It reads a single scope, `rack` by default, or `run` or `session`.
Use `--prefix observations/` to limit the keys. A citation names the key and revision.
Reread it with `memory get` in that scope before updating it.

## Conversation history

Ledger commands read the existing local ledger directly. They can span projects.
`ledger recall` considers up to 500 recent indexed human and agent messages from main transcripts.
With FTS5 it selects matching passages first. Without FTS5 it considers the start of each recent message.
Use `--session ID` for one conversation. Citations include the file number and message sequence.
For a verbatim substring use the rack's conversation search.

`ledger ask` ranks up to 20 main transcripts with positive recorded counts of turns, tool calls, interruptions,
compactions, input tokens or output tokens. A resumed session can have several files. Missing files are skipped.
The command rejects unsupported questions. Neither command opens the raw archive or sends history to a provider.

## Code and references

On **Code**, use **Code and docs** to search across the saved repository, then select a hit to open its line.
**Definitions only** looks for common declaration forms. The existing file filter narrows the drawing separately.
Refresh after staging new files. A file may have changed since the lookup.

The CLI uses the current checkout's Git index and tracked working changes. It reads the actual file again, so a
deleted file drops out and a linked checkout's edits stay local. The scan covers common source and documentation
extensions and skips hidden paths, symlinks and common generated directories. It reads up to 250 candidate files,
16 million characters (approximately), and 1,500 matching lines. Files over 2 MiB and lines over 2,000 characters
are skipped. Lookups use declaration patterns and word matches, so they cannot resolve every language or distinguish
two declarations with the same name.

To use a local reference, put a private file named `references.json` in the [config directory](../bridge/README.md#where-files-go).
The file must be owned by you with mode 0600. Each alias names a checkout on this machine, a full commit ID,
a license identifier and a use label. For example, replace the sample path and revision below with your own.

```json
{
  "garden": {
    "root": "/path/to/garden",
    "commit": "0123456789abcdef0123456789abcdef01234567",
    "license": "MIT",
    "use": "ideas"
  }
}
```

Run `tldrack code search 'fold_leaf' --reference garden`. The search reads objects at that commit.
The citation includes the pin, license and use label. Both `ideas` and `reuse` show excerpts.
Use `ideas` for conceptual study only. The label records your instruction and cannot establish reuse rights.

Only `code search --xerj-index NAME` contacts an existing Xerj service. It sends the query to a single index on
loopback port 9200, over HTTP without credentials. Use it only with a trusted local endpoint that accepts that request.
It accepts path hints to prioritize local candidates. All displayed text comes from the checkout.
Failure falls back to local search. No reference lookup, web page, history or map read uses that connection.
The rack never installs, configures or starts Xerj.

## Compare lesson matches offline

After reviewing a lesson backtest and exporting choices, run
`uv run --project bridge python scripts/lesson_backtest.py related --choices choices.json`
with the same `--name` and `--folder` as the backtest.
This counts rule matches and lists up to one additional related candidate per later step.
It only considers supported, kept lessons from the same repository. The output includes step and lesson IDs
for manual checks. A candidate has no measured benefit yet. The experiment sends nothing, changes no assignments
and leaves live worker briefs alone.
