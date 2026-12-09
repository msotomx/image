import time

from unittest.mock import patch
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from web.models import Ciudad, Estado, Pago, Precio, Sector

from web.services.creditos import obtener_creditos_disponibles

from web.views_pagos import (
    SESION_PAGOS,
    VIGENCIA_CONFIRMACION,
)


class PagoManualInterfazTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()

        cls.admin = User.objects.create_superuser(
            username="admin_manual",
            email="admin@example.com",
            password="Prueba123!",
        )

        cls.otro_admin = User.objects.create_superuser(
            username="otro_admin",
            email="otro@example.com",
            password="Prueba123!",
        )

        cls.usuario = User.objects.create_user(
            username="usuario_manual",
            password="Prueba123!",
        )

        cls.staff = User.objects.create_user(
            username="staff_manual",
            password="Prueba123!",
            is_staff=True,
        )

        cls.estado = Estado.objects.create(
            nombre="Chihuahua",
            abreviacion="CHIH",
        )

        cls.ciudad = Ciudad.objects.create(
            codigo_ciudad="000001",
            estado=cls.estado,
            nombre="Ciudad Juárez",
        )

        cls.otra_ciudad = Ciudad.objects.create(
            codigo_ciudad="000002",
            estado=cls.estado,
            nombre="Chihuahua",
        )

        cls.sector = Sector.objects.create(
            ciudad=cls.ciudad,
            codigo_sector="000001001",
            nombre="Sector Norte",
            representante="Representante Norte",
            telefono1="6560000001",
        )

        cls.otro_sector = Sector.objects.create(
            ciudad=cls.otra_ciudad,
            codigo_sector="000002001",
            nombre="Sector Centro",
            representante="Representante Centro",
            telefono1="6140000001",
        )

        cls.hoy = timezone.localdate()

        cls.precio = Precio.objects.create(
            fecha_inicio=cls.hoy - timedelta(days=10),
            precio_vigente=Decimal("10.00"),
        )

    def setUp(self):
        self.client.force_login(self.admin)

        self.url_inicio = reverse("web:inicio")

        self.url_captura = reverse(
            "web:pago_manual_captura"
        )

    def datos_captura(self, **cambios):
        datos = {
            "ciudad": self.ciudad.pk,
            "sector": self.sector.pk,
            "fecha_pago": self.hoy.isoformat(),
            "forma_pago": Pago.FormaPago.TRANSFERENCIA,
            "importe_pagado": "1000.00",
            "referencia_pago": "SPEI-001",
            "observaciones": "Pago verificado",
        }

        datos.update(cambios)

        return datos

    def preparar_pago(self, **cambios):
        respuesta = self.client.post(
            self.url_captura,
            self.datos_captura(**cambios),
        )

        self.assertEqual(respuesta.status_code, 302)

        return respuesta.url

    def obtener_token_confirmacion(self, url):

        respuesta = self.client.get(url)

        self.assertEqual(
            respuesta.status_code,
            200,
        )

        token = respuesta.context["token_confirmacion"]

        self.assertTrue(token)

        return token

    def confirmar_pago(self, url, **cambios):

        datos = {
            "pago_confirmado": "on",
        }

        datos.update(cambios)

        if "token_confirmacion" not in datos:

            datos["token_confirmacion"] = (
                self.obtener_token_confirmacion(url)
            )

        return self.client.post(url, datos)

    def url_confirmacion(self, clave):
        return reverse(
            "web:pago_manual_confirmacion",
            kwargs={"clave": clave},
        )

    def url_resultado(self, clave):
        return reverse(
            "web:pago_manual_resultado",
            kwargs={"clave": clave},
        )

    # ==================================================
    # NAVEGACION Y PERMISOS
    # ==================================================

    def test_acceso_desde_inicio(self):
        respuesta = self.client.get(self.url_inicio)

        self.assertEqual(respuesta.status_code, 200)

        self.assertContains(
            respuesta,
            "Pagos y créditos",
        )

        self.assertContains(
            respuesta,
            "Registrar pago manual",
        )

        self.assertContains(
            respuesta,
            self.url_captura,
        )

    def test_menu_oculto_para_usuarios_no_autorizados(self):
        for usuario in [self.usuario, self.staff]:

            with self.subTest(usuario=usuario.username):
                self.client.force_login(usuario)

                respuesta = self.client.get(
                    self.url_inicio
                )

                self.assertEqual(
                    respuesta.status_code,
                    200,
                )

                self.assertNotContains(
                    respuesta,
                    self.url_captura,
                )

    def test_usuario_anonimo_requiere_autenticacion(self):
        self.client.logout()

        clave = uuid4()

        urls = [
            self.url_captura,
            self.url_confirmacion(clave),
            self.url_resultado(clave),
        ]

        for url in urls:
            with self.subTest(url=url):
                respuesta = self.client.get(url)

                self.assertEqual(
                    respuesta.status_code,
                    302,
                )

                self.assertIn(
                    "next=",
                    respuesta.url,
                )

    def test_acceso_denegado_para_usuarios_no_autorizados(self):
        clave = uuid4()

        urls = [
            self.url_captura,
            self.url_confirmacion(clave),
            self.url_resultado(clave),
        ]

        for usuario in [self.usuario, self.staff]:

            self.client.force_login(usuario)

            for url in urls:

                with self.subTest(
                    usuario=usuario.username,
                    url=url,
                ):
                    respuesta = self.client.get(url)

                    self.assertEqual(
                        respuesta.status_code,
                        403,
                    )

            respuesta = self.client.post(
                self.url_captura,
                self.datos_captura(),
            )

            self.assertEqual(
                respuesta.status_code,
                403,
            )

            respuesta = self.client.post(
                self.url_confirmacion(clave),
                {"pago_confirmado": "on"},
            )

            self.assertEqual(
                respuesta.status_code,
                403,
            )

        self.assertEqual(Pago.objects.count(), 0)

    # ==================================================
    # CAPTURA Y VALIDACIONES
    # ==================================================

    def test_pantalla_captura(self):
        respuesta = self.client.get(
            self.url_captura
        )

        self.assertEqual(respuesta.status_code, 200)

        self.assertTemplateUsed(
            respuesta,
            "web/pago_manual_captura.html",
        )

        self.assertContains(
            respuesta,
            "Registrar pago manual",
        )

        self.assertEqual(
            respuesta.context["form"]["fecha_pago"].value(),
            self.hoy,
        )

        self.assertContains(
            respuesta,
            'id="datos-sectores"',
        )

    def test_sector_debe_pertenecer_a_ciudad(self):
        respuesta = self.client.post(
            self.url_captura,
            self.datos_captura(
                sector=self.otro_sector.pk,
            ),
        )

        self.assertEqual(respuesta.status_code, 200)

        self.assertFormError(
            respuesta.context["form"],
            "sector",
            "El Sector no pertenece a la ciudad seleccionada.",
        )

        self.assertEqual(Pago.objects.count(), 0)

    def test_captura_rechaza_datos_invalidos(self):
        casos = [
            {
                "importe_pagado": "0.00",
            },
            {
                "importe_pagado": "1005.00",
            },
            {
                "referencia_pago": "",
            },
            {
                "forma_pago": "INVALIDA",
            },
            {
                "fecha_pago": (
                    self.hoy + timedelta(days=1)
                ).isoformat(),
            },
            {
                "sector": 999999,
            },
        ]

        for cambios in casos:

            with self.subTest(cambios=cambios):

                respuesta = self.client.post(
                    self.url_captura,
                    self.datos_captura(**cambios),
                )

                self.assertEqual(
                    respuesta.status_code,
                    200,
                )

                self.assertTrue(
                    respuesta.context["form"].errors
                )

        self.assertEqual(Pago.objects.count(), 0)

        self.assertFalse(
            self.client.session.get(
                SESION_PAGOS,
                {},
            )
        )

    def test_preparacion_no_registra_pago(self):
        url = self.preparar_pago()

        self.assertEqual(Pago.objects.count(), 0)

        respuesta = self.client.get(url)

        self.assertEqual(respuesta.status_code, 200)

        self.assertTemplateUsed(
            respuesta,
            "web/pago_manual_confirmacion.html",
        )

        preparado = respuesta.context["preparado"]

        self.assertEqual(
            preparado.precio_unitario,
            Decimal("10.00"),
        )

        self.assertEqual(
            preparado.cantidad_creditos,
            100,
        )

        self.assertEqual(
            preparado.saldo_estimado,
            100,
        )

        self.assertEqual(
            obtener_creditos_disponibles(
                self.sector.pk
            ),
            0,
        )

        self.assertEqual(
            len(
                self.client.session[SESION_PAGOS]
            ),
            1,
        )

    # ==================================================
    # CONFIRMACION Y REGISTRO
    # ==================================================

    def test_confirmacion_requiere_aceptacion_explicita(self):

        url = self.preparar_pago()

        token = self.obtener_token_confirmacion(url)

        respuesta = self.client.post(
            url,
            {
                "token_confirmacion": token,
            },
        )

        self.assertEqual(respuesta.status_code, 200)

        self.assertIn(
            "pago_confirmado",
            respuesta.context["form"].errors,
        )

        self.assertEqual(Pago.objects.count(), 0)

    def test_registro_y_pantalla_resultado(self):
        url = self.preparar_pago()

        respuesta = self.confirmar_pago(url)

        self.assertEqual(respuesta.status_code, 302)

        pago = Pago.objects.get()

        self.assertEqual(
            pago.registrado_por_id,
            self.admin.pk,
        )

        self.assertEqual(
            pago.paquetes_pagados,
            100,
        )

        self.assertEqual(
            pago.importe_pagado,
            Decimal("1000.00"),
        )

        self.assertEqual(
            pago.referencia_pago,
            "SPEI-001",
        )

        self.assertRedirects(
            respuesta,
            self.url_resultado(
                pago.clave_idempotencia
            ),
        )

        resultado = self.client.get(
            respuesta.url
        )

        self.assertTemplateUsed(
            resultado,
            "web/pago_manual_resultado.html",
        )

        self.assertContains(
            resultado,
            "Pago registrado correctamente",
        )

        self.assertContains(
            resultado,
            pago.codigo_pago,
        )

        self.assertEqual(
            resultado.context["saldo_disponible"],
            100,
        )

    def test_confirmacion_ignora_datos_financieros_manipulados(self):
        url = self.preparar_pago()

        respuesta = self.confirmar_pago(
            url,
            sector_id=self.otro_sector.pk,
            sector=self.otro_sector.pk,
            importe_pagado="1.00",
            precio_unitario="0.01",
            cantidad_creditos=999999,
            paquetes_pagados=999999,
            referencia_pago="REFERENCIA-ALTERADA",
            registrado_por=self.usuario.pk,
        )

        self.assertEqual(respuesta.status_code, 302)

        pago = Pago.objects.get()

        self.assertEqual(
            pago.sector_id,
            self.sector.pk,
        )

        self.assertEqual(
            pago.importe_pagado,
            Decimal("1000.00"),
        )

        self.assertEqual(
            pago.precio_unitario,
            Decimal("10.00"),
        )

        self.assertEqual(
            pago.paquetes_pagados,
            100,
        )

        self.assertEqual(
            pago.referencia_pago,
            "SPEI-001",
        )

        self.assertEqual(
            pago.registrado_por_id,
            self.admin.pk,
        )

    def test_reenvio_confirmacion_no_duplica_pago(self):

        url = self.preparar_pago()

        token = self.obtener_token_confirmacion(url)

        primera = self.confirmar_pago(
            url,
            token_confirmacion=token,
        )

        segunda = self.confirmar_pago(
            url,
            token_confirmacion=token,
        )

        self.assertEqual(primera.status_code, 302)
        self.assertEqual(segunda.status_code, 302)

        self.assertEqual(
            primera.url,
            segunda.url,
        )

        self.assertEqual(Pago.objects.count(), 1)

        self.assertEqual(
            obtener_creditos_disponibles(
                self.sector.pk
            ),
            100,
        )

        self.assertRedirects(
            self.client.get(url),
            primera.url,
        )

        self.assertFalse(
            self.client.session.get(
                SESION_PAGOS,
                {},
            )
        )

    def test_clave_inexistente_no_registra_pago(self):
        url = self.url_confirmacion(uuid4())

        for metodo in [
            self.client.get,
            self.client.post,
        ]:

            with self.subTest(metodo=metodo.__name__):

                respuesta = metodo(url)

                self.assertRedirects(
                    respuesta,
                    self.url_captura,
                )

        self.assertEqual(Pago.objects.count(), 0)

    def test_preparacion_no_disponible_para_otro_administrador(self):
        url = self.preparar_pago()

        otro_cliente = Client()

        otro_cliente.force_login(
            self.otro_admin
        )

        respuesta = otro_cliente.post(
            url,
            {"pago_confirmado": "on"},
        )

        self.assertRedirects(
            respuesta,
            self.url_captura,
        )

        self.assertEqual(Pago.objects.count(), 0)

    # ==================================================
    # CAMBIOS ENTRE CAPTURA Y CONFIRMACION
    # ==================================================

    def test_cambio_precio_exige_nueva_confirmacion(self):
        url = self.preparar_pago()

        Precio.objects.filter(
            pk=self.precio.pk
        ).update(
            precio_vigente=Decimal("20.00")
        )

        respuesta = self.confirmar_pago(url)

        self.assertRedirects(
            respuesta,
            url,
        )

        self.assertEqual(Pago.objects.count(), 0)

        confirmacion = self.client.get(url)

        preparado = confirmacion.context[
            "preparado"
        ]

        self.assertEqual(
            preparado.precio_unitario,
            Decimal("20.00"),
        )

        self.assertEqual(
            preparado.cantidad_creditos,
            50,
        )

        respuesta = self.confirmar_pago(url)

        self.assertEqual(respuesta.status_code, 302)

        pago = Pago.objects.get()

        self.assertEqual(
            pago.paquetes_pagados,
            50,
        )

    def test_referencia_duplicada_entre_preparaciones(self):
        primera_url = self.preparar_pago()

        segunda_url = self.preparar_pago(
            ciudad=self.otra_ciudad.pk,
            sector=self.otro_sector.pk,
        )

        respuesta = self.confirmar_pago(
            primera_url
        )

        self.assertEqual(respuesta.status_code, 302)

        respuesta = self.confirmar_pago(
            segunda_url
        )

        self.assertEqual(respuesta.status_code, 200)

        self.assertContains(
            respuesta,
            "Ya existe un pago con esta referencia.",
        )

        self.assertEqual(Pago.objects.count(), 1)

        self.assertEqual(
            obtener_creditos_disponibles(
                self.otro_sector.pk
            ),
            0,
        )

    # ==================================================
    # PAGOS EN EFECTIVO
    # ==================================================

    def test_efectivo_requiere_confirmacion_adicional(self):
        datos = {
            "forma_pago": Pago.FormaPago.EFECTIVO,
            "referencia_pago": "",
        }

        primera_url = self.preparar_pago(**datos)

        respuesta = self.confirmar_pago(
            primera_url
        )

        self.assertEqual(respuesta.status_code, 302)

        segunda_url = self.preparar_pago(**datos)

        confirmacion = self.client.get(
            segunda_url
        )

        self.assertContains(
            confirmacion,
            "Posible pago duplicado",
        )

        self.assertTrue(
            confirmacion.context[
                "requiere_efectivo"
            ]
        )

        respuesta = self.confirmar_pago(
            segunda_url
        )

        self.assertEqual(respuesta.status_code, 200)

        self.assertIn(
            "confirmar_coincidencia_efectivo",
            respuesta.context["form"].errors,
        )

        self.assertEqual(Pago.objects.count(), 1)

        respuesta = self.confirmar_pago(
            segunda_url,
            confirmar_coincidencia_efectivo="on",
        )

        self.assertEqual(respuesta.status_code, 302)

        self.assertEqual(Pago.objects.count(), 2)

        self.assertEqual(
            obtener_creditos_disponibles(
                self.sector.pk
            ),
            200,
        )

    def test_nueva_coincidencia_efectivo_actualiza_confirmacion(self):
        datos = {
            "forma_pago": Pago.FormaPago.EFECTIVO,
            "referencia_pago": "",
        }

        primera_url = self.preparar_pago(**datos)
        segunda_url = self.preparar_pago(**datos)

        respuesta = self.confirmar_pago(
            primera_url
        )

        self.assertEqual(respuesta.status_code, 302)

        respuesta = self.confirmar_pago(
            segunda_url
        )

        self.assertRedirects(
            respuesta,
            segunda_url,
        )

        self.assertEqual(Pago.objects.count(), 1)

        confirmacion = self.client.get(
            segunda_url
        )

        self.assertTrue(
            confirmacion.context[
                "requiere_efectivo"
            ]
        )

        respuesta = self.confirmar_pago(
            segunda_url,
            confirmar_coincidencia_efectivo="on",
        )

        self.assertEqual(respuesta.status_code, 302)

        self.assertEqual(Pago.objects.count(), 2)

    # ==================================================
    # SEGURIDAD DEL RESULTADO Y CSRF
    # ==================================================

    def test_resultado_solo_disponible_para_registrador(self):
        url = self.preparar_pago()

        respuesta = self.confirmar_pago(url)

        url_resultado = respuesta.url

        self.assertEqual(
            self.client.get(
                url_resultado
            ).status_code,
            200,
        )

        self.client.force_login(
            self.otro_admin
        )

        self.assertEqual(
            self.client.get(
                url_resultado
            ).status_code,
            404,
        )

        self.client.force_login(
            self.usuario
        )

        self.assertEqual(
            self.client.get(
                url_resultado
            ).status_code,
            403,
        )

    def test_metodos_http_y_proteccion_csrf(self):
        cliente = Client(
            enforce_csrf_checks=True
        )

        cliente.force_login(self.admin)

        respuesta = cliente.post(
            self.url_captura,
            self.datos_captura(),
        )

        self.assertEqual(respuesta.status_code, 403)

        url = self.preparar_pago()

        respuesta = cliente.post(
            url,
            {"pago_confirmado": "on"},
        )

        self.assertEqual(respuesta.status_code, 403)

        self.assertEqual(
            self.client.put(
                self.url_captura
            ).status_code,
            405,
        )

        self.assertEqual(
            self.client.put(url).status_code,
            405,
        )

        self.assertEqual(
            self.client.post(
                self.url_resultado(uuid4())
            ).status_code,
            405,
        )

        self.assertEqual(Pago.objects.count(), 0)

    # ==================================================
    # SEGURIDAD DEL TOKEN DE CONFIRMACION
    # ==================================================

    def test_confirmacion_sin_token_no_registra_pago(self):

        url = self.preparar_pago()

        respuesta = self.client.post(
            url,
            {"pago_confirmado": "on"},
        )

        self.assertRedirects(respuesta, url)

        self.assertEqual(Pago.objects.count(), 0)

        self.assertEqual(
            obtener_creditos_disponibles(self.sector.pk),
            0,
        )

    def test_token_manipulado_no_registra_pago(self):

        url = self.preparar_pago()

        token = self.obtener_token_confirmacion(url)

        respuesta = self.confirmar_pago(
            url,
            token_confirmacion=token + "ALTERADO",
        )

        self.assertRedirects(respuesta, url)

        self.assertEqual(Pago.objects.count(), 0)

        self.assertEqual(
            obtener_creditos_disponibles(self.sector.pk),
            0,
        )

    def test_token_de_otra_preparacion_no_es_valido(self):

        primera_url = self.preparar_pago()

        segunda_url = self.preparar_pago(
            referencia_pago="SPEI-002",
        )

        primer_token = self.obtener_token_confirmacion(
            primera_url,
        )

        respuesta = self.confirmar_pago(
            segunda_url,
            token_confirmacion=primer_token,
        )

        self.assertRedirects(
            respuesta,
            segunda_url,
        )

        self.assertEqual(Pago.objects.count(), 0)

        # La preparación original continúa siendo válida.

        respuesta = self.confirmar_pago(
            primera_url,
            token_confirmacion=primer_token,
        )

        self.assertEqual(respuesta.status_code, 302)

        self.assertEqual(Pago.objects.count(), 1)

        self.assertEqual(
            Pago.objects.get().referencia_pago,
            "SPEI-001",
        )

    # agregado sin indicacion de clase
    def test_token_vigente_permite_registrar_pago(self):

        url = self.preparar_pago()

        instante = int(time.time())

        with patch(
            "django.core.signing.time.time",
            return_value=instante,
        ):

            token = self.obtener_token_confirmacion(url)

        with patch(
            "django.core.signing.time.time",
            return_value=(
                instante + VIGENCIA_CONFIRMACION - 1
            ),
        ):

            respuesta = self.confirmar_pago(
                url,
                token_confirmacion=token,
            )

        self.assertEqual(respuesta.status_code, 302)

        self.assertEqual(Pago.objects.count(), 1)

        self.assertEqual(
            obtener_creditos_disponibles(self.sector.pk),
            100,
        )

    def test_token_vencido_exige_nueva_confirmacion(self):

        url = self.preparar_pago()

        instante = int(time.time())

        with patch(
            "django.core.signing.time.time",
            return_value=instante,
        ):

            token = self.obtener_token_confirmacion(url)

        with patch(
            "django.core.signing.time.time",
            return_value=(
                instante + VIGENCIA_CONFIRMACION + 1
            ),
        ):

            respuesta = self.confirmar_pago(
                url,
                token_confirmacion=token,
            )

            self.assertRedirects(respuesta, url)

            self.assertEqual(Pago.objects.count(), 0)

            nuevo_token = (
                self.obtener_token_confirmacion(url)
            )

            self.assertNotEqual(
                token,
                nuevo_token,
            )

            respuesta = self.confirmar_pago(
                url,
                token_confirmacion=nuevo_token,
            )

        self.assertEqual(respuesta.status_code, 302)

        self.assertEqual(Pago.objects.count(), 1)

        self.assertEqual(
            obtener_creditos_disponibles(self.sector.pk),
            100,
        )

    def test_token_anterior_a_cambio_precio_no_es_valido(self):

        url = self.preparar_pago()

        token_anterior = (
            self.obtener_token_confirmacion(url)
        )

        Precio.objects.filter(
            pk=self.precio.pk,
        ).update(
            precio_vigente=Decimal("20.00"),
        )

        # El servicio detecta el cambio de precio.

        respuesta = self.confirmar_pago(
            url,
            token_confirmacion=token_anterior,
        )

        self.assertRedirects(respuesta, url)

        self.assertEqual(Pago.objects.count(), 0)

        confirmacion = self.client.get(url)

        self.assertEqual(
            confirmacion.context[
                "preparado"
            ].cantidad_creditos,
            50,
        )

        token_nuevo = confirmacion.context[
            "token_confirmacion"
        ]

        self.assertNotEqual(
            token_anterior,
            token_nuevo,
        )

        # Una pestaña anterior intenta confirmar.

        respuesta = self.confirmar_pago(
            url,
            token_confirmacion=token_anterior,
        )

        self.assertRedirects(respuesta, url)

        self.assertEqual(Pago.objects.count(), 0)

        # Se confirman las condiciones actualizadas.

        respuesta = self.confirmar_pago(
            url,
            token_confirmacion=token_nuevo,
        )

        self.assertEqual(respuesta.status_code, 302)

        self.assertEqual(Pago.objects.count(), 1)

        pago = Pago.objects.get()

        self.assertEqual(
            pago.precio_unitario,
            Decimal("20.00"),
        )

        self.assertEqual(
            pago.paquetes_pagados,
            50,
        )

    def test_token_anterior_a_coincidencia_efectivo_no_es_valido(self):

        datos = {
            "forma_pago": Pago.FormaPago.EFECTIVO,
            "referencia_pago": "",
        }

        primera_url = self.preparar_pago(**datos)

        segunda_url = self.preparar_pago(**datos)

        token_anterior = (
            self.obtener_token_confirmacion(
                segunda_url,
            )
        )

        respuesta = self.confirmar_pago(
            primera_url,
        )

        self.assertEqual(respuesta.status_code, 302)

        # Se detecta una nueva coincidencia.

        respuesta = self.confirmar_pago(
            segunda_url,
            token_confirmacion=token_anterior,
        )

        self.assertRedirects(
            respuesta,
            segunda_url,
        )

        self.assertEqual(Pago.objects.count(), 1)

        confirmacion = self.client.get(
            segunda_url,
        )

        self.assertTrue(
            confirmacion.context["requiere_efectivo"]
        )

        token_nuevo = confirmacion.context[
            "token_confirmacion"
        ]

        self.assertNotEqual(
            token_anterior,
            token_nuevo,
        )

        # El token anterior no puede autorizar
        # las nuevas condiciones.

        respuesta = self.confirmar_pago(
            segunda_url,
            token_confirmacion=token_anterior,
            confirmar_coincidencia_efectivo="on",
        )

        self.assertRedirects(
            respuesta,
            segunda_url,
        )

        self.assertEqual(Pago.objects.count(), 1)

        # Se acepta la coincidencia actualizada.

        respuesta = self.confirmar_pago(
            segunda_url,
            token_confirmacion=token_nuevo,
            confirmar_coincidencia_efectivo="on",
        )

        self.assertEqual(respuesta.status_code, 302)

        self.assertEqual(Pago.objects.count(), 2)

        self.assertEqual(
            obtener_creditos_disponibles(self.sector.pk),
            200,
        )

    def test_cambio_saldo_no_invalida_token(self):

        primera_url = self.preparar_pago(
            referencia_pago="SPEI-001",
        )

        primer_token = (
            self.obtener_token_confirmacion(
                primera_url,
            )
        )

        segunda_url = self.preparar_pago(
            referencia_pago="SPEI-002",
            importe_pagado="500.00",
        )

        respuesta = self.confirmar_pago(
            segunda_url,
        )

        self.assertEqual(respuesta.status_code, 302)

        self.assertEqual(
            obtener_creditos_disponibles(self.sector.pk),
            50,
        )

        # El saldo cambió, pero las condiciones
        # financieras del primer pago siguen iguales.

        respuesta = self.confirmar_pago(
            primera_url,
            token_confirmacion=primer_token,
        )

        self.assertEqual(respuesta.status_code, 302)

        self.assertEqual(Pago.objects.count(), 2)

        self.assertEqual(
            obtener_creditos_disponibles(self.sector.pk),
            150,
        )

        resultado = self.client.get(respuesta.url)

        self.assertEqual(
            resultado.context["saldo_disponible"],
            150,
        )

