"""Does a finished turn's last message ask the operator something? A rule over the text, with no model.

THE BUG THIS EXISTS FOR (2026-12-25). A session ended its turn on ten questions. Laya judged the turn "work done", which is
what it is asked (`open_work.py`), so the row was filed as completed and folded away while it waited for its answers. Whether
work is open and whether the operator is asked are two questions, and this one is read off the text.

── WHAT COUNTS AS ASKING ─────────────────────────────────────────────────────
Only the END of the message is read: its last lines up to the first prose above them, and past one short remark ("I have not
started."). There, any of these asks:

- a question as the last sentence: "Which one do you want?";
- a question in a list: a checklist of them, numbered ones. A list item that answers itself does not end in `?`;
- a question to the reader with a list of choices, or a short remark, under it. "What changed?" over a list is a heading, so
  here the question has to speak to somebody ("you", "should I", "which one");
- an instruction to reply: "Reply with …", "Tell me which …", "I'll wait for your answer".

── WHAT DOES NOT ─────────────────────────────────────────────────────────────
- **A courtesy**: "Want me to also …?", "Let me know if …", "Anything else?". The work is finished and nothing waits. An offer
  that names two ways to go ("Do you want me to use A or B?") is a choice, and asks.
- **Words that are not the agent's own**: a code block, inline code, a block quote, a quotation, a link's address.
- **A question that the message answers**: "Why did it fail? A stale cache."

THE COST OF EACH MISTAKE decides the doubtful ones. A false ask pulses at the operator for a finished turn, and a rack that
does that is soon ignored (`attention.py`). A missed one leaves the row as it was before this rule. So a doubtful text does not
ask. English only: another language asks by its question mark, at the very end or in a list.

Pure. `tests/test_closing_ask.py` holds the texts.
"""

from __future__ import annotations

import re

#: What is read at most, from the end: more than a long checklist needs.
READ_CHARS = 6000
#: A last remark under a question may be this long ("I recommend the first, and I have not started.").
REMARK_CHARS = 220

_FENCE = re.compile(r"^[ \t]*(```|~~~).*?(?:^[ \t]*\1[^\n]*$|\Z)", re.MULTILINE | re.DOTALL)
_INLINE_CODE = re.compile(r"(`+)(?!`).+?(?<!`)\1(?!`)")
_LINK = re.compile(r"!?\[([^\]\n]*)\]\([^)\n]*\)")
_URL = re.compile(r"\bhttps?://\S+")
#: One line at most, so that an unpaired mark takes nothing else with it.
_QUOTATION = re.compile(r"“[^”\n]*”|«[^»\n]*»|(?<!\w)\"[^\"\n]*\"(?!\w)")
_BLOCK_QUOTE = re.compile(r"^[ \t]*>.*$", re.MULTILINE)
_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_ITEM = re.compile(r"^\s*(?:[-*+•◦‣☐☑✅❓▪]|\[[ xX]?\]|\(?\d{1,2}[.)]|\(?[A-Za-z][.)])\s+")
_CHECKBOX = re.compile(r"^\s*(?:\[[ xX]?\]|☐)\s*")
_RULE = re.compile(r"^\s*(?:[-*_=]\s*){3,}$")
_SENTENCE = re.compile(r"(?<=[.!?…])[\"')\]]*\s+")
_MARKS = re.compile(r"[*_~#|]+")

