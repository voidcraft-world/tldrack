"""An agent's pane for the `terminals` speed case: it says which pane it is and when it read each key, and runs nothing.

    python3 -I ui/tests/e2e/speed_keys.py <the folder of the logs>    # in a pane of a sealed rack: speed-terminal.ts starts it

THE SCREEN names the pane and a token of this process, so no other session's screen, and no older one, passes for it. Under it is what
was read so far, which is how a page shows that its key came back from here and was not echoed on the way. It is the alternate screen,
drawn again when its size changes, as an agent CLI does: on the other one tmux brings old lines back above it when a page is taller.

THE LOG, `<pane number>.jsonl`, has one line for each thing that happened, on the clock of `time.time_ns`: `began` when this program
started, `ready` once it took the terminal over, `read` for each time keys came, with their letters, and `cleared`.

ONLY THE LETTERS a TO p ARE READ, and they are kept, shown and never run. Ctrl+U forgets them. Keys that were typed before this
program took the terminal over are kept for it, as Node keeps them for an agent CLI (TCSADRAIN): a real one would get them too.

`delay` in that folder is how many seconds the next start waits before it takes the terminal: a slow CLI, for a test.
Stdlib only.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import signal
import sys
import termios
import time
import tty
from pathlib import Path

CLEAR = b"\x15"
#: The letters that stay on the screen: `speed-terminal.ts` `SHOWN` is the same.
SHOWN = 24


def main(folder: Path) -> None:
    began = time.time_ns()
    pane, token = os.environ["TMUX_PANE"].lstrip("%"), secrets.token_hex(8)
    with (folder / f"{pane}.jsonl").open("a", encoding="utf-8") as log:

        def tell(**line: object) -> None:
            log.write(json.dumps(line) + "\n")
            log.flush()

        letters = ""

        def draw(*_resized: object) -> None:
            rows = [f"stand-in {pane} {token}", f"read {letters[-SHOWN:]}", "\u2500" * 40, "\u276f "]
            sys.stdout.write("\x1b[H" + "\x1b[K\r\n".join(rows) + "\x1b[J")
            sys.stdout.flush()

        tell(kind="began", at=began, token=token)
        if (folder / "delay").exists():
            time.sleep(float((folder / "delay").read_text(encoding="utf-8")))
        tty.setraw(0, termios.TCSADRAIN)
        tell(kind="ready", at=time.time_ns())
        sys.stdout.write("\x1b[?1049h")
        signal.signal(signal.SIGWINCH, draw)
        draw()
        while got := os.read(0, 4096):
            at = time.time_ns()
            if CLEAR in got:
                letters, got = "", got.rpartition(CLEAR)[2]
                tell(kind="cleared", at=at)
            came = "".join(re.findall("[a-p]", got.decode("utf-8", "ignore")))
            letters += came
            if came:
                tell(kind="read", at=at, letters=came)
            draw()


if __name__ == "__main__":
    main(Path(sys.argv[1]))
