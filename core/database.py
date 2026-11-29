"""SQLite persistence layer for AetherForge Studio.

Connections are short-lived and created per operation, which makes the layer
safe to use from several QThread workers at the same time.  WAL mode keeps the
UI responsive while video renders are being written to history.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Iterator


class Database:
    SCHEMA_VERSION = 1

    def __init__(self, db_path: str | Path) -> None:
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.initialize()

    # ------------------------------------------------------------------
    # Connections and schema
    # ------------------------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            str(self.path),
            timeout=30.0,
            isolation_level=None,
            check_same_thread=False,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=NORMAL")
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=30000")
        return connection

    @contextmanager
    def _session(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            yield connection
        finally:
            connection.close()

    def initialize(self) -> None:
        with self._lock, self._session() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS media (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind TEXT NOT NULL CHECK (kind IN ('image', 'video')),
                    file_path TEXT NOT NULL UNIQUE,
                    mime TEXT NOT NULL DEFAULT '',
                    prompt TEXT NOT NULL DEFAULT '',
                    negative_prompt TEXT NOT NULL DEFAULT '',
                    model_id TEXT NOT NULL DEFAULT '',
                    model_name TEXT NOT NULL DEFAULT '',
                    provider TEXT NOT NULL DEFAULT '',
                    params_json TEXT NOT NULL DEFAULT '{}',
                    seed INTEGER,
                    width INTEGER NOT NULL DEFAULT 0,
                    height INTEGER NOT NULL DEFAULT 0,
                    duration REAL NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    meta_json TEXT NOT NULL DEFAULT '{}'
                );

                CREATE INDEX IF NOT EXISTS idx_media_created
                    ON media(created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_media_kind_created
                    ON media(kind, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_media_model
                    ON media(model_id);

                CREATE TABLE IF NOT EXISTS presets (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    model_id TEXT NOT NULL DEFAULT '',
                    params_json TEXT NOT NULL DEFAULT '{}',
                    prompt TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    UNIQUE(name, kind)
                );

                CREATE TABLE IF NOT EXISTS cache (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS app_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                PRAGMA user_version = 1;
                """
            )

    # ------------------------------------------------------------------
    # Media
    # ------------------------------------------------------------------
    @staticmethod
    def now_iso() -> str:
        return datetime.now().astimezone().isoformat(timespec="seconds")

    def add_media(self, record: dict[str, Any]) -> int:
        file_path = str(Path(str(record.get("file_path", ""))).resolve())
        if not file_path or file_path == ".":
            raise ValueError("РќРµ СѓРєР°Р·Р°РЅ РїСѓС‚СЊ Рє РјРµРґРёР°С„Р°Р№Р»Сѓ.")
        params = record.get("params", record.get("params_json", {}))
        if isinstance(params, str):
            try:
                params = json.loads(params)
            except json.JSONDecodeError:
                params = {}
        meta = record.get("meta", record.get("meta_json", {}))
        if isinstance(meta, str):
            try:
                meta = json.loads(meta)
            except json.JSONDecodeError:
                meta = {}
        created_at = str(record.get("created_at") or self.now_iso())
        values = (
            str(record.get("kind", "image")),
            file_path,
            str(record.get("mime", "")),
            str(record.get("prompt", "")),
            str(record.get("negative_prompt", "")),
            str(record.get("model_id", "")),
            str(record.get("model_name", "")),
            str(record.get("provider", "")),
            json.dumps(params, ensure_ascii=False, default=str),
            int(record["seed"]) if record.get("seed") not in (None, "") else None,
            int(record.get("width", 0) or 0),
            int(record.get("height", 0) or 0),
            float(record.get("duration", 0) or 0),
            created_at,
            json.dumps(meta, ensure_ascii=False, default=str),
        )
        with self._lock, self._session() as connection:
            cursor = connection.execute(
                """
                INSERT INTO media (
                    kind, file_path, mime, prompt, negative_prompt, model_id,
                    model_name, provider, params_json, seed, width, height,
                    duration, created_at, meta_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(file_path) DO UPDATE SET
                    prompt = excluded.prompt,
                    negative_prompt = excluded.negative_prompt,
                    model_id = excluded.model_id,
                    model_name = excluded.model_name,
                    provider = excluded.provider,
                    params_json = excluded.params_json,
                    seed = excluded.seed,
                    width = excluded.width,
                    height = excluded.height,
                    duration = excluded.duration,
                    meta_json = excluded.meta_json
                """,
                values,
            )
            if cursor.lastrowid:
                return int(cursor.lastrowid)
            row = connection.execute(
                "SELECT id FROM media WHERE file_path = ?", (file_path,)
            ).fetchone()
            return int(row["id"]) if row else 0

    def add_media_many(self, records: Iterable[dict[str, Any]]) -> list[int]:
        return [self.add_media(record) for record in records]

    @staticmethod
    def _row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        data = dict(row)
        for key in ("params_json", "meta_json"):
            try:
                data[key] = json.loads(data.get(key) or "{}")
            except json.JSONDecodeError:
                data[key] = {}
        return data

    def get_media(self, media_id: int) -> dict[str, Any] | None:
        with self._lock, self._session() as connection:
            row = connection.execute("SELECT * FROM media WHERE id = ?", (int(media_id),)).fetchone()
        return self._row_to_dict(row)

    def list_media(
        self,
        kind: str | None = None,
        search: str = "",
        model: str = "",
        limit: int = 500,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if kind in {"image", "video"}:
            clauses.append("kind = ?")
            params.append(kind)
        if search.strip():
            clauses.append("(LOWER(prompt) LIKE ? OR LOWER(model_name) LIKE ? OR LOWER(model_id) LIKE ?)")
            needle = f"%{search.strip().lower()}%"
            params.extend([needle, needle, needle])
        if model.strip():
            clauses.append("model_id = ?")
            params.append(model.strip())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.extend([max(1, min(int(limit), 2000)), max(0, int(offset))])
        with self._lock, self._session() as connection:
            rows = connection.execute(
                f"SELECT * FROM media {where} ORDER BY datetime(created_at) DESC, id DESC LIMIT ? OFFSET ?",
                params,
            ).fetchall()
        return [self._row_to_dict(row) for row in rows if row is not None]

    def media_counts(self) -> dict[str, int]:
        with self._lock, self._session() as connection:
            rows = connection.execute(
                "SELECT kind, COUNT(*) AS amount FROM media GROUP BY kind"
            ).fetchall()
        counts = {"image": 0, "video": 0, "all": 0}
        for row in rows:
            kind = str(row["kind"])
            amount = int(row["amount"])
            if kind in counts:
                counts[kind] = amount
            counts["all"] += amount
        return counts

    def distinct_media_models(self) -> list[dict[str, str]]:
        with self._lock, self._session() as connection:
            rows = connection.execute(
                """
                SELECT model_id, MAX(model_name) AS model_name, COUNT(*) AS amount
                FROM media
                WHERE model_id != ''
                GROUP BY model_id
                ORDER BY model_name COLLATE NOCASE
                """
            ).fetchall()
        return [
            {
                "model_id": str(row["model_id"]),
                "model_name": str(row["model_name"] or row["model_id"]),
                "amount": int(row["amount"]),
            }
            for row in rows
        ]

    def delete_media(self, media_id: int, delete_file: bool = True) -> bool:
        record = self.get_media(media_id)
        if record is None:
            return False
        if delete_file:
            try:
                Path(str(record["file_path"])).unlink(missing_ok=True)
            except OSError:
                pass
        with self._lock, self._session() as connection:
            connection.execute("DELETE FROM media WHERE id = ?", (int(media_id),))
        return True

    # ------------------------------------------------------------------
    # Presets
    # ------------------------------------------------------------------
    def save_preset(
        self,
        name: str,
        kind: str,
        model_id: str,
        params: dict[str, Any],
        prompt: str = "",
    ) -> int:
        with self._lock, self._session() as connection:
            cursor = connection.execute(
                """
                INSERT INTO presets (name, kind, model_id, params_json, prompt, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(name, kind) DO UPDATE SET
                    model_id = excluded.model_id,
                    params_json = excluded.params_json,
                    prompt = excluded.prompt,
                    created_at = excluded.created_at
                """,
                (
                    name.strip() or "Р‘РµР· РЅР°Р·РІР°РЅРёСЏ",
                    kind,
                    model_id,
                    json.dumps(params, ensure_ascii=False, default=str),
                    prompt,
                    self.now_iso(),
                ),
            )
            if cursor.lastrowid:
                return int(cursor.lastrowid)
            row = connection.execute(
                "SELECT id FROM presets WHERE name = ? AND kind = ?",
                (name.strip() or "Р‘РµР· РЅР°Р·РІР°РЅРёСЏ", kind),
            ).fetchone()
            return int(row["id"]) if row else 0

    def list_presets(self, kind: str | None = None) -> list[dict[str, Any]]:
        with self._lock, self._session() as connection:
            if kind:
                rows = connection.execute(
                    "SELECT * FROM presets WHERE kind = ? ORDER BY datetime(created_at) DESC",
                    (kind,),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM presets ORDER BY datetime(created_at) DESC"
                ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            try:
                item["params_json"] = json.loads(item.get("params_json") or "{}")
            except json.JSONDecodeError:
                item["params_json"] = {}
            result.append(item)
        return result

    def delete_preset(self, preset_id: int) -> None:
        with self._lock, self._session() as connection:
            connection.execute("DELETE FROM presets WHERE id = ?", (int(preset_id),))

    # ------------------------------------------------------------------
    # Cache (model catalogues and other JSON documents)
    # ------------------------------------------------------------------
    def cache_set(self, key: str, value: Any, ttl: int | None = None) -> None:
        payload = json.dumps(value, ensure_ascii=False, default=str)
        with self._lock, self._session() as connection:
            connection.execute(
                """
                INSERT INTO cache (key, value, updated_at) VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (key, payload, time.time()),
            )
        if ttl is not None:
            # Kept for API symmetry; cache_get performs TTL checks.
            del ttl

    def cache_get(self, key: str, ttl: int | None = None) -> Any:
        with self._lock, self._session() as connection:
            row = connection.execute(
                "SELECT value, updated_at FROM cache WHERE key = ?", (key,)
            ).fetchone()
        if row is None:
            return None
        if ttl is not None and time.time() - float(row["updated_at"]) > ttl:
            return None
        try:
            return json.loads(row["value"])
        except json.JSONDecodeError:
            return None

    def cache_delete(self, key: str) -> None:
        with self._lock, self._session() as connection:
            connection.execute("DELETE FROM cache WHERE key = ?", (key,))

    # ------------------------------------------------------------------
    # App metadata
    # ------------------------------------------------------------------
    def set_meta(self, key: str, value: str) -> None:
        with self._lock, self._session() as connection:
            connection.execute(
                """
                INSERT INTO app_meta (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )

    def get_meta(self, key: str, default: str = "") -> str:
        with self._lock, self._session() as connection:
            row = connection.execute(
                "SELECT value FROM app_meta WHERE key = ?", (key,)
            ).fetchone()
        return str(row["value"]) if row else default

