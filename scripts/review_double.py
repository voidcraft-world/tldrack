"""The `tldrack` CLI of a sealed dev rack whose reviewer is a test double, behind the bridge's real routes.

    python3 scripts/dev_rack.py start --tldrack "uv run --project bridge python scripts/review_double.py"

(from the root of the checkout). `tldrack up` in that rack starts its bridge through this file too, and so does a
restart of it. What is real: the routes and their guards, the evidence, the store, the findings, the launch in its own
process with a deadline and a cancel, the answer's validation. What is not: the client is the script this file writes, its
login and its plan's use are invented, and it runs with no sandbox and no canary, because it is not the program those hold. It starts no model
and opens no connection. **It proves the transport, never what a model would find.**

WHY A NORMAL BRIDGE CANNOT DO THIS. The package holds no switch for it: no flag, no setting, no variable, no test client.
`tldrack.main.bridge_review_setup` hands over the operator's own login or none, and only this file replaces it, in its own
process, and the draw below the same way. The switches stay the rack's: a test sets `adversarial_review` or `lead_lessons`
on, as an operator does. And this file runs only inside the seal (`sealed_root`): the bridge directories in its environment are the ones of a rack that
`scripts/dev_rack.py` recorded, on the ports of that record, which are never the live ones.

A LEAD'S WORKERS ARE DOUBLES TOO (`WORKER`): a `claude` and a `codex` that draw the empty input the bridge looks for, take the
line it types, send the hooks of a turn, and run the command that the first line of a worker, or of a fix job's session, names. Anything else typed there is run
as a shell would. A first prompt on the command line that names a `tldrack` command, as a playbook step's does, is a turn that runs
it before anything is typed. One that names `tldrack lesson brief` is the session that reads a finished run or a problem: it also sends the
answer below with `tldrack lesson answer`, once. So `POST /lead/spawn` is real from the route to the brief on the worker's screen, and no model is asked. The
bridge finds them first on its PATH, and each pane's shell reads its profile from the double's own directory (`ZDOTDIR`), which
puts them first again: on this rack neither name reaches a program of the operator's.

A SPEED CASE'S KEY IS TOLD, NEVER RUN. A line that is `speed-probe <nonce>` alone sends no hook and starts nothing: the screen says
`received <nonce>`, and `probes/<pane number>.jsonl` gets the nonce and when the line's first and last byte came, on the clocks of
`time.monotonic_ns` and `time.time_ns`. So `scripts/speed_fixture.py` knows that a key was accepted, and not only echoed.

GITHUB IS A DOUBLE TOO (`GH`, `SSH`): a `gh` in that same directory, which knows the pull requests that a test named, merges one
that a test described, and does nothing else. So no rack of this file asks GitHub about an invented repository with the
operator's login. A repository whose `core.sshCommand` is that
`ssh`, and whose origin reads `git@github.com:…`, is fetched from the rack's own `origin.git`.

`--lesson-draw <0 up to 1>`, before the command, is what every draw of a held-out step gives (`lessons/assign.py` `_arm`), so a
journey knows which of three matching steps goes without: 0 the first, 0.4 the second, 0.9 the third. A restart keeps it.

WHAT A TEST CONTROLS, in `<root>/review-double/`:

- `packets/<session id>.json` appears with exactly what the client was sent, once per launch, and with the record that a
  session was given to read;
- `hold`, while it exists, keeps the client waiting after that: time for a cancel, a close or a restart, or for the
  test to read the packet and write its answer with the packet's own ids. A worker that starts meanwhile draws no input, so
  its first line waits in the bridge;
- `answer.json` is the answer (`review_answer_schema` of schemas/src/reviews.ts, `lesson_answer_schema` of
  schemas/src/lessons.ts, or anything a test wants refused). Absent, a review is clean, every claim held by the first piece
  of evidence, and a run teaches nothing (`none`);
- `workers/<session>.json` appears once a worker ran the command its first line or its first prompt named: `cli`, `command`,
  `status`, `said`, which for a reflection are those of its answer. So the files are also the count of the agents that were started;
- `pulls.json` is what GitHub says of each pull request, by its link: `landed`, `open` or `closed`. One that is not in it, and
  anything else that `gh` is asked, fails as what the login cannot see does. The bridge keeps an answer that is not `landed` for
  a minute (`fixes/landed.py`), and until a restart. One that a fix job may merge is described instead: `{"state": "open",
  "branch": "FIX-…", "head": "<40 hex>"}`, with `checks` (`green`, `red`, `running` or `none`), `merges: false` for a conflict and
  the `files` it changes, where a test wants another than green, true and one source file, the `title` and `body` a review
  of it reads, and `opened` (GitHub's `createdAt`), without which no automatic review takes it. Its merge makes it `landed`;
- `index.json` is GitHub's own list of the repository's pull requests, as rows of `gh pr list --json`: while it is there `gh` is
  logged in and answers that list, open or all, the open one with an ETag too, and the merge words of those in it. `index-answers.jsonl` gets a line for each
  list it gave, with the states in it and when, on the clock of `time.monotonic_ns`. Absent, both fail, as they always did here;
- `checkmark`, while it exists, stands in for Laya: every turn that ends draws the ✅ on its row. Absent, none is judged;
- `unavailable`, while it exists, takes the login away: the capability is `no_login`, as on a normal bridge.
"""

