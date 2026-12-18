"""Database schema and initialization."""

import json
import sqlite3
from pathlib import Path

from pricerecon.db.connection import connect

DB_PATH = Path("pricerecon.db")


def get_db_path() -> Path:
    """Get the database file path."""
    return DB_PATH


def _seed_sources(conn: sqlite3.Connection) -> None:
    """Seed the sources table with discovered connectors if empty."""
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM sources")
    if cursor.fetchone()[0] > 0:
        return

    try:
        from pricerecon.connectors import discover_connectors

        # Entry-point-based connectors (covers all connector classes including
        # Reddit, HUKD, retailers, AliExpress, etc.)
        connectors = discover_connectors()

        for cid, cls in connectors.items():
            # Instantiate to read source_role
            try:
                instance = cls()
                role = (
                    instance.source_role.value
                    if hasattr(instance.source_role, "value")
                    else str(instance.source_role)
                )
                name = getattr(instance, "display_name", cid)
            except Exception:
                role = "retailer"
                name = cid
            cursor.execute(
                "INSERT OR IGNORE INTO sources (connector_id, source_type, config_json, enabled) VALUES (?, ?, ?, 1)",
                (cid, role, json.dumps({"name": name})),
            )
    except Exception as e:
        # Don't crash init if connector discovery fails
        print(f"Warning: failed to seed sources: {e}")


def _drop_watch_source_refs(cursor: sqlite3.Cursor, connector_id: str) -> None:
    """Remove a retired connector from every watch's sources and source_queries."""
    cursor.execute("SELECT id, config_json FROM watches")
    for watch_id, config_json in cursor.fetchall():
        try:
            config = json.loads(config_json)
        except (TypeError, json.JSONDecodeError):
            continue
        if not isinstance(config, dict):
            continue
        changed = False
        sources = config.get("sources")
        if isinstance(sources, list):
            kept = [
                s
                for s in sources
                if not (isinstance(s, dict) and s.get("connector") == connector_id)
            ]
            if len(kept) != len(sources):
                config["sources"] = kept
                changed = True
        source_queries = config.get("source_queries")
        if isinstance(source_queries, dict) and connector_id in source_queries:
            del source_queries[connector_id]
            changed = True
        if changed:
            cursor.execute(
                "UPDATE watches SET config_json = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (json.dumps(config), watch_id),
            )


def _migrate_connector_ids(conn: sqlite3.Connection) -> None:
    """Repair persisted source/watch ids that predate registry naming fixes."""
    from pricerecon.connectors import CONNECTOR_ID_ALIASES, RETIRED_CONNECTOR_IDS

    cursor = conn.cursor()
    cursor.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='connector_health'")
    has_health = cursor.fetchone() is not None
    cursor.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='watches'")
    has_watches = cursor.fetchone() is not None

    for retired_id in RETIRED_CONNECTOR_IDS:
        cursor.execute("DELETE FROM sources WHERE connector_id = ?", (retired_id,))
        if has_health:
            cursor.execute("DELETE FROM connector_health WHERE connector_id = ?", (retired_id,))
        if has_watches:
            _drop_watch_source_refs(cursor, retired_id)

    for legacy_id, canonical_id in CONNECTOR_ID_ALIASES.items():
        # ``sources.connector_id`` is unique.  If the canonical row already
        # exists, the legacy duplicate can be removed; otherwise rename it.
        cursor.execute("SELECT 1 FROM sources WHERE connector_id = ?", (canonical_id,))
        canonical_exists = cursor.fetchone() is not None
        if canonical_exists:
            cursor.execute("DELETE FROM sources WHERE connector_id = ?", (legacy_id,))
        else:
            cursor.execute(
                "UPDATE sources SET connector_id = ? WHERE connector_id = ?",
                (canonical_id, legacy_id),
            )
        # Health is keyed by the id that ran; a legacy id's row never refreshes
        # and would otherwise sit in /api/sources as a permanent error.
        if has_health:
            cursor.execute("DELETE FROM connector_health WHERE connector_id = ?", (legacy_id,))
        # Keep the display/config name aligned with the persisted registry id.
        cursor.execute("SELECT config_json FROM sources WHERE connector_id = ?", (canonical_id,))
        source_row = cursor.fetchone()
        if source_row:
            try:
                source_config = json.loads(source_row[0])
            except (TypeError, json.JSONDecodeError):
                source_config = {}
            if isinstance(source_config, dict) and source_config.get("name") == legacy_id:
                source_config["name"] = canonical_id
                cursor.execute(
                    "UPDATE sources SET config_json = ? WHERE connector_id = ?",
                    (json.dumps(source_config), canonical_id),
                )

        # Watches embed source ids in JSON, so repair those records as well.
        cursor.execute("SELECT id, config_json FROM watches")
        for watch_id, config_json in cursor.fetchall():
            try:
                config = json.loads(config_json)
            except (TypeError, json.JSONDecodeError):
                continue
            changed = False
            for source in config.get("sources", []):
                if isinstance(source, dict) and source.get("connector") == legacy_id:
                    source["connector"] = canonical_id
                    changed = True
            source_queries = config.get("source_queries")
            if isinstance(source_queries, dict) and legacy_id in source_queries:
                if canonical_id not in source_queries:
                    source_queries[canonical_id] = source_queries[legacy_id]
                del source_queries[legacy_id]
                changed = True
            if changed:
                cursor.execute(
                    "UPDATE watches SET config_json = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (json.dumps(config), watch_id),
                )


