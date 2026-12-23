"""Shared fixtures: the generated dataset, loaded into a throwaway MySQL database."""
import os

import pytest

from db import get_connection
from generate_data import build_dataset, write_dataset
from load_mysql import load_all

# This database is dropped and recreated. Set TEST_DB_SUFFIX to run test files in parallel.
TEST_DB = "pricing_leakage_test" + os.getenv("TEST_DB_SUFFIX", "")


@pytest.fixture(scope="session")
def data():
    return build_dataset()


@pytest.fixture(scope="session")
def dirs(tmp_path_factory):
    root = tmp_path_factory.mktemp("data")
    write_dataset(root / "raw", root / "truth")
    return root / "raw", root / "truth"


@pytest.fixture(scope="session")
def conn():
    try:
        connection = get_connection(database=TEST_DB)
    except SystemExit as err:
        pytest.skip(str(err))
    with connection.cursor() as cur:            # always start from an empty database
        cur.execute(f"DROP DATABASE {TEST_DB}")
        cur.execute(f"CREATE DATABASE {TEST_DB}")
        cur.execute(f"USE {TEST_DB}")
    yield connection
    connection.rollback()
    with connection.cursor() as cur:
        cur.execute(f"DROP DATABASE {TEST_DB}")
    connection.close()


@pytest.fixture(scope="session")
def counts(conn, dirs):
    return load_all(conn, dirs[0])