from __future__ import annotations

import functools
import os
import shlex
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import dev_rack  # noqa: E402 — a sibling script, importable once its directory is

FOLDER = "review-double"
#: A subscription token's shape, and nobody's: spelled in parts for the scan that looks for real ones.
INVENTED_TOKEN = "sk-" + "ant-oat01-" + "invented" * 4

CLIENT = """\
#!{python}
import json, os, sys, time

if sys.argv[1:] == ["--version"]:
    print({version!r} + " (Claude Code)")
    sys.exit()
here = {here!r}
packet = json.loads(sys.stdin.buffer.read())
name = os.path.join(here, "packets", sys.argv[sys.argv.index("--session-id") + 1] + ".json")
with open(name + ".part", "w", encoding="utf-8") as file:
    json.dump(packet, file)
os.replace(name + ".part", name)
while os.path.exists(os.path.join(here, "hold")):
    time.sleep(0.02)
try:
    with open(os.path.join(here, "answer.json"), encoding="utf-8") as file:
        answer = json.load(file)
except FileNotFoundError:
    read = [packet["evidence"][0]["id"]]
    looked = "A test double looked"
    held = [dict(task=task["id"], verdict="held", checked=looked, evidence=read) for task in packet["tasks"]]
    answer = dict(coverage=held, concerns=[])
plan = dict(status="allowed", isUsingOverage=False, unifiedWindows=dict())
usage = dict(input_tokens=1, cache_read_input_tokens=0, output_tokens=1)
for event in (
    dict(type="system", subtype="init", apiKeySource="none", model="claude-opus-5-6", tools=["StructuredOutput"], mcp_servers=[]),
    dict(type="rate_limit_event", rate_limit_info=plan),
    dict(type="result", subtype="success", is_error=False, num_turns=1, duration_ms=1, total_cost_usd=0.0, usage=usage,
         structured_output=answer),
):
    print(json.dumps(event), flush=True)
"""

