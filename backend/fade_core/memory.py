"""Memória unificada da Fade em SQLite + busca rápida FTS5."""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import PROJECT_ROOT

DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "memory" / "fade_memory.db"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class UnifiedMemory:
    """Armazena histórico de conversas, memórias de longo prazo editáveis e rotinas aprendidas."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    emotion TEXT DEFAULT 'neutral',
                    language TEXT DEFAULT 'pt-BR',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    category TEXT NOT NULL DEFAULT 'geral',
                    content TEXT NOT NULL,
                    importance INTEGER NOT NULL DEFAULT 3,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
                    content,
                    category,
                    content='memories',
                    content_rowid='id'
                );

                CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
                    INSERT INTO memories_fts(rowid, content, category)
                    VALUES (new.id, new.content, new.category);
                END;

                CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
                    INSERT INTO memories_fts(memories_fts, rowid, content, category)
                    VALUES ('delete', old.id, old.content, old.category);
                END;

                CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE ON memories BEGIN
                    INSERT INTO memories_fts(memories_fts, rowid, content, category)
                    VALUES ('delete', old.id, old.content, old.category);
                    INSERT INTO memories_fts(rowid, content, category)
                    VALUES (new.id, new.content, new.category);
                END;

                CREATE TABLE IF NOT EXISTS routines (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    trigger_phrase TEXT NOT NULL UNIQUE,
                    action_spec TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )
            # Semeia fatos iniciais sobre TK apenas se a tabela estiver vazia
            count = conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
            if count == 0:
                now = _utc_now()
                seed_facts = [
                    ("identidade", "O usuário se chama TK e gosta de ser chamado de TK.", 5),
                    ("musica", "TK produz música usando FL Studio 24 e interface USB / Waves SoundGrid.", 5),
                    ("idiomas", "Idioma principal é português do Brasil; idiomas secundários: inglês, francês e japonês.", 4),
                    ("seguranca", "Frase de ativação: 'fala tu fade'. Confirmação de ações sensíveis: 'fé fé'.", 5),
                ]
                conn.executemany(
                    "INSERT INTO memories (category, content, importance, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                    [(cat, txt, imp, now, now) for cat, txt, imp in seed_facts],
                )

    # ---------------- Histórico de Conversas ---------------- #

    def add_message(self, role: str, content: str, emotion: str = "neutral", language: str = "pt-BR") -> int:
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO messages (role, content, emotion, language, created_at) VALUES (?, ?, ?, ?, ?)",
                (role, content, emotion, language, _utc_now()),
            )
            return int(cur.lastrowid)

    def get_recent_messages(self, limit: int = 16) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, role, content, emotion, language, created_at FROM messages ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    def clear_history(self) -> int:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM messages")
            return cur.rowcount

    # ---------------- Memórias de Longo Prazo ---------------- #

    def add_memory(self, content: str, category: str = "geral", importance: int = 3) -> Dict[str, Any]:
        now = _utc_now()
        importance = max(1, min(5, int(importance)))
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO memories (category, content, importance, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (category.strip() or "geral", content.strip(), importance, now, now),
            )
            mem_id = int(cur.lastrowid)
            row = conn.execute("SELECT * FROM memories WHERE id = ?", (mem_id,)).fetchone()
        return dict(row)

    def list_memories(self, category: Optional[str] = None, limit: int = 100) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            if category:
                rows = conn.execute(
                    "SELECT * FROM memories WHERE category = ? ORDER BY importance DESC, updated_at DESC LIMIT ?",
                    (category, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM memories ORDER BY importance DESC, updated_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [dict(r) for r in rows]

    def update_memory(
        self,
        memory_id: int,
        content: Optional[str] = None,
        category: Optional[str] = None,
        importance: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            existing = conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
            if not existing:
                return None
            new_content = content.strip() if content is not None else existing["content"]
            new_cat = category.strip() if category is not None else existing["category"]
            new_imp = max(1, min(5, int(importance))) if importance is not None else existing["importance"]
            conn.execute(
                "UPDATE memories SET content = ?, category = ?, importance = ?, updated_at = ? WHERE id = ?",
                (new_content, new_cat, new_imp, _utc_now(), memory_id),
            )
            row = conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
        return dict(row)

    def delete_memory(self, memory_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
            return cur.rowcount > 0

    def recall_relevant(self, query: str, limit: int = 8) -> List[Dict[str, Any]]:
        """Recupera memórias mais relevantes para a fala atual + memórias de prioridade máxima."""
        tokens = [t for t in re.findall(r"[\wÀ-ÿ]{3,}", query.lower()) if len(t) >= 3]
        found: Dict[int, Dict[str, Any]] = {}

        with self._connect() as conn:
            # Sempre inclui fatos críticos (importância 5)
            for r in conn.execute(
                "SELECT * FROM memories WHERE importance >= 5 ORDER BY updated_at DESC LIMIT 5"
            ).fetchall():
                found[r["id"]] = dict(r)

            # Busca FTS5 pelas palavras-chave da mensagem
            if tokens:
                fts_query = " OR ".join(f'"{t}"' for t in tokens[:10])
                try:
                    rows = conn.execute(
                        """
                        SELECT m.* FROM memories m
                        JOIN memories_fts f ON m.id = f.rowid
                        WHERE memories_fts MATCH ?
                        ORDER BY rank, m.importance DESC
                        LIMIT ?
                        """,
                        (fts_query, limit),
                    ).fetchall()
                    for r in rows:
                        found[r["id"]] = dict(r)
                except sqlite3.OperationalError:
                    pass

            # Completa com memórias recentes se houver espaço
            if len(found) < limit:
                for r in conn.execute(
                    "SELECT * FROM memories ORDER BY importance DESC, updated_at DESC LIMIT ?",
                    (limit,),
                ).fetchall():
                    if r["id"] not in found:
                        found[r["id"]] = dict(r)
                    if len(found) >= limit:
                        break

        return list(found.values())[:limit]

    def stats(self) -> Dict[str, int]:
        with self._connect() as conn:
            msgs = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            mems = conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
            routines = conn.execute("SELECT COUNT(*) FROM routines").fetchone()[0]
        return {"messages": msgs, "memories": mems, "routines": routines}
