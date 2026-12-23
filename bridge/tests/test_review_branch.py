"""A session's branch under review (review_evidence.py § THE BRANCH, review_branch.py): when it is offered, that it is what a
pull request would show and nothing another session wrote, what the operator asked over the whole conversation, when the list of
its files is worth an absence, and what makes it stale. Every session, file and commit here is invented."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from dataclasses import replace

import pytest
from test_review_evidence import (  # noqa: F401 — `rack` and `template` are fixtures
    BASE,
    FOREIGN,
    KEY,
    TOKEN,
    A,
    Agent,
    B,
    Rack,
    cleared,
    git,
    omitted,
    rack,
    template,
    texts,
)

from tldrack import review_evidence as evidence
from tldrack.checklists import parse_markdown
from tldrack.review_branch import branch_of
from tldrack.review_evidence import EvidenceRefused, check_freshness, evidence_digest, packet_issue, run_git

NAME = "fix/label"
WHOLE = {"over": "branch", "complete": True, "whole_work": True}
LISTED = {"over": "branch", "complete": True, "whole_work": False}
CLAIM = "The branch does what the operator asked for in this session, as their later messages left it"


def ago(minutes: float) -> float:
    return time.time() - 60 * minutes


def on_branch(rack: Rack, name: str = NAME, **more) -> Agent:
    """A session in a checkout whose branch was cut half an hour ago, before it was asked anything."""
    git(rack.repo, "switch", "-q", "-c", name, at=ago(30))
    return rack.agent(**more)


def commit_all(agent: Agent, **more) -> str:
    git(agent.cwd, "add", "-A")
    return agent.commit(**more)


def two_turns(rack: Rack, *, clean: bool = False) -> Agent:
    """A big first turn and a small second one: the case a review of the last turn gets wrong. `clean`: it is all committed."""
    a = on_branch(rack)
    a.ask("Renaming a session must keep its label. Add a test for it.", at=ago(20))
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    a.write("tests/rename.test.ts", "assert.equal(label, 'kept');\n")
    a.call("Bash", {"command": "npx vitest run tests/rename.test.ts"}, "1 passed", {"stdout": "1 passed"})
    commit_all(a, at=ago(10))
    a.say("Done. The label survives a rename.")
    a.ask("also fix the typo")
    a.edit("src/board.ts", "line 3\n", "line three\n")
    if clean:
        commit_all(a, at=ago(8))
    a.say("Fixed the typo.")
    return a


def branch(rack: Rack) -> dict:
    offer = rack.offer()
    assert "branch" in offer, offer
    return offer["branch"]


def offered_and_pinned(rack: Rack) -> tuple[dict, evidence.PinnedEvidence]:
    """The branch as it is offered, and pinned: `Rack.pin` holds every packet to the wire and to FOREIGN. An offer and a pin are
    some 90 runs of git: a test asks once for each state of its repository."""
    offered = branch(rack)
    found = rack.pin(offered["target"])
    assert found.packet["omissions"] == offered["leaves_out"], "what is left out is said before START, exactly"
    assert found.packet["changed_files"]["over"] == "branch"
    return offered, found


def pinned(rack: Rack) -> evidence.PinnedEvidence:
    return offered_and_pinned(rack)[1]


def read_once(rack: Rack) -> evidence.PinnedEvidence:
    """The packet that START pins, with no offer and no second reading: a quarter of the git, for a test of what a packet says.
    A test of what must never go in takes `pinned`, the real route. That the two are one packet is held where both are read."""
    capture = evidence._capture_branch(rack.sources, evidence._read(rack.sources, A))
    assert capture is not None
    packet, provenance = evidence._branch_packet(capture)
    assert packet_issue(packet) is None and FOREIGN not in json.dumps(packet)
    return evidence.PinnedEvidence(packet, evidence_digest(packet["evidence"]), provenance, rack.sources.clock())


def shown(found: evidence.PinnedEvidence) -> dict[str, str]:
    return texts(found, "change") | texts(found, "test")


def put_back(rack: Rack, kept: os.PathLike[str]) -> None:
    """The checkout as it was when it was copied to `kept`: the next case of a loop starts where the first one did."""
    shutil.rmtree(rack.repo)
    shutil.copytree(kept, rack.repo, symlinks=True)


# ── What it covers ────────────────────────────────────────────────────────────────────────────────────────────────


def test_the_whole_branch_is_offered_beside_the_last_turn(rack: Rack) -> None:
    a = two_turns(rack)
    offer = rack.offer()
    assert offer["state"] == "ready" and offer["target"]["scope"] == "turn"
    offered = offer["branch"]
    facts = {name: offered[name] for name in ("name", "base", "commits", "files", "tasks", "leaves_out", "latest")}
    assert facts == {"name": NAME, "base": "main", "commits": 1, "files": 3, "tasks": 1, "leaves_out": [], "latest": None}
    assert offered["target"] == {**offer["target"], "scope": "branch", "revision": offered["target"]["revision"]}

    found = rack.pin(offered["target"])
    packet = found.packet
    assert read_once(rack).packet == packet, "one reading says what START pins"
    assert packet["changed_files"] == WHOLE and packet["omissions"] == []
    assert [item["kind"] for item in packet["evidence"]] == ["request", "reply", "change", "change", "test", "test_result"]
    asked = packet["evidence"][0]
    assert asked["label"] == "The operator's requests, message 1 to 2 of 2"
    first, second = asked["text"].split("\n\n")
    assert first == "[message 1 of 2]\nRenaming a session must keep its label. Add a test for it."
    assert second == "[message 2 of 2]\nalso fix the typo"
    assert packet["tasks"] == [{"id": "request", "text": CLAIM, "source": "e1"}]
    change = texts(found, "change")
    assert "-line 20\n+line twenty" in change["src/rename.ts"] and "-line 3\n+line three" in change["src/board.ts"]

    turn = rack.pin(offer["target"])
    assert set(texts(turn, "change")) == {"src/board.ts"}, "only the last turn is still there to pick"
    assert texts(turn, "request") == {"The operator's request": "also fix the typo"}
    assert a.conversation == offered["target"]["conversation"]


def test_a_file_has_one_difference_from_the_fork_to_as_it_is_now(rack: Rack) -> None:
    a = on_branch(rack)
    a.ask("Rename them", at=ago(20))
    a.edit("src/rename.ts", "line 20\n", "line draft\n")
    commit_all(a, at=ago(10))
    a.edit("src/rename.ts", "line draft\n", "line final\n")
    a.edit("src/rename.ts", "line 2\n", "line two\n")
    a.write("notes.md", "# Notes\n")
    a.say("Renamed.")
    packet = pinned(rack)
    found = shown(packet)
    assert "draft" not in found["src/rename.ts"]
    assert "-line 20\n+line final" in found["src/rename.ts"] and "-line 2\n+line two" in found["src/rename.ts"]
    assert "\n+# Notes" in found["notes.md"]
    assert packet.packet["changed_files"] == WHOLE


def test_a_clean_branch_is_its_commit_and_a_dirty_one_a_digest(rack: Rack) -> None:
    a = on_branch(rack)
    a.ask("Rename it")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    sha = commit_all(a)
    a.say("Done.")
    assert branch(rack)["target"]["revision"] == sha
    a.ask("And that")
    a.edit("src/board.ts", "line 3\n", "line three\n")
    a.say("Done.")
    assert branch(rack)["target"]["revision"].startswith("sha256:")


def test_what_it_merged_in_from_the_base_is_not_in_it(rack: Rack) -> None:
    two_turns(rack, clean=True)
    git(rack.repo, "switch", "-q", "main", at=ago(7))
    (rack.repo / "base.ts").write_text(FOREIGN, encoding="utf-8")
    git(rack.repo, "add", "-A")
    git(rack.repo, "commit", "-q", "-m", "Theirs", at=ago(6))
    git(rack.repo, "switch", "-q", NAME, at=ago(5))
    git(rack.repo, "merge", "-q", "--no-edit", "main", at=ago(4))
    offered, found = offered_and_pinned(rack)
    assert set(shown(found)) == {"src/rename.ts", "src/board.ts", "tests/rename.test.ts"}
    assert (offered["commits"], offered["files"]) == (2, 3), "a merge of the base is no commit of its own"


# ── When it is offered ────────────────────────────────────────────────────────────────────────────────────────────


def detached(rack: Rack, a: Agent) -> None:
    git(rack.repo, "switch", "-q", "--detach")


def on_the_base(rack: Rack, a: Agent) -> None:
    git(rack.repo, "branch", "-q", "-D", "main")
    git(rack.repo, "branch", "-q", "-m", "main")


def on_a_base_called_master(rack: Rack, a: Agent) -> None:
    git(rack.repo, "branch", "-q", "-D", "main")
    git(rack.repo, "branch", "-q", "-m", "master")


def on_the_remotes_own_base(rack: Rack, a: Agent) -> None:
    git(rack.repo, "update-ref", "refs/remotes/origin/develop", "main")
    git(rack.repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/develop")
    git(rack.repo, "branch", "-q", "-m", "develop")


def no_base(rack: Rack, a: Agent) -> None:
    git(rack.repo, "branch", "-q", "-m", "main", "trunk")


def another_live_session(rack: Rack, a: Agent) -> None:
    b = rack.agent("rs-dev-b", B)
    b.ask("Something else")
    b.say("Yes.")


def test_without_a_branch_to_itself_the_offer_is_the_last_turn_as_before(rack: Rack, tmp_path) -> None:
    a = two_turns(rack)
    there = branch(rack)["target"]
    shutil.copytree(rack.repo, tmp_path / "kept", symlinks=True)
    # The session beside it is last: it stays on the rack.
    for elsewhere in (detached, on_the_base, on_a_base_called_master, on_the_remotes_own_base, no_base, another_live_session):
        put_back(rack, tmp_path / "kept")
        elsewhere(rack, a)
        offer = rack.offer()
        assert offer["state"] in ("ready", "narrow") and "branch" not in offer, elsewhere.__name__
        with pytest.raises(EvidenceRefused) as refusal:
            rack.pin(there)
        assert refusal.value.code == "stale_target" and "branch" not in refusal.value.offer, elsewhere.__name__


@pytest.mark.parametrize("why", ["no commit of its own", "only the base's own commits", "nobody here wrote it"])
def test_a_branch_with_no_work_of_the_session_is_not_offered(rack: Rack, why: str) -> None:
    a = on_branch(rack)
    a.ask("What is this?")
    if why == "only the base's own commits":
        git(rack.repo, "switch", "-q", "main")
        git(rack.repo, "commit", "-q", "--allow-empty", "-m", "Theirs", at=ago(9))
        git(rack.repo, "switch", "-q", NAME)
        git(rack.repo, "merge", "-q", "--ff-only", "main", at=ago(8))
    if why == "nobody here wrote it":
        (rack.repo / "left.ts").write_text(FOREIGN, encoding="utf-8")
    a.say("A board.")
    offer = rack.offer()
    assert offer["state"] == "ready" and "branch" not in offer


def test_no_git_at_all_is_as_before(rack: Rack) -> None:
    shutil.rmtree(rack.repo / ".git")
    a = rack.agent()
    a.ask("Rename it")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    a.say("Done.")
    offer = rack.offer()
    assert offer["state"] == "ready" and "branch" not in offer


def test_work_nobody_committed_yet_is_a_branch_too(rack: Rack) -> None:
    a = on_branch(rack)
    a.ask("Rename it")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    a.say("Done.")
    offered, found = offered_and_pinned(rack)
    assert (offered["commits"], offered["files"]) == (0, 1)
    assert set(shown(found)) == {"src/rename.ts"} and found.packet["changed_files"] == WHOLE


def test_a_base_called_master_a_remote_one_and_a_renamed_branch(rack: Rack) -> None:
    two_turns(rack)
    git(rack.repo, "branch", "-q", "-m", "main", "master")
    assert branch(rack)["base"] == "master"
    git(rack.repo, "update-ref", "refs/remotes/origin/trunk", "master")
    git(rack.repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
    before = branch(rack)
    assert before["base"] == "trunk"
    git(rack.repo, "branch", "-q", "-m", "fix/another-name", at=ago(1))
    offered, found = offered_and_pinned(rack)
    assert offered["name"] == "fix/another-name"
    assert offered["target"] == before["target"], "another name is no change of the work"
    assert found.packet["changed_files"] == WHOLE


def test_a_worktree_is_a_checkout_of_its_own(rack: Rack) -> None:
    tree = rack.repo.parent / "tree"
    git(rack.repo, "worktree", "add", "-q", "-b", NAME, str(tree), at=ago(30))
    other = rack.agent("rs-dev-b", B)  # in the main checkout: not beside this one
    other.ask("Something else")
    other.say("Yes.")
    a = rack.agent(cwd=tree)
    a.ask("Rename it")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    commit_all(a)
    a.say("Done.")
    found = pinned(rack)
    assert set(shown(found)) == {"src/rename.ts"} and found.packet["changed_files"] == WHOLE


def test_a_branch_that_has_landed_is_reviewed_as_what_it_brought(rack: Rack, tmp_path) -> None:
    two_turns(rack, clean=True)
    offered, found = offered_and_pinned(rack)
    target, before = offered["target"], shown(found)
    shutil.copytree(rack.repo, tmp_path / "kept", symlinks=True)
    for how in ("merge", "squash", "fast-forward"):
        put_back(rack, tmp_path / "kept")
        git(rack.repo, "switch", "-q", "main", at=ago(7))
        if how == "squash":
            git(rack.repo, "merge", "-q", "--squash", NAME, at=ago(6))
            git(rack.repo, "commit", "-q", "-m", "Landed", at=ago(6))
        else:
            git(rack.repo, "merge", "-q", *(["--no-ff", "--no-edit"] if how == "merge" else ["--ff-only"]), NAME, at=ago(6))
        git(rack.repo, "commit", "-q", "--allow-empty", "-m", "More", at=ago(5))
        git(rack.repo, "switch", "-q", NAME, at=ago(4))
        now, found = offered_and_pinned(rack)
        assert now["target"] == target and shown(found) == before, how
        assert check_freshness(rack.sources, target)["state"] == "current", f"{how}: landing it moved nothing of it"


def test_a_branch_stacked_on_another_names_what_is_below_it(rack: Rack) -> None:
    tree = rack.repo.parent / "tree"
    git(rack.repo, "worktree", "add", "-q", "-b", "feat/below", str(tree), at=ago(50))
    (tree / "below.ts").write_text(FOREIGN, encoding="utf-8")
    git(tree, "add", "-A")
    git(tree, "commit", "-q", "-m", "Theirs", at=ago(45))
    git(rack.repo, "switch", "-q", "-c", NAME, "feat/below", at=ago(30))
    a = rack.agent()
    a.ask("Rename it")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    commit_all(a)
    a.say("Done.")
    found = pinned(rack)
    assert set(shown(found)) == {"src/rename.ts"}
    assert omitted(found) >= {("below.ts", "unrelated")} and found.packet["changed_files"] == LISTED
    assert read_once(rack).packet == found.packet, "one reading says what START pins"


# ── What the operator asked ───────────────────────────────────────────────────────────────────────────────────────


def test_every_message_is_evidence_under_who_said_it(rack: Rack) -> None:
    a = on_branch(rack)
    a.ask("Add a dark mode")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    a.queued("and keep the light one", "human")
    a.queued("<task-notification>\n<task-id>x</task-id>\n</task-notification>", "task-notification")
    asked = {"questions": [{"question": "Which default?"}], "answers": {"Which default?": "Follow the system"}}
    a.call("AskUserQuestion", {"questions": asked["questions"]}, "answered", asked)
    refusal = "The user doesn't want to proceed with this tool use. the user said: no new dependency"
    a.call("Bash", {"command": "npm i theme"}, refusal, is_error=True)
    a.say("Done.")
    a.ask('<lead-message from="x"/> The gate is open.')
    a.say("Good.")
    a.ask("<peer-message>" + FOREIGN + "</peer-message>")
    a.say("Noted.")
    a.ask("thanks, but make the light one the default")
    a.say("Changed.")
    found = read_once(rack)
    asked_of = texts(found, "request")
    assert list(asked_of) == ["The operator's requests, message 1 to 6 of 6", "The lead's message, message 5 of 6"]
    said = asked_of["The operator's requests, message 1 to 6 of 6"]
    order = ["dark mode", "keep the light", "Asked: Which default?\nAnswered: Follow the system", "no new dep", "make the light"]
    assert [said.index(words) for words in order] == sorted(said.index(words) for words in order)
    assert "task-id" not in said and ("Messages from other agents", "unrelated") in omitted(found)
    assert found.packet["tasks"] == [{"id": "request", "text": CLAIM, "source": "e1"}], "one claim, however many messages"


def test_the_checklists_items_are_the_claims(rack: Rack) -> None:
    a = two_turns(rack)
    rack.checklists.sync(A, a.name, parse_markdown("# Rename\n- [x] Keep the label\n- [ ] Test it\n", "x"))
    packet = read_once(rack).packet
    assert [task["text"] for task in packet["tasks"]] == ["Keep the label", "Test it"]
    assert {task["source"] for task in packet["tasks"]} == {"e2"} and packet["evidence"][1]["kind"] == "tasks"
    assert "also fix the typo" in packet["evidence"][0]["text"]


def test_a_session_only_a_lead_spoke_to_is_not_said_to_be_the_operators(rack: Rack) -> None:
    a = on_branch(rack)
    a.ask('<lead-message from="x"/> Rename it.')
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    a.say("Done.")
    packet = read_once(rack).packet
    assert packet["evidence"][0]["label"] == "The lead's message" and "operator" not in packet["tasks"][0]["text"]


def test_messages_past_their_room_go_oldest_first_but_the_first_stays(rack: Rack) -> None:
    a = on_branch(rack)
    a.ask("The first one says what this is for")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    a.say("Done.")
    for n in range(8):
        a.ask(f"Request number {n}: " + "a word or two " * 1400)
        a.say("Done.")
    found = read_once(rack)
    said = "".join(texts(found, "request").values())
    assert "what this is for" in said and "Request number 7:" in said and "Request number 0:" not in said
    ((label, reason),) = omitted(found) - {("A test run of this conversation", "missing")}
    assert label.endswith("older messages, after the first") and reason == "too_large"
    assert found.packet["changed_files"] == LISTED


@pytest.mark.parametrize("why", ["cleared", "summarized", "cut"])
def test_messages_that_cannot_be_read_are_said_to_be_missing(rack: Rack, monkeypatch: pytest.MonkeyPatch, why: str) -> None:
    a = on_branch(rack)
    if why == "cleared":
        cleared(rack)
    if why == "summarized":
        a.ask("This session is being continued from a previous conversation.", isCompactSummary=True)
    a.ask("Rename it")
    if why == "cut":
        a.say("x" * 9000)
        a.ask("And that")
        monkeypatch.setattr(evidence, "TRANSCRIPT_MAX_BYTES", 6000)
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    a.say("Done.")
    found = read_once(rack)
    word = {"cut": "the part of this conversation that was read"}.get(why, f"this conversation was {why}")
    assert (f"Messages from before {word}", "missing") in omitted(found)
    assert "being continued" not in json.dumps(found.packet), "a model wrote that, not the operator"
    assert found.packet["changed_files"]["whole_work"] is False


def test_a_summary_with_the_messages_still_above_it_hides_none(rack: Rack) -> None:
    a = two_turns(rack)
    a.ask("This session is being continued from a previous conversation.", isCompactSummary=True)
    a.say("Continuing.")
    a.ask("One more look")
    a.say("Looked.")
    found = read_once(rack)
    assert found.packet["omissions"] == [] and "3 of 3" in next(iter(texts(found, "request")))


# ── What the list of its files is worth ───────────────────────────────────────────────────────────────────────────


def request_older_than_the_branch(rack: Rack, a: Agent) -> None:
    a.ask("Do the other thing", at=ago(40))
    a.say("Done.")


def earlier_branch_that_landed(rack: Rack, a: Agent) -> None:
    git(rack.repo, "switch", "-q", "-c", "fix/earlier", "main", at=ago(25))
    a.ask("Do the first thing", at=ago(24))
    a.write("first.ts", "first();\n")
    commit_all(a, at=ago(23))
    git(rack.repo, "switch", "-q", "main", at=ago(22))
    git(rack.repo, "merge", "-q", "--squash", "fix/earlier", at=ago(21))
    git(rack.repo, "commit", "-q", "-m", "Landed", at=ago(21))
    git(rack.repo, "switch", "-q", NAME, at=ago(20))
    a.say("Landed.")


def earlier_part_that_landed(rack: Rack, a: Agent) -> None:
    a.ask("Do the first thing", at=ago(24))
    a.write("first.ts", "first();\n")
    commit_all(a, at=ago(23))
    git(rack.repo, "switch", "-q", "main", at=ago(22))
    git(rack.repo, "merge", "-q", "--squash", NAME, at=ago(21))
    git(rack.repo, "commit", "-q", "-m", "Landed", at=ago(21))
    git(rack.repo, "switch", "-q", NAME, at=ago(20))
    git(rack.repo, "reset", "-q", "--hard", "main", at=ago(19))
    a.say("Landed.")


def edit_outside_the_checkout(rack: Rack, a: Agent) -> None:
    a.ask("Write it down next door")
    outside = rack.repo.parent / "elsewhere"
    outside.mkdir()
    a.cwd = outside
    a.write("other.ts", "other();\n")
    a.cwd = rack.repo
    a.say("Done.")


def commit_in_another_checkout(rack: Rack, a: Agent) -> None:
    a.ask("Commit it next door")
    a.call("Bash", {"command": "git -C ../next commit -qam 'A change'"}, "", {"stdout": ""}, at=ago(20))
    a.say("Done.")


def subagent(rack: Rack, a: Agent) -> None:
    a.ask("Send somebody")
    a.call("Agent", {"prompt": "Look"}, "Looked.")
    a.say("Done.")


def commit_from_before_the_conversation(rack: Rack, a: Agent) -> None:
    a.row["created_at"] = ago(29)
    (rack.repo / "older.ts").write_text("older();\n", encoding="utf-8")
    git(rack.repo, "add", "-A")
    git(rack.repo, "commit", "-q", "-m", "Before", at=ago(28))


def older_checklist(rack: Rack, a: Agent) -> None:
    rack.checklists.sync(A, a.name, parse_markdown("# Older\n- [x] Keep the label\n", "x"))
    time.sleep(0.02)


@pytest.mark.parametrize(
    "older",
    [
        request_older_than_the_branch,
        cleared,
        earlier_branch_that_landed,
        earlier_part_that_landed,
        edit_outside_the_checkout,
        commit_in_another_checkout,
        subagent,
        commit_from_before_the_conversation,
        older_checklist,
    ],
)
def test_the_branch_is_never_the_whole_work_when_some_of_it_may_be_elsewhere(rack: Rack, older) -> None:
    a = on_branch(rack)
    older(rack, a) if older is not cleared else cleared(rack)
    a.ask("Rename it")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    commit_all(a)
    a.say("Done.")
    found = read_once(rack)
    assert "src/rename.ts" in texts(found, "change")
    assert found.packet["changed_files"]["whole_work"] is False


def test_a_branch_whose_reflog_is_gone_is_never_the_whole_work(rack: Rack) -> None:
    two_turns(rack)
    assert read_once(rack).packet["changed_files"] == WHOLE
    shutil.rmtree(rack.repo / ".git/logs/refs")
    assert read_once(rack).packet["changed_files"] == LISTED


FORGED = f"\x1e{'a' * 40} 1 {'b' * 40}"


def test_no_name_of_a_file_breaks_the_offer_or_says_who_made_a_commit(rack: Rack) -> None:
    names = ["one\x1etwo", FORGED, FORGED[1:], "\nlead", "\n", ":100644 x", "tab\there"]
    a = on_branch(rack)
    a.ask("Rename it", at=ago(20))
    for n, name in enumerate(names):  # a commit for each: what one name breaks, no other can hide
        (rack.repo / name).write_text("odd\n", encoding="utf-8")
        (rack.repo / ".env").write_text(f"WORD={SECRET}\nTURN={n}\n", encoding="utf-8")
        commit_all(a, at=ago(19 - n))
    (rack.repo / ".env").unlink()
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    a.write("settings.txt", f"# Settings\nWORD={SECRET}\n")
    commit_all(a, at=ago(10))
    a.say("Done.")
    offered, one = offered_and_pinned(rack)
    assert (offered["commits"], offered["files"]) == (len(names) + 1, len(names) + 2)
    found = branch_of(run_git, str(rack.repo))
    assert found is not None and found.commits is not None
    touched = [{".env", "settings.txt", "src/rename.ts"}, *({name, ".env"} for name in reversed(names))]
    assert [set(commit.files) for commit in found.commits] == touched
    assert SECRET not in json.dumps(one.packet) and "+line twenty" in texts(one, "change")["src/rename.ts"]
    assert "unrelated" not in {reason for _, reason in omitted(one)}, "every commit is still the session's own"


def test_a_merges_files_are_read_whatever_their_names(rack: Rack) -> None:
    a = on_branch(rack)
    a.ask("Rename it", at=ago(20))
    (rack.repo / "\nlead").write_text("ours\n", encoding="utf-8")
    commit_all(a, at=ago(15))
    git(rack.repo, "switch", "-q", "main")
    (rack.repo / "\nlead").write_text("theirs\n", encoding="utf-8")
    git(rack.repo, "add", "-A")
    git(rack.repo, "commit", "-q", "-m", "Theirs", at=ago(14))
    git(rack.repo, "switch", "-q", NAME)
    with pytest.raises(subprocess.CalledProcessError):
        git(rack.repo, "merge", "-q", "main")
    (rack.repo / "\nlead").write_text("both\n", encoding="utf-8")
    commit_all(a, at=ago(12))
    (rack.repo / "after.ts").write_text("after();\n", encoding="utf-8")
    git(rack.repo, "add", "-A")
    git(rack.repo, "commit", "-q", "-m", "odd\x1fsubject\x1e", at=ago(10))
    found = branch_of(run_git, str(rack.repo))
    assert found is not None and found.moves[-1].subject == "commit: odd\x1fsubject\x1e"
    assert [(commit.merge, commit.files) for commit in found.commits or ()] == [
        (False, ("after.ts",)),
        (True, ("\nlead",)),
        (False, ("\nlead",)),
    ]


@pytest.mark.parametrize("said", [b"\0\0", b"\0\0word", b"\0\0" + b"a" * 40 + b" when"])
def test_what_is_no_commit_leaves_the_last_turn(rack: Rack, said: bytes) -> None:
    two_turns(rack)
    real = rack.sources.git
    odd = lambda root, *args: said if any("%at" in arg for arg in args) else real(root, *args)  # noqa: E731
    rack.sources = replace(rack.sources, git=odd)
    offer = rack.offer()
    assert offer["state"] == "ready" and "branch" not in offer


# ── What never goes in ────────────────────────────────────────────────────────────────────────────────────────────


SECRET = "hunter2-" + "invented"


@pytest.mark.parametrize("committed", [True, False], ids=["committed", "uncommitted"])
def test_a_file_that_keeps_secrets_never_goes_in(rack: Rack, committed: bool) -> None:
    routes = ("edited", "deleted", "renamed", "copied", "renamed-and-edited", "below")
    # A folder and a secret of its own for each route: what is known of one says nothing of another.
    kept = {route: f"WORD={SECRET}-{route}\nPLACE=an-invented-place-{route}\nPORT=1\n" for route in routes}
    for route in routes:
        (rack.repo / route).mkdir()
        if route != "below":
            (rack.repo / route / ".env").write_text(kept[route], encoding="utf-8")
    (rack.repo / "below/config").write_text("a line\n", encoding="utf-8")
    git(rack.repo, "add", "-A")
    git(rack.repo, "commit", "-q", "-m", "Keeps", at=ago(50))
    a = on_branch(rack)
    a.ask("Tidy it")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    a.write("plain.conf", "place = nowhere-secret\n")
    a.edit("edited/.env", "PORT=1", "PORT=2")
    for route in ("deleted", "renamed", "renamed-and-edited"):
        (rack.repo / route / ".env").unlink()
    for route in ("renamed", "copied"):
        a.write(f"{route}/settings.txt", kept[route])
    a.write("renamed-and-edited/settings.txt", f"# Settings\nother=1\nWORD={SECRET}-renamed-and-edited\n")
    (rack.repo / "below/config").unlink()
    a.write("below/config/.env", kept["below"])
    a.write("below/config/plain.ts", "plain();\n")
    if committed:
        commit_all(a)
    a.say("Tidied.")
    found = pinned(rack)
    everything = json.dumps(found.packet)
    assert SECRET not in everything and "an-invented-place" not in everything
    assert "src/rename.ts" in texts(found, "change")
    assert "nowhere-secret" in everything, "each is held back for what it is: the rest of the settings go in"
    held = {label for label, reason in omitted(found) if reason == "secret"}
    copies = {f"{route}/settings.txt" for route in ("renamed", "copied", "renamed-and-edited")}
    assert held >= {"edited/.env", "deleted/.env", "below/config/.env", *copies}
    assert held <= {"edited/.env", "below/config/.env", "below/config", *copies, *(f"{route}/.env" for route in routes)}


def test_a_copy_of_a_secret_file_that_git_does_not_have_never_goes_in(rack: Rack, tmp_path) -> None:
    a = on_branch(rack)
    written = {
        "ignored/.env": lambda text: text.encode(),
        "private/deep/.env": lambda text: text.encode(),
        "a-link/.env": lambda text: text.encode(),
        "not-ignored/.env": lambda text: text.encode(),
        "half-a-text/.env": lambda text: b"\xff\n" + text.encode(),
        "utf-16/.env": lambda text: text.encode("utf-16"),
        "utf-16-le/.env": lambda text: text.encode("utf-16-le"),
        "utf-16-be/.env": lambda text: text.encode("utf-16-be"),
        "utf-8-sig/.env": lambda text: text.encode("utf-8-sig"),
        "a-stray-nul/.env": lambda text: b"A\0B\n" + text.encode(),
    }
    (rack.repo / ".git/info/exclude").write_text(".env\n!not-ignored/.env\nprivate/\n", encoding="utf-8")
    a.ask("Tidy it", at=ago(20))
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    a.write("plain.conf", "place = nowhere-secret\n")
    for n, (where, encoded) in enumerate(written.items()):  # a secret of its own for each: no other file gives it away
        place = rack.repo / where
        place.parent.mkdir(parents=True)
        real = tmp_path / "kept-elsewhere" if where.startswith("a-link") else place
        real.write_bytes(encoded(f"WORD={SECRET}-{n}-of-them\nPLACE=an-invented-place-{n}\nPORT=1\n"))
        if real != place:
            place.symlink_to(real)
        a.write(f"copy{n}.txt", f"# Settings\nWORD={SECRET}-{n}-of-them\n")
    git(rack.repo, "add", "src", "plain.conf", *(f"copy{n}.txt" for n in range(len(written))))
    a.commit(at=ago(10))
    a.say("Tidied.")
    found = pinned(rack)
    everything = json.dumps(found.packet)
    assert SECRET not in everything and "src/rename.ts" in texts(found, "change")
    assert "nowhere-secret" in everything, "each file was read and compared: nothing is held back for a doubt"
    held = {label for label, reason in omitted(found) if reason == "secret"}
    assert held == {"not-ignored/.env", *(f"copy{n}.txt" for n in range(len(written)))}, list(written)


def test_a_secret_that_came_and_went_on_the_branch_is_still_known(rack: Rack) -> None:
    a = on_branch(rack)
    a.ask("Tidy it", at=ago(20))
    (rack.repo / ".env").write_text(f"WORD={SECRET}\n", encoding="utf-8")
    commit_all(a, at=ago(15))
    (rack.repo / ".env").unlink()
    a.write("settings.txt", f"# Settings\nWORD={SECRET}\n")
    commit_all(a, at=ago(10))
    a.say("Tidied.")
    found = pinned(rack)
    assert SECRET not in json.dumps(found.packet) and ("settings.txt", "secret") in omitted(found)


@pytest.mark.parametrize(
    "why", ["too many", "git does not answer", "not readable", "a folder too large", "a folder not readable"]
)
def test_what_may_be_a_copy_is_held_back_when_a_secret_file_cannot_be_compared(
    rack: Rack, monkeypatch, request, why: str
) -> None:
    (rack.repo / ".env").write_text(f"WORD={SECRET}\n", encoding="utf-8")
    git(rack.repo, "add", "-A")
    git(rack.repo, "commit", "-q", "-m", "Keeps", at=ago(50))
    a = on_branch(rack)
    a.ask("Tidy it", at=ago(20))
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    a.write("settings.txt", f"# Settings\nWORD={SECRET}\n")
    a.write("src/settings.ts", f"export const word = '{SECRET}';\n")
    a.write("notes.md", "Renaming a session: it keeps the label it had before.\n")
    commit_all(a, at=ago(10))
    a.say("Tidied.")
    if why == "too many":
        monkeypatch.setattr(evidence, "SECRET_FILES_MAX", 0)
    elif why.startswith("a folder"):
        (rack.repo / ".git/info/exclude").write_text("private/\n", encoding="utf-8")
        (rack.repo / "private/deep").mkdir(parents=True)
        (rack.repo / "private/deep/.env").write_text("x" * 40, encoding="utf-8")
        monkeypatch.setattr(evidence._BranchWork, "_secret_blobs", lambda work: ({}, set()))
        if why == "a folder too large":
            monkeypatch.setattr(evidence, "IGNORED_LOOK_MAX", 1)
        else:
            (rack.repo / "private/deep").chmod(0)
            request.addfinalizer(lambda: (rack.repo / "private/deep").chmod(0o700))
    elif why == "not readable":
        (rack.repo / ".git/info/exclude").write_text("*.key\n", encoding="utf-8")
        (rack.repo / "a.key").write_text("x" * 40, encoding="utf-8")
        (rack.repo / "a.key").chmod(0)
        monkeypatch.setattr(evidence._BranchWork, "_secret_blobs", lambda work: ({}, set()))
    else:
        real = rack.sources.git
        silent = lambda root, *args: None if args[:2] == ("cat-file", "blob") and ":" not in args[2] else real(root, *args)  # noqa: E731
        rack.sources = replace(rack.sources, git=silent)
    found = pinned(rack)
    assert SECRET not in json.dumps(found.packet)
    assert {"src/rename.ts", "notes.md"} <= set(texts(found, "change") | texts(found, "artifact")), "prose and code are no values"
    assert {("settings.txt", "secret"), ("src/settings.ts", "secret")} <= set(omitted(found))


def test_a_package_tree_git_ignores_holds_nothing_back(rack: Rack, monkeypatch) -> None:
    (rack.repo / ".git/info/exclude").write_text("node_modules/\n", encoding="utf-8")
    (rack.repo / "node_modules/kit").mkdir(parents=True)
    for name in ("a.pem", "b.pem", "c.js"):
        (rack.repo / "node_modules/kit" / name).write_text("x" * 40, encoding="utf-8")
    monkeypatch.setattr(evidence, "IGNORED_LOOK_MAX", 2)
    a = on_branch(rack)
    a.ask("Add a setting", at=ago(20))
    a.write("settings.txt", "place = somewhere-invented\n")
    commit_all(a, at=ago(10))
    a.say("Added.")
    found = pinned(rack)
    assert "somewhere-invented" in json.dumps(found.packet) and "secret" not in {reason for _, reason in omitted(found)}


@pytest.mark.parametrize("now", ["a folder", "a pipe"])
def test_what_took_a_secret_files_place_is_no_file_and_stays_closed(rack: Rack, now: str) -> None:
    (rack.repo / ".env").write_text(f"WORD={SECRET}\n", encoding="utf-8")
    git(rack.repo, "add", "-A")
    git(rack.repo, "commit", "-q", "-m", "Keeps", at=ago(50))
    a = on_branch(rack)
    a.ask("Tidy it", at=ago(20))
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    (rack.repo / ".env").unlink()
    (rack.repo / ".env").mkdir() if now == "a folder" else os.mkfifo(rack.repo / ".env")
    a.write("settings.conf", "place = somewhere-invented\n")
    a.say("Tidied.")
    rack.offer()
    held = len(os.listdir("/dev/fd"))
    offer = rack.offer()
    assert len(os.listdir("/dev/fd")) <= held, "every descriptor is closed again"
    left_out = {left["label"] for left in offer["branch"]["leaves_out"] if left["reason"] == "secret"}
    assert left_out == ({".env"} if now == "a folder" else {".env", "settings.conf"}), "what a pipe gave is not known"


@pytest.mark.parametrize("folder", [".", "src", "src/fresh"])
def test_a_pipe_git_never_names_still_holds_back_what_may_be_a_copy(rack: Rack, folder: str) -> None:
    a = on_branch(rack)
    if folder == "src/fresh":
        a.write("src/fresh/one.ts", "one();\n")
    os.mkfifo(rack.repo / folder / ".env")
    a.ask("Tidy it", at=ago(20))
    a.write("settings.conf", f"word = {SECRET}\n")
    commit_all(a, at=ago(10))
    a.say("Tidied.")
    found = pinned(rack)
    assert SECRET not in json.dumps(found.packet) and ("settings.conf", "secret") in omitted(found)


def test_an_offer_never_wakes_who_waits_to_write_to_a_pipe(rack: Rack, request) -> None:
    two_turns(rack)
    pipe = rack.repo / ".env"
    os.mkfifo(pipe)
    waits = threading.Event()

    def serve() -> None:
        waits.set()
        os.close(os.open(pipe, os.O_WRONLY))  # as a password manager does: it goes on once somebody reads

    writer = threading.Thread(target=serve, daemon=True)

    def let_go() -> None:
        reader = os.open(pipe, os.O_RDONLY | os.O_NONBLOCK)
        writer.join(5)
        os.close(reader)
        assert not writer.is_alive()

    writer.start()
    request.addfinalizer(let_go)
    assert waits.wait(5)
    time.sleep(0.2)
    found = pinned(rack)
    assert check_freshness(rack.sources, found.packet["target"], found.digest)["state"] == "current"
    writer.join(0.2)
    assert writer.is_alive(), "it still waits: nothing opened the pipe"


@pytest.mark.parametrize("swapped", [False, True], ids=["as it was", "replaced after the first look"])
@pytest.mark.parametrize("path", ["folder", "pipe"])
def test_only_a_regular_file_is_opened_and_nothing_else_stays_open(tmp_path, monkeypatch, path: str, swapped: bool) -> None:
    if swapped:
        (tmp_path / "file").write_text("a file", encoding="utf-8")
        regular = os.stat(tmp_path / "file")
        monkeypatch.setattr(evidence.os, "stat", lambda *_args, **_more: regular)
    (tmp_path / "folder").mkdir()
    os.mkfifo(tmp_path / "pipe")
    held = len(os.listdir("/dev/fd"))
    for _ in range(5):
        with pytest.raises(OSError, match="not a regular file"):
            evidence._open_regular(str(tmp_path / path))
    assert len(os.listdir("/dev/fd")) == held


def test_a_line_of_a_settings_file_that_may_be_a_value_is_held_back(rack: Rack, monkeypatch) -> None:
    monkeypatch.setattr(evidence._BranchWork, "_secret_blobs", lambda work: setattr(work, "unread", True) or ({}, set()))
    lines = ["machine host login me password {}", "- {}", "export word={} # mine", "word: {} and more", "word = plainly"]
    a = on_branch(rack)
    a.ask("Tidy it", at=ago(20))
    for n, line in enumerate(lines):
        a.write(f"settings{n}.conf", line.format(SECRET) + "\n")
    commit_all(a, at=ago(10))
    a.say("Tidied.")
    found = pinned(rack)
    assert SECRET not in json.dumps(found.packet) and "plainly" not in json.dumps(found.packet)
    assert omitted(found) >= {(f"settings{n}.conf", "secret") for n in range(len(lines))}, lines


def test_with_no_list_of_its_commits_or_files_no_branch_is_offered(rack: Rack) -> None:
    two_turns(rack)
    assert "branch" in rack.offer()
    sources = rack.sources
    for silent in ("log", "diff-tree"):
        mute = lambda root, *args, silent=silent: None if args[0] == silent else sources.git(root, *args)  # noqa: E731
        rack.sources = replace(sources, git=mute)
        assert "branch" not in rack.offer(), silent


def test_a_secret_in_any_message_is_scrubbed(rack: Rack) -> None:
    a = on_branch(rack)
    for text in (f"Use {TOKEN} for it", "-----BEGIN " + "PRIVATE KEY-----\nabcd", f"or api_key={KEY}", "Rename it"):
        a.ask(text)
        a.edit("src/rename.ts", "line 20\n", "line twenty\n") if text == "Rename it" else None
        a.say("Done.")
    a.queued(f"password: {KEY}", "human")
    a.say("Done.")
    found = pinned(rack)
    everything = json.dumps(found.packet)
    assert TOKEN not in everything and KEY not in everything and "abcd" not in everything
    assert "Rename it" in "".join(texts(found, "request").values()), "a key with no end takes no message after it"
    assert ("The operator's request", "secret") in omitted(found)


def test_an_uncommitted_file_the_record_does_not_explain_is_only_named(rack: Rack) -> None:
    a = two_turns(rack, clean=True)
    a.ask("Again")
    a.edit("src/board.ts", "line 9\n", "line nine\n")
    (rack.repo / "scratch.ts").write_text(FOREIGN, encoding="utf-8")
    for name, line in (("rename", "line 30\n"), ("board", "line 35\n")):
        file = rack.repo / f"src/{name}.ts"
        file.write_text(file.read_text(encoding="utf-8").replace(line, FOREIGN + "\n"), encoding="utf-8")
    a.say("Done.")
    found = pinned(rack)
    change = texts(found, "change")
    assert omitted(found) == {(name, "unrelated") for name in ("scratch.ts", "src/rename.ts", "src/board.ts")}
    assert "+line twenty" in change["src/rename.ts"], "what is committed of it is no less evidence"
    assert "+line nine" in change["src/board.ts"] and "+line three" in change["src/board.ts"]


def test_a_file_with_no_text_is_only_named(rack: Rack) -> None:
    a = two_turns(rack, clean=True)
    a.ask("Again")
    for name in ("committed.bin", "uncommitted.bin"):
        a.write(name, "placeholder\n")
        (rack.repo / name).write_bytes(b"\x00\xff\xfe" * 40)
        if name == "committed.bin":
            commit_all(a)
    a.say("Done.")
    found = pinned(rack)
    assert omitted(found) >= {("committed.bin", "unreadable"), ("uncommitted.bin", "unreadable")}
    assert "src/board.ts" in texts(found, "change")


def test_a_test_it_ran_and_did_not_change_is_shown_as_it_stands(rack: Rack) -> None:
    git(rack.repo, "switch", "-q", "main")
    (rack.repo / "tests").mkdir(exist_ok=True)
    (rack.repo / "tests/old.test.ts").write_text("assert.ok(rename);\n", encoding="utf-8")
    git(rack.repo, "add", "-A")
    git(rack.repo, "commit", "-q", "-m", "An older test", at=ago(60))
    a = on_branch(rack)
    a.ask("Rename it", at=ago(20))
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    a.call("Bash", {"command": "npx vitest run tests/old.test.ts"}, "1 passed", {"stdout": "1 passed"})
    commit_all(a, at=ago(10))
    a.say("Done.")
    offered, found = offered_and_pinned(rack)
    assert "assert.ok(rename);" in texts(found, "test")["tests/old.test.ts"]
    assert offered["files"] == 1, "it is evidence, and no changed file"


def ended(rack: Rack, b: Agent) -> None:
    """The session is gone from the rack. Its transcript is still known."""
    b.row["live"] = False


def test_what_a_session_that_ended_wrote_here_is_named_and_not_shown(rack: Rack) -> None:
    a = on_branch(rack)
    a.ask("Rename it")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    b = rack.agent("rs-dev-b", B)
    b.ask("Mine")
    b.edit("src/rename.ts", "line 30\n", FOREIGN + "\n")
    b.write("theirs.ts", FOREIGN)
    b.say("Done.")
    commit_all(a)
    ended(rack, b)
    a.say("Done.")
    found = pinned(rack)
    assert omitted(found) >= {("src/rename.ts", "unrelated"), ("theirs.ts", "unrelated")}
    assert "+line twenty" in texts(found, "change")["src/rename.ts"]


@pytest.mark.parametrize("how", ["before the session", "in another checkout", "cherry-picked", "rebased"])
def test_a_commit_the_session_did_not_make_is_named_and_not_shown(rack: Rack, how: str) -> None:
    if how != "before the session":
        tree = rack.repo.parent / "tree"
        git(rack.repo, "worktree", "add", "-q", "-b", "theirs", str(tree), at=ago(50))
        (tree / "theirs.ts").write_text(FOREIGN, encoding="utf-8")
        git(tree, "add", "-A")
        git(tree, "commit", "-q", "-m", "Theirs", at=ago(45))
    a = on_branch(rack)
    a.row["created_at"] = ago(29.5)
    if how == "before the session":
        (rack.repo / "theirs.ts").write_text(FOREIGN, encoding="utf-8")
        git(rack.repo, "add", "-A")
        git(rack.repo, "commit", "-q", "-m", "Theirs", at=ago(30))
    elif how == "in another checkout":
        git(rack.repo, "merge", "-q", "--ff-only", "theirs", at=ago(28))
    elif how == "cherry-picked":
        git(rack.repo, "cherry-pick", "theirs")
    a.ask("Rename it")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    commit_all(a)
    if how == "rebased":
        git(rack.repo, "rebase", "-q", "theirs")
    a.say("Done.")
    found = pinned(rack)
    assert ("theirs.ts", "unrelated") in omitted(found)
    assert set(texts(found, "change")) == {"src/rename.ts"}
    assert found.packet["changed_files"] == LISTED


def test_an_amend_and_a_rebase_leave_a_commit_the_sessions(rack: Rack) -> None:
    a = on_branch(rack)
    a.ask("Rename it")
    a.shell_edit("src/rename.ts", "line 20", "line twenty")
    commit_all(a)
    (rack.repo / "made-by-a-script.ts").write_text("made();\n", encoding="utf-8")
    git(rack.repo, "add", "-A")
    git(rack.repo, "commit", "-q", "--amend", "--no-edit")
    git(rack.repo, "switch", "-q", "main")
    git(rack.repo, "commit", "-q", "--allow-empty", "-m", "Moved on", at=ago(5))
    git(rack.repo, "switch", "-q", NAME)
    git(rack.repo, "rebase", "-q", "main")
    a.say("Done.")
    assert set(shown(read_once(rack))) == {"src/rename.ts", "made-by-a-script.ts"}


# ── Too large for one packet ──────────────────────────────────────────────────────────────────────────────────────


def test_a_branch_too_large_leaves_its_largest_files_out_by_name(rack: Rack) -> None:
    a = on_branch(rack)
    a.ask("Write a lot")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    for n in range(8):
        a.write(f"src/big{n}.ts", f"call({n});\n" * (4500 + n))
    commit_all(a)
    a.say("Written.")
    offered, found = offered_and_pinned(rack)
    left = {one["label"] for one in offered["leaves_out"] if one["reason"] == "too_large"}
    assert left == {"src/big5.ts", "src/big6.ts", "src/big7.ts"} and offered["files"] == 9
    assert set(shown(found)) == {"src/rename.ts", *(f"src/big{n}.ts" for n in range(5))}
    assert found.packet["changed_files"] == WHOLE, "each is still named"


def test_a_branch_of_more_files_than_a_packet_has_places_for(rack: Rack) -> None:
    a = on_branch(rack)
    a.ask("Generate them")
    for n in range(80):
        (rack.repo / f"made{n:02}.ts").write_text(f"made({n});\n", encoding="utf-8")
    a.edit("src/rename.ts", "line 20\n", "line twenty\n")
    commit_all(a)
    a.say("Done.")
    offered, found = offered_and_pinned(rack)
    assert "src/rename.ts" in texts(found, "change"), "what this session's record shows has a place first"
    assert offered["files"] == 81 and len(found.packet["evidence"]) <= 64


# ── Pinned, and stale ─────────────────────────────────────────────────────────────────────────────────────────────


def new_commit(rack: Rack, a: Agent) -> None:
    git(rack.repo, "commit", "-q", "-a", "-m", "By hand")


def edit_by_hand(rack: Rack, a: Agent) -> None:
    (rack.repo / "src/board.ts").write_text(BASE, encoding="utf-8")


def new_file_by_hand(rack: Rack, a: Agent) -> None:
    (rack.repo / "new.ts").write_text(FOREIGN, encoding="utf-8")


def new_turn(rack: Rack, a: Agent) -> None:
    a.ask("One more thing")
    a.say("Done.")


def test_what_moves_between_the_offer_and_start_is_a_refusal_with_a_new_offer(rack: Rack) -> None:
    a = two_turns(rack)
    found = pinned(rack)
    target, digest = found.packet["target"], found.digest
    assert check_freshness(rack.sources, target, digest)["state"] == "current"
    for moves in (new_commit, edit_by_hand, new_file_by_hand, new_turn):  # each moves what the one before left on offer
        moves(rack, a)
        with pytest.raises(EvidenceRefused) as refusal:
            rack.pin(target)
        assert (refusal.value.code, refusal.value.reason) == ("stale_target", "evidence_changed"), moves.__name__
        now = check_freshness(rack.sources, target, digest)
        assert (now["state"], now["moved"]) == ("stale", "turn" if moves is new_turn else "revision"), moves.__name__
        again = branch(rack)["target"]
        assert refusal.value.offer["branch"]["target"] == again != target, moves.__name__
        target, digest = again, None


def test_a_running_turn_is_a_refusal(rack: Rack) -> None:
    a = two_turns(rack)
    target = branch(rack)["target"]
    a.ask("One more thing")
    a.row["state"] = "busy"
    with pytest.raises(EvidenceRefused) as refusal:
        rack.pin(target)
    assert refusal.value.code == "not_finished" and rack.offer() == {"state": "none", "reason": "busy"}


def test_it_is_read_twice_and_pinned_only_when_both_agree(rack: Rack, monkeypatch: pytest.MonkeyPatch) -> None:
    two_turns(rack)
    target, real, calls = branch(rack)["target"], evidence._branch_packet, []

    def commit_after_the_first(capture):
        calls.append(capture)
        if len(calls) == 2:
            git(rack.repo, "commit", "-q", "-a", "-m", "In between")
        return real(capture)

    monkeypatch.setattr(evidence, "_branch_packet", lambda capture: commit_after_the_first(capture))
    calls.append(None)
    with pytest.raises(EvidenceRefused) as refusal:
        evidence.collect_evidence(rack.sources, target)
    assert refusal.value.code == "stale_target"


def test_freshness_when_the_checkout_left_the_branch_and_when_it_is_gone(rack: Rack) -> None:
    two_turns(rack, clean=True)
    found = pinned(rack)
    target = found.packet["target"]
    git(rack.repo, "switch", "-q", "main")
    now = check_freshness(rack.sources, target, found.digest)
    assert (now["state"], now["moved"], now["now"]) == ("stale", "revision", None)
    shutil.rmtree(rack.repo)
    assert check_freshness(rack.sources, target, found.digest)["state"] == "unknown", "never current"
    rack.agents.clear()
    assert check_freshness(rack.sources, target, found.digest)["state"] == "unknown"
    assert packet_issue(found.packet) is None and evidence_digest(found.packet["evidence"]) == found.digest


def test_a_session_that_comes_beside_makes_no_review_stale(rack: Rack) -> None:
    two_turns(rack)
    found = pinned(rack)
    another_live_session(rack, None)  # type: ignore[arg-type]
    assert check_freshness(rack.sources, found.packet["target"], found.digest)["state"] == "current"


# ── The branch itself (review_branch.py) ──────────────────────────────────────────────────────────────────────────


def test_a_branch_git_cannot_place_is_none(rack: Rack) -> None:
    git(rack.repo, "switch", "-q", "--orphan", "alone")
    assert branch_of(run_git, str(rack.repo)) is None, "nothing is committed on it"
    git(rack.repo, "commit", "-q", "--allow-empty", "-m", "Start")
    assert branch_of(run_git, str(rack.repo)) is None, "it left no base"
    assert branch_of(run_git, os.path.join(rack.repo, "no-such-place")) is None
