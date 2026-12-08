"""Add Zonas_metarea to taviso_temporal and to the simulated taviso sync

An alert may now cover METAREA VI marine-forecast zones. They are stored as
comma-separated zone codes, in the bulletin's order (e.g. "A,B,NORTE"), in a new
`Zonas_metarea` column; '' means none, which is every alert until METAREA VI is
enabled. `Area` is unchanged.

  1. `taviso_temporal.Zonas_metarea` varchar(200) NOT NULL DEFAULT '' — all 14
     codes together take 85 characters.
  2. `taviso.Zonas_metarea`, same definition, in the dev/test copy of the
     client's table (created in 005). The ALTER relaxes sql_mode like 009, since
     rebuilding the table revalidates its '0000-00-00 00:00:00' defaults.
  3. `sp_simulate_taviso_sync` recreated (DROP + CREATE, from 009's version) with
     a `p_zonas` parameter that it writes to `taviso.Zonas_metarea`.
  4. `ev_simulate_taviso_sync` recreated (from 008's version) to read
     `taviso_temporal.Zonas_metarea` and pass it to the procedure.

Like all migrations, this is gated by MANAGE_DB_SCHEMAS (centralized in
alembic/env.py) and is a no-op in production: there `taviso_temporal` gets the
column from the DBAs, `taviso` and its sync belong to the client, and they get
the equivalent change from them.

Revision ID: 010
Revises: 009
Create Date: 2026-12-08
"""

from alembic import op

revision = "010"
down_revision = "009"
branch_labels = None
depends_on = None

PROCEDURE_NAME = "sp_simulate_taviso_sync"
EVENT_NAME = "ev_simulate_taviso_sync"
QUEUE_TABLE = "taviso_sync_queue"

_ZONAS_COLUMN = "`Zonas_metarea` varchar(200) NOT NULL DEFAULT ''"

_INSERT_COLUMNS = """
                `Numero`, `Fenomeno`, `Area`, `Poligono`, `Parcial`, `FechaHora`,
                `gmp_general`, `gmp_ezeiza`, `gmp_anguil`, `gmp_pergamino`, `gmp_parana`,
                `CMAX_240`, `CMAX_PERGAMINO`, `CMAX_PARANA`, `CMAX_ANGUIL`, `CMAX_SRA`, `CMAX_SMA`,
                `TN_SEC_NORTE`, `TN_SEC_CENTRO`, `TN_SEC_SUR`,
                `CAP_SEVERITY`, `CAP_REFERENCE`, `FechaFin`, `IdGempak`"""

_INSERT_VALUES = """
                0, p_fenomeno, p_area, p_poligono, 'N', UTC_TIMESTAMP(),
                'TEST', 'TEST', 'TEST', 'TEST', 'TEST',
                'N', 'N', 'N', 'N', 'N', 'N',
                'N', 'N', 'N',
                'M', 'TEST', UTC_TIMESTAMP() + INTERVAL 3 HOUR, 0"""


def _create_procedure(with_zonas: bool) -> None:
    """The simulated sync's insert; `with_zonas` adds the zones (else 009's)."""
    zonas_param = ",\n            IN p_zonas VARCHAR(200)" if with_zonas else ""
    zonas_column = ", `Zonas_metarea`" if with_zonas else ""
    zonas_value = ", p_zonas" if with_zonas else ""
    op.execute(f"DROP PROCEDURE IF EXISTS {PROCEDURE_NAME}")
    op.execute(
        f"""
        CREATE PROCEDURE {PROCEDURE_NAME}(
            IN p_fenomeno VARCHAR(150),
            IN p_area VARCHAR(2000),
            IN p_poligono VARCHAR(10000){zonas_param}
        )
        BEGIN
            INSERT INTO `taviso` ({_INSERT_COLUMNS}{zonas_column}
            ) VALUES ({_INSERT_VALUES}{zonas_value}
            );
        END
        """
    )


def _create_event(with_zonas: bool) -> None:
    """The queue-draining event; `with_zonas` passes the zones (else 008's)."""
    zonas_declare = "DECLARE v_zonas VARCHAR(200);" if with_zonas else ""
    zonas_select = ", t.`Zonas_metarea`" if with_zonas else ""
    zonas_into = ", v_zonas" if with_zonas else ""
    op.execute(f"DROP EVENT IF EXISTS {EVENT_NAME}")
    op.execute(
        f"""
        CREATE EVENT {EVENT_NAME}
        ON SCHEDULE EVERY 10 SECOND
        ON COMPLETION PRESERVE
        DO
        BEGIN
            DECLARE done INT DEFAULT 0;
            DECLARE v_queue_id INT;
            DECLARE v_aviso_id INT;
            DECLARE v_fenomeno VARCHAR(150);
            DECLARE v_area VARCHAR(2000);
            DECLARE v_poligono VARCHAR(10000);
            {zonas_declare}
            DECLARE cur CURSOR FOR
                SELECT q.`id`, q.`aviso_temporal_id`, t.`Fenomeno`, t.`Area`, t.`Poligono`{zonas_select}
                FROM `{QUEUE_TABLE}` q
                JOIN `taviso_temporal` t ON t.`IdAviso_temporal` = q.`aviso_temporal_id`
                WHERE q.`process_at` <= UTC_TIMESTAMP();
            DECLARE CONTINUE HANDLER FOR NOT FOUND SET done = 1;

            OPEN cur;
            read_loop: LOOP
                FETCH cur INTO v_queue_id, v_aviso_id, v_fenomeno, v_area, v_poligono{zonas_into};
                IF done THEN
                    LEAVE read_loop;
                END IF;
                CALL {PROCEDURE_NAME}(v_fenomeno, v_area, v_poligono{zonas_into});
                UPDATE `taviso_temporal` SET `Procesado` = 'Y'
                    WHERE `IdAviso_temporal` = v_aviso_id;
                DELETE FROM `{QUEUE_TABLE}` WHERE `id` = v_queue_id;
            END LOOP;
            CLOSE cur;
        END
        """
    )


def _alter_taviso(statement: str) -> None:
    """ALTER the dev taviso table under a relaxed sql_mode, then restore it."""
    op.execute("SET @old_sql_mode = @@SESSION.sql_mode")
    op.execute("SET SESSION sql_mode=''")
    op.execute(f"ALTER TABLE `taviso` {statement}")
    op.execute("SET SESSION sql_mode = @old_sql_mode")


def upgrade() -> None:
    op.execute(f"ALTER TABLE `taviso_temporal` ADD COLUMN {_ZONAS_COLUMN}")
    _alter_taviso(f"ADD COLUMN {_ZONAS_COLUMN}")
    # The event calls the procedure, so the procedure goes first.
    _create_procedure(with_zonas=True)
    _create_event(with_zonas=True)


def downgrade() -> None:
    # Back to 009's procedure and 008's event before dropping what they read.
    _create_event(with_zonas=False)
    _create_procedure(with_zonas=False)
    _alter_taviso("DROP COLUMN `Zonas_metarea`")
    op.execute("ALTER TABLE `taviso_temporal` DROP COLUMN `Zonas_metarea`")
