"""SQLite FTS5 cache for Notion blog posts."""

import hashlib
import json
import logging
import re
import sqlite3
import time
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

DB_DIR = Path.home() / ".notion-mcp"
DB_PATH = DB_DIR / "cache.db"


class BlogCache:
    """SQLite FTS5 cache with BM25 search over Notion blog posts."""

    def __init__(self, db_path: Optional[Path] = None):
        self._db_path = db_path or DB_PATH
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn: Optional[sqlite3.Connection] = None
        self._init_db()

    def _init_db(self) -> None:
        self._conn = sqlite3.connect(str(self._db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row

        self._conn.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA synchronous=NORMAL;
            PRAGMA cache_size=-2000;
            PRAGMA temp_store=MEMORY;
        """)

        self._conn.executescript("""
            CREATE TABLE IF NOT EXISTS posts (
                page_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                status TEXT,
                categories TEXT,
                publication_date TEXT,
                created_by TEXT,
                last_edited TEXT,
                content_markdown TEXT,
                content_hash TEXT,
                ingested_at REAL
            );
        """)

        # FTS5 virtual table
        self._conn.execute("""
            CREATE VIRTUAL TABLE IF NOT EXISTS posts_fts USING fts5(
                page_id UNINDEXED,
                title,
                content_markdown,
                categories,
                tokenize='porter unicode61'
            );
        """)
        self._conn.commit()

    def close(self) -> None:
        if self._conn:
            try:
                self._conn.execute("PRAGMA optimize")
                self._conn.close()
            except Exception as e:
                logger.error("Error closing database: %s", e)
            finally:
                self._conn = None

    def upsert(
        self,
        page_id: str,
        title: str,
        content_markdown: str,
        status: Optional[str] = None,
        categories: Optional[list[str]] = None,
        publication_date: Optional[str] = None,
        created_by: Optional[str] = None,
        last_edited: Optional[str] = None,
    ) -> bool:
        """Insert or update a blog post. Returns True if content changed."""
        if not self._conn:
            return False

        content_hash = hashlib.md5(content_markdown.encode()).hexdigest()
        categories_json = json.dumps(categories or [])

        # Check if content changed
        row = self._conn.execute(
            "SELECT content_hash FROM posts WHERE page_id = ?", (page_id,)
        ).fetchone()

        if row and row[0] == content_hash:
            return False

        # Remove old FTS entry if exists
        self._conn.execute("DELETE FROM posts_fts WHERE page_id = ?", (page_id,))

        # Upsert main table
        self._conn.execute(
            """INSERT OR REPLACE INTO posts
               (page_id, title, status, categories, publication_date,
                created_by, last_edited, content_markdown, content_hash, ingested_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                page_id, title, status, categories_json, publication_date,
                created_by, last_edited, content_markdown, content_hash, time.time(),
            ),
        )

        # Insert FTS entry
        self._conn.execute(
            "INSERT INTO posts_fts (page_id, title, content_markdown, categories) VALUES (?, ?, ?, ?)",
            (page_id, title, content_markdown, categories_json),
        )
        self._conn.commit()
        return True

    def delete(self, page_id: str) -> bool:
        """Remove a post from the cache. Returns True if it existed."""
        if not self._conn:
            return False

        row = self._conn.execute(
            "SELECT page_id FROM posts WHERE page_id = ?", (page_id,)
        ).fetchone()
        if not row:
            return False

        self._conn.execute("DELETE FROM posts WHERE page_id = ?", (page_id,))
        self._conn.execute("DELETE FROM posts_fts WHERE page_id = ?", (page_id,))
        self._conn.commit()
        return True

    def get(self, page_id: str) -> Optional[dict]:
        """Get a single post by page ID."""
        if not self._conn:
            return None

        row = self._conn.execute(
            "SELECT * FROM posts WHERE page_id = ?", (page_id,)
        ).fetchone()

        if not row:
            return None
        return self._row_to_dict(row)

    def list_posts(
        self,
        category: Optional[str] = None,
        status: Optional[str] = None,
    ) -> list[dict]:
        """List all cached posts, optionally filtered."""
        if not self._conn:
            return []

        query = "SELECT * FROM posts"
        conditions = []
        params: list[str] = []

        if category:
            conditions.append("categories LIKE ?")
            params.append(f'%"{category}"%')
        if status:
            conditions.append("status = ?")
            params.append(status)

        if conditions:
            query += " WHERE " + " AND ".join(conditions)

        query += " ORDER BY publication_date DESC, ingested_at DESC"

        rows = self._conn.execute(query, params).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def search(self, query: str, max_results: int = 10) -> list[dict]:
        """BM25 full-text search across cached posts."""
        if not self._conn:
            return []

        fts_query = self._prepare_fts_query(query)
        if not fts_query:
            return []

        try:
            rows = self._conn.execute(
                """
                SELECT p.*, rank
                FROM posts_fts f
                JOIN posts p ON f.page_id = p.page_id
                WHERE posts_fts MATCH ?
                ORDER BY rank
                LIMIT ?
                """,
                (fts_query, max_results),
            ).fetchall()
        except sqlite3.OperationalError as e:
            logger.warning("FTS5 query failed for %r: %s", query, e)
            return []

        results = []
        for row in rows:
            d = self._row_to_dict(row)
            d["relevance_score"] = round(-float(row["rank"]), 4)
            d["snippet"] = self._create_snippet(
                d.get("content_markdown", ""), query
            )
            results.append(d)
        return results

    @property
    def post_count(self) -> int:
        if not self._conn:
            return 0
        row = self._conn.execute("SELECT COUNT(*) FROM posts").fetchone()
        return row[0] if row else 0

    def _row_to_dict(self, row: sqlite3.Row) -> dict:
        d = dict(row)
        # Parse categories JSON
        if "categories" in d and d["categories"]:
            try:
                d["categories"] = json.loads(d["categories"])
            except (json.JSONDecodeError, TypeError):
                d["categories"] = []
        # Remove content_hash and rank from output
        d.pop("content_hash", None)
        d.pop("rank", None)
        return d

    def _prepare_fts_query(self, query: str) -> str:
        cleaned = re.sub(r'[^\w\s]', ' ', query)
        terms = cleaned.split()
        if not terms:
            return ""
        return " ".join(f'"{t}"' for t in terms if t.strip())

    def _create_snippet(self, text: str, query: str, max_length: int = 300) -> str:
        query_terms = set(query.lower().split())
        sentences = re.split(r"(?<=[.!?])\s+", text[:3000])

        scored = []
        for sent in sentences:
            sent_lower = sent.lower()
            score = sum(1 for term in query_terms if term in sent_lower)
            scored.append((score, sent))

        scored.sort(key=lambda x: x[0], reverse=True)

        parts: list[str] = []
        length = 0
        for _, sent in scored:
            if length + len(sent) > max_length:
                break
            parts.append(sent)
            length += len(sent)

        return " ".join(parts) if parts else text[:max_length] + "..."
