from datetime import date, datetime, time, timedelta
from datetime import timezone as dt_timezone
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from web.forms_pago_manual import PagoManualForm
from web.models import Ciudad, Estado, Pago, Precio, Sector
from web.services.pagos import obtener_precio_aplicable


class ConsultaPagosTests(TestCase):

    @classmethod
    def setUpTestData(cls):

        User = get_user_model()

        cls.admin = User.objects.create_superuser(
            username="admin_consulta",
            password="Prueba123",
        )

        cls.otro_admin = User.objects.create_superuser(
            username="otro_admin_consulta",
            password="Prueba123",
        )

        cls.usuario = User.objects.create_user(
            username="usuario_consulta",
            password="Prueba123",
        )

        cls.staff = User.objects.create_user(
            username="staff_consulta",
            password="Prueba123",
            is_staff=True,
        )

        cls.estado = Estado.objects.create(
            nombre="Chihuahua",
            abreviacion="CHIH",
        )

        cls.ciudad = Ciudad.objects.create(
            codigo_ciudad="000001",
            nombre="Ciudad Juárez",
            estado=cls.estado,
        )

        cls.otra_ciudad = Ciudad.objects.create(
            codigo_ciudad="000002",
            nombre="Chihuahua",
            estado=cls.estado,
        )

        cls.sector = Sector.objects.create(
            codigo_sector="000001001",
            ciudad=cls.ciudad,
            nombre="Sector Norte",
            representante="Representante Norte",
            telefono1="6561111111",
        )

        cls.otro_sector = Sector.objects.create(
            codigo_sector="000002001",
            ciudad=cls.otra_ciudad,
            nombre="Sector Centro",
            representante="Representante Centro",
            telefono1="6141111111",
        )

        cls.hoy = timezone.localdate()

        cls.pago_real = cls.crear_pago(
            codigo="MAN-CONSULTA-001",
            sector=cls.sector,
            forma=Pago.FormaPago.TRANSFERENCIA,
            referencia="SPEI-CONSULTA-001",
            usados=25,
            reservados=5,
        )

        cls.pago_efectivo = cls.crear_pago(
            codigo="MAN-CONSULTA-002",
            sector=cls.otro_sector,
            forma=Pago.FormaPago.EFECTIVO,
            fecha=cls.hoy - timedelta(days=5),
        )

        cls.pago_prueba = cls.crear_pago(
            codigo="TEST-CONSULTA-001",
            sector=cls.sector,
        )

        cls.pago_anterior = cls.crear_pago(
            codigo="ANTERIOR-001",
            sector=cls.sector,
        )

    @classmethod
    def crear_pago(
        cls,
        *,
        codigo,
        sector,
        forma=None,
        referencia=None,
        fecha=None,
        usados=0,
        reservados=0,
    ):

        fecha = fecha or cls.hoy

        anio, semana, _ = fecha.isocalendar()

        es_prueba = codigo.startswith("TEST-")

        precio = (
            Decimal("0.01")
            if es_prueba
            else Decimal("10.00")
        )

        return Pago.objects.create(
            codigo_pago=codigo,
            sector=sector,
            anio=anio,
            semana=semana,
            fecha_pago=timezone.make_aware(
                datetime.combine(fecha, time.min)
            ),
            importe_pagado=precio * 100,
            precio_unitario=precio,
            paquetes_pagados=100,
            creditos_usados=usados,
            creditos_reservados=reservados,
            pago_consumido=False,
            forma_pago=forma,
            referencia_pago=referencia,
            registrado_por=cls.admin if forma else None,
            fecha_registro=timezone.now() if forma else None,
            clave_idempotencia=uuid4() if forma else None,
        )

    def setUp(self):

        self.client.force_login(self.admin)

        self.url_lista = reverse("web:pagos_lista")

    def url_detalle(self, pago):

        return reverse(
            "web:pago_detalle",
            kwargs={"pago_id": pago.pk},
        )

    def obtener_ids(self, response):

        self.assertEqual(response.status_code, 200)

        return {
            pago.pk
            for pago in response.context["pagina"]
        }

    # --------------------------------------------------
    # Permisos
    # --------------------------------------------------

    def test_administrador_puede_consultar(self):

        response = self.client.get(self.url_lista)

        self.assertEqual(response.status_code, 200)

        self.assertTemplateUsed(
            response,
            "web/pagos_lista.html",
        )

    def test_usuario_anonimo_no_puede_consultar(self):

        self.client.logout()

        for url in (
            self.url_lista,
            self.url_detalle(self.pago_real),
        ):
            with self.subTest(url=url):

                response = self.client.get(url)

                self.assertEqual(response.status_code, 302)

    def test_usuario_normal_no_puede_consultar(self):

        self.client.force_login(self.usuario)

        for url in (
            self.url_lista,
            self.url_detalle(self.pago_real),
        ):
            with self.subTest(url=url):

                response = self.client.get(url)

                self.assertEqual(response.status_code, 403)

    def test_staff_sin_superusuario_puede_consultar(self):

        self.client.force_login(self.staff)

        for url in (
            self.url_lista,
            self.url_detalle(self.pago_real),
        ):
            with self.subTest(url=url):

                response = self.client.get(url)

                self.assertEqual(response.status_code, 200)

    def test_otro_administrador_puede_ver_detalle(self):

        self.client.force_login(self.otro_admin)

        response = self.client.get(
            self.url_detalle(self.pago_real)
        )

        self.assertEqual(response.status_code, 200)

    # --------------------------------------------------
    # Clasificación de pagos
    # --------------------------------------------------

    def test_consulta_predeterminada_solo_pagos_reales(self):

        response = self.client.get(self.url_lista)

        self.assertEqual(
            self.obtener_ids(response),
            {
                self.pago_real.pk,
                self.pago_efectivo.pk,
            },
        )

    def test_consulta_recargas_prueba(self):

        response = self.client.get(
            self.url_lista,
            {"tipo_registro": "PRUEBA"},
        )

        self.assertEqual(
            self.obtener_ids(response),
            {self.pago_prueba.pk},
        )

        self.assertContains(response, "Simulado")

    def test_consulta_registros_anteriores(self):

        response = self.client.get(
            self.url_lista,
            {"tipo_registro": "ANTERIORES"},
        )

        self.assertEqual(
            self.obtener_ids(response),
            {self.pago_anterior.pk},
        )

    def test_consulta_todos_los_registros(self):

        response = self.client.get(
            self.url_lista,
            {"tipo_registro": "TODOS"},
        )

        self.assertEqual(
            self.obtener_ids(response),
            {
                self.pago_real.pk,
                self.pago_efectivo.pk,
                self.pago_prueba.pk,
                self.pago_anterior.pk,
            },
        )

    def test_pago_cancelado_no_aparece_en_reales(self):

        Pago.objects.filter(
            pk=self.pago_efectivo.pk
        ).update(
            cancelado=True,
            fecha_cancelacion=timezone.now(),
            cancelado_por=self.admin,
            motivo_cancelacion="Prueba de consulta",
        )

        response = self.client.get(self.url_lista)

        self.assertEqual(
            self.obtener_ids(response),
            {self.pago_real.pk},
        )

        response = self.client.get(
            self.url_lista,
            {"tipo_registro": "TODOS"},
        )

        self.assertIn(
            self.pago_efectivo.pk,
            self.obtener_ids(response),
        )

    # --------------------------------------------------
    # Filtros
    # --------------------------------------------------

    def test_filtro_ciudad(self):

        response = self.client.get(
            self.url_lista,
            {"ciudad": self.ciudad.pk},
        )

        self.assertEqual(
            self.obtener_ids(response),
            {self.pago_real.pk},
        )

    def test_filtro_sector(self):

        response = self.client.get(
            self.url_lista,
            {"sector": self.otro_sector.pk},
        )

        self.assertEqual(
            self.obtener_ids(response),
            {self.pago_efectivo.pk},
        )

    def test_filtro_forma_pago(self):

        response = self.client.get(
            self.url_lista,
            {"forma_pago": Pago.FormaPago.EFECTIVO},
        )

        self.assertEqual(
            self.obtener_ids(response),
            {self.pago_efectivo.pk},
        )

    def test_filtro_rango_fechas_inclusivo(self):

        response = self.client.get(
            self.url_lista,
            {
                "fecha_desde": self.hoy.isoformat(),
                "fecha_hasta": self.hoy.isoformat(),
            },
        )

        self.assertEqual(
            self.obtener_ids(response),
            {self.pago_real.pk},
        )

    def test_filtros_combinados(self):

        response = self.client.get(
            self.url_lista,
            {
                "ciudad": self.ciudad.pk,
                "sector": self.sector.pk,
                "forma_pago": Pago.FormaPago.TRANSFERENCIA,
                "fecha_desde": self.hoy.isoformat(),
                "fecha_hasta": self.hoy.isoformat(),
                "q": "CONSULTA-001",
            },
        )

        self.assertEqual(
            self.obtener_ids(response),
            {self.pago_real.pk},
        )

    def test_busqueda_por_codigo(self):

        response = self.client.get(
            self.url_lista,
            {"q": "man-consulta-001"},
        )

        self.assertEqual(
            self.obtener_ids(response),
            {self.pago_real.pk},
        )

    def test_busqueda_por_referencia(self):

        response = self.client.get(
            self.url_lista,
            {"q": "spei-consulta-001"},
        )

        self.assertEqual(
            self.obtener_ids(response),
            {self.pago_real.pk},
        )

    def test_sector_no_pertenece_a_ciudad(self):

        response = self.client.get(
            self.url_lista,
            {
                "ciudad": self.ciudad.pk,
                "sector": self.otro_sector.pk,
            },
        )

        self.assertIn(
            "sector",
            response.context["form"].errors,
        )

        self.assertEqual(
            self.obtener_ids(response),
            set(),
        )

    def test_rango_fechas_invalido(self):

        response = self.client.get(
            self.url_lista,
            {
                "fecha_desde": self.hoy.isoformat(),
                "fecha_hasta": (
                    self.hoy - timedelta(days=1)
                ).isoformat(),
            },
        )

        self.assertIn(
            "fecha_hasta",
            response.context["form"].errors,
        )

        self.assertEqual(
            self.obtener_ids(response),
            set(),
        )

    def test_tipo_registro_invalido(self):

        response = self.client.get(
            self.url_lista,
            {"tipo_registro": "INVALIDO"},
        )

        self.assertIn(
            "tipo_registro",
            response.context["form"].errors,
        )

        self.assertEqual(
            self.obtener_ids(response),
            set(),
        )

    def test_busqueda_sin_resultados(self):

        response = self.client.get(
            self.url_lista,
            {"q": "NO-EXISTE"},
        )

        self.assertEqual(
            self.obtener_ids(response),
            set(),
        )

        self.assertContains(
            response,
            "No se encontraron pagos.",
        )

    # --------------------------------------------------
    # Detalle
    # --------------------------------------------------

    def test_detalle_creditos_del_pago(self):

        response = self.client.get(
            self.url_detalle(self.pago_real)
        )

        self.assertEqual(response.status_code, 200)

        self.assertTemplateUsed(
            response,
            "web/pago_detalle.html",
        )

        pago = response.context["pago"]

        self.assertEqual(pago.paquetes_pagados, 100)
        self.assertEqual(pago.creditos_usados, 25)
        self.assertEqual(pago.creditos_reservados, 5)

        self.assertEqual(
            response.context["creditos_disponibles"],
            70,
        )

        self.assertContains(
            response,
            "SPEI-CONSULTA-001",
        )

    def test_detalle_recarga_prueba(self):

        response = self.client.get(
            self.url_detalle(self.pago_prueba)
        )

        self.assertContains(
            response,
            "Recarga de prueba.",
        )

        self.assertEqual(
            response.context["pago"].tipo_registro,
            "PRUEBA",
        )

    def test_detalle_registro_anterior(self):

        response = self.client.get(
            self.url_detalle(self.pago_anterior)
        )

        self.assertEqual(
            response.context["pago"].tipo_registro,
            "ANTERIOR",
        )

    def test_detalle_inexistente(self):

        response = self.client.get(
            reverse(
                "web:pago_detalle",
                kwargs={"pago_id": 999999999},
            )
        )

        self.assertEqual(response.status_code, 404)

    # --------------------------------------------------
    # Paginación e integridad
    # --------------------------------------------------

    def test_paginacion_conserva_filtros(self):

        for numero in range(26):

            self.crear_pago(
                codigo=f"MAN-PAGINA-{numero:03d}",
                sector=self.sector,
                forma=Pago.FormaPago.EFECTIVO,
            )

        filtros = {
            "sector": self.sector.pk,
            "tipo_registro": "REALES",
        }

        primera = self.client.get(
            self.url_lista,
            filtros,
        )

        segunda = self.client.get(
            self.url_lista,
            {**filtros, "page": 2},
        )

        ids_primera = self.obtener_ids(primera)
        ids_segunda = self.obtener_ids(segunda)

        self.assertEqual(len(ids_primera), 25)
        self.assertEqual(len(ids_segunda), 2)

        self.assertFalse(
            ids_primera.intersection(ids_segunda)
        )

        self.assertEqual(
            primera.context["total_registros"],
            27,
        )

        self.assertIn(
            f"sector={self.sector.pk}",
            segunda.context["parametros"],
        )

    def test_consulta_no_modifica_pagos(self):

        antes = list(
            Pago.objects.order_by("pk").values()
        )

        self.client.get(
            self.url_lista,
            {"tipo_registro": "TODOS"},
        )

        self.client.get(
            self.url_detalle(self.pago_real)
        )

        despues = list(
            Pago.objects.order_by("pk").values()
        )

        self.assertEqual(antes, despues)

    def test_consulta_no_permite_post(self):

        for url in (
            self.url_lista,
            self.url_detalle(self.pago_real),
        ):
            with self.subTest(url=url):

                response = self.client.post(url)

                self.assertEqual(response.status_code, 405)