#: An agent CLI in a worker's pane, `claude` or `codex` by the name it is run by. What of a screen the bridge reads before it
#: types: owned by `bridge/tldrack/pane_typist.py` — see the note there.
WORKER = r"""#!{python}
import json, os, re, shlex, subprocess, sys, time, tty, urllib.request, uuid

READS_A_RUN = "tldrack lesson brief"

asked = " ".join(sys.argv[1:])
answers = {{  # what the bridge asks of a CLI before it starts a worker on it
    "--help": '--permission-mode <mode>  (choices: "auto")\n--approve-for-me\n--no-daemon',
    "auth status": json.dumps(dict(loggedIn=True, authMethod="claude.ai", apiProvider="firstParty")),
    "login status": "Logged in using ChatGPT",
}}
prompted = re.search("Run `(tldrack [^`]+)`", sys.argv[-1]) if sys.stdin.isatty() else None
if not prompted and (asked in answers or (asked and not asked.startswith("-")) or not sys.stdin.isatty()):
    print(answers.get(asked, ""))
    sys.exit()
here, cli = {here!r}, os.path.basename(sys.argv[0])
conversation, pane = str(uuid.uuid4()), os.environ["TMUX_PANE"]
rule = "\u2500" * 40


def hook(event, **more):
    url = "http://127.0.0.1:" + os.environ["TLDRACK_STATUS_PORT"] + "/hook?event=" + event
    body = json.dumps(dict(session_id=conversation, cwd=os.getcwd(), **more)).encode()
    headers = dict({{"Content-Type": "application/json", "X-VC-Pane": pane}})
    try:
        urllib.request.urlopen(urllib.request.Request(url, body, headers), timeout=5).read()
    except OSError:
        pass  # a hook that fails never stops an agent


received = []  # the last probe's answer, above the box


def draw(typed):
    if cli == "claude":
        box = [*received, rule, "\u276f " + typed, rule]
    else:
        box = [*received, "\u203a " + (typed or "Ask Codex to do anything"), "", "  ? for shortcuts"]
    sys.stdout.write("\x1b[2J\x1b[H" + "\r\n".join(box))
    sys.stdout.flush()


def typed_line():
    typed, came = b"", []
    draw("")
    while not typed.endswith(b"\r"):
        got = os.read(0, 4096)
        came.append(dict(monotonic_ns=time.monotonic_ns(), time_ns=time.time_ns()))
        if not got:
            sys.exit()
        typed += got
        draw(typed.decode("utf-8", "ignore").rstrip("\r"))
    return typed.decode("utf-8").rstrip("\r"), came[0], came[-1]


def probed(line, first, last):  # a speed case's key: told, and never run
    nonce = re.fullmatch("speed-probe ([0-9a-f]{{8,64}})", line)
    if nonce:
        received[:] = ["received " + nonce.group(1)]
        os.makedirs(os.path.join(here, "probes"), exist_ok=True)
        with open(os.path.join(here, "probes", pane.lstrip("%") + ".jsonl"), "a", encoding="utf-8") as file:
            file.write(json.dumps(dict(nonce=nonce.group(1), first=first, last=last)) + "\n")
    return nonce


def held():
    while os.path.exists(os.path.join(here, "hold")):
        time.sleep(0.02)


def run(command):
    return subprocess.run(command, shell=True, stdin=subprocess.DEVNULL, capture_output=True, text=True)


def reflect(command):  # the record, then the test's answer to it, or that it teaches nothing
    ran = run(command)
    told = re.search("JSON file '([^']+)'", ran.stdout)
    if not told:
        return ran
    with open(told.group(1), encoding="utf-8") as file:
        packet = json.load(file)
    name, wanted = os.path.join(here, "packets", conversation + ".json"), os.path.join(here, "answer.json")
    os.makedirs(os.path.dirname(name), exist_ok=True)
    with open(name + ".part", "w", encoding="utf-8") as file:
        json.dump(packet, file)
    os.replace(name + ".part", name)
    held()
    if os.path.exists(wanted):
        return run("tldrack lesson answer " + shlex.quote(wanted))
    looked = "A test double looked"
    tried = [dict(what="What the run did", verdict="no_effect", why=looked, evidence=[packet["evidence"][0]["id"]])]
    answer = json.dumps(dict(tried=tried, none=dict(reason=looked + " and found nothing new")))
    return run("printf %s " + shlex.quote(answer) + " | tldrack lesson answer -")


def run_named(command):  # what the first words to this agent name: a test reads what came of it
    ran = reflect(command) if command == READS_A_RUN else run(command)
    name_of = ["tmux", "display-message", "-p", "-t", pane, "#S"]
    session = subprocess.run(name_of, capture_output=True, text=True, check=True).stdout.strip()
    name = os.path.join(here, "workers", session + ".json")
    with open(name + ".part", "w", encoding="utf-8") as file:
        json.dump(dict(cli=cli, command=command, status=ran.returncode, said=ran.stdout + ran.stderr), file)
    os.replace(name + ".part", name)


if not prompted or prompted.group(1) != READS_A_RUN:  # that one waits with its record in hand
    held()
tty.setraw(0)
if prompted:
    draw("")
    time.sleep(1)  # the bridge looks for a pane it does not know every half second, and a model takes longer to say a word
    hook("UserPromptSubmit", prompt=sys.argv[-1])
    run_named(prompted.group(1))
    hook("Stop", last_assistant_message="I read it.")
while True:
    line, first, last = typed_line()
    if probed(line, first, last):
        continue
    draw("")
    hook("UserPromptSubmit", prompt=line)
    named = re.search("[Rr]un `(tldrack [^`]+)`", line) if line.startswith(("<lead-message", "<rack-fix")) else None
    if named:
        run_named(named.group(1))
    else:
        run(line)
    hook("Stop", last_assistant_message="Done.")
"""

