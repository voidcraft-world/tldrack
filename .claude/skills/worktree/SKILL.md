---
name: worktree
description: Create a rack-managed git worktree for this session, a parallel agent or an isolated subagent. Use for a repository change, “work in a worktree”, “parallelize this”, “spin up an agent on a branch” or “/worktree <name>”. Keep the rack’s configured root so PR and CLEAN work. Skip for plain branch switching.
---

# Worktree

## Managed worktrees

Use `wt` (`plugins/worktree/scripts/wt` in the TLDRack checkout) from the target repository.
Keep the bridge’s configured `WORKTREE_ROOT` (default `~/worktrees`). Never override it for one
command to use a writable temporary directory. The rack can see an outside checkout in Git
but excludes it from **PR** and **CLEAN**.

1. Check `wt path <branch>`. If a sandbox blocks creation or later writes, request permission
   for the same managed path. If denied, report the blocker and leave the checkout in place.
2. Run `wt create <branch>` and `cd` to the printed path. Use that working directory for later
   commands too.
3. Before editing, verify `git rev-parse --show-toplevel` matches `wt path <branch>`.
   With a live rack, also check `GET /plugin/worktree/state?repo=<key>` on its status port
   (key from `GET /plugin/worktree/repos`). Match branch and path in `worktrees`.
   `worktree_paths` also includes unmanaged trees. If the row is missing, check the repository
   and `root` before proceeding. For a rack session, confirm its `/snapshot` row points to
   the tree via `cwd` or `work_tree` after the next hook. Leave existing trees in place.

`$ARGUMENTS` takes `<branch> [prompt…]`. For `feat/foo` the slug is `feat-foo`.

## What the repository adds, if anything

- `.tldrack/bootstrap.sh` runs after a worktree is created (link dependency directories, write an env
  file), **only once pinned**: `wt trust` shows it and its sha256, `wt trust <sha256>` pins exactly
  those bytes. Unpinned or absent, nothing runs, and the row says so.
- `.tldrack/worktree.json` sets the base branch and directories to leave out (`sparse_exclude`).

## 1. Isolate THIS session

- Use the managed steps above. Claude Code can substitute `EnterWorktree({ name: "<branch>" })`
  for creation when `.claude/settings.json` uses `wt hook-create` and `wt hook-remove`
  (see `plugins/worktree/README.md` § `wt`).
- Report three lines: the branch, the path (`wt path <branch>`), and the tmux name `wt-<slug>`
  (`wt session <branch>`). If this session is inside a tmux pane the rack already lists, say the
  rack shows it on its island after the next hook event (the bridge reads `cwd` from the hooks).
- Finishing: a worktree's work is done when its pull request is open. Once it is finished and checked, commit,
  push and run `gh pr create` yourself, with a title and body that say what changed and how you checked it, and
  close with the link. Do not wait to be asked. Leave it only if the user or the repository said to, and say so.
- Leaving: `ExitWorktree({ action: "keep" })` keeps the tree, for the PR's review and the rack's CLEAN. `"remove"`
  runs the `WorktreeRemove` hook when it is installed, which deletes the worktree, and the branch
  only if merged. Claude Code cannot verify a hook-created worktree's state itself, so `remove`
  needs `discard_changes: true` even on a clean tree: check `git status` first, and never remove on
  the user's behalf.

## 2. Spawn a PARALLEL agent

- Bridge up? `curl -s -m 2 localhost:7682/plugin/worktree/state` answers JSON.
  - Yes: `curl -s -X POST localhost:7682/plugin/worktree/create -H 'Content-Type: application/json'
    -d '{"branch":"<branch>","prompt":"<prompt>"}'`. It returns `202`; poll `/state` until the row
    leaves `creating` (steps `worktree → bootstrap → session → prompt`). The rack draws the same
    ladder. When spawning from another rack session, include `"parent_session":"<caller>"`
    in the JSON body. Resolve the caller with `tmux display-message -p -t "$TMUX_PANE" '#{session_name}'`
    in the launching agent's shell; omit it outside tmux. Never use a name prefix or cwd to infer ancestry.
    The prompt is TYPED into the new agent, one line, ≤ 2000 chars.
  - No: `wt create <branch>` prints the path. Start the agent in a session the rack recognises:
    `tmux new -d -s "$(wt session <branch>)" -c "$(wt path <branch>)" claude`, then tell the user
    the session name.
- Report the session name `wt-<slug>` and that the rack row is attach-only (`attach:`, the
  invariant in the plugin's README); `PR` on that row commits, pushes and opens the pull request.

## 3. Fan out subagents

The work splits into independent pieces this session should run itself.

- `Agent({ …, isolation: "worktree" })` per piece. With the `WorktreeCreate` hook installed, each
  one lands under `~/worktrees/<repo>/agent-<id>`; a subagent that changed nothing is removed when it
  finishes, one with changes stays and shows in the harbor as an island until someone lands or
  removes it. Without the hook, use the managed CLI path above.

## 4. Hand the branch to Codex

The user wants Codex (not Claude) working the branch.

- From the rack: pick the **CODEX** LAUNCH chip (the profile with `"kind": "codex"` in
  `~/.config/tldrack/profiles.json`), then `+ WORKTREE`. `POST /create` takes that `profile` and
  spawns its CLI. The first-task prompt is NOT typed into Codex: its first launch in a new tree
  shows a trust list, and Enter would pick "trust, no approvals". The user types the task once Codex
  is up.
- From a shell: `wt create <branch>`, then
  `tmux new -d -s "$(wt session <branch>)" -c "$(wt path <branch>)" codex`: the same tree and the
  same `wt-<slug>` session, Codex in the pane.
- Codex reads `AGENTS.md`. Where a repository keeps it as a symlink to `CLAUDE.md`, a worktree
  branches from the base's HEAD, so a guide change reaches it only once COMMITTED.

## Rules that travel with every door

- **Never `git stash`, `checkout`, `reset` or `clean` in the main checkout.** Other agents' work may
  be live there, uncommitted.
- **If the repository's bootstrap LINKS dependency directories from the main checkout, `npm install`
  inside a worktree writes THROUGH the link** into main's `node_modules`. Fine for a source-only
  branch; wrong for one that changes dependencies: install into a real directory there instead.
- **Test only what you touched; never a whole suite.** Every worktree is one more agent on the same
  CPU.
- Leave cleanup to the operator. **CLEAN** becomes available after the work lands and the tree is clean. With automatic
  cleanup on, a finished idle tree goes by itself.
- The hook rejects `#1234`. Use the PR’s branch name.