def _apply_migrations(conn: sqlite3.Connection) -> None:
    """Apply pending schema migrations in version order."""
    cursor = conn.cursor()

    # Check if migrations table exists and has any data
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='schema_migrations'")
    if cursor.fetchone() is None:
        return

    # Get applied migrations
    cursor.execute("SELECT version FROM schema_migrations ORDER BY version")
    applied = {row[0] for row in cursor.fetchall()}

    # Migration 1.1: Add checked_at column to connector_health
    if "1.1" not in applied:
        cursor.execute("PRAGMA table_info(connector_health)")
        columns = {row[1] for row in cursor.fetchall()}
        if "checked_at" not in columns:
            cursor.execute("ALTER TABLE connector_health ADD COLUMN checked_at TEXT")
            cursor.execute(
                "INSERT INTO schema_migrations (version, description) VALUES (?, ?)",
                ("1.1", "Add checked_at column to connector_health"),
            )

    # Migration 1.2: configure the initial shadow-only false-positive floors.
    # This is a JSON config update, not a schema/data migration of listings or alerts.
    if "1.2" not in applied:
        floors = {18: 1000, 19: 1250, 20: 2000, 21: 2000, 22: 1250}
        for watch_id, floor in floors.items():
            row = cursor.execute(
                "SELECT config_json FROM watches WHERE id = ?", (watch_id,)
            ).fetchone()
            if not row:
                continue
            try:
                config = json.loads(row[0])
            except (TypeError, json.JSONDecodeError):
                config = {}
            filters = config.setdefault("filters", {})
            filters.setdefault("min_price_gbp", floor)
            filters.setdefault("component_subject_pattern", None)
            cursor.execute(
                "UPDATE watches SET config_json = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (json.dumps(config), watch_id),
            )
        cursor.execute(
            "INSERT INTO schema_migrations (version, description) VALUES (?, ?)",
            ("1.2", "Configure shadow-mode price floors for watches 18-22"),
        )

    conn.commit()