#: GitHub, as far as `fixes/landed.py` and `fixes/finish.py` ask: what a pull request became, whether its merge commit is on the
#: default branch, and what decides whether one may merge. That commit is the pull request's number as a hash. It takes a merge
#: of a pull request that a test described, at the commit named there, open and with green checks. Everything else fails.
GH = """\
#!{python}
import hashlib, json, os, re, sys, time

HOST, STATES = "https://github.com/", dict(landed="MERGED", open="OPEN", closed="CLOSED")
CHECKS = dict(green=("COMPLETED", "SUCCESS"), red=("COMPLETED", "FAILURE"), running=("IN_PROGRESS", ""))
asked, file_of = sys.argv[1:], os.path.join({here!r}, "pulls.json")
try:
    with open(file_of, encoding="utf-8") as file:
        pulls = {{link: one if isinstance(one, dict) else dict(state=one) for link, one in json.load(file).items()}}
except FileNotFoundError:
    pulls = dict()


def option(name):
    return asked[asked.index(name) + 1] if name in asked[:-1] else None


def listed():  # the repository's own list, as the worktree plugin asks for it. None: no test wrote one
    try:
        with open(os.path.join({here!r}, "index.json"), encoding="utf-8") as file:
            rows = json.load(file)
    except FileNotFoundError:
        return None
    if asked == ["auth", "status"]:
        return "Logged in to github.com", None
    if asked[:2] == ["pr", "list"] and option("--state") in ("all", "open"):
        rows = [row for row in rows if option("--state") == "all" or row["state"] == "OPEN"]
        fields = option("--json").split(",")
        return json.dumps([{{name: row.get(name) for name in fields}} for row in rows]), dict(
            asked=option("--state"), states={{str(row["number"]): row["state"] for row in rows}})
    if asked[:2] == ["api", "-i"] and asked[2].partition("?")[0].endswith("/pulls"):  # `open_look.py`: only a new list has a line
        rows = [row for row in rows if row["state"] == "OPEN"]
        body = json.dumps([[row["number"], row["headRefName"], row.get("headRefOid")] for row in rows])
        tag = '"%s"' % hashlib.sha256(body.encode()).hexdigest()
        if option("-H") == "If-None-Match: " + tag:
            return "HTTP/2.0 304 Not Modified\\nEtag: " + tag + "\\n", None
        return "HTTP/2.0 200 OK\\nEtag: " + tag + "\\n\\n" + body, dict(
            asked="open", states={{str(row["number"]): row["state"] for row in rows}})
    if asked[:2] == ["api", "graphql"]:
        wanted = set(map(int, re.findall("pullRequest\\(number:([0-9]+)\\)", " ".join(asked))))
        ready = dict(isDraft=False, mergeable="MERGEABLE", mergeStateStatus="CLEAN", reviewDecision=None, commits=dict(nodes=[]))
        found = {{"p%d" % row["number"]: dict(ready, number=row["number"], state=row["state"]) for row in rows if row["number"] in wanted}}
        return json.dumps(dict(data=dict(repository=found))), None
    return None


def rollup(one):
    status, conclusion = CHECKS.get(one.get("checks", "green"), (None, None))
    return [dict(name="tests", status=status, conclusion=conclusion)] if status else []


def commit(link):
    return format(int(link.rpartition("/")[2]), "040x")


def answer():
    what, repository = asked[:2], (option("--repo") or "").removeprefix("github.com/")
    if what[:1] == ["api"]:
        path = next((one for one in asked if one.startswith("repos/")), "").partition("?")[0].removeprefix("repos/")
        repository, compared, wanted = path.partition("/compare/HEAD...")
        if compared:
            merged = [link for link, one in pulls.items() if one["state"] == "landed" and link.startswith(HOST + repository + "/pull/")]
            return json.dumps(dict(status="behind", base=wanted)) if wanted in map(commit, merged) else None
        one = pulls.get(HOST + path.removesuffix("/files").replace("/pulls/", "/pull/"))
        described = one if one and "branch" in one and path.endswith("/files") else None
        return "\\n".join(json.dumps(["modified", name, None]) for name in files(described)) if described else None
    described = [one for link, one in pulls.items() if "branch" in one and link.startswith(HOST + (repository or asked[2]) + "/pull/")]
    if what == ["repo", "view"] and any(link.startswith(HOST + asked[2] + "/pull/") for link in pulls):
        return json.dumps(dict(defaultBranchRef=dict(name="main"), squashMergeAllowed=True))
    if what == ["pr", "list"] and described:
        return json.dumps([dict(mergeCommit=None, statusCheckRollup=rollup(dict()))])
    link = HOST + repository + "/pull/" + asked[2]
    one = pulls.get(link)
    if one is None or one["state"] not in STATES:
        return None
    if what == ["pr", "merge"]:
        fits = "branch" in one and one["state"] == "open" and rollup(one) == rollup(dict())
        if not fits or option("--match-head-commit") != one["head"] or "--admin" in asked or "--auto" in asked:
            return None
        one["state"] = "landed"
        with open(file_of + ".part", "w", encoding="utf-8") as file:
            json.dump(pulls, file)
        os.replace(file_of + ".part", file_of)
        return ""
    if what != ["pr", "view"]:
        return None
    said = dict(number=int(asked[2]), url=link, state=STATES[one["state"]], mergeCommit=None)
    if one["state"] == "landed":
        said["mergeCommit"] = dict(oid=commit(link))
    if "branch" in one:
        merges = one.get("merges", True)
        said.update(headRefName=one["branch"], headRefOid=one["head"], baseRefName="main", isDraft=False, isCrossRepository=False)
        said.update(mergeable="MERGEABLE" if merges else "CONFLICTING", mergeStateStatus="CLEAN" if merges else "DIRTY")
        said.update(statusCheckRollup=rollup(one), changedFiles=len(files(one)))
        said.update(title=one.get("title", ""), body=one.get("body", ""), createdAt=one.get("opened"))
    return json.dumps(said)


def files(one):
    return one.get("files", ["src/shop.py"])


of_list = listed()
if of_list:
    print(of_list[0], flush=True)
    if of_list[1]:
        with open(os.path.join({here!r}, "index-answers.jsonl"), "a", encoding="utf-8") as file:
            file.write(json.dumps(dict(of_list[1], monotonic_ns=time.monotonic_ns())) + "\\n")
    sys.exit()
said = answer() if len(asked) > 2 else None
if said is None:
    sys.exit("gh: Not Found (HTTP 404)")
print(said)
"""

