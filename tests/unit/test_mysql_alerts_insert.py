"""Unit tests for MySQLAlertsRepository.insert_alert's SQL, without a database."""

from adapters.mysql_alerts import MySQLAlertsRepository


class _Cursor:
    lastrowid = 7

    def __init__(self, log):
        self._log = log

    def execute(self, sql, params):
        self._log.append((sql, params))

    def close(self):
        pass


class _Connection:
    def __init__(self, log):
        self._log = log

    def cursor(self):
        return _Cursor(self._log)

    def commit(self):
        pass

    def close(self):
        pass


class _Pool:
    def __init__(self):
        self.log: list = []

    def get_connection(self):
        return _Connection(self.log)


def _repo() -> MySQLAlertsRepository:
    # Bypass __init__ so no real MySQL connection is attempted.
    repo = object.__new__(MySQLAlertsRepository)
    repo.pool = _Pool()
    return repo


def test_an_alert_without_zones_leaves_the_column_out():
    repo = _repo()

    assert repo.insert_alert("F", "A", "P", "g.gif", "z.gif") == 7

    ((sql, params),) = repo.pool.log
    assert "Zonas_metarea" not in sql
    assert params == ("F", "A", "P", "g.gif", "z.gif")


def test_an_alert_with_zones_writes_them():
    repo = _repo()

    repo.insert_alert("F", "A", "P", "g.gif", "z.gif", metarea_zones="A,NORTE")

    ((sql, params),) = repo.pool.log
    assert sql == (
        "INSERT INTO taviso_temporal"
        " (fenomeno, area, poligono, Gif_general, Gif_zoom, Zonas_metarea)"
        " VALUES (%s, %s, %s, %s, %s, %s)"
    )
    assert params == ("F", "A", "P", "g.gif", "z.gif", "A,NORTE")
