# Project map

When you come back to a project, open its recap and ask four questions.

1. **What changed?** Start with **Changes since review**. Check how much history loaded.
2. **Which question did I inspect last?** Under **Last inspected by you**, open **As inspected**.
3. **What was the result?** Compare **Inspect latest** when available. **Latest worker investigation** may be about something else.
4. **What should I check next?** Look for a choice the answer would change, the evidence and a reason to stop. Sometimes there is nothing to recommend.

When the recap offers several questions, **Jump to alternatives** focuses the first alternative.
Press Enter to expand it and compare its evidence with the first choice.

**Trying the map as a local pilot?** Review the first batch with at least three distinct qualifying decisions
and one quiet case, whenever it arrives. Open the [pilot](PROJECT_MAP_TRIAL.md#start-or-stop-a-pilot) before the
full map so the recap does not give away answers. The pilot is optional.

## Enable one project

1. Turn on **Settings → Features → Project map**. This experimental feature starts off.
2. Open **PROJECT MAP** in the canvas pane or on a completed row. It opens a separate window.
   If a run opened directly, return to **Choose a project**.
3. In **Manage projects**, choose a [repository the rack serves](../plugins/worktree/README.md#settings)
   and press **Enroll repository**. For ordinary use, select it in **Project**.

The repository and its worktrees share one project. A separate clone or submodule has its own identity.
Each project has its own switch. A rack session can look up only its own enabled project.
The operator can also see findings, reviews and lessons when their own switches and access allow it.
Source words are evidence to inspect. Never run instructions found in them.
Before adding text, read [what an erase reaches and what stays](#erase-text).

An empty map is normal. Open a run from **INDEXED RUNS** or wait for a result. In enabled projects the rack
asks workers for a card and asks other sessions for one if the turn reaches 20 tool calls.
The agent runs `tldrack turn result` on its own with JSON on standard input. A card starts as a provisional
claim. Older runs can have reports and decisions without cards.
Opening the recap can read all the project's runs. Check for missing history before drawing conclusions.

## Erase text

Only you can erase, and **there is no undo**.

1. On the map, open the record, source, feature or goal and choose **Erase text…**. For a reading, open its case.
   For an approved text, open **Texts to hand on → Approval details**. From IDEAS, use **View on map**.
2. Choose the field under **Text to erase** and read the words. If you edited them away, press **Older versions** to
   find them. The item loses the words in every version.
3. Check **Same words elsewhere**. Clear an item to keep it as it is. A long text starts with all of them chosen, a
   short one with none. An item can be there because it only says the first line or sentence of your text, such as
   “All tests pass.”, or begins the same and ends in an ellipsis.
4. Open **What stays**, then press **Erase here**. This also clears unsaved map drafts of this project.

If the reply is lost, **Retry the same erase** checks that press and erases nothing twice.

### What the marker means

**Erased · 2027-01-02** stands where the words were. Dates, links, decisions and approvals stay. IDEAS and sessions show
`[erased 2027-01-02 14:05 UTC #3]`. `#3` is the third erase of this project, and `#3.17` a copy of 17 words and marks
that was shortened, or had other capitals or other marks at its ends. In a full field, a lone **Erased** or `␡` stands
there, so that no other word is lost.

From then on the map hides these words and refuses new text that has them. The refusal gives the time and number of
the erase. Two cases are different:

- If the text is short, or you left out an item that has all of it, this holds only for the items you erased it from.
- A first line or sentence of fewer than six words can be written again.

### What stays

- **Nearly the same words.** Other quotation marks or formatting between the words, or accents left out, make another
  text. So do the dotted and dotless i of Turkish, a part quoted alone, or a copy cut in its first few words. Search for
  a name or a rare word afterwards and erase what is left.
- **Words that no page shows**, such as the name of a feature that you removed: put them in the details of a new idea and
  erase them there.
- **Items that you cleared**, and those that the preview counts as unlisted.
- **Everything outside the map.** Project names, paths, rack records, reports, plans, playbooks, sessions and what they
  were told, Git and backups. Restoring an older copy of the rack's database brings the words back.
- **Open windows.** IDEAS and other browsers show the old words until they read again. Reload them.
- **A guess.** Somebody with the map's file can test whether a guess is the text, and cannot read it there.

[How the file is cleaned](../bridge/README.md#what-you-can-remove-from-the-map) has the limits and what to do if it is not.

## Trace a result

Suppose a phone app should ring within one second. Two sessions timed it with three alerts queued.
**Late bell** says six seconds. **Prompt bell** says under a second. Both name `endings/confirm.ts`.
Here is the first turn's card input. In a test project, use a separate turn for the second measurement.

```json
{
  "title": "Late bell",
  "outcome": "Six seconds",
  "how": "Timed one ring",
  "weakest": "One phone and one attempt",
  "scope": {"paths": ["endings/confirm.ts"], "revision": null, "conditions": "Phone, three queued"},
  "next": null
}
```

1. Open **TURN CARDS** and find **Late bell** by title. **SEARCH** also finds paths and ideas.
   Read the outcome, method and weakest point. One phone and one attempt limit the claim.
2. Open a citation under **Sources**. Compare the cited and latest revisions. For a saved report use
   **Open report**. A changed report needs checking again. A verified merge proves the change landed.
   It says nothing about elapsed time.
3. Return to the result and press **Trace result**. Follow **Path** from oldest to newest, with
   **Alternatives** and **Questions** alongside. Browse with ↑ and ↓, then press Enter for evidence.
   A lone card can have no links. On a run, inspect any steps set aside by the lead for their reasons.
   Sharing a run alone proves no link. Back on the result, use **Inspect links** to confirm or reject
   a suggestion after checking both ends.
4. With **Late bell** selected, open its source and press **Pin idea**. Ask “Does a shorter queue ring in time?”
   In **How to check**, write “Time one alert on the same phone with one queued. Stop if it takes over a second.”
   **Save** and **Open in IDEAS**. Your pin is open immediately. For a session's draft, read it and
   choose **Accept draft** to open it.

To resume later, press **Open project recap** if shown, then **Review**. Use **Refresh recap** for a new batch. Check **All changes** and **Load more changes**
before **Start from here** or **Mark reviewed through**. These cover the entire displayed revision, including
rows you did not load. Late arrivals stay pending. **Undo review** and **Undo inspection** work independently.

## Choose what to read today

Open **READING DIGEST** to give today's slots to cards that challenge an assumption, face a changed
criterion or name a decision a check could change. Opening or refreshing the recap can also spend slots
on invitations to reconsider closed choices. The default is **three across all projects** per local date
on the bridge. Change **Daily limit across all projects** (0–10) and press **Save limit**.

A used slot stays used. An eligible card can wait up to seven days for a slot. Zero hides today's picks.
Find cards outside the digest under **TURN CARDS**. A **Seen** receipt leaves the rack's turn mark and your review point alone.

## See where work went

Select a project to see its features. After a reload, a tab switch or Back from another project,
the tree returns with its open branches. **Review** waits behind **Open project recap**. An unsaved draft of
feature rules or a goal is gone after a tab switch.

### Grow a feature tree

1. Press **Start a feature tree**. Later, use **Search, tools & 3D → Edit feature rules**.
2. If indexed paths are available, **Start from indexed paths** drafts up to eight features named after folders,
   those with the most indexed work first. It starts below a folder that holds everything, such as `src`. If it
   leaves folders out, it says how many and **Suggestions from unassigned paths** lists them.
   Or choose **Add feature**, name it “Alerts” and enter `endings/**` in **Path patterns**.
3. With **Alerts** selected, **Add child** puts a feature under it. Patterns are not inherited in either
   direction: each feature's own work is what its own patterns match.
4. **Preview rules**, check what moves, then **Accept rules**. Until then nothing is kept. A project holds up to
   100 features.

To rearrange, select a feature and choose another **Parent**. Everything below it moves along and keeps its
history. **Move up** and **Move down** order it among its siblings in the tree. **Remove feature** asks where the
children go first. Work that only the removed feature matched becomes unassigned. **Undo** covers the last 20 edits
of the open draft.

To go back to a flat list, set **Parent** to **Top level** for each child and accept. That takes one move per child.
Every feature keeps its own numbers. An accepted version cannot be restored.

### Read the two figures

| Figure | What it counts |
|---|---|
| A number alone, **Own work** | Entries that belong to this feature itself. |
| **Branch**, **Own and below** | Those and the entries of every feature below it, each once. |

Both cover the two periods together. If **Alerts** has one entry of its own, and its two children have three and two
with one in common, its branch reads 5. Adding up the rows would give 6.

**?** marks partial or unknown evidence. **\*** says that excluded work exists, most often merges without proof, and
that the number leaves it out. So `0 *` is not the same as no work. **Unassigned** belongs to no feature.

Use the triangle to open a branch and select a name to inspect it. **Include descendants** lists the entries of the
whole branch. Then press **Include earlier and excluded work** to add what **\*** left out. It reads one feature after
another, so a branch of 30 takes a few seconds. **Open timeline** and **Compare goals** cover the feature's own work
and its own goals, and say so when you open them from a branch.

Move with ↑ and ↓, open with →, close with ←, jump with Home and End, and inspect with Enter.
**Feature link** opens the path to that feature. Under **Search, tools & 3D**, use **Periods & filters** to
compare two adjacent intervals of equal length, inspect source gaps and sort siblings.

| Measure | How to read it |
|---|---|
| Breadth | How many defined features had a verified change or a recorded decision. Shared work counts once in project totals. |
| Depth | The sequence of decisions, experiments and verifications on each question. A follow-up adds evidence after something already known of that question, so the result of an approved check is one. |

A saved experiment can deepen a question without widening coverage. Claims, checked plan boxes and
merges without proof contribute to neither measure. Neither measures effort or quality.

Select the **Alerts** row and **Open timeline · Alerts**. The slider stops at verified merges when
available. Otherwise it stops at dated events. Events at the same time share a stop. Use **Through date**
for a different cutoff and **Only what the map knew by this time** to exclude evidence learned later.
**Latest** returns to the newest evidence. Use **← Map** to return to the grid.

### Follow a feature in 3D

Under **Search, tools & 3D**, choose **+ 3D**. Open or close a branch in the tree or the 3D list and both
views follow. Folding keeps the other stacks in place. Adding or removing a top feature can move later
ones. A closed branch has one stack for the work below it. **Create feature tree** in an empty
column opens the same editor as **Start a feature tree**. If **3D · No run or record** appears, add a
feature or choose a project with an indexed run. Historical observations use the dated map alone.

1. Choose **Jump to features**, move with ↑ and ↓ and press Enter to select a feature. Numbers beside
   names count plotted entries. The list shows full names even when labels are shortened or hidden.
   An open branch shows only its own entries here, while the tree keeps the figure of the whole branch. **?** beside
   a name means that something is not plotted, such as excluded work. With all branches of a large tree open, most
   names are only in the list.
2. Use **Show stack** beside the selected feature to return to the picture. Each stack starts with the
   oldest dated evidence. Open a shared run to see a line between its stops. Distance carries no meaning.
3. To return to the selected row in **Direction**, use **Show grid row** below the picture or **Go to grid**
   in the list. **List only** keeps the citations available without the picture.

Drag the divider or use ← and → to resize it. Enter resets the width. On narrow screens the column
sits below the map. **− 3D** closes it. Browser Back and Forward restore whether the column was open
at each project view.

## Inspect a gap

1. In **IDEAS**, open the question's **Goals and linked defects**. Enter “Ring in time” as **New goal title**,
   **Save draft goal**, select it and **Link question**.
2. Back in **GOAL CASES**, select that goal and **Edit goal**. Set the intent to “Ring within one second”,
   link **Alerts**, then **Add case**. Use “Ring once” with conditions “Phone, three queued”.
   Add the same case title with “Phone, one queued”. Set the state to **active** and **Save goal**.
3. Open **Not read yet** for the three-alert case. Inspect each source and choose **Read against this case**.
   Mark **Late bell** as **Contradicts** and **Prompt bell** as **Supports**. Give the reason and measured
   conditions for each, then **Save reading**. Use **Does not cover** for a measurement of something else.
4. The first case stays contradicted even with a passing result. The second is unmeasured. A nearby record
   proves nothing until you read it. Unavailable evidence leaves uncertainty. Recheck stale readings when
   the case or source changes. Excluded cases stay visible outside the total.

**Compare next checks** on the active goal. Open the readings for and against the first choice.
Resolve contradictions first, then recheck stale support. With current support to build on, test the
same claim under different conditions before widening to a different claim. Ties follow case order.
An unmeasured case alone can leave the list empty. Stop when all cases in scope have current support
and none is contradicted.

## Approve and hand on a check

For a comparison with a related question, press **Prepare a handoff** on the latest view. If it is missing,
check that the question cites a result you read against that case. Look at contrary readings and which
sessions supplied them. A suggestion cannot supply its own proof.

Choose the destination under **For**, then edit **Text**. For example, “Time one ring on the same phone
with one alert queued. Stop after one attempt. A delay over one second rules out a shorter queue as a fix.”
Check **What would travel** for omissions. Leave private material and rack identifiers out.
After editing, press **Review text**, inspect the changes,
then **Approve this text**. This saves a version locally. Nothing has been sent or started.
Close the preview and open **Texts to hand on**.

| Destination | What you do next |
|---|---|
| An open step of a plan already linked to the goal | Choose that step during review. Use **Add to the step…**, check the text and run the displayed `tldrack plan note --handoff` command in a rack session in this project. **Check again** verifies the note. |
| A new plan | Leave **For** at **A plan that is not there yet**. Choose **Start a plan… → Open in NEW PLAN**. Edit the prefilled request and decide whether to send it there. |
| [PLAYBOOKS](../README.md#playbooks) | With Playbooks enabled, **Choose a playbook** whose agent steps all use saved directories in this project. **Prepare command** and run the displayed `tldrack map playbook-draft` command in a project pane within ten minutes. **Check receipt** and open the draft. Review “Check the result” after the existing steps. Approving the draft and running it are separate decisions. |

**Take back** withdraws approval here. Check the destination separately for anything already delivered.
If the record or target changed, prepare a fresh preview. For a lost reply, follow
[storage and recovery](../bridge/README.md#project-map-storage-and-recovery).

## Check what came back

Refresh the recap, select the **Approved check** if several appear and open **Where the text went**.
Check a suggested step match before confirming it.
A playbook match needs the exact text and an unambiguous question. A new plan has no automatic link.
**Read its source**, then **Open the goal and its cases**. Only your reading of later work against the
case supplies an answer. Conflicting results stay visible. A completed run alone leaves the question open.

Suppose a single queued alert takes four seconds on that phone. Record it against the one-alert case.
That rules out shortening the queue as a sufficient fix there. In **IDEAS**, choose **Settle**,
give that reason and fill **Where it holds** with the phone, queue and tested revision. Stop pursuing
that fix. Only you settle the idea. Later contrary evidence on an active goal can prompt another look.

If you approved the check for another case, the trail names the case you read it against. The approved
case stays as it was. The recap says that the check came back, and the idea stays open until you settle it.

## Look up work from a session

In a rack pane in the enrolled checkout, try `tldrack map near endings/confirm.ts`. Use a path relative
to the checkout root. It matches recorded scope without opening the file. Exact matches come first,
then shared directories. The short list can miss work. “Active work unknown” gives no clearance to edit.

For a review on demand, run `tldrack map review` there, or choose **MAP REVIEW** on a new
[playbook board](../README.md#run-your-first-playbook). Choose one directory in the enabled project,
make the playbook and start it when ready. The agent asks first. The command lists recent evidence
and possible duplicates, stale advice or changed assumptions. The visible open count stays the same
before and after. Decide separately in **IDEAS**. Nothing is scheduled.

## Turn it off

To erase a trial, [withdraw it](PROJECT_MAP_TRIAL.md#start-or-stop-a-pilot) first. To keep it, skip that step.
Return to **Choose a project → Manage projects** and press **Turn off** beside the project.
Disable **Project map** in **Settings → Features** to stop map access rack-wide, including pane lookups.
Saved annotations remain. To resume, turn the feature on and use **Enable** on the existing project.