_REPLY_NOUN = r"(?:answers?|repl(?:y|ies)|responses?|decisions?|choices?|picks?|selection|go-?ahead|approval|confirmation|input|call|ok(?:ay)?)"
#: An instruction to reply, or a wait for one. "If you want …, reply …" is an offer: `_OFFER`.
_INSTRUCTION = re.compile(
    # As verbs: "your answer to it is queued" and "the late reply no longer lands" are none.
    r"(?:(?:^|[,:;—–] ?|\b(?:please|just|can|may|simply|and|or|then|to) )"
    r"(?:reply|respond|answer) (?:with|using|here|below|in|each|these|those|the|all|yes|no|quoted)\b"
    r"|\b(?:tell me|let me know) (?:which|what|whether|how|where|when|who|your)\b"
    r"|please (?:confirm|choose|pick|decide|answer|reply|clarify|specify)\b"
    r"|(?:pick|choose) (?:one|an option|a number|any|which)\b"
    rf"|i need your (?:\w+ )?{_REPLY_NOUN}\b"
    r")",
    re.IGNORECASE,
)
#: The agent's OWN wait, so it opens the sentence. "The change request is filed, waiting for your approval" is approved
#: somewhere else, with no reply that would end the ask.
_WAIT = re.compile(
    r"^(?:(?:so|and|then|for now|until then|meanwhile),? )*(?:(?:i(?:'ll| will|'m| am)|still|now) )*(?:now |still |then |here )*"
    rf"(?:wait(?:ing)?|hold(?:ing)?|paus(?:ed|ing)|blocked|awaiting)(?: here)?(?: (?:for|on|until))? (?:you\b|your (?:\w+ )?{_REPLY_NOUN}\b)",
    re.IGNORECASE,
)
#: A question or an instruction that is a courtesy, by how it begins or by its condition.
_OFFER = re.compile(
    r"^(?:(?:and|or|also|so|otherwise|then|finally|if (?:you|it)[^,]*),? )*"
    r"(?:(?:do|would|did) you (?:also )?(?:want|like|prefer|need)(?: me)?(?: to|\b)(?= ?(?:me|to|also|any|anything|help|a |an |the |more)\b)"
    r"|(?:want|need|like|care for) (?:me|to|a|an|the|any|anything|help|more)\b"
    r"|(?:shall|should|can|could|may) i (?:also|additionally|help|do anything)\b"
    r"|(?:is there |was there )?any(?:thing)? (?:else|other|more|questions?|thoughts|feedback|concerns)\b"
    r"|(?:questions|thoughts|ready|curious|interested|make sense|does (?:that|this) (?:help|make sense|answer))\b"
    r"|what(?:'s| is) next\b|what (?:would|do) you (?:like|want) (?:me )?to (?:do|work on|tackle|look at) next\b"
    r"|how can i help\b|what can i (?:do|help)\b)",
    re.IGNORECASE,
)
_CONDITION = re.compile(
    r"^if you (?:did|do|have|ever|run|see|hit|notice)\b|\bif (?:you(?:'d| would)? (?:want|like|prefer|need|wish)|that(?:'s| is) (?:useful|helpful)|anything|something|useful|needed)\b",
    re.IGNORECASE,
)
#: The work stopped to be let go on, which is no extra. "Also" makes it one again.
_GO_AHEAD = re.compile(
    r"\bme to (?:(?:proceed|continue|go ahead|go on)\b|(?:start|begin|implement)(?=\?| (?:it|this|that|now|with|on)\b))(?!.*\b(?:also|too|as well)\b)",
    re.IGNORECASE,
)
#: The offer names a second way to go, and not only "or not".
_CHOICE = re.compile(
    r"\bor\b(?! (?:not|no|else|so|anything|something|is (?:this|that|it)|are (?:we|you)|leave|stop|skip|call it|keep (?:it|this|that|things))\b)",
    re.IGNORECASE,
)
_OPEN_OFFER = re.compile(r"^(?:do|would) you (?:want|like|prefer)\b", re.IGNORECASE)
#: It speaks to somebody, so it is no heading and no question the text puts to itself.
_ADDRESSED = re.compile(
    r"\b(?:should (?:i|we|it|this|that|these|the)|shall (?:i|we)|may i|can i|do we|are we|do you|are you|would you|will you|can you|could you|have you|did you"
    r"|you (?:want|prefer|like|mean|expect|choose|pick)|your|which (?:one|ones|option|way|approach|of (?:these|those|the|them)|do|would|should)|ok(?:ay)? (?:to|with|if)|okay|sound good)\b",
    re.IGNORECASE,
)


def _own_words(text: str) -> str:
    """The message without what it only shows: code, quotations, links' addresses."""
    for pattern in (_FENCE, _COMMENT, _BLOCK_QUOTE):
        text = pattern.sub("\n", text)
    text = _INLINE_CODE.sub("code", text)
    text = _LINK.sub(r"\1", text)
    text = _URL.sub("link", text)
    return _QUOTATION.sub("quoted", text)


def _plain(line: str) -> str:
    """A line's words, with no list mark, checkbox or emphasis."""
    line = _CHECKBOX.sub("", _ITEM.sub("", line))
    return " ".join(_MARKS.sub("", line).split())


def _is_question(sentence: str) -> bool:
    return sentence.rstrip("\"'”’) ").endswith("?")


def _is_offer(sentence: str) -> bool:
    if _CONDITION.search(sentence):
        return True
    # The topic of a checklist line ("Schedule — want me to run it weekly?") is no part of the question.
    question = re.split(r"\s[—–-]\s|:\s", sentence)[-1]
    if not _OFFER.match(question):
        return False
    return not (_GO_AHEAD.search(question) or (_OPEN_OFFER.match(question) and _CHOICE.search(question)))


def _asks(sentence: str, *, addressed: bool) -> bool:
    """`addressed`: the question has to speak to somebody, because something follows it that may be its answer."""
    if _is_question(sentence):
        return not _is_offer(sentence) and (not addressed or _ADDRESSED.search(sentence) is not None)
    if _WAIT.match(sentence):
        return True
    return _INSTRUCTION.search(sentence) is not None and not _is_offer(sentence)


def closing_asks(text: object) -> bool:
    """Whether the operator is asked something by the end of `text`, a turn's whole last message or its end. Pure."""
    if not isinstance(text, str):
        return False
    lines = [
        line for line in _own_words(text[-READ_CHARS:].replace("’", "'")).split("\n") if line.strip() and not _RULE.match(line)
    ]
    passed = False  # one short remark was read past
    questions = 0  # in the list under a remark
    below = False  # something stands under this line
    for line in reversed(lines):
        words = _plain(line)
        if not words:
            continue
        sentences = [part for part in _SENTENCE.split(words) if part]
        if line.lstrip().startswith("#"):
            # A heading is a label and gives no instruction. It can ask.
            if _is_question(words) and _asks(words, addressed=below):
                return True
            below = True
            continue
        if _ITEM.match(line) or _CHECKBOX.match(line):
            # A list's item asks with its last sentence, whatever else is in the list.
            if _asks(sentences[-1], addressed=passed):
                return True
            questions += _asks(sentences[-1], addressed=False)
            if questions > 1:  # under a remark one bare question may be a heading of a list, and two are a list of questions
                return True
            below = True
            continue
        for back, sentence in enumerate(reversed(sentences)):
            if _asks(sentence, addressed=below or back > 0):
                return True
            if back >= 2:
                break
        if passed or below or len(words) > REMARK_CHARS:
            return False
        passed = below = True
    return False
