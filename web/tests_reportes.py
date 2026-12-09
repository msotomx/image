from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.test import TestCase, TransactionTestCase
from unittest.mock import patch
from django.urls import reverse
from datetime import date, datetime, time
from decimal import Decimal
from uuid import uuid4
from django.utils import timezone

from web.models import (
    Estado,
    Ciudad,
    Sector,
    UnidadVenta,
    Pago,
    PaqueteImagen,
)

from web.forms_reportes import ReporteFiltroForm

from web.services.permisos_reportes import (
    REPORTE_PAGOS_SECTOR,
    REPORTE_CONSUMO_SECTOR,
    REPORTE_CONSUMO_UNIDAD,
    REPORTES_DISPONIBLES,
    obtener_ambito_reportes,
    validar_permiso_reporte,
    obtener_ciudades_reportes,
    obtener_sectores_reportes,
    obtener_unidades_venta_reportes,
    restringir_pagos_reportes,
    restringir_paquetes_reportes,
)
from web.services.consulta_reportes import (
    consultar_reporte_pagos_sector,
    consultar_reporte_consumo_sector,
)

from web.services.consulta_balance_creditos import (
    consultar_movimientos_creditos_unidad,
)

User = get_user_model()


class DatosReportesMixin:

    def fijar_reloj_reportes(self):

        ahora = timezone.make_aware(
            datetime(2026, 12, 31, 18, 0)
        )

        parche = patch(
            "django.utils.timezone.now",
            return_value=ahora,
        )

        parche.start()

        self.addCleanup(parche.stop)

    @classmethod
    def preparar_datos_reportes(cls):

        cls.admin = User.objects.create_user(
            username="reportes_admin",
            is_staff=True,
            is_superuser=True,
        )

        cls.staff = User.objects.create_user(
            username="reportes_staff",
            is_staff=True,
        )

        cls.usuario_sector = User.objects.create_user(
            username="reportes_sector",
        )

        cls.usuario_unidad = User.objects.create_user(
            username="reportes_unidad",
        )

        cls.usuario_unidad_inactiva = (
            User.objects.create_user(
                username="reportes_unidad_inactiva",
            )
        )

        cls.usuario_sin_asignacion = (
            User.objects.create_user(
                username="reportes_sin_asignacion",
            )
        )

        cls.usuario_inactivo = User.objects.create_user(
            username="reportes_inactivo",
            is_active=False,
        )

        cls.estado = Estado.objects.create(
            nombre="Chihuahua",
            abreviacion="CHIH",
        )

        cls.ciudad1 = Ciudad.objects.create(
            codigo_ciudad="000001",
            estado=cls.estado,
            nombre="Ciudad Juárez",
        )

        cls.ciudad2 = Ciudad.objects.create(
            codigo_ciudad="000002",
            estado=cls.estado,
            nombre="Chihuahua",
        )

        cls.sector1 = Sector.objects.create(
            ciudad=cls.ciudad1,
            codigo_sector="000001001",
            nombre="Sector Norte",
            usuario=cls.usuario_sector,
            representante="Representante Norte",
            telefono1="6560000001",
        )

        cls.sector2 = Sector.objects.create(
            ciudad=cls.ciudad2,
            codigo_sector="000002001",
            nombre="Sector Centro",
            representante="Representante Centro",
            telefono1="6140000001",
        )

        cls.unidad1 = UnidadVenta.objects.create(
            sector=cls.sector1,
            usuario=cls.usuario_unidad,
            nombre="Unidad Norte 1",
            whatsapp="526560000001",
        )

        cls.unidad2 = UnidadVenta.objects.create(
            sector=cls.sector1,
            usuario=cls.usuario_unidad_inactiva,
            nombre="Unidad Norte 2",
            whatsapp="526560000002",
            activo=False,
        )

        cls.unidad3 = UnidadVenta.objects.create(
            sector=cls.sector2,
            nombre="Unidad Centro 1",
            whatsapp="526140000001",
        )

        cls.url_reportes = reverse(
            "web:reportes_inicio"
        )

        cls.url_inicio = reverse(
            "web:inicio"
        )

        cls.url_pagos_sector = reverse(
            "web:reporte_pagos_sector"
        )

        cls.filtros_diciembre = {
            "fecha_desde": date(2026, 12, 1),
            "fecha_hasta": date(2026, 12, 31),
        }

        cls.pago_real1 = cls._crear_pago_reporte(
            codigo="RB-001",
            sector=cls.sector1,
            fecha=date(2026, 12, 1),
            creditos=100,
        )

        cls.pago_real2 = cls._crear_pago_reporte(
            codigo="RB-002",
            sector=cls.sector1,
            fecha=date(2026, 12, 5),
            creditos=50,
            forma_pago=Pago.FormaPago.EFECTIVO,
            consumido=True,
        )

        cls.pago_real3 = cls._crear_pago_reporte(
            codigo="RB-003",
            sector=cls.sector2,
            fecha=date(2026, 12, 31),
            creditos=200,
            forma_pago=Pago.FormaPago.DEPOSITO,
        )

        cls.pago_prueba = cls._crear_pago_reporte(
            codigo="TEST-RB-004",
            sector=cls.sector1,
            fecha=date(2026, 12, 3),
            creditos=300,
        )

        cls.pago_historico = cls._crear_pago_reporte(
            codigo="RB-005",
            sector=cls.sector1,
            fecha=date(2026, 12, 3),
            creditos=400,
            forma_pago=None,
        )

        cls.pago_cancelado = cls._crear_pago_reporte(
            codigo="RB-006",
            sector=cls.sector1,
            fecha=date(2026, 12, 4),
            creditos=500,
            cancelado=True,
        )

        cls.pago_noviembre = cls._crear_pago_reporte(
            codigo="RB-007",
            sector=cls.sector1,
            fecha=date(2026, 11, 30),
            creditos=60,
        )

    @classmethod
    def _crear_pago_reporte(
        cls,
        *,
        codigo,
        sector,
        fecha,
        creditos,
        forma_pago=Pago.FormaPago.TRANSFERENCIA,
        consumido=False,
        cancelado=False,
    ):

        fecha_pago = timezone.make_aware(
            datetime.combine(
                fecha,
                time(12, 0),
            )
        )

        calendario_iso = fecha.isocalendar()

        precio = Decimal("10.00")

        datos = {
            "codigo_pago": codigo,
            "sector": sector,
            "fecha_pago": fecha_pago,
            "anio": calendario_iso.year,
            "semana": calendario_iso.week,
            "importe_pagado": precio * creditos,
            "precio_unitario": precio,
            "paquetes_pagados": creditos,
            "creditos_usados": (
                creditos if consumido else 0
            ),
            "creditos_reservados": 0,
            "pago_consumido": consumido,
            "forma_pago": forma_pago,
        }

        if forma_pago is not None:

            datos.update({
                "referencia_pago": f"REF-{codigo}",
                "registrado_por": cls.admin,
                "fecha_registro": timezone.now(),
                "clave_idempotencia": uuid4(),
            })

        if cancelado:

            datos.update({
                "cancelado": True,
                "fecha_cancelacion": timezone.now(),
                "cancelado_por": cls.admin,
                "motivo_cancelacion": (
                    "Cancelación para prueba de reporte"
                ),
            })

        return Pago.objects.create(**datos)

    def _preparar_consumos_reporte(self):

        # Operación con dos créditos consumidos.
        for numero in (1, 2):

            self._crear_paquete_consumo_reporte(
                codigo="RC-001",
                numero_paquete=numero,
                unidad=self.unidad1,
                pago=self.pago_real1,
                fecha=date(2026, 12, 1),
            )

        # Consumo procedente de un pago de prueba.
        self._crear_paquete_consumo_reporte(
            codigo="RC-002",
            unidad=self.unidad2,
            pago=self.pago_prueba,
            fecha=date(2026, 12, 1),
        )

        # Consumo procedente de un pago histórico.
        self._crear_paquete_consumo_reporte(
            codigo="RC-003",
            unidad=self.unidad1,
            pago=self.pago_historico,
            fecha=date(2026, 12, 5),
        )

        # Consumo de otro Sector.
        self._crear_paquete_consumo_reporte(
            codigo="RC-004",
            unidad=self.unidad3,
            pago=self.pago_real3,
            fecha=date(2026, 12, 31),
        )

    def _crear_paquete_consumo_reporte(
        self,
        *,
        codigo,
        unidad,
        pago,
        fecha,
        numero_paquete=1,
        estado_credito=PaqueteImagen.EstadoCredito.CONSUMIDO,
        estado=PaqueteImagen.EstadoPaquete.CERRADO,
    ):
        fecha_cierre = None

        if fecha is not None:
            fecha_cierre = timezone.make_aware(
                datetime.combine(
                    fecha,
                    time(12, 0),
                )
            )

        return PaqueteImagen.objects.create(
            codigo_proceso=codigo,
            numero_paquete=numero_paquete,
            unidad_venta=unidad,
            pago=pago,
            fecha_creacion=timezone.make_aware(
                datetime(2026, 11, 25, 12, 0)
            ),
            estado=estado,
            estado_credito=estado_credito,
            fecha_cierre=fecha_cierre,
        )

