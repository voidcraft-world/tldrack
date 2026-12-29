"""Every test gets its own empty config, state and data directories.

The kept stores (the ledger, decisions, the rack database) are on by default (`tldrack/paths.py`),
so a test that builds the production wiring would otherwise write into the home of whoever runs
the suite. A test that wants a particular layout sets its own environment on top.

The property tests' profiles and seed are set here too, once, for every `test_property_*.py`.
"""

import copy
import os
import random
import socketserver
import sys
import tempfile
from pathlib import Path

import held_db
import pytest
from hypothesis import seed as hypothesis_seed
from hypothesis import settings
from hypothesis.configuration import set_hypothesis_home_dir
from hypothesis.internal.conjecture import providers

from tldrack import paths

# A share of the suite, when CI asks for one: owned by scripts/projects.py — see the note there.
sys.path.append(str(Path(__file__).resolve().parents[2] / "scripts"))
import projects

# `shutdown()` waits for the serving loop to come round, and the loop comes round once per poll: half a second by
# default, so every test that starts a server and stops it slept that long (65 s of the suite, 2026-12-23). The
# default is shortened once, here, for every server a test starts and every one the package starts inside a test.
socketserver.BaseServer.serve_forever.__defaults__ = (0.01,)


@pytest.fixture(autouse=True)
def held_connections_end_with_the_test():
    yield
    held_db.release()


@pytest.fixture(autouse=True)
def isolated_tldrack_dirs(tmp_path_factory, monkeypatch):
    root = tmp_path_factory.mktemp("tldrack-home")
    for role in paths.ROLES:
        monkeypatch.setenv(paths.ROLE_ENV[role], str(root / role))
    # A test that runs the CLI exports this (paths.py `export_env`); it must not outlive the test.
    monkeypatch.setenv(paths.PATHS_FILE_ENV, str(root / "config" / paths.PATHS_FILE))
    return root


# ── property tests (tests/test_property_*.py) ────────────────────────────────
# Every kind of test, and how the property kind runs: owned by docs/TESTING.md — see the note there.
#
# `gate` is what the edit hook and `ci-ok` run: derandomized, so both draw the SAME 100 examples on
# every run and a red is a real red, never a flake; no deadline, because a loaded runner is not a
# bug; no example database, because a replay that only one machine holds is not a fixed seed.
# `long` is the weekly run: a random seed and 5,000 examples, chosen by `HYPOTHESIS_PROFILE=long`;
# a failure prints the blob `@reproduce_failure` replays.
# `TLDRACK_PROPERTY_SEED` is the weekly run's other door: `random` draws a seed and prints it in the
# run's header, any other value replays that seed, so a weekly failure comes back on any machine.
#
# A seed alone fixes the examples only if nothing else feeds the draw, and Hypothesis also draws
# from a pool of literals it scrapes from every local module loaded so far: one file run alone, the
# whole suite and CI each load a different set, so each would draw different examples from the same
# seed (seen 2026-12-03: a fold bug one context found and another never drew). Wherever the seed is
# the promise (the gate, a replayed seed) the pool is emptied; the unseeded long run keeps it. It is
# Hypothesis's own name, held by the dev group's `<7` bound: if a release renames it, this import
# fails on the bump that renamed it, instead of the gate quietly drawing by module set again.
# Hypothesis's own files (its literal cache) go to the system's temporary directory, never the tree.
settings.register_profile("gate", derandomize=True, max_examples=100, deadline=None, database=None)
settings.register_profile("long", max_examples=5000, deadline=None, database=None, print_blob=True)
set_hypothesis_home_dir(Path(tempfile.gettempdir()) / "tldrack-hypothesis")

PROPERTY_SEED_ENV = "TLDRACK_PROPERTY_SEED"


def property_seed() -> int | None:
    """The seed every property test runs under, or None for the profile's own choice."""
    chosen = os.environ.get(PROPERTY_SEED_ENV, "").strip()
    if not chosen:
        return None
    if chosen == "random":
        drawn = random.SystemRandom().randrange(2**32)
        os.environ[PROPERTY_SEED_ENV] = str(drawn)  # one draw per run, and the header prints it
        return drawn
    return int(chosen)


_SEED = property_seed()
_PROFILE = "long" if _SEED is not None else os.environ.get("HYPOTHESIS_PROFILE", "gate")
settings.load_profile(_PROFILE)
if _SEED is not None or _PROFILE == "gate":
    _NO_LOCAL_CONSTANTS = copy.deepcopy(providers._local_constants)
    providers._get_local_constants = lambda: _NO_LOCAL_CONSTANTS


def pytest_report_header(config):
    if _SEED is not None:
        return f"property seed: {_SEED} (replay: {PROPERTY_SEED_ENV}={_SEED})"
    return None


def pytest_collection_modifyitems(config, items):
    projects.keep_share(items)
    if _SEED is None:
        return
    for item in items:
        test = getattr(item, "obj", None)
        if getattr(test, "is_hypothesis_test", False):
            hypothesis_seed(_SEED)(test)
