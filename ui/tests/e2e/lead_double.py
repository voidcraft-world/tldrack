"""What a LEAD launch and `lead spawn` leave in a sealed rack's store, for sessions that are shells. `harness.ts` runs it.

    uv run --project bridge python ui/tests/e2e/lead_double.py <the rack's root> launched <session> <lineage> [<reviews JSON>]
    uv run --project bridge python ui/tests/e2e/lead_double.py <the rack's root> spawned <run> <step> <session> <lineage>

A worker's branch has its session's name. `map-history <repo key> <label> <count>` leaves that many ended runs, two reports
each, without launching sessions.

WHY. A sealed rack has no account to launch a coordinator or a worker on, so `POST /lead/launch` and `/lead/spawn` start
nothing there, and no journey may start a real agent. Everything after those two is the bridge's own: a journey calls its
routes from the shell's pane with the key `launched` prints. On a rack whose agent CLIs are doubles (`scripts/review_double.py`)
`/lead/spawn` is the bridge's own too, and a journey that takes one needs `launched` alone. What a launch refuses and what it
stores is held by `bridge/tests/test_lead_review_policy.py`, not here.

IT WRITES ONLY INSIDE A SEAL: the root is one `scripts/dev_rack.py` recorded, and every directory comes from that record.
"""

from __future__ import annotations

import json
import os
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))

import dev_rack  # noqa: E402 — a sibling of the checkout's other scripts


def main(root: str, verb: str, *given: str) -> None:
    rack = dev_rack.Rack.load(Path(root))
    dev_rack.refuse_live_ports(rack.port, rack.status_port)
    for name in [name for name in os.environ if name.startswith(dev_rack.SHED_PREFIXES)]:
        del os.environ[name]
    os.environ.update({name: str(path) for name, path in dev_rack.sealed_dirs(Path(rack.root)).items()})

    from tldrack.lead.keys import LeadKeys, key_dir
    from tldrack.lead.runs import LeadRuns
    from tldrack.rack_db import RackDb, resolve_rack_db_path

    db = RackDb(resolve_rack_db_path())
    if verb == "launched":
        session, lineage, *reviews = given
        LeadRuns(db).note_lead(lineage, session, None, reviews=json.loads(reviews[0]) if reviews else None)
        print(LeadKeys(db, key_dir()).issue(lineage, str(uuid.uuid4()), "launch")[1])
    elif verb == "map-history":
        repo, label, count = given
        runs = LeadRuns(db)
        folder = Path(rack.root) / "runs"
        for n in range(int(count)):
            title = f"{label} {n}"
            run = runs.start(
                lead_identity=str(uuid.uuid4()),
                lead_session="fold",
                profile=None,
                title=title,
                plan_path=None,
                plan_text="# Fold",
                run_dir=lambda key: folder / key,
                repo=repo,
            )["id"]
            for step in ("S1", "S2"):
                runs.add_step(run, step_id=step, title=f"{title} {step}", brief="Fold", kind="report")
                runs.update_step(run, step, state="working")
                runs.save_report(run, step, f"Checked {title} {step}", folder / run / "reports")
                runs.update_step(run, step, state="closed", closed_at=time.time())
            runs.end(run, "Folded")
    elif verb == "spawned":
        run, step, session, lineage = given
        LeadRuns(db).update_step(run, step, state="working", branch=session, worker_session=session, worker_lineage=lineage)
    else:
        sys.exit(f"lead_double: no verb {verb}")


if __name__ == "__main__":
    main(*sys.argv[1:])
