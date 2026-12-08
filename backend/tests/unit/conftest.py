"""Fail fast if a unit test reaches a database or starts another process."""
import multiprocessing.process
import subprocess

import mysql.connector
import psycopg
import psycopg_pool
import pytest


@pytest.fixture(autouse=True)
def prevent_database_and_subprocess_access(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail('Unit tests may not connect to databases or start child processes; use tests/integration.')

    monkeypatch.setattr(psycopg, 'connect', forbidden)
    monkeypatch.setattr(psycopg.Connection, 'connect', forbidden)
    monkeypatch.setattr(psycopg_pool.ConnectionPool, 'open', forbidden)
    monkeypatch.setattr(mysql.connector, 'connect', forbidden)
    monkeypatch.setattr(subprocess, 'Popen', forbidden)
    monkeypatch.setattr(multiprocessing.process.BaseProcess, 'start', forbidden)