def init_db(path: Path | None = None, *, seed_sources: bool = True) -> None:
    """Initialize the SQLite database with all required tables.

    Args:
        path: Database file path (default: pricerecon.db)
    """
    if path is None:
        path = DB_PATH

    conn = connect(path)
    cursor = conn.cursor()

    # Create tables
    cursor.executescript("""
        -- Watches: watch configurations
        CREATE TABLE IF NOT EXISTS watches (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            query TEXT NOT NULL,
            category TEXT,
            config_json TEXT NOT NULL,
            last_check_at TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        -- Sources: connector configurations
        CREATE TABLE IF NOT EXISTS sources (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            connector_id TEXT NOT NULL UNIQUE,
            source_type TEXT NOT NULL,
            config_json TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        -- Listings: current snapshot of listings per watch
        CREATE TABLE IF NOT EXISTS listings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            watch_id INTEGER NOT NULL,
            source TEXT NOT NULL,
            source_listing_id TEXT NOT NULL,
            title_raw TEXT NOT NULL,
            price TEXT NOT NULL,
            currency TEXT NOT NULL,
            url TEXT NOT NULL,
            timestamp_seen TEXT NOT NULL,
            listing_json TEXT NOT NULL,
            UNIQUE(watch_id, source, source_listing_id),
            FOREIGN KEY (watch_id) REFERENCES watches(id) ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_listings_watch ON listings(watch_id);
        CREATE INDEX IF NOT EXISTS idx_listings_source ON listings(source, source_listing_id);

        -- Price history: time series of price + stock
        CREATE TABLE IF NOT EXISTS price_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            listing_key TEXT NOT NULL,
            watch_id INTEGER NOT NULL,
            price TEXT NOT NULL,
            currency TEXT NOT NULL,
            stock_state TEXT,
            in_stock INTEGER,
            timestamp TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (watch_id) REFERENCES watches(id) ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_price_history_listing ON price_history(listing_key);
        CREATE INDEX IF NOT EXISTS idx_price_history_watch ON price_history(watch_id);

        -- Events: diff engine events
        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            watch_id INTEGER NOT NULL,
            event_type TEXT NOT NULL,
            listing_key TEXT,
            severity TEXT NOT NULL,
            event_json TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (watch_id) REFERENCES watches(id) ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_events_watch ON events(watch_id);
        CREATE INDEX IF NOT EXISTS idx_events_type ON events(event_type);

        -- Notifications: sent notification log
        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_id INTEGER NOT NULL,
            channel TEXT NOT NULL,
            status TEXT NOT NULL,
            message TEXT,
            error_message TEXT,
            sent_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (event_id) REFERENCES events(id)
        );

        CREATE INDEX IF NOT EXISTS idx_notifications_event ON notifications(event_id);

        -- Connector configs: per-connector settings
        CREATE TABLE IF NOT EXISTS connector_configs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            connector_id TEXT NOT NULL UNIQUE,
            config_json TEXT NOT NULL,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        -- Deal signals: signal source posts (Reddit, HUKD)
        CREATE TABLE IF NOT EXISTS deal_signals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT NOT NULL,
            signal_id TEXT NOT NULL,
            title TEXT NOT NULL,
            url TEXT,
            price TEXT,
            posted_at TEXT,
            signal_json TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(source, signal_id)
        );

        CREATE INDEX IF NOT EXISTS idx_deal_signals_source ON deal_signals(source);

        -- Connector health: structured degraded states for each connector
        CREATE TABLE IF NOT EXISTS connector_health (
            connector_id TEXT PRIMARY KEY,
            status TEXT NOT NULL,
            last_error TEXT,
            details_json TEXT NOT NULL DEFAULT '{}',
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE INDEX IF NOT EXISTS idx_connector_health_status ON connector_health(status);

        -- Schema migrations: schema version tracking
        CREATE TABLE IF NOT EXISTS schema_migrations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            version TEXT NOT NULL UNIQUE,
            applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            description TEXT
        );

        -- Insert initial schema version
        INSERT OR IGNORE INTO schema_migrations (version, description)
        VALUES ('1.0', 'Initial schema');
        """)

    from pricerecon.db.discovery import init_discovery_tables

    init_discovery_tables(conn)
    from pricerecon.db.tracking import init_tracking_tables

    init_tracking_tables(conn)
    from pricerecon.db.history import init_history_tables

    init_history_tables(conn)
    from pricerecon.db.collection import init_collection_tables

    init_collection_tables(conn)
    from pricerecon.db.corrections import init_correction_tables

    init_correction_tables(conn)
    from pricerecon.db.assessments import init_assessment_tables

    init_assessment_tables(conn)
    conn.commit()
    if seed_sources:
        _seed_sources(conn)
    _migrate_connector_ids(conn)
    _apply_migrations(conn)
    conn.close()
