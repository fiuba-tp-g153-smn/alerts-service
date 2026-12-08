"""MySQL adapter for alert database operations."""

import queue
from typing import Dict, List, Optional, Tuple

from mysql.connector import pooling

from ports.mysql_repository import IMySQLRepository

# Bounds how long acquiring/establishing a connection may block, so a dead DB
# fails fast (on a worker thread) instead of hanging indefinitely.
_CONNECTION_TIMEOUT_SECONDS = 30

# Weather phenomenon codes and descriptions (from genero_aviso.py)
PHENOMENA = {
    1: "TORMENTAS FUERTES CON RAFAGAS.",
    2: "TORMENTAS FUERTES CON OCASIONAL CAIDA DE GRANIZO.",
    3: "TORMENTAS FUERTES CON CAIDA DE GRANIZO.",
    4: "TORMENTAS FUERTES CON LLUVIAS INTENSAS.",
    5: "TORMENTAS FUERTES CON RAFAGAS Y OCASIONAL CAIDA DE GRANIZO.",
    6: "TORMENTAS FUERTES CON RAFAGAS Y CAIDA DE GRANIZO.",
    7: "TORMENTAS FUERTES CON LLUVIAS INTENSAS Y RAFAGAS.",
    8: "TORMENTAS FUERTES CON LLUVIAS INTENSAS Y OCASIONAL CAIDA DE GRANIZO.",
    9: "TORMENTAS FUERTES CON LLUVIAS INTENSAS Y CAIDA DE GRANIZO.",
    10: "TORMENTAS FUERTES CON LLUVIAS INTENSAS, RAFAGAS Y OCASIONAL CAIDA DE GRANIZO.",
    11: "TORMENTAS FUERTES CON LLUVIAS INTENSAS, RAFAGAS Y CAIDA DE GRANIZO.",
    21: "TORMENTAS SEVERAS CON RAFAGAS.",
    22: "TORMENTAS SEVERAS CON OCASIONAL CAIDA DE GRANIZO.",
    23: "TORMENTAS SEVERAS CON CAIDA DE GRANIZO.",
    24: "TORMENTAS SEVERAS CON LLUVIAS INTENSAS.",
    25: "TORMENTAS SEVERAS CON RAFAGAS Y OCASIONAL CAIDA DE GRANIZO.",
    26: "TORMENTAS SEVERAS CON RAFAGAS Y CAIDA DE GRANIZO.",
    27: "TORMENTAS SEVERAS CON LLUVIAS INTENSAS Y RAFAGAS.",
    28: "TORMENTAS SEVERAS CON LLUVIAS INTENSAS Y OCASIONAL CAIDA DE GRANIZO.",
    29: "TORMENTAS SEVERAS CON LLUVIAS INTENSAS Y CAIDA DE GRANIZO.",
    30: "TORMENTAS SEVERAS CON LLUVIAS INTENSAS, RAFAGAS Y OCASIONAL CAIDA DE GRANIZO.",
    31: "TORMENTAS SEVERAS CON LLUVIAS INTENSAS, RAFAGAS Y CAIDA DE GRANIZO.",
    40: "LLUVIAS INTENSAS.",
    41: "NEVADAS INTENSAS.",
    50: None,
    90: "POSIBLE FORMACION DE TORNADOS.",
    91: "TORMENTAS SEVERAS CON LLUVIAS INTENSAS, RAFAGAS, GRANIZO Y POSIBLE FORMACION DE TORNADOS.",
    92: "TORMENTAS SEVERAS CON LLUVIAS INTENSAS, RAFAGAS, GRANIZO Y TORNADOS.",
}


