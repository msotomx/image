from datetime import date, datetime
from decimal import Decimal

from django.contrib import admin as django_admin
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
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

from web.services.consulta_reportes import (
    consultar_reporte_consumo_sector,
)

from web.services.consulta_distribucion_creditos import (
    consultar_distribucion_creditos_sector,
)

from web.services.conciliacion_creditos import (
    consultar_conciliacion_creditos,
)


User = get_user_model()


class DatosAtribucionFinancieraMixin:

    @classmethod
    def preparar_datos_atribucion(cls):

        cls.admin = User.objects.create_user(
            username="af_admin",
            is_staff=True,
            is_superuser=True,
        )

        cls.usuario_sector_a = User.objects.create_user(
            username="af_sector_a",
        )

        cls.usuario_sector_b = User.objects.create_user(
            username="af_sector_b",
        )

        cls.usuario_unidad_b = User.objects.create_user(
            username="af_unidad_b",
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

        cls.sector_a = Sector.objects.create(
            ciudad=ciudad,
            codigo_sector="000001001",
            nombre="Sector Financiero A",
            usuario=cls.usuario_sector_a,
            representante="Representante A",
            telefono1="6560000001",
        )

        cls.sector_b = Sector.objects.create(
            ciudad=ciudad,
            codigo_sector="000001002",
            nombre="Sector Financiero B",
            usuario=cls.usuario_sector_b,
            representante="Representante B",
            telefono1="6560000002",
        )

        cls.unidad_a = UnidadVenta.objects.create(
            sector=cls.sector_a,
            nombre="Unidad Financiera A",
            whatsapp="526560000001",
        )

        cls.unidad_b = UnidadVenta.objects.create(
            sector=cls.sector_b,
            usuario=cls.usuario_unidad_b,
            nombre="Unidad Financiera B",
            whatsapp="526560000002",
        )

        cls.pago_a = cls._crear_pago(
            codigo="AF-PAGO-A",
            sector=cls.sector_a,
        )

        cls.pago_b = cls._crear_pago(
            codigo="AF-PAGO-B",
            sector=cls.sector_b,
        )

        cls.filtros = {
            "fecha_desde": date(2025, 1, 1),
            "fecha_hasta": date(2025, 1, 31),
        }

        cls.parametros = {
            "periodo": "PERSONALIZADO",
            "fecha_desde": "2025-01-01",
            "fecha_hasta": "2025-01-31",
        }

    @staticmethod
    def _fecha(dia):

        return timezone.make_aware(
            datetime(2025, 1, dia, 12, 0)
        )

    @classmethod
    def _crear_pago(cls, *, codigo, sector):

        fecha_pago = cls._fecha(1)
        calendario = fecha_pago.date().isocalendar()

        return Pago.objects.create(
            codigo_pago=codigo,
            sector=sector,
            fecha_pago=fecha_pago,
            anio=calendario.year,
            semana=calendario.week,
            importe_pagado=Decimal("1000.00"),
            precio_unitario=Decimal("10.00"),
            paquetes_pagados=100,
            creditos_usados=0,
            creditos_reservados=0,
            pago_consumido=False,
            forma_pago=None,
        )

    def _crear_paquetes(
        self,
        *,
        prefijo,
        unidad,
        pago,
        cantidad,
        consumido,
    ):

        for numero in range(1, cantidad + 1):

            PaqueteImagen.objects.create(
                codigo_proceso=f"{prefijo}-{numero}",
                numero_paquete=1,
                unidad_venta=unidad,
                pago=pago,
                fecha_creacion=self._fecha(5),
                fecha_cierre=(
                    self._fecha(6)
                    if consumido
                    else None
                ),
                estado=(
                    PaqueteImagen.EstadoPaquete.CERRADO
                    if consumido
                    else PaqueteImagen.EstadoPaquete.LISTO
                ),
                estado_credito=(
                    PaqueteImagen.EstadoCredito.CONSUMIDO
                    if consumido
                    else PaqueteImagen.EstadoCredito.RESERVADO
                ),
            )

    def _actualizar_contadores(
        self,
        *,
        pago,
        consumidos,
        reservados,
    ):

        pago.creditos_usados = consumidos
        pago.creditos_reservados = reservados

        pago.save(
            update_fields=[
                "creditos_usados",
                "creditos_reservados",
            ]
        )

    def _preparar_movimientos_correctos(self):

        self._crear_paquetes(
            prefijo="AF-CONS-A",
            unidad=self.unidad_a,
            pago=self.pago_a,
            cantidad=3,
            consumido=True,
        )

        self._crear_paquetes(
            prefijo="AF-RES-A",
            unidad=self.unidad_a,
            pago=self.pago_a,
            cantidad=2,
            consumido=False,
        )

        self._crear_paquetes(
            prefijo="AF-CONS-B",
            unidad=self.unidad_b,
            pago=self.pago_b,
            cantidad=4,
            consumido=True,
        )

        self._crear_paquetes(
            prefijo="AF-RES-B",
            unidad=self.unidad_b,
            pago=self.pago_b,
            cantidad=1,
            consumido=False,
        )

        self._actualizar_contadores(
            pago=self.pago_a,
            consumidos=3,
            reservados=2,
        )

        self._actualizar_contadores(
            pago=self.pago_b,
            consumidos=4,
            reservados=1,
        )

    def _preparar_inconsistencias(self):

        self._preparar_movimientos_correctos()

        self._crear_paquetes(
            prefijo="AF-CONS-CRUZADO",
            unidad=self.unidad_b,
            pago=self.pago_a,
            cantidad=2,
            consumido=True,
        )

        self._crear_paquetes(
            prefijo="AF-RES-CRUZADO",
            unidad=self.unidad_b,
            pago=self.pago_a,
            cantidad=1,
            consumido=False,
        )

        self._crear_paquetes(
            prefijo="AF-SIN-PAGO",
            unidad=self.unidad_b,
            pago=None,
            cantidad=1,
            consumido=True,
        )

        self._actualizar_contadores(
            pago=self.pago_a,
            consumidos=5,
            reservados=3,
        )

class AtribucionFinancieraTests(
    DatosAtribucionFinancieraMixin,
    TestCase,
):

    @classmethod
    def setUpTestData(cls):

        cls.preparar_datos_atribucion()

    # ==========================================
    # AF01 - ATRIBUCION CORRECTA
    # ==========================================

    def test_atribucion_correcta(self):

        self._preparar_movimientos_correctos()

        resultado = consultar_balance_creditos_sector(
            usuario=self.admin,
            filtros=self.filtros,
        )

        balance = resultado["balance"]

        self.assertEqual(
            balance["creditos_pagados"], 200
        )

        self.assertEqual(
            balance["creditos_consumidos"], 7
        )

        self.assertEqual(
            balance["creditos_reservados_finales"], 3
        )

        self.assertEqual(
            balance["creditos_disponibles_finales"], 190
        )

        self.assertEqual(
            resultado["sectores_sin_atribucion_valida"],
            0,
        )

        conciliacion = consultar_conciliacion_creditos(
            usuario=self.admin,
        )

        self.assertTrue(conciliacion["conciliado"])

    # ==========================================
    # AF02 - CONSUMO FINANCIERO CRUZADO
    # ==========================================

    def test_consumo_atribuido_al_sector_del_pago(self):

        self._preparar_inconsistencias()

        resultado = consultar_reporte_consumo_sector(
            usuario=self.admin,
            filtros=self.filtros,
        )

        self.assertEqual(
            resultado["total_creditos"], 9
        )

        self.assertEqual(
            resultado["creditos_sin_atribucion_operativa"],
            2,
        )

        sectores = {
            sector["sector_id"]: sector
            for sector in resultado["sectores"]
        }

        sector_a = sectores[self.sector_a.pk]
        sector_b = sectores[self.sector_b.pk]

        self.assertEqual(
            sector_a["total_creditos"], 5
        )

        self.assertEqual(
            sector_b["total_creditos"], 4
        )

        unidades_invalidas = [
            unidad
            for unidad in sector_a["unidades"]
            if not unidad["atribucion_valida"]
        ]

        self.assertEqual(
            len(unidades_invalidas), 1
        )

        self.assertEqual(
            unidades_invalidas[0]["creditos_consumidos"],
            2,
        )

        self.assertEqual(
            sector_a["total_unidades"], 1
        )

    # ==========================================
    # AF03 - BALANCE FINANCIERO CRUZADO
    # ==========================================

    def test_balance_financiero_con_atribucion_invalida(self):

        self._preparar_inconsistencias()

        resultado = consultar_balance_creditos_sector(
            usuario=self.admin,
            filtros=self.filtros,
        )

        balance = resultado["balance"]

        self.assertEqual(
            balance["creditos_pagados"], 200
        )

        self.assertEqual(
            balance["creditos_consumidos"], 9
        )

        self.assertEqual(
            balance["creditos_reservados_finales"], 4
        )

        self.assertEqual(
            balance["creditos_disponibles_finales"], 187
        )

        self.assertEqual(
            resultado["sectores_sin_atribucion_valida"],
            1,
        )

        sectores = {
            sector["sector_id"]: sector
            for sector in resultado["sectores"]
        }

        sector_a = sectores[self.sector_a.pk]
        sector_b = sectores[self.sector_b.pk]

        self.assertEqual(
            sector_a["balance"][
                "creditos_disponibles_finales"
            ],
            92,
        )

        self.assertEqual(
            sector_b["balance"][
                "creditos_disponibles_finales"
            ],
            95,
        )

        self.assertTrue(
            sector_a["tiene_movimientos_sin_atribucion"]
        )

        self.assertFalse(
            sector_b["tiene_movimientos_sin_atribucion"]
        )

        self.assertEqual(
            sector_a["sin_atribucion_operativa"],
            {
                "creditos_consumidos": 2,
                "creditos_reservados_iniciales": 0,
                "creditos_reservados_finales": 1,
                "creditos_reservados": 1,
            },
        )

    # ==========================================
    # AF04 - PAQUETES SIN PAGO
    # ==========================================

    def test_conciliacion_detecta_paquetes_invalidos(self):

        self._preparar_inconsistencias()

        resultado = consultar_conciliacion_creditos(
            usuario=self.admin,
        )

        self.assertFalse(
            resultado["conciliado"]
        )

        self.assertFalse(
            resultado["conciliacion_contable"]
        )

        self.assertEqual(
            resultado["paquetes_con_incidencias"],
            4,
        )

        incidencias = {
            incidencia["codigo"]: incidencia["cantidad"]
            for incidencia in resultado["incidencias"]
        }

        # Pago de otro Sector.
        self.assertEqual(incidencias["C05"], 3)

        # Paquete sin Pago.
        self.assertEqual(incidencias["C06"], 1)


    # ==========================================
    # AF07 - SECTOR INMUTABLE EN UNIDAD
    # ==========================================

    def test_no_permite_cambiar_sector_unidad(self):

        self.unidad_a.sector = self.sector_b

        with self.assertRaises(ValidationError):

            self.unidad_a.clean()

        with self.assertRaises(ValidationError):

            self.unidad_a.save()

        self.unidad_a.refresh_from_db()

        self.assertEqual(
            self.unidad_a.sector_id,
            self.sector_a.pk,
        )

    # ==========================================
    # AF08 - SECTOR INMUTABLE EN PAGO
    # ==========================================

    def test_no_permite_cambiar_sector_pago(self):

        self.pago_a.sector = self.sector_b

        with self.assertRaises(ValidationError):

            self.pago_a.clean()

        with self.assertRaises(ValidationError):

            self.pago_a.save()

        self.pago_a.refresh_from_db()

        self.assertEqual(
            self.pago_a.sector_id,
            self.sector_a.pk,
        )


    # ==========================================
    # AF10 - DISTRIBUCION FINANCIERA
    # ==========================================

    def test_distribucion_financiera_con_inconsistencias(self):

        self._preparar_inconsistencias()

        resultado = consultar_distribucion_creditos_sector(
            usuario=self.admin,
        )

        self.assertEqual(
            resultado["sectores_sin_atribucion_valida"],
            1,
        )

        self.assertFalse(
            resultado["conciliado"]
        )

        sectores = {
            sector["sector_id"]: sector
            for sector in resultado["sectores"]
        }

        sector_a = sectores[self.sector_a.pk]

        self.assertEqual(
            sector_a["sin_atribucion_operativa"][
                "creditos_consumidos"
            ],
            2,
        )

        self.assertEqual(
            sector_a["sin_atribucion_operativa"][
                "creditos_reservados"
            ],
            1,
        )

        self.assertTrue(
            sector_a["conciliacion"][
                "conciliacion_contable"
            ]
        )

        self.assertFalse(
            sector_a["conciliacion"][
                "atribucion_valida"
            ]
        )

    # ==========================================
    # AF11 - PROTECCION DJANGO ADMIN
    # ==========================================

    def test_pago_no_registrado_en_admin(self):

        self.assertFalse(
            django_admin.site.is_registered(Pago)
        )

class VistasAtribucionFinancieraTests(
    DatosAtribucionFinancieraMixin,
    TransactionTestCase,
):

    def setUp(self):

        super().setUp()

        self.preparar_datos_atribucion()

    # ==========================================
    # AF05 - REPORTE INDIVIDUAL
    # ==========================================

    def test_unidad_excluye_paquetes_invalidos(self):

        self._preparar_inconsistencias()

        resultado = consultar_movimientos_creditos_unidad(
            usuario=self.usuario_unidad_b,
            filtros=self.filtros,
        )

        self.assertEqual(
            resultado["unidad_venta_id"],
            self.unidad_b.pk,
        )

        self.assertEqual(
            resultado["total_creditos"], 4
        )

        self.assertEqual(
            resultado["creditos_reservados_finales"], 1
        )

        self.assertEqual(
            resultado["paquetes_sin_atribucion"], 4
        )

        self.assertFalse(
            resultado["atribucion_valida"]
        )

        self.assertFalse(
            resultado["conciliado"]
        )

        self.client.force_login(
            self.usuario_unidad_b
        )

        respuesta = self.client.get(
            reverse("web:reporte_consumo_unidad"),
            self.parametros,
        )

        self.assertContains(
            respuesta,
            "Movimientos sin atribución financiera válida",
        )

        self.assertNotContains(
            respuesta,
            self.unidad_a.nombre,
        )

        self.assertNotContains(
            respuesta,
            self.sector_a.nombre,
        )

    # ==========================================
    # AF06 - AISLAMIENTO FINANCIERO
    # ==========================================

    def test_sector_no_revela_unidades_ajenas(self):

        self._preparar_inconsistencias()

        self.client.force_login(
            self.usuario_sector_a
        )

        respuesta = self.client.get(
            reverse("web:reporte_consumo_sector"),
            self.parametros,
        )

        self.assertEqual(
            respuesta.status_code, 200
        )

        self.assertContains(
            respuesta,
            "Sin atribución operativa válida",
        )

        self.assertContains(
            respuesta,
            "Consumos sin atribución operativa válida",
        )

        self.assertNotContains(
            respuesta,
            self.unidad_b.nombre,
        )

        self.assertNotContains(
            respuesta,
            self.sector_b.nombre,
        )

        self.assertNotContains(
            respuesta,
            self.pago_b.codigo_pago,
        )

        self.assertEqual(
            respuesta.context["resultado"]["total_creditos"],
            5,
        )

    # ==========================================
    # AF09 - PRESENTACION SIN INCONSISTENCIAS
    # ==========================================

    def test_reportes_correctos_sin_advertencias(self):

        self._preparar_movimientos_correctos()

        self.client.force_login(self.admin)

        respuesta = self.client.get(
            reverse("web:reporte_consumo_sector"),
            self.parametros,
        )

        self.assertNotContains(
            respuesta,
            "Inconsistencias de atribución operativa",
        )

        self.assertNotContains(
            respuesta,
            "Consumos sin atribución operativa válida",
        )

        respuesta = self.client.get(
            reverse("web:reporte_consumo_unidad"),
            {
                **self.parametros,
                "unidad_venta": self.unidad_b.pk,
            },
        )

        self.assertNotContains(
            respuesta,
            "Movimientos sin atribución financiera válida",
        )

