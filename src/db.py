"""MySQL connection and small helpers. Credentials come only from .env."""
import os
import re
from pathlib import Path

import pandas as pd
import pymysql
from dotenv import load_dotenv

from config import ROOT

SQL_DIR = ROOT / "sql"


def get_connection(database: str | None = None, password: str | None = None) -> pymysql.connections.Connection:
    """Connect to MySQL, creating the project database if needed. Exits with one clear message on failure."""
    load_dotenv(ROOT / ".env")
    database = database or os.getenv("MYSQL_DATABASE") or "pricing_leakage"
    if not re.fullmatch(r"\w+", database):
        raise SystemExit("MYSQL_DATABASE may contain only letters, digits and underscores.")
    host, port = os.getenv("MYSQL_HOST", "localhost"), os.getenv("MYSQL_PORT", "3306")
    try:
        conn = pymysql.connect(
            host=host, port=int(port), user=os.getenv("MYSQL_USER", ""),
            password=os.getenv("MYSQL_PASSWORD", "") if password is None else password,
            charset="utf8mb4", autocommit=False)
    except (pymysql.MySQLError, RuntimeError, ValueError) as err:
        raise SystemExit(f"Cannot connect to MySQL at {host}:{port}. Check that the server is running "
                         f"and that the login in .env is right.\n  {err}") from None
    with conn.cursor() as cur:
        cur.execute(f"CREATE DATABASE IF NOT EXISTS `{database}` CHARACTER SET utf8mb4")
        cur.execute(f"USE `{database}`")
    return conn


def run_sql_file(conn, path: Path) -> None:
    """Run every statement in a file. Statements end with a semicolon at the end of a line."""
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("--")]
    with conn.cursor() as cur:
        for statement in re.split(r";\s*$", "\n".join(lines), flags=re.MULTILINE):
            if statement.strip():
                cur.execute(statement)


def query(conn, sql: str, args=None) -> pd.DataFrame:
    with conn.cursor() as cur:
        cur.execute(sql, args)
        return pd.DataFrame(cur.fetchall(), columns=[col[0] for col in cur.description])
