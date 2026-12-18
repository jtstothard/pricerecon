import json
import sqlite3

from pricerecon.connectors import canonical_connector_id, discover_connectors
from pricerecon.db.schema import init_db


def test_legacy_john_lewis_id_is_canonicalized():
    assert canonical_connector_id("john_lewis") == "johnlewis"
    assert "johnlewis" in discover_connectors()


def test_init_db_repairs_legacy_source_and_watch_ids(tmp_path):
    db_path = tmp_path / "registry.db"
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE sources (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            connector_id TEXT NOT NULL UNIQUE,
            source_type TEXT NOT NULL,
            config_json TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE watches (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            query TEXT NOT NULL,
            category TEXT,
            config_json TEXT NOT NULL,
            last_check_at TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        INSERT INTO sources (connector_id, source_type, config_json)
        VALUES ('john_lewis', 'retailer', '{"name":"john_lewis"}');
        INSERT INTO watches (name, query, config_json)
        VALUES ('legacy', 'laptop', '{"sources":[{"connector":"john_lewis"}],"source_queries":{"john_lewis":"laptop"}}');
        """)
    conn.commit()
    conn.close()

    init_db(db_path)

    conn = sqlite3.connect(db_path)
    source = conn.execute("SELECT connector_id, config_json FROM sources").fetchall()
    watch_config = conn.execute("SELECT config_json FROM watches").fetchone()[0]
    conn.close()

    assert source == [("johnlewis", '{"name": "johnlewis"}')]
    config = json.loads(watch_config)
    assert config["sources"] == [{"connector": "johnlewis"}]
    assert config["source_queries"] == {"johnlewis": "laptop"}


def _legacy_db(tmp_path, sources_sql: str, watches_sql: str = ""):
    db_path = tmp_path / "registry.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(f"""
        CREATE TABLE sources (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            connector_id TEXT NOT NULL UNIQUE,
            source_type TEXT NOT NULL,
            config_json TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE watches (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            query TEXT NOT NULL,
            category TEXT,
            config_json TEXT NOT NULL,
            last_check_at TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE connector_health (
            connector_id TEXT PRIMARY KEY,
            status TEXT NOT NULL,
            last_error TEXT,
            details_json TEXT NOT NULL DEFAULT '{{}}',
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            checked_at TEXT
        );
        {sources_sql}
        {watches_sql}
        """)
    conn.commit()
    conn.close()
    return db_path


def test_legacy_reddit_bapcsalesuk_id_is_canonicalized():
    assert canonical_connector_id("reddit_bapcsalesuk") == "reddit_buildapcsalesuk"
    assert "reddit_buildapcsalesuk" in discover_connectors()


def test_init_db_renames_reddit_source_and_drops_its_stale_health(tmp_path):
    db_path = _legacy_db(
        tmp_path,
        """
        INSERT INTO sources (connector_id, source_type, config_json)
        VALUES ('reddit_bapcsalesuk', 'marketplace', '{"name":"reddit_bapcsalesuk"}');
        INSERT INTO connector_health (connector_id, status, last_error)
        VALUES ('reddit_bapcsalesuk', 'unknown_error', 'not found in registry'),
               ('john_lewis', 'unknown_error', 'not found in registry'),
               ('johnlewis', 'ok', NULL);
        """,
    )

    init_db(db_path)

    conn = sqlite3.connect(db_path)
    sources = conn.execute("SELECT connector_id, config_json FROM sources").fetchall()
    health = {row[0] for row in conn.execute("SELECT connector_id FROM connector_health")}
    conn.close()

    assert sources == [("reddit_buildapcsalesuk", '{"name": "reddit_buildapcsalesuk"}')]
    assert health == {"johnlewis"}


def test_init_db_drops_retired_aria_everywhere(tmp_path):
    db_path = _legacy_db(
        tmp_path,
        """
        INSERT INTO sources (connector_id, source_type, config_json)
        VALUES ('aria', 'retailer', '{"name":"aria"}'),
               ('scan', 'retailer', '{"name":"scan"}');
        INSERT INTO connector_health (connector_id, status, last_error)
        VALUES ('aria', 'unknown_error', '404 Not Found');
        """,
        """
        INSERT INTO watches (name, query, config_json)
        VALUES ('gpu', 'RTX 5070',
                '{"sources":[{"connector":"aria"},{"connector":"scan"}],"source_queries":{"aria":"x","scan":"y"}}');
        """,
    )

    init_db(db_path)

    conn = sqlite3.connect(db_path)
    sources = [row[0] for row in conn.execute("SELECT connector_id FROM sources")]
    health = conn.execute("SELECT connector_id FROM connector_health").fetchall()
    config = json.loads(conn.execute("SELECT config_json FROM watches").fetchone()[0])
    conn.close()

    assert sources == ["scan"]
    assert health == []
    assert config["sources"] == [{"connector": "scan"}]
    assert config["source_queries"] == {"scan": "y"}