class InfraestructuraReportesTests(
    DatosReportesMixin,
    TestCase,
):

    @classmethod
    def setUpTestData(cls):

        cls.preparar_datos_reportes()

    def setUp(self):

        super().setUp()

        self.fijar_reloj_reportes()

    # RA-01
    def test_perfiles_globales(self):

        for usuario in (self.admin, self.staff):

            with self.subTest(usuario=usuario.username):

                ambito = obtener_ambito_reportes(
                    usuario
                )

                self.assertTrue(ambito.es_global)

                for reporte in REPORTES_DISPONIBLES:

                    self.assertTrue(
                        ambito.permite_reporte(reporte)
                    )

                self.assertEqual(
                    obtener_ciudades_reportes(
                        ambito=ambito
                    ).count(),
                    2,
                )

                self.assertEqual(
                    obtener_sectores_reportes(
                        ambito=ambito
                    ).count(),
                    2,
                )

                self.assertEqual(
                    obtener_unidades_venta_reportes(
                        ambito=ambito
                    ).count(),
                    3,
                )

    # RA-02
    def test_ambito_sector(self):

        ambito = obtener_ambito_reportes(
            self.usuario_sector
        )

        self.assertEqual(ambito.perfil, "SECTOR")

        self.assertEqual(
            ambito.ciudad_id,
            self.ciudad1.pk,
        )

        self.assertEqual(
            ambito.sector_id,
            self.sector1.pk,
        )

        self.assertIsNone(
            ambito.unidad_venta_id
        )

        for reporte in REPORTES_DISPONIBLES:

            self.assertTrue(
                ambito.permite_reporte(reporte)
            )

        self.assertSetEqual(
            set(
                obtener_unidades_venta_reportes(
                    ambito=ambito
                ).values_list("pk", flat=True)
            ),
            {
                self.unidad1.pk,
                self.unidad2.pk,
            },
        )

    # RA-03
    def test_ambito_unidad_venta(self):

        ambito = validar_permiso_reporte(
            usuario=self.usuario_unidad,
            reporte=REPORTE_CONSUMO_UNIDAD,
        )

        self.assertEqual(
            ambito.perfil,
            "UNIDAD_VENTA",
        )

        self.assertEqual(
            ambito.unidad_venta_id,
            self.unidad1.pk,
        )

        for reporte in (
            REPORTE_PAGOS_SECTOR,
            REPORTE_CONSUMO_SECTOR,
        ):

            with self.subTest(reporte=reporte):

                with self.assertRaises(PermissionDenied):

                    validar_permiso_reporte(
                        usuario=self.usuario_unidad,
                        reporte=reporte,
                    )

        self.assertEqual(
            list(
                obtener_unidades_venta_reportes(
                    ambito=ambito
                ).values_list("pk", flat=True)
            ),
            [self.unidad1.pk],
        )

    # RA-04
    def test_unidad_inactiva_conserva_consulta(self):

        self.assertFalse(self.unidad2.activo)

        ambito = validar_permiso_reporte(
            usuario=self.usuario_unidad_inactiva,
            reporte=REPORTE_CONSUMO_UNIDAD,
        )

        self.assertEqual(
            ambito.unidad_venta_id,
            self.unidad2.pk,
        )

        self.client.force_login(
            self.usuario_unidad_inactiva
        )

        respuesta = self.client.get(
            self.url_reportes
        )

        self.assertEqual(
            respuesta.status_code,
            200,
        )

    # RA-05
    def test_usuarios_no_autorizados(self):

        for usuario in (
            self.usuario_sin_asignacion,
            self.usuario_inactivo,
            None,
        ):

            with self.subTest(usuario=usuario):

                with self.assertRaises(PermissionDenied):

                    obtener_ambito_reportes(usuario)

        self.client.force_login(
            self.usuario_sin_asignacion
        )

        respuesta = self.client.get(
            self.url_reportes
        )

        self.assertEqual(
            respuesta.status_code,
            403,
        )

        self.client.logout()

        respuesta = self.client.get(
            self.url_reportes
        )

        self.assertEqual(
            respuesta.status_code,
            302,
        )

    # RA-06
    def test_asignacion_comercial_ambigua(self):

        self.unidad3.usuario = self.usuario_sector

        self.unidad3.save(
            update_fields=["usuario"]
        )

        with self.assertRaises(PermissionDenied):

            obtener_ambito_reportes(
                self.usuario_sector
            )

        self.client.force_login(
            self.usuario_sector
        )

        respuesta = self.client.get(
            self.url_reportes
        )

        self.assertEqual(
            respuesta.status_code,
            403,
        )

    # RA-07
    def test_menu_reportes_segun_perfil(self):

        casos = (
            (self.admin, 3),
            (self.staff, 3),
            (self.usuario_sector, 3),
            (self.usuario_unidad, 1),
            (self.usuario_unidad_inactiva, 1),
        )

        for usuario, cantidad in casos:

            with self.subTest(usuario=usuario.username):

                self.client.force_login(usuario)

                respuesta = self.client.get(
                    self.url_reportes
                )

                self.assertEqual(
                    respuesta.status_code,
                    200,
                )

                self.assertTemplateUsed(
                    respuesta,
                    "web/reportes/inicio.html",
                )

                reportes = respuesta.context["reportes"]

                self.assertEqual(
                    len(reportes),
                    cantidad,
                )

                if cantidad == 1:

                    self.assertEqual(
                        reportes[0]["codigo"],
                        REPORTE_CONSUMO_UNIDAD,
                    )

    # RA-08
    def test_acceso_reportes_desde_inicio(self):

        casos = (
            (self.admin, True),
            (self.staff, True),
            (self.usuario_sector, True),
            (self.usuario_unidad, True),
            (self.usuario_unidad_inactiva, True),
            (self.usuario_sin_asignacion, False),
        )

        for usuario, permitido in casos:

            with self.subTest(usuario=usuario.username):

                self.client.force_login(usuario)

                respuesta = self.client.get(
                    self.url_inicio
                )

                self.assertEqual(
                    respuesta.status_code,
                    200,
                )

                self.assertEqual(
                    respuesta.context[
                        "puede_consultar_reportes"
                    ],
                    permitido,
                )

                if permitido:

                    self.assertContains(
                        respuesta,
                        self.url_reportes,
                    )

                else:

                    self.assertNotContains(
                        respuesta,
                        self.url_reportes,
                    )

    # RA-09
    def test_manipulacion_filtros_comerciales(self):

        formulario = ReporteFiltroForm(
            {
                "ciudad": self.ciudad2.pk,
                "sector": self.sector2.pk,
                "unidad_venta": self.unidad3.pk,
                "periodo": "MES",
            },
            usuario=self.usuario_unidad,
            reporte=REPORTE_CONSUMO_UNIDAD,
        )

        self.assertTrue(
            formulario.is_valid(),
            formulario.errors,
        )

        datos = formulario.cleaned_data

        self.assertEqual(
            datos["ciudad"].pk,
            self.ciudad1.pk,
        )

        self.assertEqual(
            datos["sector"].pk,
            self.sector1.pk,
        )

        self.assertEqual(
            datos["unidad_venta"].pk,
            self.unidad1.pk,
        )

        formulario_sector = ReporteFiltroForm(
            {
                "unidad_venta": self.unidad3.pk,
                "periodo": "MES",
            },
            usuario=self.usuario_sector,
            reporte=REPORTE_CONSUMO_UNIDAD,
        )

        self.assertFalse(
            formulario_sector.is_valid()
        )

        self.assertIn(
            "unidad_venta",
            formulario_sector.errors,
        )

    # RA-10
    def test_relaciones_geograficas_invalidas(self):

        formulario = ReporteFiltroForm(
            {
                "ciudad": self.ciudad1.pk,
                "sector": self.sector2.pk,
                "periodo": "MES",
            },
            usuario=self.admin,
            reporte=REPORTE_PAGOS_SECTOR,
        )

        self.assertFalse(formulario.is_valid())

        self.assertIn(
            "sector",
            formulario.errors,
        )

        formulario = ReporteFiltroForm(
            {
                "ciudad": self.ciudad1.pk,
                "sector": self.sector1.pk,
                "unidad_venta": self.unidad3.pk,
                "periodo": "MES",
            },
            usuario=self.admin,
            reporte=REPORTE_CONSUMO_UNIDAD,
        )

        self.assertFalse(formulario.is_valid())

        self.assertIn(
            "unidad_venta",
            formulario.errors,
        )

    # RA-11
    def test_unidad_obligatoria_reporte_individual(self):

        formulario = ReporteFiltroForm(
            {"periodo": "MES"},
            usuario=self.admin,
            reporte=REPORTE_CONSUMO_UNIDAD,
        )

        self.assertFalse(formulario.is_valid())

        self.assertIn(
            "unidad_venta",
            formulario.errors,
        )

        for reporte in (
            REPORTE_PAGOS_SECTOR,
            REPORTE_CONSUMO_SECTOR,
        ):

            with self.subTest(reporte=reporte):

                formulario = ReporteFiltroForm(
                    {"periodo": "MES"},
                    usuario=self.admin,
                    reporte=reporte,
                )

                self.assertTrue(
                    formulario.is_valid(),
                    formulario.errors,
                )

                self.assertNotIn(
                    "unidad_venta",
                    formulario.fields,
                )

    # RA-12
    def test_restricciones_consultas(self):

        ambito_global = obtener_ambito_reportes(
            self.admin
        )

        ambito_sector = obtener_ambito_reportes(
            self.usuario_sector
        )

        ambito_unidad = obtener_ambito_reportes(
            self.usuario_unidad
        )

        pagos = Pago.objects.all()

        paquetes = PaqueteImagen.objects.all()

        self.assertIs(
            restringir_pagos_reportes(
                pagos=pagos,
                ambito=ambito_global,
            ),
            pagos,
        )

        self.assertIs(
            restringir_paquetes_reportes(
                paquetes=paquetes,
                ambito=ambito_global,
            ),
            paquetes,
        )

        with self.assertRaises(PermissionDenied):

            restringir_pagos_reportes(
                pagos=pagos,
                ambito=ambito_unidad,
            )

        self.assertEqual(
            str(
                restringir_pagos_reportes(
                    pagos=pagos,
                    ambito=ambito_sector,
                ).query
            ),
            str(
                pagos.filter(
                    sector_id=self.sector1.pk
                ).query
            ),
        )

        self.assertEqual(
            str(
                restringir_paquetes_reportes(
                    paquetes=paquetes,
                    ambito=ambito_sector,
                ).query
            ),
            str(
                paquetes.filter(
                    unidad_venta__sector_id=self.sector1.pk
                ).query
            ),
        )

        self.assertEqual(
            str(
                restringir_paquetes_reportes(
                    paquetes=paquetes,
                    ambito=ambito_unidad,
                ).query
            ),
            str(
                paquetes.filter(
                    unidad_venta_id=self.unidad1.pk
                ).query
            ),
        )

    def test_reporte_pagos_agrupacion_y_totales(self):

        resultado = consultar_reporte_pagos_sector(
            usuario=self.admin,
            filtros=self.filtros_diciembre,
        )

        self.assertEqual(
            resultado["total_sectores"],
            2,
        )

        self.assertEqual(
            resultado["totales"],
            {
                "total_pagos": 3,
                "creditos_adquiridos": 350,
                "importe_recibido": Decimal("3500.00"),
            },
        )

        sectores = {
            grupo["sector_id"]: grupo
            for grupo in resultado["sectores"]
        }

        self.assertEqual(
            sectores[self.sector1.pk]["totales"],
            {
                "total_pagos": 2,
                "creditos_adquiridos": 150,
                "importe_recibido": Decimal("1500.00"),
            },
        )

        self.assertEqual(
            sectores[self.sector2.pk]["totales"],
            {
                "total_pagos": 1,
                "creditos_adquiridos": 200,
                "importe_recibido": Decimal("2000.00"),
            },
        )

        self.assertEqual(
            [
                pago.pk
                for pago in sectores[
                    self.sector1.pk
                ]["pagos"]
            ],
            [
                self.pago_real1.pk,
                self.pago_real2.pk,
            ],
        )

    def test_reporte_excluye_pagos_no_elegibles(self):

        resultado = consultar_reporte_pagos_sector(
            usuario=self.admin,
            filtros=self.filtros_diciembre,
        )

        codigos = {
            pago.codigo_pago
            for grupo in resultado["sectores"]
            for pago in grupo["pagos"]
        }

        self.assertSetEqual(
            codigos,
            {
                "RB-001",
                "RB-002",
                "RB-003",
            },
        )

        for pago in (
            self.pago_prueba,
            self.pago_historico,
            self.pago_cancelado,
            self.pago_noviembre,
        ):

            with self.subTest(pago=pago.codigo_pago):

                self.assertNotIn(
                    pago.codigo_pago,
                    codigos,
                )

    def test_reporte_incluye_pago_consumido(self):

        self.assertTrue(
            self.pago_real2.pago_consumido
        )

        self.assertEqual(
            self.pago_real2.creditos_usados,
            self.pago_real2.paquetes_pagados,
        )

        resultado = consultar_reporte_pagos_sector(
            usuario=self.admin,
            filtros={
                **self.filtros_diciembre,
                "forma_pago": Pago.FormaPago.EFECTIVO,
            },
        )

        self.assertEqual(
            resultado["totales"],
            {
                "total_pagos": 1,
                "creditos_adquiridos": 50,
                "importe_recibido": Decimal("500.00"),
            },
        )

        self.assertEqual(
            resultado["sectores"][0]["pagos"][0].pk,
            self.pago_real2.pk,
        )

    def test_reporte_pagos_filtros(self):

        casos = (
            (
                {"ciudad": self.ciudad1},
                2,
                150,
                Decimal("1500.00"),
            ),
            (
                {"sector": self.sector2},
                1,
                200,
                Decimal("2000.00"),
            ),
            (
                {
                    "forma_pago": (
                        Pago.FormaPago.TRANSFERENCIA
                    ),
                },
                1,
                100,
                Decimal("1000.00"),
            ),
            (
                {
                    "fecha_desde": date(2026, 12, 5),
                    "fecha_hasta": date(2026, 12, 5),
                },
                1,
                50,
                Decimal("500.00"),
            ),
            (
                {
                    "fecha_desde": date(2026, 12, 31),
                    "fecha_hasta": date(2026, 12, 31),
                },
                1,
                200,
                Decimal("2000.00"),
            ),
            (
                {
                    "fecha_desde": date(2026, 11, 1),
                    "fecha_hasta": date(2026, 11, 30),
                },
                1,
                60,
                Decimal("600.00"),
            ),
        )

        for filtros, pagos, creditos, importe in casos:

            with self.subTest(filtros=filtros):

                resultado = consultar_reporte_pagos_sector(
                    usuario=self.admin,
                    filtros={
                        **self.filtros_diciembre,
                        **filtros,
                    },
                )

                self.assertEqual(
                    resultado["totales"],
                    {
                        "total_pagos": pagos,
                        "creditos_adquiridos": creditos,
                        "importe_recibido": importe,
                    },
                )

    def test_reporte_pagos_aislamiento_sector(self):

        resultado = consultar_reporte_pagos_sector(
            usuario=self.usuario_sector,
            filtros=self.filtros_diciembre,
        )

        self.assertEqual(
            resultado["total_sectores"],
            1,
        )

        self.assertEqual(
            resultado["sectores"][0]["sector_id"],
            self.sector1.pk,
        )

        self.assertEqual(
            resultado["totales"]["importe_recibido"],
            Decimal("1500.00"),
        )

        resultado_ajeno = consultar_reporte_pagos_sector(
            usuario=self.usuario_sector,
            filtros={
                **self.filtros_diciembre,
                "sector": self.sector2,
            },
        )

        self.assertEqual(
            resultado_ajeno["total_sectores"],
            0,
        )

        self.assertEqual(
            resultado_ajeno["totales"]["total_pagos"],
            0,
        )

        with self.assertRaises(PermissionDenied):

            consultar_reporte_pagos_sector(
                usuario=self.usuario_unidad,
                filtros=self.filtros_diciembre,
            )

    def test_vista_reporte_pagos_segun_perfil(self):

        parametros = {
            "periodo": "PERSONALIZADO",
            "fecha_desde": "2026-12-01",
            "fecha_hasta": "2026-12-31",
        }

        casos = (
            (self.admin, 200, Decimal("3500.00")),
            (self.staff, 200, Decimal("3500.00")),
            (
                self.usuario_sector,
                200,
                Decimal("1500.00"),
            ),
            (self.usuario_unidad, 403, None),
            (self.usuario_unidad_inactiva, 403, None),
            (self.usuario_sin_asignacion, 403, None),
        )

        for usuario, status, importe in casos:

            with self.subTest(usuario=usuario.username):

                self.client.force_login(usuario)

                respuesta = self.client.get(
                    self.url_pagos_sector,
                    parametros,
                )

                self.assertEqual(
                    respuesta.status_code,
                    status,
                )

                if status == 200:

                    self.assertTemplateUsed(
                        respuesta,
                        "web/reportes/pagos_sector.html",
                    )

                    self.assertEqual(
                        respuesta.context["resultado"][
                            "totales"
                        ]["importe_recibido"],
                        importe,
                    )

                    if usuario == self.usuario_sector:

                        self.assertNotContains(
                            respuesta,
                            self.pago_real3.codigo_pago,
                        )

        self.client.logout()

        respuesta = self.client.get(
            self.url_pagos_sector,
            parametros,
        )

        self.assertEqual(
            respuesta.status_code,
            302,
        )

    def test_reporte_pagos_sin_resultados(self):

        resultado = consultar_reporte_pagos_sector(
            usuario=self.admin,
            filtros={
                "fecha_desde": date(2026, 1, 1),
                "fecha_hasta": date(2026, 1, 31),
            },
        )

        self.assertEqual(
            resultado,
            {
                "sectores": [],
                "total_sectores": 0,
                "totales": {
                    "total_pagos": 0,
                    "creditos_adquiridos": 0,
                    "importe_recibido": Decimal("0.00"),
                },
            },
        )

        self.client.force_login(self.admin)

        respuesta = self.client.get(
            self.url_pagos_sector,
            {
                "periodo": "PERSONALIZADO",
                "fecha_desde": "2026-01-01",
                "fecha_hasta": "2026-01-31",
            },
        )

        self.assertContains(
            respuesta,
            "No se encontraron pagos reales",
        )

    def test_reporte_pagos_proteccion_filtros(self):

        for tipo in (
            "TODOS",
            "PRUEBA",
            "ANTERIORES",
        ):

            with self.subTest(tipo=tipo):

                resultado = consultar_reporte_pagos_sector(
                    usuario=self.admin,
                    filtros={
                        **self.filtros_diciembre,
                        "tipo_registro": tipo,
                    },
                )

                self.assertEqual(
                    resultado["totales"]["importe_recibido"],
                    Decimal("3500.00"),
                )

        self.client.force_login(self.admin)

        respuesta = self.client.get(
            self.url_pagos_sector,
            {
                "periodo": "PERSONALIZADO",
                "fecha_desde": "2026-12-01",
                "fecha_hasta": "2026-12-31",
                "forma_pago": "FORMA_INVALIDA",
            },
        )

        self.assertEqual(
            respuesta.status_code,
            200,
        )

        self.assertIn(
            "forma_pago",
            respuesta.context["formulario"].errors,
        )

        self.assertIsNone(
            respuesta.context["resultado"]
        )

        self.client.force_login(
            self.usuario_sector
        )

        respuesta = self.client.get(
            self.url_pagos_sector,
            {
                "periodo": "PERSONALIZADO",
                "fecha_desde": "2026-12-01",
                "fecha_hasta": "2026-12-31",
                "ciudad": self.ciudad2.pk,
                "sector": self.sector2.pk,
                "tipo_registro": "TODOS",
            },
        )

        self.assertEqual(
            respuesta.status_code,
            200,
        )

        self.assertEqual(
            respuesta.context["resultado"][
                "totales"
            ]["importe_recibido"],
            Decimal("1500.00"),
        )

        self.assertNotContains(
            respuesta,
            self.pago_real3.codigo_pago,
        )

    def test_reporte_consumo_sector_agrupacion(self):

        self._preparar_consumos_reporte()

        resultado = consultar_reporte_consumo_sector(
            usuario=self.admin,
            filtros=self.filtros_diciembre,
        )

        self.assertEqual(resultado["total_creditos"], 5)
        self.assertEqual(resultado["total_sectores"], 2)
        self.assertEqual(resultado["total_unidades"], 3)

        sectores = {
            sector["sector_id"]: sector
            for sector in resultado["sectores"]
        }

        norte = sectores[self.sector1.pk]
        centro = sectores[self.sector2.pk]

        self.assertEqual(norte["total_creditos"], 4)
        self.assertEqual(norte["total_unidades"], 2)
        self.assertEqual(norte["total_dias"], 2)

        self.assertEqual(centro["total_creditos"], 1)

        dias = {
            dia["fecha"]: dia
            for dia in norte["dias"]
        }

        self.assertEqual(
            dias[date(2026, 12, 1)]["total_creditos"],
            3,
        )

        self.assertEqual(
            dias[date(2026, 12, 5)]["total_creditos"],
            1,
        )

        unidades = {
            unidad["unidad_venta_id"]:
                unidad["creditos_consumidos"]
            for unidad in norte["unidades"]
        }

        self.assertEqual(unidades[self.unidad1.pk], 3)
        self.assertEqual(unidades[self.unidad2.pk], 1)

        for sector in resultado["sectores"]:

            self.assertEqual(
                sum(
                    dia["total_creditos"]
                    for dia in sector["dias"]
                ),
                sector["total_creditos"],
            )

            self.assertEqual(
                sum(
                    unidad["creditos_consumidos"]
                    for unidad in sector["unidades"]
                ),
                sector["total_creditos"],
            )

        self.assertEqual(
            sum(
                sector["total_creditos"]
                for sector in resultado["sectores"]
            ),
            resultado["total_creditos"],
        )

    def test_reporte_consumo_excluye_no_consumidos(self):

        self._preparar_consumos_reporte()

        self._crear_paquete_consumo_reporte(
            codigo="RC-LIBERADO",
            unidad=self.unidad1,
            pago=self.pago_real1,
            fecha=date(2026, 12, 1),
            estado_credito=(
                PaqueteImagen.EstadoCredito.LIBERADO
            ),
        )

        self._crear_paquete_consumo_reporte(
            codigo="RC-RESERVADO",
            unidad=self.unidad1,
            pago=self.pago_real1,
            fecha=None,
            estado_credito=(
                PaqueteImagen.EstadoCredito.RESERVADO
            ),
            estado=PaqueteImagen.EstadoPaquete.LISTO,
        )

        self._crear_paquete_consumo_reporte(
            codigo="RC-NUEVO",
            unidad=self.unidad1,
            pago=None,
            fecha=None,
            estado_credito=(
                PaqueteImagen.EstadoCredito.NUEVO
            ),
            estado=PaqueteImagen.EstadoPaquete.RECIBIDO,
        )

        resultado = consultar_reporte_consumo_sector(
            usuario=self.admin,
            filtros=self.filtros_diciembre,
        )

        self.assertEqual(resultado["total_creditos"], 5)

        self.assertEqual(
            resultado["consumidos_sin_fecha"],
            0,
        )

    def test_reporte_consumo_utiliza_fecha_cierre(self):

        self._preparar_consumos_reporte()

        self._crear_paquete_consumo_reporte(
            codigo="RC-NOVIEMBRE",
            unidad=self.unidad1,
            pago=self.pago_noviembre,
            fecha=date(2026, 11, 30),
        )

        self._crear_paquete_consumo_reporte(
            codigo="RC-ENERO",
            unidad=self.unidad1,
            pago=self.pago_real1,
            fecha=date(2027, 1, 1),
        )

        resultado = consultar_reporte_consumo_sector(
            usuario=self.admin,
            filtros=self.filtros_diciembre,
        )

        self.assertEqual(resultado["total_creditos"], 5)

        resultado_dia = consultar_reporte_consumo_sector(
            usuario=self.admin,
            filtros={
                "fecha_desde": date(2026, 12, 1),
                "fecha_hasta": date(2026, 12, 1),
            },
        )

        self.assertEqual(
            resultado_dia["total_creditos"],
            3,
        )

        resultado_vacio = consultar_reporte_consumo_sector(
            usuario=self.admin,
            filtros={
                "fecha_desde": date(2026, 12, 10),
                "fecha_hasta": date(2026, 12, 15),
            },
        )

        self.assertEqual(
            resultado_vacio["total_creditos"],
            0,
        )

        self.assertEqual(
            resultado_vacio["sectores"],
            [],
        )

    def test_reporte_consumo_advierte_sin_fecha(self):

        self._preparar_consumos_reporte()

        self._crear_paquete_consumo_reporte(
            codigo="RC-SIN-FECHA",
            unidad=self.unidad1,
            pago=self.pago_real1,
            fecha=None,
        )

        resultado = consultar_reporte_consumo_sector(
            usuario=self.admin,
            filtros=self.filtros_diciembre,
        )

        self.assertEqual(resultado["total_creditos"], 5)

        self.assertEqual(
            resultado["consumidos_sin_fecha"],
            1,
        )

        resultado_otro_sector = (
            consultar_reporte_consumo_sector(
                usuario=self.admin,
                filtros={
                    **self.filtros_diciembre,
                    "sector": self.sector2,
                },
            )
        )

        self.assertEqual(
            resultado_otro_sector["consumidos_sin_fecha"],
            0,
        )

    def test_reporte_consumo_aislamiento_sector(self):

        self._preparar_consumos_reporte()

        resultado = consultar_reporte_consumo_sector(
            usuario=self.usuario_sector,
            filtros=self.filtros_diciembre,
        )

        self.assertEqual(resultado["total_creditos"], 4)
        self.assertEqual(resultado["total_sectores"], 1)

        self.assertEqual(
            resultado["sectores"][0]["sector_id"],
            self.sector1.pk,
        )

        # Intento de consultar otro Sector directamente.
        resultado_otro = consultar_reporte_consumo_sector(
            usuario=self.usuario_sector,
            filtros={
                **self.filtros_diciembre,
                "sector": self.sector2,
            },
        )

        self.assertEqual(
            resultado_otro["total_creditos"],
            0,
        )

        # Filtro geográfico de un usuario global.
        resultado_ciudad = consultar_reporte_consumo_sector(
            usuario=self.staff,
            filtros={
                **self.filtros_diciembre,
                "ciudad": self.ciudad2,
            },
        )

        self.assertEqual(
            resultado_ciudad["total_creditos"],
            1,
        )

        # Unidad de Venta sin permiso para este reporte.
        with self.assertRaises(PermissionDenied):

            consultar_reporte_consumo_sector(
                usuario=self.usuario_unidad,
                filtros=self.filtros_diciembre,
            )

    def test_reporte_consumo_unidad_agrupacion(self):

        self._preparar_consumos_reporte()

        resultado = consultar_movimientos_creditos_unidad(
            usuario=self.admin,
            filtros={
                **self.filtros_diciembre,
                "unidad_venta": self.unidad1,
            },
        )

        self.assertEqual(
            resultado["unidad_venta_id"],
            self.unidad1.pk,
        )

        self.assertEqual(resultado["total_creditos"], 3)
        self.assertEqual(resultado["total_nuevas_reservas"], 0)
        self.assertEqual(resultado["total_liberados"], 0)

        self.assertEqual(
            resultado["creditos_reservados_iniciales"], 3
        )

        self.assertEqual(
            resultado["creditos_reservados_finales"], 0
        )

        self.assertEqual(
            resultado["creditos_reservados"], -3
        )

        self.assertEqual(resultado["dias_con_consumo"], 2)
        self.assertEqual(resultado["dias_con_movimientos"], 2)

        dias = resultado["dias"]

        self.assertEqual(len(dias), 2)

        # 1 de diciembre.
        self.assertEqual(
            dias[0]["fecha"], date(2026, 12, 1)
        )

        self.assertEqual(dias[0]["reservados_iniciales"], 3)
        self.assertEqual(dias[0]["creditos_consumidos"], 2)
        self.assertEqual(dias[0]["reservados_finales"], 1)

        # 5 de diciembre.
        self.assertEqual(
            dias[1]["fecha"], date(2026, 12, 5)
        )

        self.assertEqual(dias[1]["reservados_iniciales"], 1)
        self.assertEqual(dias[1]["creditos_consumidos"], 1)
        self.assertEqual(dias[1]["reservados_finales"], 0)

        self.assertTrue(resultado["conciliado"])

    def test_reporte_consumo_unidad_sin_consumo(self):

        self._preparar_consumos_reporte()

        resultado = consultar_movimientos_creditos_unidad(
            usuario=self.admin,
            filtros={
                "unidad_venta": self.unidad1,
                "fecha_desde": date(2026, 12, 10),
                "fecha_hasta": date(2026, 12, 15),
            },
        )

        self.assertEqual(resultado["total_creditos"], 0)
        self.assertEqual(resultado["total_nuevas_reservas"], 0)
        self.assertEqual(resultado["total_liberados"], 0)
        self.assertEqual(resultado["dias_con_consumo"], 0)
        self.assertEqual(resultado["dias_con_movimientos"], 0)

        self.assertEqual(
            resultado["creditos_reservados_iniciales"], 0
        )

        self.assertEqual(
            resultado["creditos_reservados_finales"], 0
        )

        self.assertEqual(resultado["dias"], [])

        self.assertTrue(resultado["conciliado"])

    def test_reporte_consumo_unidad_aislamiento(self):

        self._preparar_consumos_reporte()

        # La Unidad de Venta consulta automáticamente
        # su propia información.
        resultado = consultar_movimientos_creditos_unidad(
            usuario=self.usuario_unidad,
            filtros=self.filtros_diciembre,
        )

        self.assertEqual(
            resultado["unidad_venta_id"],
            self.unidad1.pk,
        )

        self.assertEqual(resultado["total_creditos"], 3)

        # No puede consultar otra unidad del mismo sector.
        with self.assertRaises(PermissionDenied):

            consultar_movimientos_creditos_unidad(
                usuario=self.usuario_unidad,
                filtros={
                    **self.filtros_diciembre,
                    "unidad_venta": self.unidad2,
                },
            )

        # El Sector puede consultar sus unidades.
        resultado = consultar_movimientos_creditos_unidad(
            usuario=self.usuario_sector,
            filtros={
                **self.filtros_diciembre,
                "unidad_venta": self.unidad2,
            },
        )

        self.assertEqual(resultado["total_creditos"], 1)

        # El Sector no puede consultar unidades ajenas.
        with self.assertRaises(PermissionDenied):

            consultar_movimientos_creditos_unidad(
                usuario=self.usuario_sector,
                filtros={
                    **self.filtros_diciembre,
                    "unidad_venta": self.unidad3,
                },
            )

        # El Staff tiene alcance global.
        resultado = consultar_movimientos_creditos_unidad(
            usuario=self.staff,
            filtros={
                **self.filtros_diciembre,
                "unidad_venta": self.unidad3,
            },
        )

        self.assertEqual(resultado["total_creditos"], 1)


    def test_reporte_consumo_unidad_sin_fecha(self):

        self._preparar_consumos_reporte()

        self._crear_paquete_consumo_reporte(
            codigo="RD-SIN-FECHA-01",
            unidad=self.unidad1,
            pago=self.pago_real1,
            fecha=None,
        )

        self._crear_paquete_consumo_reporte(
            codigo="RD-SIN-FECHA-02",
            unidad=self.unidad2,
            pago=self.pago_real1,
            fecha=None,
        )

        resultado = consultar_movimientos_creditos_unidad(
            usuario=self.admin,
            filtros={
                **self.filtros_diciembre,
                "unidad_venta": self.unidad1,
            },
        )

        self.assertIsNone(
            resultado["total_creditos"]
        )

        self.assertEqual(
            resultado["consumidos_sin_fecha"],
            1,
        )

        self.assertFalse(
            resultado["historial_completo"]
        )

        self.assertFalse(
            resultado["conciliado"]
        )

        self.assertTrue(
            resultado["atribucion_valida"]
        )

        self.assertIsNone(
            resultado["creditos_reservados_iniciales"]
        )

        self.assertIsNone(
            resultado["creditos_reservados"]
        )

        self.assertEqual(
            resultado["dias_con_consumo"],
            2,
        )

        self.assertEqual(
            sum(
                dia["creditos_consumidos"]
                for dia in resultado["dias"]
            ),
            3,
        )

        for dia in resultado["dias"]:

            self.assertIsNone(
                dia["reservados_iniciales"]
            )

            self.assertIsNone(
                dia["reservados_finales"]
            )

    def test_reporte_consumo_unidad_parametros(self):

        # Administrador sin Unidad de Venta seleccionada.
        with self.assertRaises(ValueError):

            consultar_movimientos_creditos_unidad(
                usuario=self.admin,
                filtros=self.filtros_diciembre,
            )

        # Periodo incompleto.
        with self.assertRaises(ValueError):

            consultar_movimientos_creditos_unidad(
                usuario=self.admin,
                filtros={
                    "unidad_venta": self.unidad1,
                    "fecha_desde": date(2026, 12, 1),
                },
            )

        # Periodo invertido.
        with self.assertRaises(ValueError):

            consultar_movimientos_creditos_unidad(
                usuario=self.admin,
                filtros={
                    "unidad_venta": self.unidad1,
                    "fecha_desde": date(2026, 12, 31),
                    "fecha_hasta": date(2026, 12, 1),
                },
            )

        # Ciudad incompatible.
        with self.assertRaises(ValueError):

            consultar_movimientos_creditos_unidad(
                usuario=self.admin,
                filtros={
                    **self.filtros_diciembre,
                    "unidad_venta": self.unidad1,
                    "ciudad": self.ciudad2,
                },
            )

        # Sector incompatible.
        with self.assertRaises(ValueError):

            consultar_movimientos_creditos_unidad(
                usuario=self.admin,
                filtros={
                    **self.filtros_diciembre,
                    "unidad_venta": self.unidad1,
                    "sector": self.sector2,
                },
            )


