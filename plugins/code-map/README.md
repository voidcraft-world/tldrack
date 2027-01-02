# code-map/

A tldrack plugin behind the **Code** page (`code-map.html`): every file git tracks in a repository, drawn
by how many lines it has and coloured by language. Open a file from the page to read it.

**On by default**, and idle until the page asks. The repositories are the ones that hold a directory you
saved on Settings → Directories; there is nothing else to set.

```text
GET /plugin/code-map/repos                                  → {version, repos: [{id, name}]}
GET /plugin/code-map/state?repo=<id>[&refresh=1]            → {version, repo, name, branch, sha, files[], scan_ms}
GET /plugin/code-map/search?repo=<id>&q=<words>&mode=text|definition|semantic → {version, repo, rows[], cut, embedded?}
GET /plugin/code-map/file?repo=<id>&path=<rel>[&from&count] → {version, path, from, lines[], total_lines, truncated}
```

The shapes are `schemas/src/code-map.ts`. A file's `lines` is null when it is not text, or is over 4 MB.

[Code search](../../docs/RETRIEVAL.md#code-and-references) uses the host’s optional `code_lookup` function.

## What it can read

- A repository is named by an id from `/repos`, never by a path. Take its directory off Settings and it stops
  answering.
- `/file` reads only text that git tracks. An untracked file, a `.env`, an `.npmrc`, a link out of the
  repository: refused. `code_map/paths.py` owns the rules.
- It never writes, and its git calls take no lock an agent's commit could wait on.

## What counts as third-party

`node_modules` and build output are not tracked, so they never appear. A tracked `vendor/`, `generated/`,
`public/` or `dist/` counts as **Third-party** on the page, which is off until you press it:
`code_map/classify.py`.

## Tests

`uv run pytest`