class PrecioAdminTests(TestCase):

    @classmethod
    def setUpTestData(cls):

        User = get_user_model()

        cls.admin = User.objects.create_superuser(
            username="admin_precios",
            password="Prueba123",
        )

        cls.staff = User.objects.create_user(
            username="staff_precios",
            password="Prueba123",
            is_staff=True,
        )

        cls.precio = Precio.objects.create(
            fecha_inicio=timezone.localdate(),
            precio_vigente=Decimal("10.00"),
        )

    def setUp(self):

        self.client.force_login(self.admin)

        self.url_lista = reverse(
            "admin:web_precio_changelist"
        )

        self.url_agregar = reverse(
            "admin:web_precio_add"
        )

        self.url_cambiar = reverse(
            "admin:web_precio_change",
            args=[self.precio.pk],
        )

        self.url_eliminar = reverse(
            "admin:web_precio_delete",
            args=[self.precio.pk],
        )

    def test_admin_puede_consultar_precios(self):

        response = self.client.get(self.url_lista)

        self.assertEqual(response.status_code, 200)

    def test_admin_puede_registrar_precio_futuro(self):

        fecha = timezone.localdate() + timedelta(days=30)

        response = self.client.post(
            self.url_agregar,
            {
                "fecha_inicio": fecha.isoformat(),
                "precio_vigente": "12.00",
                "_save": "Guardar",
            },
        )

        self.assertEqual(response.status_code, 302)

        self.assertTrue(
            Precio.objects.filter(
                fecha_inicio=fecha,
                precio_vigente=Decimal("12.00"),
            ).exists()
        )

    def test_no_permite_fecha_duplicada(self):

        response = self.client.post(
            self.url_agregar,
            {
                "fecha_inicio": (
                    self.precio.fecha_inicio.isoformat()
                ),
                "precio_vigente": "12.00",
                "_save": "Guardar",
            },
        )

        self.assertEqual(response.status_code, 200)

        self.assertEqual(Precio.objects.count(), 1)

    def test_no_permite_precio_cero(self):

        fecha = timezone.localdate() + timedelta(days=1)

        response = self.client.post(
            self.url_agregar,
            {
                "fecha_inicio": fecha.isoformat(),
                "precio_vigente": "0.00",
                "_save": "Guardar",
            },
        )

        self.assertEqual(response.status_code, 200)

        self.assertEqual(Precio.objects.count(), 1)

    def test_no_permite_modificar_precio(self):

        response = self.client.post(
            self.url_cambiar,
            {
                "fecha_inicio": (
                    self.precio.fecha_inicio.isoformat()
                ),
                "precio_vigente": "20.00",
                "_save": "Guardar",
            },
        )

        self.assertEqual(response.status_code, 403)

        self.precio.refresh_from_db()

        self.assertEqual(
            self.precio.precio_vigente,
            Decimal("10.00"),
        )

    def test_no_permite_eliminar_precio(self):

        response = self.client.post(
            self.url_eliminar,
            {"post": "yes"},
        )

        self.assertEqual(response.status_code, 403)

        self.assertTrue(
            Precio.objects.filter(
                pk=self.precio.pk
            ).exists()
        )

    def test_staff_no_puede_administrar_precios(self):

        self.client.force_login(self.staff)

        for url in (
            self.url_lista,
            self.url_agregar,
            self.url_cambiar,
            self.url_eliminar,
        ):
            with self.subTest(url=url):

                response = self.client.get(url)

                self.assertRedirects(
                    response,
                    f"/admin/login/?next={url}",
                    status_code=302,
                    fetch_redirect_response=False,
                )