class VistasFinancierasReportesTests(
    DatosReportesMixin,
    TransactionTestCase,
):

    def setUp(self):

        super().setUp()

        self.fijar_reloj_reportes()

        self.preparar_datos_reportes()

    def test_vista_reporte_consumo_sector(self):

        self._preparar_consumos_reporte()

        url = reverse(
            "web:reporte_consumo_sector"
        )

        filtros = {
            "periodo": "PERSONALIZADO",
            "fecha_desde": "2026-12-01",
            "fecha_hasta": "2026-12-31",
        }

        for usuario, total_esperado in (
            (self.admin, 5),
            (self.staff, 5),
            (self.usuario_sector, 4),
        ):

            with self.subTest(usuario=usuario.pk):

                self.client.force_login(usuario)

                respuesta = self.client.get(
                    url,
                    filtros,
                )

                self.assertEqual(
                    respuesta.status_code,
                    200,
                )

                self.assertTemplateUsed(
                    respuesta,
                    "web/reportes/consumo_sector.html",
                )

                self.assertEqual(
                    respuesta.context["resultado"][
                        "total_creditos"
                    ],
                    total_esperado,
                )

        self.client.force_login(
            self.usuario_unidad
        )

        respuesta = self.client.get(
            url,
            filtros,
        )

        self.assertEqual(
            respuesta.status_code,
            403,
        )

    def test_vista_reporte_consumo_unidad(self):

        self._preparar_consumos_reporte()

        url = reverse("web:reporte_consumo_unidad")

        filtros = {
            "periodo": "PERSONALIZADO",
            "fecha_desde": "2026-12-01",
            "fecha_hasta": "2026-12-31",
            "unidad_venta": self.unidad1.pk,
        }

        # Administrador: ingreso inicial sin errores.
        self.client.force_login(self.admin)

        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            response.context["formulario"].is_bound
        )
        self.assertIsNone(response.context["resultado"])

        # Administrador: consulta individual.
        response = self.client.get(url, filtros)

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.context["resultado"]["total_creditos"],
            3,
        )

        # Staff operativo y Sector.
        for usuario in (self.staff, self.usuario_sector):

            self.client.force_login(usuario)

            response = self.client.get(url, filtros)

            self.assertEqual(response.status_code, 200)

            self.assertEqual(
                response.context["resultado"]["total_creditos"],
                3,
            )

        # Unidad de Venta: consulta propia automática.
        self.client.force_login(self.usuario_unidad)

        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.context["resultado"]["unidad_venta_id"],
            self.unidad1.pk,
        )

        # Manipulación de la Unidad de Venta por GET.
        response = self.client.get(
            url,
            {
                **filtros,
                "unidad_venta": self.unidad3.pk,
            },
        )

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.context["resultado"]["unidad_venta_id"],
            self.unidad1.pk,
        )

        self.assertEqual(
            response.context["resultado"]["total_creditos"],
            3,
        )

        # Usuario sin asignación comercial.
        self.client.force_login(
            self.usuario_sin_asignacion
        )

        response = self.client.get(url)

        self.assertEqual(response.status_code, 403)
