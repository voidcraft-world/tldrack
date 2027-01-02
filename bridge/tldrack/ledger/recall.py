"""Explicit local history read. Only main-thread dialogue can be a candidate. Never sent to the map or a provider."""

from __future__ import annotations

import re
import sqlite3

from tldrack import retrieval
from tldrack.ledger.store import fts_enabled


METRICS = {
    "turns": "s.turns",
    "tool calls": "s.tool_calls",
    "input tokens": "s.input_tokens",
    "output tokens": "s.output_tokens",
    "compactions": "s.compactions",
    "interruptions": "(SELECT count(*) FROM turns t WHERE t.file_id=s.file_id AND t.interrupted=1)",
}


def leaders(conn: sqlite3.Connection, question: str) -> tuple[str, list[tuple[str, str]]] | None:
    """Closed vocabulary. A transcript is the unit counted, including when several belong to a resumed thread."""
    intent = re.fullmatch(
        r"(?:which|what) sessions? (?:used|had|made) (?:the )?most (.+?)\??", " ".join(question.casefold().split())
    )
    if not intent or intent[1] not in METRICS:
        return None
    measure = intent[1]
    sql = (
        f"SELECT s.file_id,s.source,s.session_id,{METRICS[measure]} AS amount "
        "FROM sessions s JOIN files f ON f.id=s.file_id WHERE s.kind='main' AND f.gone_at IS NULL "
        "ORDER BY amount DESC,s.file_id DESC LIMIT 20"
    )
    return measure, [
        (f"[{source} {name or 'unknown'} #{file}]", f"{amount} {measure}")
        for file, source, name, amount in conn.execute(sql)
        if amount > 0
    ]


def recall(conn: sqlite3.Connection, query: str, related: bool, session: str | None, semantic: bool = False) -> retrieval.Ranked:
    groups = retrieval.expanded(retrieval.terms(query), related)
    args: list[str] = []
    table, sample = "messages m", "substr(m.text,1,4096)"
    where = ["s.kind='main'", "m.role IN ('human','agent')", "f.gone_at IS NULL"]
    if session is not None:
        where.append("s.session_id=?")
        args.append(session)
    order = "m.id DESC"

    def passages(limit: int) -> list[retrieval.Passage]:
        sql = (
            f"SELECT m.file_id,m.seq,m.role,s.session_id,{sample} FROM {table} "
            "JOIN sessions s ON m.file_id=s.file_id JOIN files f ON m.file_id=f.id "
            f"WHERE {' AND '.join(where)} ORDER BY {order} LIMIT ?"
        )
        return [
            retrieval.Passage(f"{name or file} #{file}/{seq} {role}", "", text[:4096])
            for file, seq, role, name, text in conn.execute(sql, [*args, limit])
        ]

    recent: list[retrieval.Passage] = []
    if fts_enabled(conn):
        if semantic:
            recent = passages(retrieval.MAX_PASSAGES)
        table = "messages_fts JOIN messages m ON m.id=messages_fts.rowid"
        sample = "snippet(messages_fts,0,'','','…',48)"
        where.append("messages_fts MATCH ?")
        order = "messages_fts.rowid DESC"
        args.append(retrieval.expression(word for group in groups.values() for word in group))
    return retrieval.retrieve(query, passages(500), related, semantic, recent)