class MySQLAlertsRepository(IMySQLRepository):
    """MySQL implementation for alert operations."""

    def __init__(  # pylint: disable=too-many-arguments
        self,
        host: str,
        port: int,
        database: str,
        user: str,
        password: str,
        read_zonas: bool = False,
    ):
        """Initialize MySQL connection pool.

        `read_zonas` adds Zonas_metarea to the pending alerts query; leave it off
        where the column may not exist yet (METAREA VI disabled).
        """
        self.read_zonas = read_zonas
        self.pool = pooling.MySQLConnectionPool(
            pool_name="alerts_pool",
            pool_size=5,
            host=host,
            port=port,
            database=database,
            user=user,
            password=password,
            connection_timeout=_CONNECTION_TIMEOUT_SECONDS,
        )

    def get_departments(self) -> List[dict]:
        """Return all departments with coordinates and province info."""
        conn = self.pool.get_connection()
        cursor = None
        try:
            cursor = conn.cursor(dictionary=True)
            cursor.execute("""
                SELECT d.id_provincia, d.id_localidad, d.nom_departamento,
                       d.latitud, d.longitud, pr.provincia
                FROM departamentos d JOIN provincia pr ON d.id_provincia = pr.id_provincia
            """)
            rows = cursor.fetchall()
            for row in rows:
                row["latitud"] = float(row["latitud"])
                row["longitud"] = float(row["longitud"])
            return rows
        finally:
            if cursor is not None:
                cursor.close()
            conn.close()

    def insert_alert(
        self,
        phenomenon: str,
        area: str,
        polygon: str,
        gif_general: str,
        gif_zoom: str,
        metarea_zones: str = "",
    ) -> int:
        """Insert alert record and return the generated ID.

        Zonas_metarea is written only when there are zones, so an alert without
        them is the same insert as before the column existed.
        """
        columns = ["fenomeno", "area", "poligono", "Gif_general", "Gif_zoom"]
        values = [phenomenon, area, polygon, gif_general, gif_zoom]
        if metarea_zones:
            columns.append("Zonas_metarea")
            values.append(metarea_zones)
        placeholders = ", ".join(["%s"] * len(values))
        conn = self.pool.get_connection()
        cursor = None
        try:
            cursor = conn.cursor()
            cursor.execute(
                f"INSERT INTO taviso_temporal ({', '.join(columns)})"
                f" VALUES ({placeholders})",
                tuple(values),
            )
            conn.commit()
            return cursor.lastrowid
        finally:
            if cursor is not None:
                cursor.close()
            conn.close()

    def get_pending_alerts(self, since_id: Optional[int] = None) -> List[dict]:
        """Return pending alerts (taviso_temporal with Procesado='N'), optionally
        filtered to those with IdAviso_temporal greater than since_id."""
        conn = self.pool.get_connection()
        cursor = None
        try:
            cursor = conn.cursor(dictionary=True)
            zonas = ", Zonas_metarea" if self.read_zonas else ""
            cursor.execute(
                f"""
                SELECT IdAviso_temporal, Fenomeno, Area, Poligono,
                       Gif_general, Gif_zoom{zonas}
                FROM taviso_temporal
                WHERE Procesado = 'N'
                  AND (%s IS NULL OR IdAviso_temporal > %s)
                ORDER BY IdAviso_temporal
                """,
                (since_id, since_id),
            )
            return cursor.fetchall()
        finally:
            if cursor is not None:
                cursor.close()
            conn.close()

    def get_pending_alerts_etag(self) -> Tuple[int, Optional[int]]:
        """Return (count, max_id) of pending alerts in a single query."""
        conn = self.pool.get_connection()
        cursor = None
        try:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT COUNT(*), MAX(IdAviso_temporal) FROM taviso_temporal"
                " WHERE Procesado = 'N'"
            )
            row = cursor.fetchone()
            if row is None:
                return (0, None)
            return (int(row[0]), row[1])
        finally:
            if cursor is not None:
                cursor.close()
            conn.close()

    def get_polygon_max_length(self) -> int:
        """Return the VARCHAR character limit of taviso_temporal.Poligono."""
        return self._get_column_max_length("Poligono")

    def get_area_max_length(self) -> int:
        """Return the VARCHAR character limit of taviso_temporal.Area."""
        return self._get_column_max_length("Area")

    def get_zonas_max_length(self) -> int:
        """Return the VARCHAR character limit of taviso_temporal.Zonas_metarea."""
        return self._get_column_max_length("Zonas_metarea")

    def _get_column_max_length(self, column: str) -> int:
        """Return the CHARACTER_MAXIMUM_LENGTH of a taviso_temporal column."""
        conn = self.pool.get_connection()
        cursor = None
        try:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT CHARACTER_MAXIMUM_LENGTH FROM INFORMATION_SCHEMA.COLUMNS"
                " WHERE TABLE_SCHEMA = DATABASE()"
                "   AND TABLE_NAME = 'taviso_temporal'"
                "   AND COLUMN_NAME = %s",
                (column,),
            )
            row = cursor.fetchone()
            if row is None or row[0] is None:
                raise RuntimeError(
                    f"Could not determine VARCHAR limit of taviso_temporal.{column}"
                )
            return int(row[0])
        finally:
            if cursor is not None:
                cursor.close()
            conn.close()

    def get_phenomenon_text(self, code: int) -> Optional[str]:
        """Get phenomenon description by code."""
        return PHENOMENA.get(code)

    def get_all_phenomena(self) -> Dict[int, Optional[str]]:
        """Get all phenomenon codes and descriptions."""
        return PHENOMENA.copy()

    def close(self) -> None:
        """Close every pooled connection by draining the pool's internal queue.

        A pooled connection's own ``close()`` only returns it to the pool, so the
        old ``get_connection()``/``close()`` loop never closed sockets and could
        spin. Drain the underlying queue and disconnect each raw connection instead
        — bounded by ``pool_size``, with no timeout wait.
        """
        cnx_queue = self.pool._cnx_queue  # pylint: disable=protected-access
        while True:
            try:
                cnx = cnx_queue.get(block=False)
            except queue.Empty:
                break
            try:
                cnx.close()  # raw MySQLConnection.close() actually disconnects
            except Exception:  # pylint: disable=broad-exception-caught
                pass
