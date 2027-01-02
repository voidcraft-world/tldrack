# The project map's trial

Does the map help the operator decide what to do next? This page says which finished work can answer that, how it is read, and what the answer is worth. The rules are fixed before anybody compares anything. The mechanism, and why it is as it is: owned by `bridge/tldrack/project_map/trial.py` — see the note there.

## Start or stop a pilot

After [enrolling one project](PROJECT_MAP.md#enable-one-project), reopen **Manage projects → Open local pilot**
before browsing the full map. Seeing the answers can spoil a reading. Only the operator can start a trial.
The trial collects nothing until you start it. **Start local pilot** and **Check evidence** read every run of this
project. The first [qualifying batch](#what-counts) is the one to review. Follow the [panel order](#reading-the-panel)
before opening other views. An inconclusive comparison is a valid result.

Starting leaves two separate choices off. **Look at later replies** permits [local sampling](#later-replies).
**Compare worker briefs** enables the [worker comparison](#the-comparison-of-worker-briefs).
You can turn either off independently.

To pause collection and keep the trial, [switch the project or map off](PROJECT_MAP.md#turn-it-off).
To end the trial and erase its data while the project is enabled, choose **Withdraw pilot → Confirm withdrawal and erase data**.
Only the start count remains. Ordinary map annotations stay in place.

## What counts

A **decision** counts when the record has all three of these, each reached from the decision by a stored id or a link the operator confirmed:

| It needs | What is accepted | What is not |
|---|---|---|
| A real choice | A question in the operator's inbox, answered or still waiting. An idea that waits, or that the operator parked, declined or settled | A question that was withdrawn or dismissed. A next step that only a card mentions |
| An investigation before it | A report, or the card of a turn. The report of an earlier step that the decision's step was set to come after, directly or over other steps. It was there before the choice, or the choice still waits | A change, also one of an earlier step. A report that came after the answer |
| An outcome that can be checked | A saved report whose bytes are the recorded ones, or a verified merge | A close with no verified merge. What a session says of its own work |

One report can be both the investigation and the outcome.

**Work from before the map was switched on** has no cards. A question is opened while its step is still at work, so the step's own report comes too late to be the investigation, and most of those decisions will lack one. Expect a batch from work done with the map on, where a worker's card is on its step before the question is.

A **quiet case** is finished work that asks nothing: no question, no idea and no card's next step is on it, and no question came after its report. It is a verified result, or the settled card of an ordinary turn that nobody flagged. A view that urges something there fails the case.

A **batch** is the first inventory with at least:

- **3 decisions**, one for each of the three views below;
- **1 quiet case**.

Every decision that counts is in the batch, so a second worker is in it wherever there is one with a decision that counts. The inventory gives two numbers, the workers behind the counted decisions and all that the record has. Work of a single worker can be a batch, and the verdict then says so.

**Time is no rule.** One busy night can be a batch. A year with two decisions is not. Nothing counts days or runs down.

### Repeats count once

- Nine reports on one question are one decision.
- Nine questions about one report are one decision: an outcome speaks for one of them.
- The same bytes saved twice, the same pull request in two steps, and a result that replaces another are one outcome.
- A question in the same words as another, or that replaces it, is the same decision.

Two different questions in the same words are also counted once. The count can be too low for that, and the inventory names the decision that each repeat was taken for.

## What the inventory says

An inventory holds ids, revisions and numbers. It has no title, answer or name. This one is of an invented project that is not there yet:

```json
{
  "ready": false,
  "inventory": {
    "rev": 41,
    "gap": false,
    "found": {"decisions": 1, "quiet": 0},
    "missing": [
      {"what": "decisions", "have": 1, "need": 3},
      {"what": "quiet", "have": 0, "need": 1}
    ],
    "workers": {"counted": 1, "recorded": 2},
    "decisions": [
      {"id": "decision-00000000000a", "rev": 38, "counts": true, "choice": "waiting",
       "investigations": [["result-00000000000b", 30]], "outcomes": [["result-00000000000b", 30]],
       "missing": [], "same_as": null},
      {"id": "decision-00000000000c", "rev": 22, "counts": false, "choice": "answered",
       "investigations": [], "outcomes": [],
       "missing": ["investigation", "outcome"], "same_as": null}
    ],
    "left_out": 0,
    "quiet": []
  }
}
```

| A decision lacks | That means |
|---|---|
| `choice` | It was withdrawn or dismissed |
| `investigation` | No report or card was there before the answer, on its step or on one that it came after |
| `outcome` | Nothing it led to can be checked |
| `own_outcome` | What can be checked already speaks for a newer decision |

`gap` says that some history of the project is missing. It stops nothing, and the verdict has to mention it.

## What is fixed, and when

1. **At the start**: the rules, and the project's revision. What is older than that revision was done before the trial, so reading it is a replay and not fresh use. Report the two apart.
2. **At the first inventory that meets the rules**: the batch, each record at the revision that was read, and the order of reading. Until then every look takes the inventory anew, so proof that comes in late counts.

After that nothing changes the batch. What becomes of its records is listed beside it: `decided`, `changed`, `contradicted`, `replaced`, `gone`, or `asked` for a quiet case that has a question now. Whoever reads the verdict has to see that list.

The rules have a version, now 2. Version 1 mixed the recap in with the other readings. A trial that began under it and has no batch yet is refused: withdraw it and begin again. A batch that was fixed under it is kept and is never drawn again.

Each project has its own trial. One that is sparse, off or withdrawn says nothing about another, and their numbers are never added up.

## How the cases are read

Each case is read once, in one of three views:

| View | What the reader has |
|---|---|
| `close` | The ordinary close of the work, as the rack shows it without the map |
| `card` | The result's card |
| `return` | The project's return view |

- **One reading per case.** Who has read a case knows how it ends, so a second reading measures memory.
- **The same time for each**: at most 5 minutes, in every view.
- **Chance decides which case gets which view.** Cases go in blocks of three, the newest first, and each view gets one case of a block. Stop after any whole block and each view has as many.
- **The recap is always read last in its block**, because it shows how other cases ended. The rest of the block comes in random order. So the first block is three decisions, one in each view, each decided before anything could give it away, and whoever stops there has read as many in each view. That is a comparison only if the three are a matched set: all read, and all replay or all fresh.
- **Quiet cases** are mixed into the first block, before its recap. They are read as a close or a card, never as a recap, so how quiet the recap itself is, is not measured by a reading.
- **Later blocks may have been given away** by the recap of an earlier one. The panel says so after the first block and marks the cases.
- **Turns that nobody flagged** are sampled too. Else the trial only sees what the rack already pointed at.

For each case the reader says what to do next, pursue, defer or stop, and why. "Nothing" is a good answer. Then the record is opened and compared.

| Measure | How it is taken |
|---|---|
| Missed decisions | Choices that are in the record and that the reader did not name |
| Rework | Work done again, or a choice taken back, because something on record was not seen |
| Reading cost | Seconds from opening the case to the answer, and how many sources were opened |
| Time to a justified next choice | Seconds to the first answer whose reason cites something on record. None, when there was no such answer |

Give the counts themselves, with how many cases each rests on. A case that was skipped is a skipped case, not a zero.

## What is collected

All of it stays in the rack's own database on this machine. Each project has at most 1000 readings, 1000 ratings and 200 follow-ups. A full table refuses, and drops nothing.

| What | When | What is kept |
|---|---|---|
| A reading | The operator read a case or any other record | The record, the view, the seconds, how many sources were opened, and after how many seconds there was a choice with a reason |
| A rating | The operator says what a record was worth | `useful`, `already_answered`, `too_vague` or `missed`, and whether the check that it proposed changed a choice |
| A follow-up | The operator also agreed to have later replies looked at | The card of the turn, one word for the reply, and how many turns were in between |

- **Only the first reading of a case in the view that the batch gave it is a measure.** Every other one is a repeat visit.
- **What was not said stays empty.** A skipped rating is no zero.

### Later replies

This has a switch of its own, off when a trial begins. With it on, the rack looks at what the operator typed next after some turns:

- **Which turns**: those that left a card in this project and ended after the switch was turned on. One in two is drawn by chance, flagged or not, before anybody looks for a reply.
- **Which reply**: the next prompt that a person typed in the same conversation, from the session ledger. What a machine, the rack or another agent typed is gone over. No transcript is opened.
- **What is kept**: `continuation`, `doubt`, `correction`, `direction` or `unknown`. Never a word of the prompt. The word is a guess off a few English phrases, so much is `unknown`.

**A reply is a reason to look again, and proves nothing.** "Are you sure?" may follow a right answer, and "go on" a wrong one. No reply yet means only that.

The session ledger cannot always tell a prompt that an agent typed from the operator's own. `bridge/tldrack/ledger/relay.py` says which ones it misses.

### What takes it away

| What happens | What goes |
|---|---|
| The trial is withdrawn | Everything |
| Later replies are switched off | Every follow-up |
| A card's words are removed | The follow-up of that card, in the same write |
| A turn is no longer in the ledger, or the ledger was removed | Its follow-up, at the next look |
| The project or the map is switched off | Nothing. Nothing new is collected |

Nothing else reads any of this: not Laya's scoring or training, no export, not `/snapshot`, no metric and no worker's brief.

## What a batch cannot show

- **It is feedback on the product.** Three decisions and a quiet case can show that the map helped once, or where it misled. They do not show how large the effect is.
- **No difference between views is a finding** at this size. With one case for each view, the case and the view cannot be told apart. Write "inconclusive".
- **The recap has an order of its own.** It is always read last in a block, so practice or tiredness can count for or against it, and no number here tells that from the view.
- **Cases are matched by kind and by age**, and not by how hard they are.
- **The operator reads their own project** and may remember a case. Say which ones.
- **Whether a question mattered is a person's judgement.** The rules see that there was a choice, not that it was worth making. They do not read where an answer leads.
- **Long-term benefits need more evidence**: later batches, and use over time.

## The comparison of worker briefs

A second question of the same trial: does a short excerpt of the map in a worker's brief help the worker? Only steps are compared here, never the operator's reading. The mechanism: owned by `bridge/tldrack/project_map/assignment.py` — see the note there.

- **It has a switch of its own**, off until the operator turns it on for one project whose trial is on.
- **Who is in it**: a change step, at its first spawn, when the map has something on the files that its brief names. Of every two such steps one gets the ordinary brief and one the excerpt, by chance.
- **Beside the two sides** the record counts the steps with no match, and those for which the map could not be asked in time. Report both with every result: a comparison in which most steps had no match says little of the project.
- **Count delivery separately from the draw.** The bridge records the UTF-8 byte size of the first excerpt delivered and whether the worker used `tldrack map near` successfully. A step has no size if it received no excerpt or its first delivery predates size tracking. A lookup on the ordinary side is a crossover. See [brief.py](../bridge/tldrack/project_map/brief.py).
- **Nobody who works on a step is told its side**, and the lead is not either.
- **Advice in other words cannot be caught.** A card or an idea that repeats a lesson of its worker's own step is refused, but the same advice in other words is kept and can reach a brief. That limits what the comparison shows, of lessons as of the map.
- **A lesson is drawn apart.** A step can have a lesson, an excerpt, both or neither, and neither draw looks at the other.
- **Withdrawing the trial removes the switch and every side.** Turning only the switch off ends the draws and keeps what was drawn.

## Reading the panel

Record readings manually in batch order. Use the assigned view, then check the case. Opening a link alone records no reading.
Save each reading before you open the next case. Once the recap, the index or the full map was open in this browser, in any tab,
every case without a saved reading is marked with •: it may have been given away. Skip it if you saw how it ended. Reading a case in its own assigned recap
does not mark that case. The marks are a guess, stay in this browser, and are never part of a reading.
You can also rate the current selection. A useful reason to stop counts as useful. Leave unanswered fields blank.
The panel separates replay from fresh readings and quiet cases from decisions. It matches only complete blocks of three decisions
from the same period, and always says how many sets matched, replay and fresh apart. At zero it says why the views cannot be compared,
and it marks every time outside a matched set as a single reading. A batch whose first three decisions mix the two periods says so before
the first case. Totals show their own denominators. A case over the reading limit contributes no measure.

Worker results follow the draw even when delivery failed. A correction needs a closed change with a verified merge and a known
outcome after the first ready. The difference is the excerpt correction rate minus the ordinary rate. The approximate 95% interval
treats steps as independent. The range from leaving out one run at a time shows how much that assumption can matter.
If removing a run leaves either side empty, that omission has no estimate. An interval containing zero is inconclusive.

CI coverage counts steps with a passing or failing check. Repeat reports count each explicitly repeated finding once per step,
where both reports belong to the project. Costs cover only visible step reviews with a recorded list price. Missing prices and
unrecorded delivery sizes stay unknown. The calculations are in `bridge/tldrack/project_map/comparison.py`.
