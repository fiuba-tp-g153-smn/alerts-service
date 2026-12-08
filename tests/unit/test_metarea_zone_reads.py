"""Unit tests for reading Zonas_metarea back, without a database."""

import pytest

from adapters.mysql_alerts import MySQLAlertsRepository
from adapters.mysql_taviso import MySQLTavisoReadRepository
from domain.models import parse_zone_codes


class _Cursor:
    def __init__(self, log):
        self._log = log

    def execute(self, sql, params):
        self._log.append(sql)

    def fetchall(self):
        return []

    def close(self):
        pass


class _Connection:
    def __init__(self, log):
        self._log = log

    def cursor(self, dictionary=False):
        return _Cursor(self._log)

    def close(self):
        pass


class _Pool:
    def __init__(self):
        self.log: list[str] = []

    def get_connection(self):
        return _Connection(self.log)


def _repo(repo_cls, read_zonas: bool):
    # Bypass __init__ so no real MySQL connection is attempted.
    repo = object.__new__(repo_cls)
    repo.pool = _Pool()
    repo.read_zonas = read_zonas
    return repo


@pytest.mark.parametrize(
    ("repo_cls", "query"),
    [
        (MySQLAlertsRepository, "get_pending_alerts"),
        (MySQLTavisoReadRepository, "get_active_alerts"),
    ],
)
@pytest.mark.parametrize("read_zonas", [True, False])
def test_the_listing_names_zonas_metarea_only_when_told_to(repo_cls, query, read_zonas):
    repo = _repo(repo_cls, read_zonas)

    getattr(repo, query)()

    (sql,) = repo.pool.log
    assert ("Zonas_metarea" in sql) is read_zonas


@pytest.mark.parametrize(
    ("raw", "codes"),
    [
        ("A,B,NORTE", ["A", "B", "NORTE"]),
        ("RIO_DE_LA_PLATA", ["RIO_DE_LA_PLATA"]),
        ("", []),
        (None, []),
    ],
)
def test_zone_codes_are_parsed_from_the_column(raw, codes):
    assert parse_zone_codes(raw) == codes
