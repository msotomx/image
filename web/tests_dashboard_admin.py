from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from web.forms_dashboard import DashboardAdminFiltroForm

from web.models import (
    Estado,
    Ciudad,
    Sector,
    UnidadVenta,
    Pago,
    PaqueteImagen,
    IntentoProcesamiento,
    IntentoEntrega,
    Fondo,
    Imagen,
    IntentoEntregaImagen,
)

from web.services.consulta_dashboard import (
    consultar_dashboard,
)


@override_settings(HORAS_CONSERVACION_IMAGENES=12)
class DashboardAdminTests(TestCase):

    @classmethod
    def setUpTestData(cls):

        User = get_user_model()

        cls.ahora = timezone.now()

        cls.admin = User.objects.create_superuser(
            username="dashboard_admin",
            password="Test123456",
        )

        cls.staff = User.objects.create_user(
            username="dashboard_staff",
            password="Test123456",
            is_staff=True,
        )

        cls.usuario_sector = User.objects.create_user(
            username="dashboard_sector",
            password="Test123456",
        )

        cls.usuario_unidad = User.objects.create_user(
            username="dashboard_unidad",
            password="Test123456",
        )

        cls.admin_inactivo = User.objects.create_superuser(
            username="dashboard_inactivo",
            password="Test123456",
            is_active=False,
        )

        cls.estado = Estado.objects.create(
            nombre="Chihuahua",
            abreviacion="CHIH",
        )

        cls.ciudad1 = Ciudad.objects.create(
            estado=cls.estado,
            codigo_ciudad="CJZ",
            nombre="Ciudad Juarez",
        )

        cls.ciudad2 = Ciudad.objects.create(
            estado=cls.estado,
            codigo_ciudad="CUU",
            nombre="Chihuahua",
        )

        cls.sector1 = Sector.objects.create(
            ciudad=cls.ciudad1,
            codigo_sector="CJZ001",
            nombre="Sector Norte",
            representante="Representante Norte",
            telefono1="6560000001",
            usuario=cls.usuario_sector,
        )

        cls.sector2 = Sector.objects.create(
            ciudad=cls.ciudad1,
            codigo_sector="CJZ002",
            nombre="Sector Sur",
            representante="Representante Sur",
            telefono1="6560000002",
        )

        cls.sector3 = Sector.objects.create(
            ciudad=cls.ciudad2,
            codigo_sector="CUU001",
            nombre="Sector Centro",
            representante="Representante Centro",
            telefono1="6140000001",
        )

        cls.unidad1 = UnidadVenta.objects.create(
            sector=cls.sector1,
            nombre="Unidad Norte 1",
            whatsapp="526560000001",
            usuario=cls.usuario_unidad,
            activo=True,
        )

        cls.unidad2 = UnidadVenta.objects.create(
            sector=cls.sector1,
            nombre="Unidad Norte 2",
            whatsapp="526560000002",
            activo=False,
        )

        cls.unidad3 = UnidadVenta.objects.create(
            sector=cls.sector3,
            nombre="Unidad Centro 1",
            whatsapp="526140000001",
            activo=True,
        )

        # Pago real: 100 créditos.
        cls.pago_real = cls.crear_pago(
            codigo="MAN-DASH-001",
            sector=cls.sector1,
            creditos=100,
            usados=2,
            reservados=2,
            forma=Pago.FormaPago.EFECTIVO,
        )

        # Recarga de prueba: 20 créditos.
        cls.crear_pago(
            codigo="TEST-DASH-001",
            sector=cls.sector1,
            creditos=20,
        )

        # Pago anterior: 10 créditos.
        cls.crear_pago(
            codigo="ANT-DASH-001",
            sector=cls.sector1,
            creditos=10,
        )

        # Pago real de otra ciudad: 50 créditos.
        cls.pago_otro_sector = cls.crear_pago(
            codigo="MAN-DASH-002",
            sector=cls.sector3,
            creditos=50,
            forma=Pago.FormaPago.EFECTIVO,
        )

        # Una operación cerrada con dos paquetes.
        for numero in (1, 2):

            PaqueteImagen.objects.create(
                codigo_proceso="DASH-OP-001",
                numero_paquete=numero,
                unidad_venta=cls.unidad1,
                pago=cls.pago_real,
                estado=PaqueteImagen.EstadoPaquete.CERRADO,
                estado_credito=(
                    PaqueteImagen.EstadoCredito.CONSUMIDO
                ),
                fecha_creacion=cls.ahora,
                fecha_cierre=cls.ahora,
                fecha_fin_proceso=cls.ahora,
            )

        # Una operación lista para seleccionar.
        PaqueteImagen.objects.create(
            codigo_proceso="DASH-OP-002",
            numero_paquete=1,
            unidad_venta=cls.unidad1,
            pago=cls.pago_real,
            estado=PaqueteImagen.EstadoPaquete.LISTO,
            estado_credito=(
                PaqueteImagen.EstadoCredito.RESERVADO
            ),
            fecha_creacion=cls.ahora,
            fecha_fin_proceso=cls.ahora,
        )

        # Una operación recibida de otra ciudad.
        PaqueteImagen.objects.create(
            codigo_proceso="DASH-OP-003",
            numero_paquete=1,
            unidad_venta=cls.unidad3,
            estado=PaqueteImagen.EstadoPaquete.RECIBIDO,
            estado_credito=(
                PaqueteImagen.EstadoCredito.NUEVO
            ),
            fecha_creacion=cls.ahora,
        )

    @classmethod
    def crear_pago(
        cls,
        *,
        codigo,
        sector,
        creditos,
        usados=0,
        reservados=0,
        forma=None,
        fecha=None,
    ):

        fecha = fecha or cls.ahora

        fecha_local = timezone.localtime(fecha).date()

        calendario = fecha_local.isocalendar()

        datos = {
            "codigo_pago": codigo,
            "sector": sector,
            "anio": calendario.year,
            "semana": calendario.week,
            "fecha_pago": fecha,
            "importe_pagado": (
                Decimal("10.00") * creditos
            ),
            "precio_unitario": Decimal("10.00"),
            "paquetes_pagados": creditos,
            "creditos_usados": usados,
            "creditos_reservados": reservados,
            "forma_pago": forma,
            "pago_consumido": usados == creditos,
        }

        if forma is not None:

            datos.update({
                "registrado_por": cls.admin,
                "fecha_registro": fecha,
                "clave_idempotencia": uuid4(),
            })

        return Pago.objects.create(**datos)

    def obtener_dashboard(self, filtros=None):

        return consultar_dashboard(
            usuario=self.admin,
            filtros=filtros,
        )

    # DA-01
    def test_administrador_visualiza_dashboard(self):

        self.client.force_login(self.admin)

        response = self.client.get(
            reverse("web:inicio")
        )

        self.assertEqual(response.status_code, 200)

        self.assertTemplateUsed(
            response,
            "web/dashboard_admin.html",
        )

        self.assertIsNotNone(
            response.context["dashboard"]
        )

        self.assertTrue(
            response.context["es_administrador"]
        )

        self.assertContains(
            response,
            "Panel de control administrativo",
        )

    # DA-02
    def test_otros_perfiles_no_visualizan_dashboard(self):

        usuarios = (
            self.staff,
            self.usuario_sector,
            self.usuario_unidad,
        )

        for usuario in usuarios:

            with self.subTest(usuario=usuario.username):

                self.client.force_login(usuario)

                with patch(
                    "web.views.consultar_dashboard"
                ) as consulta:

                    response = self.client.get(
                        reverse("web:inicio")
                    )

                    self.assertEqual(
                        response.status_code,
                        200,
                    )

                    self.assertIsNone(
                        response.context["dashboard"]
                    )

                    self.assertIsNone(
                        response.context[
                            "formulario_dashboard"
                        ]
                    )

                    self.assertTemplateNotUsed(
                        response,
                        "web/dashboard_admin.html",
                    )

                    consulta.assert_not_called()

                self.client.logout()

    # DA-03
    def test_servicio_rechaza_usuarios_no_autorizados(self):

        usuarios = (
            self.staff,
            self.usuario_sector,
            self.usuario_unidad,
            self.admin_inactivo,
        )

        for usuario in usuarios:

            with self.subTest(usuario=usuario.username):

                with self.assertRaises(PermissionDenied):

                    consultar_dashboard(
                        usuario=usuario
                    )

    # DA-04
    def test_usuario_anonimo_redirige_login(self):

        response = self.client.get(
            reverse("web:inicio")
        )

        self.assertEqual(
            response.status_code,
            302,
        )

        self.assertIn(
            "next=",
            response.url,
        )

    # DA-05
    def test_estructura_comercial(self):

        dashboard = self.obtener_dashboard()

        estructura = dashboard[
            "estructura_comercial"
        ]

        self.assertEqual(
            estructura,
            {
                "total_ciudades": 2,
                "total_sectores": 3,
                "total_unidades": 3,
                "unidades_activas": 2,
                "unidades_inactivas": 1,
            },
        )

    # DA-06
    def test_ingresos_excluyen_pruebas_anteriores_y_cancelados(self):

        pago_cancelado = self.crear_pago(
            codigo="MAN-DASH-CANCELADO",
            sector=self.sector1,
            creditos=30,
            forma=Pago.FormaPago.EFECTIVO,
        )

        Pago.objects.filter(
            pk=pago_cancelado.pk
        ).update(
            cancelado=True,
            fecha_cancelacion=self.ahora,
            cancelado_por=self.admin,
            motivo_cancelacion="Registro de prueba",
        )

        dashboard = self.obtener_dashboard()

        ingresos = dashboard["ingresos_periodo"]

        self.assertEqual(
            ingresos["total_pagos"],
            2,
        )

        self.assertEqual(
            ingresos["importe_real"],
            Decimal("1500.00"),
        )

        self.assertEqual(
            ingresos["creditos_adquiridos"],
            150,
        )

    # DA-07
    def test_balance_actual_creditos(self):

        dashboard = self.obtener_dashboard()

        balance = dashboard["balance_creditos"]

        self.assertEqual(
            balance,
            {
                "creditos_asignados": 180,
                "creditos_consumidos": 2,
                "creditos_reservados": 2,
                "creditos_disponibles": 176,
            },
        )

    # DA-08
    def test_operaciones_agrupadas_por_codigo(self):

        dashboard = self.obtener_dashboard()

        operaciones = dashboard[
            "operaciones_periodo"
        ]

        self.assertEqual(
            operaciones["total_operaciones"],
            3,
        )

        self.assertEqual(
            operaciones["cerrado"],
            1,
        )

        self.assertEqual(
            operaciones["listo"],
            1,
        )

        self.assertEqual(
            operaciones["recibido"],
            1,
        )

        self.assertEqual(
            operaciones["inconsistente"],
            0,
        )

    # DA-09
    def test_filtros_geograficos(self):

        dashboard = self.obtener_dashboard({
            "ciudad": self.ciudad1,
        })

        self.assertEqual(
            dashboard["estructura_comercial"][
                "total_sectores"
            ],
            2,
        )

        self.assertEqual(
            dashboard["balance_creditos"][
                "creditos_disponibles"
            ],
            126,
        )

        self.assertEqual(
            dashboard["ingresos_periodo"][
                "importe_real"
            ],
            Decimal("1000.00"),
        )

        self.assertEqual(
            dashboard["operaciones_periodo"][
                "total_operaciones"
            ],
            2,
        )

        # Sector sin actividad.
        dashboard = self.obtener_dashboard({
            "ciudad": self.ciudad1,
            "sector": self.sector2,
        })

        self.assertEqual(
            dashboard["estructura_comercial"][
                "total_sectores"
            ],
            1,
        )

        self.assertEqual(
            dashboard["estructura_comercial"][
                "total_unidades"
            ],
            0,
        )

        self.assertEqual(
            dashboard["balance_creditos"][
                "creditos_disponibles"
            ],
            0,
        )

        self.assertEqual(
            dashboard["operaciones_periodo"][
                "total_operaciones"
            ],
            0,
        )

        # Sector seleccionado sin Ciudad.
        dashboard = self.obtener_dashboard({
            "sector": self.sector3,
        })

        self.assertEqual(
            dashboard["estructura_comercial"][
                "total_ciudades"
            ],
            1,
        )

        self.assertEqual(
            dashboard["balance_creditos"][
                "creditos_disponibles"
            ],
            50,
        )

    # DA-10
    def test_periodo_no_modifica_indicadores_actuales(self):

        dashboard_global = self.obtener_dashboard()

        dashboard = self.obtener_dashboard({
            "fecha_desde": date(2000, 1, 1),
            "fecha_hasta": date(2000, 1, 31),
        })

        self.assertEqual(
            dashboard["ingresos_periodo"][
                "total_pagos"
            ],
            0,
        )

        self.assertEqual(
            dashboard["operaciones_periodo"][
                "total_operaciones"
            ],
            0,
        )

        for indicador in (
            "estructura_comercial",
            "balance_creditos",
            "alertas_operativas",
        ):

            self.assertEqual(
                dashboard[indicador],
                dashboard_global[indicador],
            )

        # Periodo con actividad.
        hoy = timezone.localtime(self.ahora).date()

        dashboard = self.obtener_dashboard({
            "fecha_desde": hoy,
            "fecha_hasta": hoy,
        })

        self.assertEqual(
            dashboard["ingresos_periodo"][
                "total_pagos"
            ],
            2,
        )

        self.assertEqual(
            dashboard["operaciones_periodo"][
                "total_operaciones"
            ],
            3,
        )

    # DA-11
    def test_periodos_predefinidos(self):

        casos = (
            (
                "HOY",
                date(2026, 12, 5),
                date(2026, 12, 5),
            ),
            (
                "SEMANA",
                date(2026, 11, 30),
                date(2026, 12, 6),
            ),
            (
                "MES",
                date(2026, 12, 1),
                date(2026, 12, 31),
            ),
            (
                "ANIO",
                date(2026, 1, 1),
                date(2026, 12, 31),
            ),
        )

        with patch(
            "web.forms_comunes.timezone.localdate",
            return_value=date(2026, 12, 5),
        ):
            for periodo, desde, hasta in casos:

                with self.subTest(periodo=periodo):

                    formulario = DashboardAdminFiltroForm({
                        "periodo": periodo,
                    })

                    self.assertTrue(
                        formulario.is_valid(),
                        formulario.errors,
                    )

                    self.assertEqual(
                        formulario.cleaned_data[
                            "fecha_desde"
                        ],
                        desde,
                    )

                    self.assertEqual(
                        formulario.cleaned_data[
                            "fecha_hasta"
                        ],
                        hasta,
                    )

    # DA-12
    def test_filtros_invalidos_no_ejecutan_dashboard(self):

        self.client.force_login(self.admin)

        casos = (
            (
                {
                    "ciudad": self.ciudad1.pk,
                    "sector": self.sector3.pk,
                },
                "sector",
            ),
            (
                {
                    "periodo": "PERSONALIZADO",
                    "fecha_desde": "2026-12-31",
                    "fecha_hasta": "2026-12-01",
                },
                "fecha_hasta",
            ),
            (
                {
                    "periodo": "PERSONALIZADO",
                },
                "fecha_desde",
            ),
            (
                {
                    "periodo": "INVALIDO",
                },
                "periodo",
            ),
        )

        for datos, campo_error in casos:

            with self.subTest(datos=datos):

                with patch(
                    "web.views.consultar_dashboard"
                ) as consulta:

                    response = self.client.get(
                        reverse("web:inicio"),
                        datos,
                    )

                    self.assertEqual(
                        response.status_code,
                        200,
                    )

                    formulario = response.context[
                        "formulario_dashboard"
                    ]

                    self.assertIn(
                        campo_error,
                        formulario.errors,
                    )

                    self.assertIsNone(
                        response.context["dashboard"]
                    )

                    consulta.assert_not_called()

    # DA-13
    def test_alertas_sectores_sin_creditos(self):

        dashboard = self.obtener_dashboard()

        alertas = dashboard[
            "alertas_operativas"
        ]["creditos"]

        self.assertEqual(
            alertas["total_sectores_sin_creditos"],
            1,
        )

        self.assertEqual(
            alertas["total_sectores_saldo_negativo"],
            0,
        )

        self.assertEqual(
            alertas["sectores_sin_creditos"][0][
                "sector_id"
            ],
            self.sector2.pk,
        )

        self.assertEqual(
            alertas["sectores_sin_creditos"][0][
                "creditos_disponibles"
            ],
            0,
        )

    # DA-14
    def test_alertas_incidencias_procesamiento(self):

        ahora = timezone.now()

        casos = (
            ("DASH-INC-001", timedelta(hours=2)),
            (
                "DASH-INC-002",
                timedelta(hours=11, minutes=30),
            ),
            ("DASH-INC-003", timedelta(hours=12)),
        )

        pago_incidencias = self.crear_pago(
            codigo="TEST-DASH-INC",
            sector=self.sector1,
            creditos=10,
            reservados=3,
        )

        for codigo, antiguedad in casos:

            fecha_fin = ahora - antiguedad

            PaqueteImagen.objects.create(
                codigo_proceso=codigo,
                numero_paquete=1,
                unidad_venta=self.unidad1,
                pago=pago_incidencias,
                estado=PaqueteImagen.EstadoPaquete.ERROR,
                estado_credito=(
                    PaqueteImagen.EstadoCredito.RESERVADO
                ),
                fecha_creacion=(
                    fecha_fin - timedelta(minutes=5)
                ),
            )

            IntentoProcesamiento.objects.create(
                codigo_proceso=codigo,
                numero_intento=1,
                token_procesamiento=uuid4(),
                estado=IntentoProcesamiento.Estado.ERROR,
                fecha_creacion=(
                    fecha_fin - timedelta(minutes=5)
                ),
                fecha_inicio=(
                    fecha_fin - timedelta(minutes=5)
                ),
                fecha_fin=fecha_fin,
                tipo_error="Error de prueba",
            )

        # Incidencia irregular sin intento registrado.
        PaqueteImagen.objects.create(
            codigo_proceso="DASH-INC-004",
            numero_paquete=1,
            unidad_venta=self.unidad1,
            estado=PaqueteImagen.EstadoPaquete.ERROR,
            estado_credito=(
                PaqueteImagen.EstadoCredito.NUEVO
            ),
        )

        with patch(
            "web.services.consulta_dashboard.timezone.now",
            return_value=ahora,
        ):

            dashboard = self.obtener_dashboard()

        alertas = dashboard[
            "alertas_operativas"
        ]["incidencias"]

        self.assertEqual(
            alertas,
            {
                "total_incidencias": 4,
                "suspensiones_validas": 3,
                "suspensiones_vigentes": 2,
                "proximas_a_vencer": 1,
                "vencidas": 1,
                "incidencias_irregulares": 1,
            },
        )

    # DA-15
    def test_alertas_entregas_y_revision_global(self):

        ahora = timezone.now()

        IntentoEntrega.objects.create(
            codigo_proceso="DASH-OP-001",
            canal=IntentoEntrega.Canal.WHATSAPP,
            destinatario="526560000001",
            estado=IntentoEntrega.Estado.ERROR,
            clave_idempotencia="DASH-ENT-001",
        )

        IntentoEntrega.objects.create(
            codigo_proceso="DASH-OP-001",
            canal=IntentoEntrega.Canal.WHATSAPP,
            destinatario="526560000001",
            estado=IntentoEntrega.Estado.ENVIANDO,
            fecha_inicio_envio=(
                ahora - timedelta(minutes=30)
            ),
            clave_idempotencia="DASH-ENT-002",
        )

        IntentoEntrega.objects.create(
            codigo_proceso="DASH-OP-001",
            canal=IntentoEntrega.Canal.WHATSAPP,
            destinatario="526560000001",
            estado=IntentoEntrega.Estado.ENVIANDO,
            fecha_inicio_envio=None,
            clave_idempotencia="DASH-ENT-003",
        )

        # Intento sin operación asociada.
        IntentoEntrega.objects.create(
            codigo_proceso="DASH-INEXISTENTE",
            canal=IntentoEntrega.Canal.WHATSAPP,
            destinatario="526560000001",
            estado=IntentoEntrega.Estado.PENDIENTE,
            clave_idempotencia="DASH-ENT-004",
        )
        # Imagen con error de entrega.

        paquete = PaqueteImagen.objects.get(
            codigo_proceso="DASH-OP-001",
            numero_paquete=1,
        )

        fondo1 = Fondo.objects.create(
            codigo_fondo="DASH-FONDO-001",
            imagen="fondos/prueba1.jpg",
        )

        fondo2 = Fondo.objects.create(
            codigo_fondo="DASH-FONDO-002",
            imagen="fondos/prueba2.jpg",
        )

        imagen_error = Imagen.objects.create(
            paquete=paquete,
            fondo=fondo1,
            codigo_imagen="DASH-IMG-001",
            estado_proceso=Imagen.EstadoProceso.PROCESADA,
            seleccionada=True,
        )

        imagen_incierta = Imagen.objects.create(
            paquete=paquete,
            fondo=fondo2,
            codigo_imagen="DASH-IMG-002",
            estado_proceso=Imagen.EstadoProceso.PROCESADA,
            seleccionada=True,
        )

        intento_error = IntentoEntrega.objects.get(
            clave_idempotencia="DASH-ENT-001",
        )

        IntentoEntregaImagen.objects.create(
            intento=intento_error,
            imagen=imagen_error,
            estado=IntentoEntregaImagen.Estado.ERROR,
        )

        IntentoEntregaImagen.objects.create(
            intento=intento_error,
            imagen=imagen_incierta,
            estado=IntentoEntregaImagen.Estado.INCIERTA,
        )

        # Intento asociado a una imagen de otra operación.

        paquete_otro = PaqueteImagen.objects.get(
            codigo_proceso="DASH-OP-002",
            numero_paquete=1,
        )

        imagen_otra = Imagen.objects.create(
            paquete=paquete_otro,
            fondo=fondo1,
            codigo_imagen="DASH-IMG-003",
            estado_proceso=Imagen.EstadoProceso.PROCESADA,
            seleccionada=True,
        )

        intento_inconsistente = IntentoEntrega.objects.create(
            codigo_proceso="DASH-OP-001",
            canal=IntentoEntrega.Canal.WHATSAPP,
            destinatario="526560000001",
            estado=IntentoEntrega.Estado.PENDIENTE,
            clave_idempotencia="DASH-ENT-005",
        )

        IntentoEntregaImagen.objects.create(
            intento=intento_inconsistente,
            imagen=imagen_otra,
            estado=IntentoEntregaImagen.Estado.PENDIENTE,
        )

        dashboard = self.obtener_dashboard()

        alertas = dashboard["alertas_operativas"]

        self.assertEqual(
            alertas["entregas"]["intentos_imagenes_error"],
            1,
        )

        self.assertEqual(
            alertas["entregas"]["intentos_imagenes_inciertas"],
            1,
        )

        self.assertEqual(
            alertas["entregas"]["intentos_inconsistentes"],
            1,
        )

        self.assertEqual(
            alertas["entregas"]["intentos_error"],
            1,
        )

        self.assertEqual(
            alertas["entregas"]["intentos_sin_operacion"],
            1,
        )

        self.assertEqual(
            alertas["entregas_pendientes_revision"],
            {
                "total": 2,
                "tiempo_excedido": 1,
                "sin_fecha_inicio": 1,
            },
        )

        # Las entregas pertenecen a otra Ciudad.
        dashboard = self.obtener_dashboard({
            "ciudad": self.ciudad2,
        })

        alertas = dashboard["alertas_operativas"]

        # Las alertas operativas respetan el filtro geográfico.
        self.assertEqual(
            alertas["entregas"]["intentos_error"],
            0,
        )

        self.assertEqual(
            alertas["entregas"]["intentos_imagenes_error"],
            0,
        )

        self.assertEqual(
            alertas["entregas"]["intentos_imagenes_inciertas"],
            0,
        )

        # Las alertas de integridad permanecen globales.
        self.assertEqual(
            alertas["entregas"]["intentos_inconsistentes"],
            1,
        )

        self.assertEqual(
            alertas["entregas"]["intentos_sin_operacion"],
            1,
        )

        # La revisión administrativa permanece global.
        self.assertEqual(
            alertas["entregas_pendientes_revision"]["total"],
            2,
        )
