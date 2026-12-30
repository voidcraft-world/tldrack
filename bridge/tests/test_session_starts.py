"""Who may take a session name while a session starts under it (`tldrack/session_starts.py`)."""

import pytest

from tldrack.session_starts import PICK_LISTING_SECONDS, UNSEEN_START_SECONDS, SessionStarts


@pytest.fixture
def clock():
    return [100.0]


@pytest.fixture
def starts(clock):
    return SessionStarts(clock=lambda: clock[0])


def test_one_start_holds_a_name_and_the_next_waits_for_its_end(starts):
    with starts.claim("vc-1") as first:
        with starts.claim("vc-1") as second, starts.claim("vc-2") as other:
            assert (first, second, other) == (True, False, True)
        with starts.claim("vc-1") as third:  # the refused one did not let the name go
            assert third is False
    with starts.claim("vc-1") as after:
        assert after is True


def test_a_start_that_raised_lets_the_name_go(starts):
    with pytest.raises(OSError), starts.claim("vc-1"):
        raise OSError("no tmux")
    with starts.claim("vc-1") as after:
        assert after is True


def test_a_listing_from_before_a_claims_end_says_nothing_of_that_name(starts, clock):
    with starts.claim("vc-1"):
        starts.began("vc-1")  # the command it runs: the claim's end is when tmux had answered
        clock[0] = 101.0
    assert not starts.counts("vc-1", 100.5) and not starts.counts("vc-1", 101.0)
    assert starts.counts("vc-1", 101.1) and starts.counts("vc-2", 100.5)


def test_a_start_nobody_saw_the_end_of_counts_as_unfinished_for_a_while(starts, clock):
    starts.began("vc-1")
    assert not starts.counts("vc-1", 100.0) and not starts.counts("vc-1", 100.0 + UNSEEN_START_SECONDS)
    assert starts.counts("vc-1", 100.1 + UNSEEN_START_SECONDS)


def test_a_start_is_dropped_once_no_listing_is_old_enough_to_need_it(starts, clock):
    starts.began("plugin")
    with starts.claim("vc-1"):
        pass
    clock[0] += PICK_LISTING_SECONDS + 0.1
    with starts.claim("vc-2"):
        pass
    assert set(starts._unsure_until) == {"plugin", "vc-2"}
    clock[0] += UNSEEN_START_SECONDS
    with starts.claim("vc-3"):
        pass
    assert set(starts._unsure_until) == {"vc-3"}
