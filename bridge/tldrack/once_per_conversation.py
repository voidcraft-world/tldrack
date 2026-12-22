"""Which conversation each session was last told something in, so a hook's answer says it once per conversation.

An agent keeps what it was told until its context is dropped. So a line is due again only in another conversation, or
after `forget`, which the hook calls when a conversation starts, ends or is compacted (`main.py` `_handle_hook`).

In memory only: a restarted bridge says its line once more.
"""

from __future__ import annotations

import threading


class OncePerConversation:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._told: dict[str, str] = {}

    def due(self, session: str, conversation: str) -> bool:
        """Is it still to be said in this conversation? Asking counts as saying it."""
        with self._lock:
            if self._told.get(session) == conversation:
                return False
            self._told[session] = conversation
            return True

    def forget(self, session: str) -> None:
        with self._lock:
            self._told.pop(session, None)

    def rename(self, old: str, new: str) -> None:
        """The conversation goes on under `new`; what an earlier holder of that name was told goes."""
        with self._lock:
            told = self._told.pop(old, None)
            self._told.pop(new, None)
            if told is not None:
                self._told[new] = told
