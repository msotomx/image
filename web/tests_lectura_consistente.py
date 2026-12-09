from concurrent.futures import ThreadPoolExecutor

from django.db import (
    connection,
    connections,
    transaction,
)
from django.test import TransactionTestCase

from web.models import Estado

from web.services.lectura_consistente import (
    lectura_consistente,
)


class LecturaConsistenteTests(TransactionTestCase):

    def setUp(self):

        if connection.vendor not in (
            "mysql",
            "postgresql",
        ):
            self.skipTest(
                "Motor no soportado para estas pruebas."
            )

        self.estado = Estado.objects.create(
            nombre="Estado inicial",
            abreviacion="CC",
        )

    @staticmethod
    def _modificar_estado_concurrente(
        estado_id,
        nombre,
    ):
        """
        Ejecuta una modificación utilizando
        una conexión independiente.
        """

        conexion = connections["default"]

        try:

            with transaction.atomic():

                actualizados = Estado.objects.filter(
                    pk=estado_id,
                ).update(
                    nombre=nombre,
                )

            return actualizados

        finally:

            conexion.close()

    def _ejecutar_modificacion_concurrente(
        self,
        nombre,
    ):

        with ThreadPoolExecutor(
            max_workers=1,
        ) as executor:

            futuro = executor.submit(
                self._modificar_estado_concurrente,
                self.estado.pk,
                nombre,
            )

            actualizados = futuro.result(
                timeout=15,
            )

        self.assertEqual(
            actualizados,
            1,
        )

    def _obtener_nombre_estado(self):

        return Estado.objects.values_list(
            "nombre",
            flat=True,
        ).get(
            pk=self.estado.pk,
        )

    def _obtener_aislamiento_sesion(self):

        with connection.cursor() as cursor:

            if connection.vendor == "mysql":

                cursor.execute(
                    "SELECT @@transaction_isolation"
                )

            else:

                cursor.execute(
                    "SHOW transaction_isolation"
                )

            return cursor.fetchone()[0]

    # ======================================
    # CC01 - INSTANTANEA CONSISTENTE
    # ======================================

    def test_cc01_conserva_instantanea_ante_cambio_concurrente(
        self,
    ):

        with lectura_consistente():

            nombre_inicial = (
                self._obtener_nombre_estado()
            )

            self.assertEqual(
                nombre_inicial,
                "Estado inicial",
            )

            self._ejecutar_modificacion_concurrente(
                "Estado modificado",
            )

            nombre_durante_transaccion = (
                self._obtener_nombre_estado()
            )

            self.assertEqual(
                nombre_durante_transaccion,
                nombre_inicial,
            )

    # ======================================
    # CC02 - NUEVA TRANSACCION
    # ======================================

    def test_cc02_nueva_transaccion_observa_cambios_confirmados(
        self,
    ):

        with lectura_consistente():

            self.assertEqual(
                self._obtener_nombre_estado(),
                "Estado inicial",
            )

            self._ejecutar_modificacion_concurrente(
                "Estado actualizado",
            )

            self.assertEqual(
                self._obtener_nombre_estado(),
                "Estado inicial",
            )

        with lectura_consistente():

            self.assertEqual(
                self._obtener_nombre_estado(),
                "Estado actualizado",
            )

    # ======================================
    # CC03 - RESTAURACION DE LA CONEXION
    # ======================================

    def test_cc03_restaura_configuracion_de_conexion(
        self,
    ):

        aislamiento_inicial = (
            self._obtener_aislamiento_sesion()
        )

        self.assertTrue(
            connection.get_autocommit()
        )

        self.assertFalse(
            connection.in_atomic_block
        )

        with lectura_consistente():

            self.assertFalse(
                connection.get_autocommit()
            )

            self.assertTrue(
                connection.in_atomic_block
            )

            self._obtener_nombre_estado()

        self.assertTrue(
            connection.get_autocommit()
        )

        self.assertFalse(
            connection.in_atomic_block
        )

        self.assertEqual(
            self._obtener_aislamiento_sesion(),
            aislamiento_inicial,
        )

    # ======================================
    # CC04 - EXCEPCION Y RESTAURACION
    # ======================================

    def test_cc04_restaura_conexion_despues_de_excepcion(
        self,
    ):

        aislamiento_inicial = (
            self._obtener_aislamiento_sesion()
        )

        with self.assertRaisesMessage(
            ValueError,
            "Error controlado CC04",
        ):

            with lectura_consistente():

                self._obtener_nombre_estado()

                raise ValueError(
                    "Error controlado CC04"
                )

        self.assertTrue(
            connection.get_autocommit()
        )

        self.assertFalse(
            connection.in_atomic_block
        )

        self.assertEqual(
            self._obtener_aislamiento_sesion(),
            aislamiento_inicial,
        )

        # Verificar que la conexión continúa
        # funcionando después de la excepción.

        self.assertEqual(
            self._obtener_nombre_estado(),
            "Estado inicial",
        )

    # ======================================
    # CC05 - TRANSACCIONES ANIDADAS
    # ======================================

    def test_cc05_rechaza_transaccion_anidada(
        self,
    ):

        with transaction.atomic():

            with self.assertRaisesMessage(
                RuntimeError,
                "fuera de otra transacción",
            ):

                with lectura_consistente():

                    self.fail(
                        "No debe iniciar una "
                        "transacción anidada."
                    )

            self.assertTrue(
                connection.in_atomic_block
            )

        self.assertTrue(
            connection.get_autocommit()
        )

        self.assertFalse(
            connection.in_atomic_block
        )
