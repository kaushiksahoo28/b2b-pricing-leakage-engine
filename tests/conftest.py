"""Shared fixtures: the generated dataset, loaded into a throwaway MySQL database."""
import os
from contextlib import contextmanager

import pytest

from db import get_connection
from generate_data import build_dataset, write_dataset
from load_mysql import load_all

# This database is dropped and recreated. Set TEST_DB_SUFFIX to run test files in parallel.
os.environ["MIN_INVOICE_LINES"] = "50000"      # what the generated dataset must reach
TEST_DB = "pricing_leakage_test" + os.getenv("TEST_DB_SUFFIX", "")


@pytest.fixture(scope="session")
def data():
    return build_dataset()


@pytest.fixture(scope="session")
def dirs(tmp_path_factory):
    root = tmp_path_factory.mktemp("data")
    write_dataset(root / "raw", root / "truth")
    return root / "raw", root / "truth"


@contextmanager
def scratch_database(suffix: str = ""):
    """An empty database that is dropped afterwards."""
    name = TEST_DB + (f"_{suffix}" if suffix else "")
    try:
        connection = get_connection(database=name)
    except SystemExit as err:
        if os.getenv("REQUIRE_MYSQL"):       # set in GitHub Actions, so a missing server cannot pass unnoticed
            pytest.fail(str(err))
        pytest.skip(str(err))
    with connection.cursor() as cur:            # always start from an empty database
        cur.execute(f"DROP DATABASE {name}")
        cur.execute(f"CREATE DATABASE {name}")
        cur.execute(f"USE {name}")
    try:
        yield connection
    finally:
        connection.rollback()
        with connection.cursor() as cur:
            cur.execute(f"DROP DATABASE {name}")
        connection.close()


@pytest.fixture(scope="session")
def conn():
    with scratch_database() as connection:
        yield connection


@pytest.fixture(scope="session")
def counts(conn, dirs):
    return load_all(conn, dirs[0])