#: An `ssh` that reaches one place: what git fetches by it is the rack's own `origin.git`. A repository names it in its own
#: `core.sshCommand`, because the bridge runs git on a PATH of its own (`lead/close.py` `run_git`).
SSH = """\
#!/bin/sh
for said; do :; done
case "$said" in "git-upload-pack "*) exec git upload-pack {origin} ;; esac
echo "ssh: this rack reaches no other machine" >&2
exit 255
"""

#: `tldrack` as a worker types it: this checkout's, whatever the machine has installed and whatever folder the worker is
#: in (`-I`: owned by bridge/tldrack/own_python.py — see the note there).
TLDRACK = """\
#!/bin/sh
exec {python} -I -m tldrack.main "$@"
"""


def sealed_root(environ: dict[str, str]) -> Path:
    """The root of the sealed rack this environment is inside, or RackError. The record is dev_rack.py's, and every
    directory and port must be the ones it makes for that root."""
    config = environ.get("TLDRACK_CONFIG_DIR")
    if not config:
        raise dev_rack.RackError("a review double runs only inside a sealed dev rack (scripts/dev_rack.py)")
    rack = next((dev_rack.Rack.load(root) for root in Path(config).parents if (root / dev_rack.RECORD_FILE).is_file()), None)
    if rack is None:
        raise dev_rack.RackError(f"{config} belongs to no sealed dev rack: no {dev_rack.RECORD_FILE} above it")
    dev_rack.refuse_live_ports(rack.port, rack.status_port)
    wanted = {name: str(path) for name, path in dev_rack.sealed_dirs(Path(rack.root)).items()}
    wanted |= {"TLDRACK_PORT": str(rack.port), "TLDRACK_STATUS_PORT": str(rack.status_port)}
    unsealed = sorted(name for name, value in wanted.items() if environ.get(name) != value)
    if unsealed:
        raise dev_rack.RackError(f"not inside the seal of {rack.root}: {', '.join(unsealed)}")
    return Path(rack.root)


