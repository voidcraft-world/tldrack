"""Explicit local history read. Only main-thread dialogue can be a candidate. Never sent to the map or a provider."""

from __future__ import annotations

import sqlite3

from tldrack import retrieval
from tldrack.ledger.store import fts_enabled


def recall(conn: sqlite3.Connection, query: str, related: bool, session: str | None) -> list[retrieval.Hit]:
    groups = retrieval.expanded(retrieval.terms(query), related)
    args: list[str] = []
    table, sample = "messages m", "substr(m.text,1,4096)"
    where = ["s.kind='main'", "m.role IN ('human','agent')", "f.gone_at IS NULL"]
    if session is not None:
        where.append("s.session_id=?")
        args.append(session)
    order = "m.id DESC"
    if fts_enabled(conn):
        table = "messages_fts JOIN messages m ON m.id=messages_fts.rowid"
        sample = "snippet(messages_fts,0,'','','…',48)"
        where.append("messages_fts MATCH ?")
        order = "messages_fts.rowid DESC"
        args.append(retrieval.expression(word for group in groups.values() for word in group))
    sql = (
        f"SELECT m.file_id,m.seq,m.role,s.session_id,{sample} FROM {table} "
        "JOIN sessions s ON m.file_id=s.file_id JOIN files f ON m.file_id=f.id "
        f"WHERE {' AND '.join(where)} ORDER BY {order} LIMIT 500"
    )
    docs = [
        retrieval.Passage(f"{name or file} #{file}/{seq} {role}", "", text[:4096])
        for file, seq, role, name, text in conn.execute(sql, args)
    ]
    return retrieval.rank(query, docs, related)
