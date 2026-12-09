from datetime import date, datetime
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from web.models import (
    Estado,
    Ciudad,
    Sector,
    UnidadVenta,
    Pago,
    PaqueteImagen,
)

from web.services.consulta_balance_creditos import (
    consultar_balance_creditos_sector,
    consultar_movimientos_creditos_unidad,
)
from web.services.conciliacion_creditos import (
    consultar_conciliacion_creditos,
    _obtener_pagos_conciliacion,
)


User = get_user_model()


class BalanceHistoricoCreditosTests(TestCase):

    @classmethod
    def setUpTestData(cls):

        cls.admin = User.objects.create_user(
            username="bh_admin",
            is_staff=True,
            is_superuser=True,
        )

        estado = Estado.objects.create(
            nombre="Chihuahua",
            abreviacion="CHIH",
        )

        ciudad = Ciudad.objects.create(
            codigo_ciudad="000001",
            estado=estado,
            nombre="Ciudad Juárez",
        )

        cls.sector = Sector.objects.create(
            ciudad=ciudad,
            codigo_sector="000001001",
            nombre="Sector Balance Histórico",
            representante="Representante BH",
            telefono1="6560000001",
        )

        cls.unidad = UnidadVenta.objects.create(
            sector=cls.sector,
            nombre="Unidad Balance Histórico",
            whatsapp="526560000001",
        )

        cls.filtros = {
            "fecha_desde": date(2025, 2, 1),
            "fecha_hasta": date(2025, 2, 28),
        }

    def setUp(self):

        super().setUp()

        self.secuencia = 0

        self.ahora = self._fecha(3, 15)

    # ==========================================
    # METODOS AUXILIARES
    # ==========================================

    @staticmethod
    def _fecha(mes, dia, hora=12, minuto=0):

        return timezone.make_aware(
            datetime(
                2025,
                mes,
                dia,
                hora,
                minuto,
            )
        )

    def _crear_pago(
        self,
        *,
        fecha,
        creditos,
        consumidos=0,
        reservados=0,
    ):

        self.secuencia += 1

        calendario = fecha.date().isocalendar()

        precio = Decimal("10.00")

        return Pago.objects.create(
            codigo_pago=f"BH-PAGO-{self.secuencia}",
            sector=self.sector,
            fecha_pago=fecha,
            anio=calendario.year,
            semana=calendario.week,
            importe_pagado=precio * creditos,
            precio_unitario=precio,
            paquetes_pagados=creditos,
            creditos_usados=consumidos,
            creditos_reservados=reservados,
            pago_consumido=consumidos == creditos,
            forma_pago=None,
        )

    def _crear_paquetes(
        self,
        *,
        pago,
        cantidad,
        fecha_creacion,
        fecha_cierre=None,
        fecha_liberacion=None,
    ):

        if fecha_cierre and fecha_liberacion:

            raise ValueError(
                "Un crédito no puede estar consumido "
                "y liberado simultáneamente."
            )

        if fecha_cierre:

            estado_credito = (
                PaqueteImagen.EstadoCredito.CONSUMIDO
            )

            estado = (
                PaqueteImagen.EstadoPaquete.CERRADO
            )

        elif fecha_liberacion:

            estado_credito = (
                PaqueteImagen.EstadoCredito.LIBERADO
            )

            estado = (
                PaqueteImagen.EstadoPaquete.CANCELADO
            )

        else:

            estado_credito = (
                PaqueteImagen.EstadoCredito.RESERVADO
            )

            estado = (
                PaqueteImagen.EstadoPaquete.LISTO
            )

        for _ in range(cantidad):

            self.secuencia += 1

            PaqueteImagen.objects.create(
                codigo_proceso=f"BH-PROC-{self.secuencia}",
                numero_paquete=1,
                unidad_venta=self.unidad,
                pago=pago,
                fecha_creacion=fecha_creacion,
                fecha_cierre=fecha_cierre,
                fecha_liberacion_credito=fecha_liberacion,
                estado=estado,
                estado_credito=estado_credito,
            )

    def _consultar_balance(
        self,
        *,
        ahora=None,
        filtros=None,
    ):

        resultado = consultar_balance_creditos_sector(
            usuario=self.admin,
            filtros=(
                self.filtros
                if filtros is None
                else filtros
            ),
            ahora=(
                self.ahora
                if ahora is None
                else ahora
            ),
        )

        return resultado["balance"]

    def _validar_balance(
        self,
        balance,
        *,
        disponibles_previos,
        pagados,
        consumidos,
        reservados_iniciales,
        reservados_finales,
        disponibles_finales,
    ):

        variacion_reservas = (
            reservados_finales
            - reservados_iniciales
        )

        self.assertTrue(
            balance["balance_exacto"]
        )

        self.assertEqual(
            balance["creditos_disponibles_previos"],
            disponibles_previos,
        )

        self.assertEqual(
            balance["creditos_pagados"],
            pagados,
        )

        self.assertEqual(
            balance["creditos_consumidos"],
            consumidos,
        )

        self.assertEqual(
            balance["creditos_reservados_iniciales"],
            reservados_iniciales,
        )

        self.assertEqual(
            balance["creditos_reservados_finales"],
            reservados_finales,
        )

        self.assertEqual(
            balance["creditos_reservados"],
            variacion_reservas,
        )

        self.assertEqual(
            balance["creditos_disponibles_finales"],
            disponibles_finales,
        )

        self.assertEqual(
            disponibles_previos
            + pagados
            - consumidos
            - variacion_reservas,
            disponibles_finales,
        )

    # ==========================================
    # BH01 - SALDO ANTERIOR AL PERIODO
    # ==========================================

    def test_saldo_anterior_al_periodo(self):

        pago = self._crear_pago(
            fecha=self._fecha(1, 1),
            creditos=100,
            consumidos=20,
            reservados=10,
        )

        self._crear_paquetes(
            pago=pago,
            cantidad=20,
            fecha_creacion=self._fecha(1, 5),
            fecha_cierre=self._fecha(1, 6),
        )

        self._crear_paquetes(
            pago=pago,
            cantidad=10,
            fecha_creacion=self._fecha(1, 20),
        )

        balance = self._consultar_balance()

        self._validar_balance(
            balance,
            disponibles_previos=70,
            pagados=0,
            consumidos=0,
            reservados_iniciales=10,
            reservados_finales=10,
            disponibles_finales=70,
        )

    # ==========================================
    # BH02 - CONSUMO DE RESERVAS ANTERIORES
    # ==========================================

    def test_consumo_reservas_anteriores(self):

        pago = self._crear_pago(
            fecha=self._fecha(1, 1),
            creditos=100,
            consumidos=10,
        )

        self._crear_paquetes(
            pago=pago,
            cantidad=10,
            fecha_creacion=self._fecha(1, 25),
            fecha_cierre=self._fecha(2, 5),
        )

        balance = self._consultar_balance()

        self._validar_balance(
            balance,
            disponibles_previos=90,
            pagados=0,
            consumidos=10,
            reservados_iniciales=10,
            reservados_finales=0,
            disponibles_finales=90,
        )

    # ==========================================
    # BH03 - LIBERACION DE RESERVAS ANTERIORES
    # ==========================================

    def test_liberacion_reservas_anteriores(self):

        pago = self._crear_pago(
            fecha=self._fecha(1, 1),
            creditos=100,
        )

        self._crear_paquetes(
            pago=pago,
            cantidad=10,
            fecha_creacion=self._fecha(1, 25),
            fecha_liberacion=self._fecha(2, 5),
        )

        balance = self._consultar_balance()

        self._validar_balance(
            balance,
            disponibles_previos=90,
            pagados=0,
            consumidos=0,
            reservados_iniciales=10,
            reservados_finales=0,
            disponibles_finales=100,
        )

    # ==========================================
    # BH04 - NUEVOS PAGOS Y MOVIMIENTOS
    # ==========================================

    def test_balance_con_movimientos_combinados(self):

        pago_anterior = self._crear_pago(
            fecha=self._fecha(1, 1),
            creditos=100,
            consumidos=27,
        )

        pago_nuevo = self._crear_pago(
            fecha=self._fecha(2, 3),
            creditos=50,
            consumidos=8,
            reservados=8,
        )

        # Consumos anteriores al periodo.

        self._crear_paquetes(
            pago=pago_anterior,
            cantidad=20,
            fecha_creacion=self._fecha(1, 5),
            fecha_cierre=self._fecha(1, 6),
        )

        # Reservas anteriores consumidas en febrero.

        self._crear_paquetes(
            pago=pago_anterior,
            cantidad=7,
            fecha_creacion=self._fecha(1, 25),
            fecha_cierre=self._fecha(2, 5),
        )

        # Reservas anteriores liberadas en febrero.

        self._crear_paquetes(
            pago=pago_anterior,
            cantidad=3,
            fecha_creacion=self._fecha(1, 25),
            fecha_liberacion=self._fecha(2, 6),
        )

        # Nuevas reservas consumidas en febrero.

        self._crear_paquetes(
            pago=pago_nuevo,
            cantidad=8,
            fecha_creacion=self._fecha(2, 10),
            fecha_cierre=self._fecha(2, 11),
        )

        # Nuevas reservas pendientes al cierre.

        self._crear_paquetes(
            pago=pago_nuevo,
            cantidad=8,
            fecha_creacion=self._fecha(2, 20),
        )

        balance = self._consultar_balance()

        self._validar_balance(
            balance,
            disponibles_previos=70,
            pagados=50,
            consumidos=15,
            reservados_iniciales=10,
            reservados_finales=8,
            disponibles_finales=107,
        )

    # ==========================================
    # BH05 - LIMITES EXACTOS DEL PERIODO
    # ==========================================

    def test_limites_del_periodo(self):

        pago_anterior = self._crear_pago(
            fecha=self._fecha(1, 31, 23, 59),
            creditos=100,
            consumidos=2,
        )

        pago_periodo = self._crear_pago(
            fecha=self._fecha(2, 1, 0, 0),
            creditos=50,
            consumidos=1,
        )

        # Pago exactamente al inicio de marzo.
        # Debe quedar fuera del periodo.

        self._crear_pago(
            fecha=self._fecha(3, 1, 0, 0),
            creditos=30,
        )

        # Consumo exactamente al inicio de febrero.

        self._crear_paquetes(
            pago=pago_anterior,
            cantidad=1,
            fecha_creacion=self._fecha(1, 31, 23, 59),
            fecha_cierre=self._fecha(2, 1, 0, 0),
        )

        # Consumo exactamente al inicio de marzo.
        # En febrero todavía estaba reservado.

        self._crear_paquetes(
            pago=pago_anterior,
            cantidad=1,
            fecha_creacion=self._fecha(1, 31, 23, 59),
            fecha_cierre=self._fecha(3, 1, 0, 0),
        )

        # Consumo durante el último día de febrero.

        self._crear_paquetes(
            pago=pago_periodo,
            cantidad=1,
            fecha_creacion=self._fecha(2, 28, 22, 0),
            fecha_cierre=self._fecha(2, 28, 23, 59),
        )

        balance = self._consultar_balance()

        self._validar_balance(
            balance,
            disponibles_previos=98,
            pagados=50,
            consumidos=2,
            reservados_iniciales=2,
            reservados_finales=1,
            disponibles_finales=147,
        )

    # ==========================================
    # BH06 - PERIODO EN CURSO
    # ==========================================

    def test_periodo_en_curso_respeta_corte(self):

        pago = self._crear_pago(
            fecha=self._fecha(1, 1),
            creditos=100,
            consumidos=2,
        )

        # Consumo anterior al corte.

        self._crear_paquetes(
            pago=pago,
            cantidad=1,
            fecha_creacion=self._fecha(2, 5),
            fecha_cierre=self._fecha(2, 6),
        )

        # Consumo posterior al corte.
        # Al momento del corte estaba reservado.

        self._crear_paquetes(
            pago=pago,
            cantidad=1,
            fecha_creacion=self._fecha(2, 8),
            fecha_cierre=self._fecha(2, 20),
        )

        # Liberación posterior al corte.
        # Al momento del corte estaba reservado.

        self._crear_paquetes(
            pago=pago,
            cantidad=1,
            fecha_creacion=self._fecha(2, 9),
            fecha_liberacion=self._fecha(2, 21),
        )

        # Pago posterior al corte.

        self._crear_pago(
            fecha=self._fecha(2, 22),
            creditos=50,
        )

        corte = self._fecha(2, 15)

        resultado = consultar_balance_creditos_sector(
            usuario=self.admin,
            filtros=self.filtros,
            ahora=corte,
        )

        self.assertTrue(
            resultado["periodo_en_curso"]
        )

        self.assertEqual(
            resultado["corte_final"],
            corte,
        )

        self._validar_balance(
            resultado["balance"],
            disponibles_previos=100,
            pagados=0,
            consumidos=1,
            reservados_iniciales=0,
            reservados_finales=2,
            disponibles_finales=97,
        )

    def _consultar_movimientos_unidad(self):

        return consultar_movimientos_creditos_unidad(
            usuario=self.admin,
            filtros={
                **self.filtros,
                "unidad_venta": self.unidad,
            },
            ahora=self.ahora,
        )

    # ==========================================
    # MD01 - MOVIMIENTOS DIARIOS COMBINADOS
    # ==========================================

    def test_movimientos_diarios_combinados(self):

        pago = self._crear_pago(
            fecha=self._fecha(1, 1),
            creditos=100,
            consumidos=6,
            reservados=2,
        )

        # ======================================
        # RESERVAS ANTERIORES AL PERIODO
        # ======================================

        # Una reserva anterior consumida el 1/feb.

        self._crear_paquetes(
            pago=pago,
            cantidad=1,
            fecha_creacion=self._fecha(1, 25),
            fecha_cierre=self._fecha(2, 1),
        )

        # Una reserva anterior consumida el 3/feb.

        self._crear_paquetes(
            pago=pago,
            cantidad=1,
            fecha_creacion=self._fecha(1, 25),
            fecha_cierre=self._fecha(2, 3),
        )

        # Dos reservas anteriores liberadas el 7/feb.

        self._crear_paquetes(
            pago=pago,
            cantidad=2,
            fecha_creacion=self._fecha(1, 25),
            fecha_liberacion=self._fecha(2, 7),
        )

        # ======================================
        # NUEVAS RESERVAS DEL 1/FEB
        # ======================================

        # Una reserva consumida el 3/feb.

        self._crear_paquetes(
            pago=pago,
            cantidad=1,
            fecha_creacion=self._fecha(2, 1),
            fecha_cierre=self._fecha(2, 3),
        )

        # Una reserva liberada el 3/feb.

        self._crear_paquetes(
            pago=pago,
            cantidad=1,
            fecha_creacion=self._fecha(2, 1),
            fecha_liberacion=self._fecha(2, 3),
        )

        # ======================================
        # NUEVAS RESERVAS DEL 3/FEB
        # ======================================

        # Una reserva consumida el 7/feb.

        self._crear_paquetes(
            pago=pago,
            cantidad=1,
            fecha_creacion=self._fecha(2, 3),
            fecha_cierre=self._fecha(2, 7),
        )

        # Dos reservas pendientes al cierre.

        self._crear_paquetes(
            pago=pago,
            cantidad=2,
            fecha_creacion=self._fecha(2, 3),
        )

        # ======================================
        # NUEVAS RESERVAS DEL 10/FEB
        # ======================================

        # Dos créditos reservados y consumidos
        # durante el mismo día.

        self._crear_paquetes(
            pago=pago,
            cantidad=2,
            fecha_creacion=self._fecha(2, 10, 10),
            fecha_cierre=self._fecha(2, 10, 15),
        )

        # ======================================
        # CONSULTAR REPORTE
        # ======================================

        resultado = self._consultar_movimientos_unidad()

        # ======================================
        # VALIDAR TOTALES
        # ======================================

        self.assertEqual(
            resultado["total_nuevas_reservas"],
            7,
        )

        self.assertEqual(
            resultado["total_creditos"],
            6,
        )

        self.assertEqual(
            resultado["total_liberados"],
            3,
        )

        self.assertEqual(
            resultado["creditos_reservados_iniciales"],
            4,
        )

        self.assertEqual(
            resultado["creditos_reservados_finales"],
            2,
        )

        self.assertEqual(
            resultado["creditos_reservados"],
            -2,
        )

        self.assertEqual(
            resultado["dias_con_movimientos"],
            4,
        )

        self.assertEqual(
            resultado["dias_con_consumo"],
            4,
        )

        # ======================================
        # VALIDAR DETALLE DIARIO
        # ======================================

        dias_esperados = [
            {
                "fecha": date(2025, 2, 1),
                "nuevas_reservas": 2,
                "creditos_consumidos": 1,
                "creditos_liberados": 0,
                "reservados_iniciales": 4,
                "reservados_finales": 5,
            },
            {
                "fecha": date(2025, 2, 3),
                "nuevas_reservas": 3,
                "creditos_consumidos": 2,
                "creditos_liberados": 1,
                "reservados_iniciales": 5,
                "reservados_finales": 5,
            },
            {
                "fecha": date(2025, 2, 7),
                "nuevas_reservas": 0,
                "creditos_consumidos": 1,
                "creditos_liberados": 2,
                "reservados_iniciales": 5,
                "reservados_finales": 2,
            },
            {
                "fecha": date(2025, 2, 10),
                "nuevas_reservas": 2,
                "creditos_consumidos": 2,
                "creditos_liberados": 0,
                "reservados_iniciales": 2,
                "reservados_finales": 2,
            },
        ]

        self.assertEqual(
            resultado["dias"],
            dias_esperados,
        )

        # ======================================
        # VALIDAR CONCILIACION
        # ======================================

        self.assertTrue(
            resultado["historial_completo"]
        )

        self.assertTrue(
            resultado["conciliado"]
        )

        self.assertTrue(
            resultado["atribucion_valida"]
        )

        self.assertEqual(
            resultado["diferencia_reservas"],
            0,
        )

        self.assertFalse(
            resultado["saldo_negativo_detectado"]
        )

        self.assertEqual(
            resultado["consumidos_sin_fecha"],
            0,
        )

        self.assertEqual(
            resultado["liberados_sin_fecha"],
            0,
        )

        self.assertEqual(
            resultado["paquetes_sin_atribucion"],
            0,
        )

    # ==========================================
    # MD02 - RESERVAS SIN MOVIMIENTOS
    # ==========================================

    def test_reservas_pendientes_sin_movimientos(self):

        pago = self._crear_pago(
            fecha=self._fecha(1, 1),
            creditos=100,
            reservados=2,
        )

        # Dos créditos reservados en enero
        # que permanecen reservados en febrero.

        self._crear_paquetes(
            pago=pago,
            cantidad=2,
            fecha_creacion=self._fecha(1, 25),
        )

        resultado = self._consultar_movimientos_unidad()

        self.assertEqual(
            resultado["total_nuevas_reservas"],
            0,
        )

        self.assertEqual(
            resultado["total_creditos"],
            0,
        )

        self.assertEqual(
            resultado["total_liberados"],
            0,
        )

        self.assertEqual(
            resultado["creditos_reservados_iniciales"],
            2,
        )

        self.assertEqual(
            resultado["creditos_reservados_finales"],
            2,
        )

        self.assertEqual(
            resultado["creditos_reservados"],
            0,
        )

        self.assertEqual(
            resultado["dias_con_movimientos"],
            0,
        )

        self.assertEqual(
            resultado["dias_con_consumo"],
            0,
        )

        self.assertEqual(
            resultado["dias"],
            [],
        )

        self.assertTrue(
            resultado["historial_completo"]
        )

        self.assertTrue(
            resultado["conciliado"]
        )

        self.assertTrue(
            resultado["atribucion_valida"]
        )

        self.assertEqual(
            resultado["diferencia_reservas"],
            0,
        )

        self.assertFalse(
            resultado["saldo_negativo_detectado"]
        )

    def _consultar_conciliacion(self):

        return consultar_conciliacion_creditos(
            usuario=self.admin,
            filtros=self.filtros,
        )

    # ==========================================
    # CI01 - CONCILIACION CORRECTA
    # ==========================================

    def test_conciliacion_creditos_correcta(self):

        pago = self._crear_pago(
            fecha=self._fecha(1, 1),
            creditos=100,
            consumidos=5,
            reservados=3,
        )

        self._crear_paquetes(
            pago=pago,
            cantidad=5,
            fecha_creacion=self._fecha(2, 1),
            fecha_cierre=self._fecha(2, 3),
        )

        self._crear_paquetes(
            pago=pago,
            cantidad=3,
            fecha_creacion=self._fecha(2, 5),
        )

        self._crear_paquetes(
            pago=pago,
            cantidad=2,
            fecha_creacion=self._fecha(2, 7),
            fecha_liberacion=self._fecha(2, 8),
        )

        resultado = self._consultar_conciliacion()

        self.assertEqual(resultado["total_pagos"], 1)

        self.assertEqual(resultado["pagos_conciliados"], 1)

        self.assertEqual(resultado["pagos_con_diferencias"], 0)

        self.assertEqual(resultado["creditos_pagados"], 100)

        self.assertEqual(resultado["creditos_consumidos"], 5)

        self.assertEqual(resultado["creditos_reservados"], 3)

        self.assertEqual(resultado["creditos_disponibles"], 92)

        self.assertEqual(resultado["paquetes_con_incidencias"], 0)

        self.assertTrue(resultado["conciliacion_contable"])

        self.assertTrue(resultado["integridad_historica"])

        self.assertTrue(resultado["conciliado"])

        self.assertEqual(resultado["incidencias"], [])

    # ==========================================
    # CI02 - DIFERENCIAS CONTABLES
    # ==========================================

    def test_conciliacion_diferencias_positivas_y_negativas(self):

        pago_a = self._crear_pago(
            fecha=self._fecha(1, 1),
            creditos=100,
            consumidos=5,
            reservados=4,
        )

        pago_b = self._crear_pago(
            fecha=self._fecha(1, 1),
            creditos=100,
            consumidos=3,
            reservados=2,
        )

        # ======================================
        # PAGO A: DIFERENCIAS POSITIVAS
        # ======================================

        self._crear_paquetes(
            pago=pago_a,
            cantidad=3,
            fecha_creacion=self._fecha(2, 1),
            fecha_cierre=self._fecha(2, 3),
        )

        self._crear_paquetes(
            pago=pago_a,
            cantidad=2,
            fecha_creacion=self._fecha(2, 5),
        )

        # ======================================
        # PAGO B: DIFERENCIAS NEGATIVAS
        # ======================================

        self._crear_paquetes(
            pago=pago_b,
            cantidad=5,
            fecha_creacion=self._fecha(2, 1),
            fecha_cierre=self._fecha(2, 3),
        )

        self._crear_paquetes(
            pago=pago_b,
            cantidad=4,
            fecha_creacion=self._fecha(2, 5),
        )

        # ======================================
        # VALIDAR DIFERENCIAS INDIVIDUALES
        # ======================================

        registros = {
            pago.pk: pago
            for pago in _obtener_pagos_conciliacion(
                sectores=[self.sector.pk],
            )
        }

        self.assertEqual(
            registros[pago_a.pk].diferencia_consumidos,
            2,
        )

        self.assertEqual(
            registros[pago_a.pk].diferencia_reservados,
            2,
        )

        self.assertEqual(
            registros[pago_b.pk].diferencia_consumidos,
            -2,
        )

        self.assertEqual(
            registros[pago_b.pk].diferencia_reservados,
            -2,
        )

        # ======================================
        # VALIDAR REPORTE DE CONCILIACION
        # ======================================

        resultado = self._consultar_conciliacion()

        incidencias = {
            incidencia["codigo"]: incidencia["cantidad"]
            for incidencia in resultado["incidencias"]
        }

        self.assertEqual(
            incidencias,
            {
                "C01": 2,
                "C02": 2,
            },
        )

        self.assertEqual(resultado["total_pagos"], 2)

        self.assertEqual(resultado["pagos_con_diferencias"], 2)

        self.assertEqual(resultado["pagos_conciliados"], 0)

        self.assertEqual(resultado["creditos_pagados"], 200)

        self.assertEqual(resultado["creditos_consumidos"], 8)

        self.assertEqual(resultado["creditos_reservados"], 6)

        self.assertEqual(resultado["creditos_disponibles"], 186)

        self.assertFalse(resultado["conciliacion_contable"])

        self.assertTrue(resultado["integridad_historica"])

        self.assertFalse(resultado["conciliado"])

        self.assertEqual(resultado["paquetes_con_incidencias"], 0)

    # ==========================================
    # CI03 - INDICADOR PAGO CONSUMIDO
    # ==========================================

    def test_conciliacion_indicador_pago_consumido(self):

        pago_a = self._crear_pago(
            fecha=self._fecha(1, 1),
            creditos=10,
            consumidos=3,
        )

        pago_b = self._crear_pago(
            fecha=self._fecha(1, 1),
            creditos=5,
            consumidos=5,
        )

        self._crear_paquetes(
            pago=pago_a,
            cantidad=3,
            fecha_creacion=self._fecha(2, 1),
            fecha_cierre=self._fecha(2, 3),
        )

        self._crear_paquetes(
            pago=pago_b,
            cantidad=5,
            fecha_creacion=self._fecha(2, 1),
            fecha_cierre=self._fecha(2, 3),
        )

        # Generar inconsistencias deliberadas.

        Pago.objects.filter(
            pk=pago_a.pk,
        ).update(
            pago_consumido=True,
        )

        Pago.objects.filter(
            pk=pago_b.pk,
        ).update(
            pago_consumido=False,
        )

        resultado = self._consultar_conciliacion()

        incidencias = {
            incidencia["codigo"]: incidencia["cantidad"]
            for incidencia in resultado["incidencias"]
        }

        self.assertEqual(
            incidencias,
            {"C04": 2},
        )

        self.assertEqual(
            resultado["pagos_con_diferencias"],
            2,
        )

        self.assertEqual(
            resultado["pagos_conciliados"],
            0,
        )

        self.assertEqual(
            resultado["creditos_disponibles"],
            7,
        )

        self.assertFalse(
            resultado["conciliacion_contable"]
        )

        self.assertTrue(
            resultado["integridad_historica"]
        )

        self.assertFalse(
            resultado["conciliado"]
        )

        # ======================================
        # CORREGIR LOS INDICADORES
        # ======================================

        Pago.objects.filter(
            pk=pago_a.pk,
        ).update(
            pago_consumido=False,
        )

        Pago.objects.filter(
            pk=pago_b.pk,
        ).update(
            pago_consumido=True,
        )

        resultado = self._consultar_conciliacion()

        self.assertEqual(
            resultado["pagos_con_diferencias"],
            0,
        )

        self.assertEqual(
            resultado["pagos_conciliados"],
            2,
        )

        self.assertEqual(
            resultado["creditos_disponibles"],
            7,
        )

        self.assertTrue(
            resultado["conciliado"]
        )

        self.assertEqual(
            resultado["incidencias"],
            [],
        )

    # ==========================================
    # CI04 - INTEGRIDAD HISTORICA
    # ==========================================

    def test_conciliacion_integridad_historica(self):

        pago = self._crear_pago(
            fecha=self._fecha(1, 10),
            creditos=100,
            consumidos=3,
            reservados=1,
        )

        # C07: consumo sin fecha de cierre.

        self._crear_paquetes(
            pago=pago,
            cantidad=1,
            fecha_creacion=self._fecha(2, 1),
            fecha_cierre=self._fecha(2, 3),
        )

        PaqueteImagen.objects.filter(
            pago=pago,
            estado_credito=(
                PaqueteImagen.EstadoCredito.CONSUMIDO
            ),
        ).update(
            fecha_cierre=None,
        )

        # C08: liberacion sin fecha.

        self._crear_paquetes(
            pago=pago,
            cantidad=1,
            fecha_creacion=self._fecha(2, 1),
            fecha_liberacion=self._fecha(2, 3),
        )

        PaqueteImagen.objects.filter(
            pago=pago,
            estado_credito=(
                PaqueteImagen.EstadoCredito.LIBERADO
            ),
        ).update(
            fecha_liberacion_credito=None,
        )

        # C09: consumo anterior a la creacion.

        self._crear_paquetes(
            pago=pago,
            cantidad=1,
            fecha_creacion=self._fecha(2, 10),
            fecha_cierre=self._fecha(2, 5),
        )

        # C09: liberacion anterior a la creacion.

        self._crear_paquetes(
            pago=pago,
            cantidad=1,
            fecha_creacion=self._fecha(2, 10),
            fecha_liberacion=self._fecha(2, 5),
        )

        # C10: reserva anterior al pago.

        self._crear_paquetes(
            pago=pago,
            cantidad=1,
            fecha_creacion=self._fecha(1, 5),
            fecha_cierre=self._fecha(2, 3),
        )

        # Reserva valida.

        self._crear_paquetes(
            pago=pago,
            cantidad=1,
            fecha_creacion=self._fecha(2, 15),
        )

        resultado = self._consultar_conciliacion()

        incidencias = {
            incidencia["codigo"]: incidencia["cantidad"]
            for incidencia in resultado["incidencias"]
        }

        self.assertEqual(
            incidencias,
            {
                "C07": 1,
                "C08": 1,
                "C09": 2,
                "C10": 1,
            },
        )

        self.assertEqual(
            resultado["paquetes_con_incidencias"],
            5,
        )

        self.assertEqual(
            resultado["pagos_con_diferencias"],
            0,
        )

        self.assertEqual(
            resultado["creditos_disponibles"],
            96,
        )

        self.assertTrue(
            resultado["conciliacion_contable"]
        )

        self.assertFalse(
            resultado["integridad_historica"]
        )

        self.assertFalse(
            resultado["conciliado"]
        )

    # ==========================================
    # CI05 - INCERTIDUMBRE HISTORICA
    # ==========================================

    def test_balance_incertidumbre_y_recuperacion(self):

        pago = self._crear_pago(
            fecha=self._fecha(1, 1),
            creditos=100,
        )

        self._crear_paquetes(
            pago=pago,
            cantidad=10,
            fecha_creacion=self._fecha(1, 25),
            fecha_liberacion=self._fecha(2, 10),
        )

        # Simular fechas historicas desconocidas.

        PaqueteImagen.objects.filter(
            pago=pago,
        ).update(
            fecha_liberacion_credito=None,
        )

        balance = self._consultar_balance()

        # ======================================
        # VALIDAR INCERTIDUMBRE
        # ======================================

        self.assertFalse(
            balance["balance_exacto"]
        )

        self.assertEqual(
            balance["inciertos_inicio"],
            10,
        )

        self.assertEqual(
            balance["inciertos_fin"],
            10,
        )

        self.assertIsNone(
            balance["creditos_disponibles_previos"]
        )

        self.assertIsNone(
            balance["creditos_disponibles_finales"]
        )

        self.assertIsNone(
            balance["creditos_reservados_iniciales"]
        )

        self.assertIsNone(
            balance["creditos_reservados_finales"]
        )

        self.assertIsNone(
            balance["creditos_reservados"]
        )

        self.assertEqual(
            balance["disponibles_previos_minimo"],
            90,
        )

        self.assertEqual(
            balance["disponibles_previos_maximo"],
            100,
        )

        self.assertEqual(
            balance["disponibles_finales_minimo"],
            90,
        )

        self.assertEqual(
            balance["disponibles_finales_maximo"],
            100,
        )

        conciliacion = self._consultar_conciliacion()

        self.assertTrue(
            conciliacion["conciliacion_contable"]
        )

        self.assertFalse(
            conciliacion["integridad_historica"]
        )

        # ======================================
        # RECUPERAR LAS FECHAS HISTORICAS
        # ======================================

        PaqueteImagen.objects.filter(
            pago=pago,
        ).update(
            fecha_liberacion_credito=self._fecha(2, 10),
        )

        balance = self._consultar_balance()

        # ======================================
        # VALIDAR RECUPERACION DE EXACTITUD
        # ======================================

        self.assertTrue(
            balance["balance_exacto"]
        )

        self.assertEqual(
            balance["inciertos_inicio"],
            0,
        )

        self.assertEqual(
            balance["inciertos_fin"],
            0,
        )

        self.assertEqual(
            balance["creditos_disponibles_previos"],
            90,
        )

        self.assertEqual(
            balance["creditos_pagados"],
            0,
        )

        self.assertEqual(
            balance["creditos_consumidos"],
            0,
        )

        self.assertEqual(
            balance["creditos_reservados_iniciales"],
            10,
        )

        self.assertEqual(
            balance["creditos_reservados_finales"],
            0,
        )

        self.assertEqual(
            balance["creditos_reservados"],
            -10,
        )

        self.assertEqual(
            balance["creditos_disponibles_finales"],
            100,
        )

        self.assertEqual(
            balance["disponibles_previos_minimo"],
            90,
        )

        self.assertEqual(
            balance["disponibles_previos_maximo"],
            90,
        )

        self.assertEqual(
            balance["disponibles_finales_minimo"],
            100,
        )

        self.assertEqual(
            balance["disponibles_finales_maximo"],
            100,
        )

        conciliacion = self._consultar_conciliacion()

        self.assertTrue(
            conciliacion["conciliacion_contable"]
        )

        self.assertTrue(
            conciliacion["integridad_historica"]
        )

        self.assertTrue(
            conciliacion["conciliado"]
        )

        self.assertEqual(
            conciliacion["incidencias"],
            [],
        )