def refuse_other_ports(argv: list[str], environ: dict[str, str]) -> None:
    """A port named on the command line is the seal's too: the CLI believes it over the environment."""
    for flag, name in (("--port", "TLDRACK_PORT"), ("--status-port", "TLDRACK_STATUS_PORT")):
        given = [(arg.partition("="), after) for arg, after in zip(argv, [*argv[1:], ""], strict=True)]
        named = [value if equals else after for (said, equals, value), after in given if said == flag]
        if any(value != environ[name] for value in named):
            raise dev_rack.RackError(f"{flag} is not this sealed rack's {environ[name]}")


class NoSandbox:
    """The double is not a program to hold in: this file wrote it."""

    def available(self) -> bool:
        return True

    def argv(self, client: str, scratch: str, port: int) -> list[str]:
        return [client]


def write_program(path: Path, text: str) -> None:
    """`text` as an executable at `path`, whole at every moment; left alone when it is there already."""
    if path.exists() and path.read_text(encoding="utf-8") == text:
        return
    part = path.with_suffix(".part")
    part.write_text(text, encoding="utf-8")
    part.chmod(0o700)
    part.replace(path)


def double_workers(root: Path, environ: dict[str, str]) -> dict[str, str]:
    """The variables that make every `claude`, `codex`, `gh` and `tldrack` of the rack at `root` the double's, its programs
    written on the way."""
    here = root / FOLDER
    programs, profile = here / "bin", here / "zsh"
    for folder in (programs, profile, here / "workers"):
        folder.mkdir(parents=True, exist_ok=True)
    for cli in ("claude", "codex"):
        write_program(programs / cli, WORKER.format(python=sys.executable, here=str(here)))
    write_program(programs / "gh", GH.format(python=sys.executable, here=str(here)))
    write_program(programs / "ssh", SSH.format(origin=shlex.quote(str(root / "origin.git"))))
    write_program(programs / "tldrack", TLDRACK.format(python=shlex.quote(sys.executable)))
    # Ubuntu's /etc/zsh/zshrc runs `compinit`, which stops at a question when anyone may write to a completion directory. On
    # GitHub's runners anyone may, so no agent CLI ever started in a pane there. This is that file's own way to say no.
    (profile / ".zshenv").write_text("skip_global_compinit=1\n", encoding="utf-8")
    # `.zlogin` is read last, after a system file that puts its own directories first (macOS's `path_helper`).
    (profile / ".zlogin").write_text(f"export PATH={shlex.quote(str(programs))}:$PATH\n", encoding="utf-8")
    return {"PATH": f"{programs}{os.pathsep}{environ.get('PATH', os.defpath)}", "ZDOTDIR": str(profile)}


