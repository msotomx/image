from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import (
    connection,
    connections,
    transaction,
)
from django.test import TransactionTestCase
from django.utils import timezone

from web.models import (
    Estado,
    Ciudad,
    Sector,
    UnidadVenta,
    Pago,
    PaqueteImagen,
)

from web.services.coordinador_reportes import (
    generar_reporte_creditos_sector,
)

from web.services.consulta_balance_creditos import (
    consultar_balance_creditos_sector,
)

from web.services.consulta_reportes import (
    consultar_reporte_consumo_sector,
)


class ConcurrenciaReportesTests(TransactionTestCase):

    def setUp(self):

        if connection.vendor not in (
            "mysql",
            "postgresql",
        ):
            self.skipTest(
                "Motor no soportado."
            )

        self.admin = (
            get_user_model().objects.create_superuser(
                username="admin_concurrencia",
                email="admin@example.com",
                password="Prueba12345",
            )
        )

        self.estado = Estado.objects.create(
            nombre="Estado concurrencia",
            abreviacion="CC",
        )

        self.ciudad = Ciudad.objects.create(
            estado=self.estado,
            codigo_ciudad="CC0001",
            nombre="Ciudad concurrencia",
        )

        self.sector = Sector.objects.create(
            ciudad=self.ciudad,
            codigo_sector="CC0001001",
            nombre="Sector concurrencia",
            representante="Representante prueba",
            telefono1="6560000000",
        )

        self.unidad = UnidadVenta.objects.create(
            sector=self.sector,
            nombre="Unidad concurrencia",
            whatsapp="526560000000",
        )

        ahora = timezone.now()

        fecha_pago = ahora - timedelta(days=3)

        calendario = timezone.localtime(
            fecha_pago
        ).isocalendar()

        self.pago = Pago.objects.create(
            sector=self.sector,
            codigo_pago="CC-P001",
            anio=calendario.year,
            semana=calendario.week,
            fecha_pago=fecha_pago,
            importe_pagado=Decimal("1000.00"),
            precio_unitario=Decimal("10.00"),
            paquetes_pagados=100,
            creditos_usados=1,
            creditos_reservados=1,
            pago_consumido=False,
            forma_pago=None,
        )

        # Primer crédito: consumido.

        self.paquete_consumido = (
            PaqueteImagen.objects.create(
                unidad_venta=self.unidad,
                pago=self.pago,
                codigo_proceso="CC-OP001",
                numero_paquete=1,
                fecha_creacion=(
                    ahora - timedelta(days=2)
                ),
                fecha_cierre=(
                    ahora - timedelta(days=1)
                ),
                estado=(
                    PaqueteImagen.EstadoPaquete.CERRADO
                ),
                estado_credito=(
                    PaqueteImagen.EstadoCredito.CONSUMIDO
                ),
            )
        )

        # Segundo crédito: reservado.

        self.paquete_reservado = (
            PaqueteImagen.objects.create(
                unidad_venta=self.unidad,
                pago=self.pago,
                codigo_proceso="CC-OP002",
                numero_paquete=1,
                fecha_creacion=(
                    ahora - timedelta(hours=2)
                ),
                estado=(
                    PaqueteImagen.EstadoPaquete.LISTO
                ),
                estado_credito=(
                    PaqueteImagen.EstadoCredito.RESERVADO
                ),
            )
        )

        self.filtros = {
            "fecha_desde": (
                timezone.localdate()
                - timedelta(days=7)
            ),
            "fecha_hasta": timezone.localdate(),
        }

    # ======================================
    # ESCRITOR CONCURRENTE
    # ======================================

    @staticmethod
    def _consumir_credito_concurrente(
        pago_id,
        paquete_id,
    ):

        conexion = connections["default"]

        try:

            with transaction.atomic():

                pago = (
                    Pago.objects.select_for_update()
                    .get(pk=pago_id)
                )

                paquete = (
                    PaqueteImagen.objects
                    .select_for_update()
                    .get(pk=paquete_id)
                )

                if paquete.estado_credito != (
                    PaqueteImagen.EstadoCredito.RESERVADO
                ):
                    raise RuntimeError(
                        "El crédito no está reservado."
                    )

                if pago.creditos_reservados < 1:

                    raise RuntimeError(
                        "No existen créditos reservados."
                    )

                pago.creditos_reservados -= 1
                pago.creditos_usados += 1

                pago.pago_consumido = (
                    pago.creditos_usados
                    == pago.paquetes_pagados
                )

                pago.save(
                    update_fields=[
                        "creditos_reservados",
                        "creditos_usados",
                        "pago_consumido",
                    ],
                )

                paquete.estado = (
                    PaqueteImagen.EstadoPaquete.CERRADO
                )

                paquete.estado_credito = (
                    PaqueteImagen.EstadoCredito.CONSUMIDO
                )

                paquete.fecha_cierre = timezone.now()

                paquete.save(
                    update_fields=[
                        "estado",
                        "estado_credito",
                        "fecha_cierre",
                    ],
                )

            return True

        finally:

            conexion.close()

    # ======================================
    # CC06 - CORTE TEMPORAL COMPARTIDO
    # ======================================

    def test_cc06_coordinador_comparte_corte_temporal(
        self,
    ):

        ruta = (
            "web.services.coordinador_reportes."
        )

        with patch(
            ruta + "consultar_balance_creditos_sector",
            wraps=consultar_balance_creditos_sector,
        ) as servicio_balance:

            with patch(
                ruta + "consultar_reporte_consumo_sector",
                wraps=consultar_reporte_consumo_sector,
            ) as servicio_consumo:

                reporte = generar_reporte_creditos_sector(
                    usuario=self.admin,
                    filtros=self.filtros,
                )

        servicio_balance.assert_called_once()
        servicio_consumo.assert_called_once()

        corte_balance = (
            servicio_balance.call_args.kwargs["ahora"]
        )

        corte_consumo = (
            servicio_consumo.call_args.kwargs["ahora"]
        )

        self.assertEqual(
            corte_balance,
            corte_consumo,
        )

        self.assertEqual(
            corte_balance,
            reporte["fecha_generacion"],
        )

        self.assertEqual(
            corte_balance,
            reporte["balance_periodo"]["corte_final"],
        )

        self.assertEqual(
            reporte["balance_periodo"]["balance"][
                "creditos_consumidos"
            ],
            reporte["resultado"]["total_creditos"],
        )

    # ======================================
    # CC07 - CONCURRENCIA FINANCIERA REAL
    # ======================================

    def test_cc07_reporte_consistente_ante_consumo_concurrente(
        self,
    ):

        def consultar_balance_y_consumir(**kwargs):

            balance = consultar_balance_creditos_sector(
                **kwargs
            )

            # El lector ya estableció su instantánea.
            # Ejecutar y confirmar un consumo desde
            # una segunda conexión independiente.

            with ThreadPoolExecutor(
                max_workers=1,
            ) as executor:

                futuro = executor.submit(
                    self._consumir_credito_concurrente,
                    self.pago.pk,
                    self.paquete_reservado.pk,
                )

                self.assertTrue(
                    futuro.result(timeout=15)
                )

            return balance

        with patch(
            "web.services.coordinador_reportes."
            "consultar_balance_creditos_sector",
            side_effect=consultar_balance_y_consumir,
        ):

            reporte = generar_reporte_creditos_sector(
                usuario=self.admin,
                filtros=self.filtros,
            )

        balance = reporte["balance_periodo"]["balance"]

        consumo = reporte["resultado"]

        conciliacion = reporte["conciliacion"]

        # ==================================
        # INSTANTANEA ORIGINAL
        # ==================================

        self.assertEqual(
            balance["creditos_pagados"],
            100,
        )

        self.assertEqual(
            balance["creditos_consumidos"],
            1,
        )

        self.assertEqual(
            balance["creditos_reservados_finales"],
            1,
        )

        self.assertEqual(
            balance["creditos_disponibles_finales"],
            98,
        )

        self.assertEqual(
            consumo["total_creditos"],
            1,
        )

        self.assertEqual(
            conciliacion["creditos_consumidos"],
            1,
        )

        self.assertEqual(
            conciliacion["creditos_reservados"],
            1,
        )

        self.assertEqual(
            conciliacion["creditos_disponibles"],
            98,
        )

        self.assertTrue(
            conciliacion["conciliado"]
        )

        # ==================================
        # CAMBIOS CONFIRMADOS EN LA BD
        # ==================================

        self.pago.refresh_from_db()

        self.paquete_reservado.refresh_from_db()

        self.assertEqual(
            self.pago.creditos_usados,
            2,
        )

        self.assertEqual(
            self.pago.creditos_reservados,
            0,
        )

        self.assertEqual(
            self.paquete_reservado.estado_credito,
            PaqueteImagen.EstadoCredito.CONSUMIDO,
        )

        # ==================================
        # NUEVO REPORTE
        # ==================================

        nuevo_reporte = generar_reporte_creditos_sector(
            usuario=self.admin,
            filtros=self.filtros,
        )

        nuevo_balance = (
            nuevo_reporte["balance_periodo"]["balance"]
        )

        nuevo_consumo = nuevo_reporte["resultado"]

        nueva_conciliacion = (
            nuevo_reporte["conciliacion"]
        )

        self.assertEqual(
            nuevo_balance["creditos_consumidos"],
            2,
        )

        self.assertEqual(
            nuevo_balance["creditos_reservados_finales"],
            0,
        )

        self.assertEqual(
            nuevo_balance["creditos_disponibles_finales"],
            98,
        )

        self.assertEqual(
            nuevo_consumo["total_creditos"],
            2,
        )

        self.assertEqual(
            nueva_conciliacion["creditos_consumidos"],
            2,
        )

        self.assertEqual(
            nueva_conciliacion["creditos_reservados"],
            0,
        )

        self.assertEqual(
            nueva_conciliacion["creditos_disponibles"],
            98,
        )

        self.assertTrue(
            nueva_conciliacion["conciliado"]
        )
