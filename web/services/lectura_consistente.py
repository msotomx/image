from contextlib import contextmanager

from django.db import connections, transaction
from django.db.utils import NotSupportedError


@contextmanager
def lectura_consistente(*, using="default"):
    """
    Ejecuta consultas dentro de una transacción
    con aislamiento REPEATABLE READ.

    Compatible con MySQL y PostgreSQL.

    No modifica el aislamiento global de la
    conexión ni utiliza bloqueos explícitos
    sobre los registros financieros.

    Debe ejecutarse fuera de otra transacción.
    """

    conexion = connections[using]

    # ======================================
    # VALIDAR CONTEXTO TRANSACCIONAL
    # ======================================

    if conexion.in_atomic_block:

        raise RuntimeError(
            "La lectura consistente debe iniciarse "
            "fuera de otra transacción."
        )

    if not conexion.get_autocommit():

        raise RuntimeError(
            "La lectura consistente requiere "
            "AUTOCOMMIT habilitado."
        )

    # ======================================
    # MYSQL
    # ======================================

    if conexion.vendor == "mysql":

        # Aplica exclusivamente a la siguiente
        # transacción de esta conexión.

        with conexion.cursor() as cursor:

            cursor.execute(
                "SET TRANSACTION ISOLATION LEVEL "
                "REPEATABLE READ"
            )

        with transaction.atomic(
            using=using,
            durable=True,
        ):

            yield

        return

    # ======================================
    # POSTGRESQL
    # ======================================

    if conexion.vendor == "postgresql":

        with transaction.atomic(
            using=using,
            durable=True,
        ):

            # Debe ejecutarse antes de realizar
            # consultas dentro de la transacción.

            with conexion.cursor() as cursor:

                cursor.execute(
                    "SET TRANSACTION ISOLATION LEVEL "
                    "REPEATABLE READ"
                )

            yield

        return

    # ======================================
    # MOTOR NO SOPORTADO
    # ======================================

    raise NotSupportedError(
        "El motor de base de datos "
        f"'{conexion.vendor}' no está soportado "
        "por la lectura consistente."
    )