class ZonaHorariaPagosTests(TestCase):

    def test_configuracion_zona_horaria(self):

        from django.conf import settings

        self.assertEqual(
            settings.TIME_ZONE,
            "America/Ciudad_Juarez",
        )

        self.assertTrue(settings.USE_TZ)

    def test_fecha_local_antes_de_medianoche(self):

        instante_utc = datetime(
            2026, 11, 27, 6, 5,
            tzinfo=dt_timezone.utc,
        )

        with timezone.override(
            ZoneInfo("America/Ciudad_Juarez")
        ):

            with patch(
                "django.utils.timezone.now",
                return_value=instante_utc,
            ):

                self.assertEqual(
                    timezone.localdate(),
                    date(2026, 11, 26),
                )

    def test_fecha_predeterminada_captura_es_local(self):

        instante_utc = datetime(
            2026, 11, 27, 6, 5,
            tzinfo=dt_timezone.utc,
        )

        with timezone.override(
            ZoneInfo("America/Ciudad_Juarez")
        ):

            with patch(
                "django.utils.timezone.now",
                return_value=instante_utc,
            ):

                formulario = PagoManualForm()

                self.assertEqual(
                    formulario["fecha_pago"].value(),
                    date(2026, 11, 26),
                )

    def test_precio_aplicable_usa_fecha_local(self):

        Precio.objects.create(
            fecha_inicio=date(2026, 11, 26),
            precio_vigente=Decimal("10.00"),
        )

        Precio.objects.create(
            fecha_inicio=date(2026, 11, 27),
            precio_vigente=Decimal("12.00"),
        )

        instante_utc = datetime(
            2026, 11, 27, 6, 5,
            tzinfo=dt_timezone.utc,
        )

        with timezone.override(
            ZoneInfo("America/Ciudad_Juarez")
        ):

            with patch(
                "django.utils.timezone.now",
                return_value=instante_utc,
            ):

                precio = obtener_precio_aplicable(
                    timezone.localdate()
                )

                self.assertEqual(
                    precio,
                    Decimal("10.00"),
                )

    def test_medianoche_local_guardada_en_utc(self):

        fecha = date(2026, 11, 26)

        with timezone.override(
            ZoneInfo("America/Ciudad_Juarez")
        ):

            fecha_local = timezone.make_aware(
                datetime.combine(fecha, time.min)
            )

            fecha_utc = fecha_local.astimezone(
                dt_timezone.utc
            )

            self.assertEqual(
                fecha_utc,
                datetime(
                    2026, 11, 26, 7, 0,
                    tzinfo=dt_timezone.utc,
                ),
            )