def take_draw(argv: list[str]) -> tuple[list[str], float | None]:
    """`argv` without a leading `--lesson-draw <number>`, and the number."""
    if argv[:1] != ["--lesson-draw"]:
        return argv, None
    try:
        draw = float(argv[1])
    except (IndexError, ValueError):
        draw = -1.0
    if not 0 <= draw < 1:
        raise dev_rack.RackError("--lesson-draw takes a number from 0 up to 1, 1 left out")
    return argv[2:], draw


def double_setup(root: Path, plans: Any) -> Any:
    """The `ReviewSetup` of the double at `root`, its client written on the way."""
    from tldrack.reviewer import PROVEN_CLIENTS, ReviewLogin, ReviewSetup
    from tldrack.usage import USAGE_WINDOWS

    here = root / FOLDER
    (here / "packets").mkdir(parents=True, exist_ok=True)
    client = here / "claude"
    write_program(client, CLIENT.format(python=sys.executable, version=PROVEN_CLIENTS[0], here=str(here)))
    return ReviewSetup(
        client=str(client),
        login=None if (here / "unavailable").exists() else ReviewLogin("review-double", INVENTED_TOKEN),
        plans=plans,
        usage=lambda _account: {**{name: {"used_percentage": 1.0} for name in USAGE_WINDOWS}, "age_seconds": 0.0},
        isolation=NoSandbox(),
        canary=lambda _isolation: True,
    )


def draw_checkmarks(store: Any, flag: Path) -> None:
    """Judge every turn that ends as done while `flag` is there: the verdict lands on the row as Laya's would."""
    begin = store.begin_open_work

    def begin_open_work(self: Any, session: str, *when: Any) -> int | None:
        token = begin(self, session, *when)
        if token is not None and flag.exists():
            verdict = {"p": 0.0, "v": 1, "model": "review-double", "at": 0.5, "done_at": 0.5, "decision_id": None}
            self.set_open_work(session, token, {**verdict, "ended_at": self.turn_ended(session, token)})
        return token

    store.begin_open_work = begin_open_work


def main() -> None:
    environ = dict(os.environ)
    try:
        root = sealed_root(environ)
        argv, draw = take_draw(sys.argv[1:])
        refuse_other_ports(argv, environ)
    except dev_rack.RackError as refused:
        sys.exit(f"review-double: {refused}")
    from tldrack import ensure
    from tldrack import main as bridge

    mine = sys.argv[1 : len(sys.argv) - len(argv)]
    sys.argv[1:] = argv
    real_argv = ensure.bridge_argv

    def bridge_argv(python: str, *rest: Any) -> list[str]:
        """`up` starts the bridge through this file, with the arguments it would have had."""
        argv = real_argv(python, *rest)
        given = argv[argv.index("tldrack.main") + 1 :]
        return [python, str(Path(__file__).resolve()), *mine, *given]

    ensure.bridge_argv = bridge_argv
    # The worktree plugin lists the trees under its own root alone, and that is in the operator's home unless it is named.
    os.environ["WORKTREE_ROOT"] = str(root / "trees")
    os.environ.update(double_workers(root, environ))
    if draw is not None:
        bridge.StepLessons = functools.partial(bridge.StepLessons, chance=lambda: draw)
    bridge.bridge_review_setup = lambda _profiles, plans, _usage: double_setup(root, plans)
    draw_checkmarks(bridge.StatusStore, root / FOLDER / "checkmark")
    bridge.main()


if __name__ == "__main__":
    main()
