from io import BytesIO
from PIL import Image as PILImage

from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch
from datetime import datetime, timezone as datetime_timezone

from django.core.exceptions import PermissionDenied
from django.conf import settings
from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from web.models import (
    Estado,
    Ciudad,
    Sector,
    UnidadVenta,
    VentaFotografias,
    Pago,
    PaqueteImagen,
    Fondo,
    Imagen,
    EventoWhatsApp,
    IntentoEntrega,
    IntentoEntregaImagen,
)
from web.services.ventas import (
    registrar_venta_pendiente,
    buscar_ventas_pendientes,
    confirmar_pago_venta,
    programar_entrega_venta_si_autorizada,
)

from web.services.whatsapp_qr import (
    generar_token_whatsapp,
    validar_token_whatsapp,
    TOKEN_MAX_AGE,
)
from web.services.whatsapp_mensajes import (
    procesar_mensaje_whatsapp,
)
from web.services.whatsapp_ejecutor import (
    ejecutar_solicitud_whatsapp,
)
from web.services.whatsapp_imagenes import (
    preparar_solicitud_envio_whatsapp,
)
from web.services.consulta_ventas import (
    obtener_ambito_ventas,
    obtener_ventas_consultables,
    consultar_ventas,
)


class VentaFotografiasModelTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.estado = Estado.objects.create(
            nombre="Chihuahua",
            abreviacion="CHIH",
        )

        cls.ciudad = Ciudad.objects.create(
            estado=cls.estado,
            codigo_ciudad="000001",
            nombre="Ciudad Juárez",
        )

        cls.sector = Sector.objects.create(
            ciudad=cls.ciudad,
            codigo_sector="000001001",
            nombre="Sector Norte",
            representante="Representante de prueba",
            telefono1="6561234567",
        )

        cls.usuario = get_user_model().objects.create_user(
            username="usuario_ventas",
            password="test-password",
        )

        cls.unidad_venta = UnidadVenta.objects.create(
            sector=cls.sector,
            usuario=cls.usuario,
            nombre="Unidad de Venta 01",
            whatsapp="6561234567",
        )

    def crear_venta(self, **kwargs):
        datos = {
            "codigo_proceso": "VENTA-TEST-001",
            "unidad_venta": self.unidad_venta,
        }

        datos.update(kwargs)

        return VentaFotografias.objects.create(**datos)

    def test_crear_venta_pendiente(self):
        venta = self.crear_venta()

        self.assertEqual(
            venta.estado,
            VentaFotografias.EstadoVenta.PENDIENTE,
        )
        self.assertEqual(venta.version_autorizacion, 1)
        self.assertIsNone(venta.fecha_pago)
        self.assertIsNone(venta.confirmado_por_id)
        self.assertIsNone(venta.evento_solicitud_id)

    def test_codigo_proceso_unico(self):
        self.crear_venta()

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self.crear_venta()

    def test_venta_pagada_con_datos_confirmacion(self):
        fecha_pago = timezone.now()

        venta = self.crear_venta(
            estado=VentaFotografias.EstadoVenta.PAGADO,
            fecha_pago=fecha_pago,
            confirmado_por=self.usuario,
        )

        venta.refresh_from_db()

        self.assertEqual(
            venta.estado,
            VentaFotografias.EstadoVenta.PAGADO,
        )
        self.assertIsNotNone(venta.fecha_pago)
        self.assertEqual(
            venta.confirmado_por_id,
            self.usuario.pk,
        )

    def test_venta_pagada_requiere_datos_confirmacion(self):
        casos = [
            {
                "fecha_pago": None,
                "confirmado_por": None,
            },
            {
                "fecha_pago": timezone.now(),
                "confirmado_por": None,
            },
            {
                "fecha_pago": None,
                "confirmado_por": self.usuario,
            },
        ]

        for datos in casos:
            with self.subTest(datos=datos):
                with self.assertRaises(IntegrityError):
                    with transaction.atomic():
                        self.crear_venta(
                            estado=(
                                VentaFotografias
                                .EstadoVenta.PAGADO
                            ),
                            **datos,
                        )

    def test_venta_no_pagada_rechaza_datos_confirmacion(self):
        estados = [
            VentaFotografias.EstadoVenta.PENDIENTE,
            VentaFotografias.EstadoVenta.CANCELADO,
        ]

        casos = [
            {
                "fecha_pago": timezone.now(),
                "confirmado_por": None,
            },
            {
                "fecha_pago": None,
                "confirmado_por": self.usuario,
            },
            {
                "fecha_pago": timezone.now(),
                "confirmado_por": self.usuario,
            },
        ]

        for estado in estados:
            for datos in casos:
                with self.subTest(
                    estado=estado,
                    datos=datos,
                ):
                    with self.assertRaises(IntegrityError):
                        with transaction.atomic():
                            self.crear_venta(
                                estado=estado,
                                **datos,
                            )

    def test_version_autorizacion_mayor_que_cero(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self.crear_venta(
                    version_autorizacion=0,
                )

class VentaPendienteBaseTests(TestCase):

    @classmethod
    def setUpTestData(cls):

        cls.estado = Estado.objects.create(
            nombre="Chihuahua",
            abreviacion="CHIH",
        )

        cls.ciudad = Ciudad.objects.create(
            estado=cls.estado,
            codigo_ciudad="JUAREZ",
            nombre="Ciudad Juárez",
        )

        cls.sector = Sector.objects.create(
            ciudad=cls.ciudad,
            codigo_sector="JUAREZ001",
            nombre="Sector Ventas",
            representante="Representante Prueba",
            telefono1="6560000000",
        )

        User = get_user_model()

        cls.usuario = User.objects.create_user(
            username="unidad_ventas",
            password="Test12345!",
        )

        cls.unidad_venta = UnidadVenta.objects.create(
            sector=cls.sector,
            usuario=cls.usuario,
            nombre="Unidad Ventas",
            whatsapp="6560000000",
        )

        cls.usuario_ajeno = User.objects.create_user(
            username="unidad_ajena",
            password="Test12345!",
        )

        cls.unidad_ajena = UnidadVenta.objects.create(
            sector=cls.sector,
            usuario=cls.usuario_ajeno,
            nombre="Unidad Ajena",
            whatsapp="6560000001",
        )

        cls.pago = Pago.objects.create(
            codigo_pago="PAGO-VENTAS-001",
            sector=cls.sector,
            anio=2026,
            semana=44,
            importe_pagado=Decimal("200.00"),
            paquetes_pagados=2,
            creditos_reservados=2,
            creditos_usados=0,
            precio_unitario=Decimal("100.00"),
        )

        cls.codigo_proceso = "PROCESO-VENTAS-001"

        cls.telefono = "6561234567"
        cls.telefono_normalizado = "526561234567"

        cls.imagenes_ids = []

        for numero_paquete in range(1, 3):

            paquete = PaqueteImagen.objects.create(
                numero_paquete=numero_paquete,
                unidad_venta=cls.unidad_venta,
                pago=cls.pago,
                codigo_proceso=cls.codigo_proceso,
                estado=PaqueteImagen.EstadoPaquete.LISTO,
                estado_credito=(
                    PaqueteImagen.EstadoCredito.RESERVADO
                ),
                fecha_fin_proceso=timezone.now(),
            )

            for numero_imagen in range(1, 4):

                codigo = (
                    f"{numero_paquete}-{numero_imagen}"
                )

                fondo = Fondo.objects.create(
                    codigo_fondo=f"FONDO-{codigo}",
                    imagen=f"fondos/{codigo}.jpg",
                )

                imagen = Imagen.objects.create(
                    paquete=paquete,
                    fondo=fondo,
                    codigo_imagen=f"IMAGEN-{codigo}",
                    imagen_procesada=(
                        f"imagenes/procesadas/{codigo}.jpg"
                    ),
                    estado_proceso=(
                        Imagen.EstadoProceso.PROCESADA
                    ),
                )

                cls.imagenes_ids.append(imagen.pk)

    def registrar_venta(self, **kwargs):

        datos = {
            "usuario": self.usuario,
            "codigo_proceso": self.codigo_proceso,
            "imagenes_ids": self.imagenes_ids[:3],
            "telefono": self.telefono,
        }

        datos.update(kwargs)

        return registrar_venta_pendiente(**datos)

    def registrar_autorizacion(self, venta):

        evento = EventoWhatsApp.objects.create(
            clave_evento="EVENTO-VENTAS-001",
            tipo=EventoWhatsApp.Tipo.MENSAJE,
            mensaje_id="MENSAJE-VENTAS-001",
            telefono=self.telefono_normalizado,
            contenido={"type": "text"},
            estado_procesamiento=(
                EventoWhatsApp.EstadoProcesamiento.PROCESADO
            ),
            fecha_procesamiento=timezone.now(),
        )

        venta.evento_solicitud = evento

        venta.save(
            update_fields=["evento_solicitud"]
        )

        return evento

    def obtener_seleccion(self):

        return set(
            Imagen.objects.filter(
                paquete__codigo_proceso=self.codigo_proceso,
                seleccionada=True,
            ).values_list("pk", flat=True)
        )

    def comprobar_operacion_sin_consumo(self):

        self.pago.refresh_from_db()

        self.assertEqual(
            self.pago.creditos_reservados,
            2,
        )

        self.assertEqual(
            self.pago.creditos_usados,
            0,
        )

        paquetes = PaqueteImagen.objects.filter(
            codigo_proceso=self.codigo_proceso,
        )

        self.assertEqual(paquetes.count(), 2)

        self.assertFalse(
            paquetes.exclude(
                estado=PaqueteImagen.EstadoPaquete.LISTO,
                estado_credito=(
                    PaqueteImagen.EstadoCredito.RESERVADO
                ),
                fecha_cierre__isnull=True,
            ).exists()
        )

        self.assertFalse(
            IntentoEntrega.objects.filter(
                codigo_proceso=self.codigo_proceso,
            ).exists()
        )

class VentaPendienteServiceTests(VentaPendienteBaseTests):

    def test_registrar_venta_pendiente(self):

        venta = self.registrar_venta()

        self.assertEqual(
            venta.estado,
            VentaFotografias.EstadoVenta.PENDIENTE,
        )

        self.assertEqual(
            venta.unidad_venta_id,
            self.unidad_venta.pk,
        )

        self.assertEqual(
            venta.version_autorizacion,
            1,
        )

        self.assertIsNone(venta.evento_solicitud_id)
        self.assertIsNone(venta.fecha_pago)

        self.assertEqual(
            self.obtener_seleccion(),
            set(self.imagenes_ids[:3]),
        )

        self.assertFalse(
            PaqueteImagen.objects.filter(
                codigo_proceso=self.codigo_proceso,
            ).exclude(
                whatsapp_destino=self.telefono_normalizado,
            ).exists()
        )

        self.comprobar_operacion_sin_consumo()

    def test_guardar_sin_cambios_conserva_autorizacion(self):

        venta = self.registrar_venta()

        evento = self.registrar_autorizacion(venta)

        venta_actualizada = self.registrar_venta(
            telefono="+52 656 123 4567",
            imagenes_ids=list(
                reversed(self.imagenes_ids[:3])
            ),
        )

        self.assertEqual(
            venta_actualizada.pk,
            venta.pk,
        )

        self.assertEqual(
            venta_actualizada.version_autorizacion,
            1,
        )

        self.assertEqual(
            venta_actualizada.evento_solicitud_id,
            evento.pk,
        )

        self.assertEqual(
            VentaFotografias.objects.filter(
                codigo_proceso=self.codigo_proceso,
            ).count(),
            1,
        )

        self.comprobar_operacion_sin_consumo()

    def test_modificar_seleccion_invalida_autorizacion(self):

        venta = self.registrar_venta()

        self.registrar_autorizacion(venta)

        nueva_seleccion = self.imagenes_ids[:5]

        venta_actualizada = self.registrar_venta(
            imagenes_ids=nueva_seleccion,
        )

        self.assertEqual(
            venta_actualizada.pk,
            venta.pk,
        )

        self.assertEqual(
            venta_actualizada.version_autorizacion,
            2,
        )

        self.assertIsNone(
            venta_actualizada.evento_solicitud_id
        )

        self.assertEqual(
            self.obtener_seleccion(),
            set(nueva_seleccion),
        )

        self.comprobar_operacion_sin_consumo()

    def test_modificar_telefono_invalida_autorizacion(self):

        venta = self.registrar_venta()

        self.registrar_autorizacion(venta)

        venta_actualizada = self.registrar_venta(
            telefono="6569876543",
        )

        self.assertEqual(
            venta_actualizada.pk,
            venta.pk,
        )

        self.assertEqual(
            venta_actualizada.version_autorizacion,
            2,
        )

        self.assertIsNone(
            venta_actualizada.evento_solicitud_id
        )

        self.assertEqual(
            self.obtener_seleccion(),
            set(self.imagenes_ids[:3]),
        )

        self.assertFalse(
            PaqueteImagen.objects.filter(
                codigo_proceso=self.codigo_proceso,
            ).exclude(
                whatsapp_destino="526569876543",
            ).exists()
        )

        self.comprobar_operacion_sin_consumo()

    def test_venta_pagada_o_cancelada_no_puede_modificarse(self):

        venta = self.registrar_venta()

        estados = [
            VentaFotografias.EstadoVenta.PAGADO,
            VentaFotografias.EstadoVenta.CANCELADO,
        ]

        for estado in estados:

            with self.subTest(estado=estado):

                venta.estado = estado

                if estado == VentaFotografias.EstadoVenta.PAGADO:

                    venta.fecha_pago = timezone.now()
                    venta.confirmado_por = self.usuario

                else:

                    venta.fecha_pago = None
                    venta.confirmado_por = None

                venta.save()

                with self.assertRaises(ValueError):

                    self.registrar_venta(
                        telefono="6569876543",
                        imagenes_ids=self.imagenes_ids[:5],
                    )

                venta.refresh_from_db()

                self.assertEqual(
                    venta.estado,
                    estado,
                )

                self.assertEqual(
                    venta.version_autorizacion,
                    1,
                )

                self.assertEqual(
                    self.obtener_seleccion(),
                    set(self.imagenes_ids[:3]),
                )

        self.comprobar_operacion_sin_consumo()

    def test_datos_invalidos_no_modifican_venta(self):

        venta = self.registrar_venta()

        evento = self.registrar_autorizacion(venta)

        casos = [
            {"imagenes_ids": []},
            {
                "imagenes_ids": [
                    self.imagenes_ids[0],
                    self.imagenes_ids[0],
                ]
            },
            {
                "imagenes_ids": [
                    max(self.imagenes_ids) + 1000
                ]
            },
            {
                "imagenes_ids": (
                    self.imagenes_ids
                    + [self.imagenes_ids[0]]
                )
            },
            {"telefono": ""},
            {"telefono": "12345"},
        ]

        for datos in casos:

            with self.subTest(datos=datos):

                with self.assertRaises(ValueError):

                    self.registrar_venta(**datos)

                venta.refresh_from_db()

                self.assertEqual(
                    venta.version_autorizacion,
                    1,
                )

                self.assertEqual(
                    venta.evento_solicitud_id,
                    evento.pk,
                )

                self.assertEqual(
                    self.obtener_seleccion(),
                    set(self.imagenes_ids[:3]),
                )

        self.assertFalse(
            PaqueteImagen.objects.filter(
                codigo_proceso=self.codigo_proceso,
            ).exclude(
                whatsapp_destino=self.telefono_normalizado,
            ).exists()
        )

        self.comprobar_operacion_sin_consumo()

    def test_unidad_ajena_no_puede_registrar_venta(self):

        with self.assertRaises(ValueError):

            self.registrar_venta(
                usuario=self.usuario_ajeno,
            )

        self.assertFalse(
            VentaFotografias.objects.filter(
                codigo_proceso=self.codigo_proceso,
            ).exists()
        )

        self.assertEqual(
            self.obtener_seleccion(),
            set(),
        )

        self.comprobar_operacion_sin_consumo()

    def test_operacion_vencida_no_permite_registrar_o_modificar(self):

        fecha_vencida = timezone.now() - timedelta(
            hours=settings.HORAS_CONSERVACION_IMAGENES,
            minutes=1,
        )

        paquetes = PaqueteImagen.objects.filter(
            codigo_proceso=self.codigo_proceso,
        )

        paquetes.update(
            fecha_fin_proceso=fecha_vencida,
        )

        with self.assertRaises(ValueError):

            self.registrar_venta()

        self.assertFalse(
            VentaFotografias.objects.filter(
                codigo_proceso=self.codigo_proceso,
            ).exists()
        )

        paquetes.update(
            fecha_fin_proceso=timezone.now(),
        )

        venta = self.registrar_venta()

        paquetes.update(
            fecha_fin_proceso=fecha_vencida,
        )

        with self.assertRaises(ValueError):

            self.registrar_venta(
                telefono="6569876543",
            )

        venta.refresh_from_db()

        self.assertEqual(
            venta.version_autorizacion,
            1,
        )

        self.assertEqual(
            self.obtener_seleccion(),
            set(self.imagenes_ids[:3]),
        )

        self.comprobar_operacion_sin_consumo()

# ***

class WhatsAppTokenVersionadoTests(SimpleTestCase):

    def test_token_recupera_codigo_y_version(self):

        codigo_proceso = "PROCESO-TOKEN-001"

        token = generar_token_whatsapp(
            codigo_proceso,
            3,
        )

        self.assertEqual(
            validar_token_whatsapp(token),
            (codigo_proceso, 3),
        )

    def test_token_rechaza_datos_invalidos(self):

        casos = [
            ("", 1),
            ("   ", 1),
            ("PROCESO-001", 0),
            ("PROCESO-001", -1),
            ("PROCESO-001", "1"),
            ("PROCESO-001", True),
        ]

        for codigo, version in casos:

            with self.subTest(
                codigo=codigo,
                version=version,
            ):

                with self.assertRaises(ValueError):

                    generar_token_whatsapp(
                        codigo,
                        version,
                    )

        with self.assertRaises(ValueError):

            validar_token_whatsapp(
                "TOKEN-NO-VALIDO"
            )

    def test_token_vigente_y_vencido(self):

        self.assertEqual(
            TOKEN_MAX_AGE,
            120 * 60,
        )

        tiempo_inicial = 1800000000

        with patch(
            "django.core.signing.time.time",
            return_value=tiempo_inicial,
        ):

            token = generar_token_whatsapp(
                "PROCESO-TOKEN-002",
                1,
            )

        with patch(
            "django.core.signing.time.time",
            return_value=(
                tiempo_inicial + TOKEN_MAX_AGE - 1
            ),
        ):

            self.assertEqual(
                validar_token_whatsapp(token),
                ("PROCESO-TOKEN-002", 1),
            )

        with patch(
            "django.core.signing.time.time",
            return_value=(
                tiempo_inicial + TOKEN_MAX_AGE + 1
            ),
        ):

            with self.assertRaises(ValueError):

                validar_token_whatsapp(token)

@override_settings(
    IMAGE_ENGINE_WHATSAPP_NUMBER="526560000000",
)
class VentaPendienteViewTests(VentaPendienteBaseTests):

    def setUp(self):

        self.client.force_login(self.usuario)

        self.url = reverse(
            "web:ver_imagenes",
            args=[self.codigo_proceso],
        )

    def test_vista_registra_venta_y_presenta_qr(self):

        respuesta = self.client.get(self.url)

        self.assertEqual(
            respuesta.status_code,
            200,
        )

        self.assertTrue(
            respuesta.context["puede_modificar_venta"]
        )

        self.assertIsNone(
            respuesta.context["qr_whatsapp"]
        )

        respuesta = self.client.post(
            self.url,
            {
                "accion": "registrar_venta_pendiente",
                "imagenes_ids": self.imagenes_ids[:3],
                "whatsapp_cliente": self.telefono,
            },
            follow=True,
        )

        self.assertEqual(
            respuesta.status_code,
            200,
        )

        self.assertTrue(
            respuesta.context["venta_pendiente"]
        )

        self.assertTrue(
            respuesta.context["puede_modificar_venta"]
        )

        self.assertEqual(
            respuesta.context["whatsapp_cliente"],
            self.telefono_normalizado,
        )

        self.assertTrue(
            respuesta.context["qr_whatsapp"]
        )

        self.assertContains(
            respuesta,
            "Guardar selección y teléfono",
        )

        self.assertContains(
            respuesta,
            "Pendiente de pago",
        )

        self.assertEqual(
            self.obtener_seleccion(),
            set(self.imagenes_ids[:3]),
        )

        self.comprobar_operacion_sin_consumo()

    def test_vista_no_permite_registrar_operacion_ajena(self):

        self.client.force_login(
            self.usuario_ajeno,
        )

        respuesta = self.client.post(
            self.url,
            {
                "accion": "registrar_venta_pendiente",
                "imagenes_ids": self.imagenes_ids[:3],
                "whatsapp_cliente": self.telefono,
            },
        )

        self.assertRedirects(
            respuesta,
            reverse("web:inicio"),
            fetch_redirect_response=False,
        )

        self.assertFalse(
            VentaFotografias.objects.filter(
                codigo_proceso=self.codigo_proceso,
            ).exists()
        )

        self.comprobar_operacion_sin_consumo()

    def test_vista_rechaza_acciones_anteriores(self):

        acciones = [
            "cerrar",
            "enviar_email",
            "registrar_whatsapp_cliente",
            "",
        ]

        for accion in acciones:

            with self.subTest(accion=accion):

                respuesta = self.client.post(
                    self.url,
                    {
                        "accion": accion,
                        "imagenes_ids": self.imagenes_ids[:3],
                        "whatsapp_cliente": self.telefono,
                    },
                    follow=True,
                )

                self.assertEqual(
                    respuesta.status_code,
                    200,
                )

                mensaje = (
                    "El envío por correo electrónico está deshabilitado."
                    if accion == "enviar_email"
                    else "Acción no válida."
                )

                self.assertContains(
                    respuesta,
                    mensaje,
                )

                self.assertFalse(
                    VentaFotografias.objects.filter(
                        codigo_proceso=self.codigo_proceso,
                    ).exists()
                )

        self.assertEqual(
            self.obtener_seleccion(),
            set(),
        )

        self.comprobar_operacion_sin_consumo()

    def test_vista_venta_pagada_es_solo_lectura(self):

        venta = self.registrar_venta()

        venta.estado = (
            VentaFotografias.EstadoVenta.PAGADO
        )

        venta.fecha_pago = timezone.now()
        venta.confirmado_por = self.usuario

        venta.save()

        PaqueteImagen.objects.filter(
            codigo_proceso=self.codigo_proceso,
        ).update(
            estado=PaqueteImagen.EstadoPaquete.CERRADO,
            estado_credito=(
                PaqueteImagen.EstadoCredito.CONSUMIDO
            ),
            fecha_cierre=timezone.now(),
        )

        Pago.objects.filter(
            pk=self.pago.pk,
        ).update(
            creditos_reservados=0,
            creditos_usados=2,
        )

        respuesta = self.client.get(self.url)

        self.assertEqual(
            respuesta.status_code,
            200,
        )

        self.assertTrue(
            respuesta.context["venta_pagada"]
        )

        self.assertFalse(
            respuesta.context["puede_modificar_venta"]
        )

        self.assertContains(
            respuesta,
            "Pago confirmado.",
        )

        self.assertNotContains(
            respuesta,
            "Guardar selección y teléfono",
        )

        self.assertNotContains(
            respuesta,
            'name="imagenes_ids"',
        )

        self.assertNotContains(
            respuesta,
            'name="whatsapp_cliente"',
        )

class CajaServiceTests(VentaPendienteBaseTests):

    def buscar_ventas(self, **kwargs):

        datos = {
            "usuario": self.usuario,
            "telefono": self.telefono,
        }

        datos.update(kwargs)

        return buscar_ventas_pendientes(**datos)

    def crear_venta_adicional(
        self,
        codigo_proceso,
        unidad_venta=None,
    ):

        unidad_venta = (
            unidad_venta or self.unidad_venta
        )

        PaqueteImagen.objects.create(
            numero_paquete=1,
            unidad_venta=unidad_venta,
            codigo_proceso=codigo_proceso,
            estado=PaqueteImagen.EstadoPaquete.LISTO,
            estado_credito=(
                PaqueteImagen.EstadoCredito.RESERVADO
            ),
            fecha_fin_proceso=timezone.now(),
            whatsapp_destino=self.telefono_normalizado,
        )

        return VentaFotografias.objects.create(
            codigo_proceso=codigo_proceso,
            unidad_venta=unidad_venta,
        )

    def test_buscar_venta_por_telefono_normalizado(self):

        venta = self.registrar_venta()

        telefonos = [
            "6561234567",
            "526561234567",
            "+52 656 123 4567",
            "5216561234567",
        ]

        for telefono in telefonos:

            with self.subTest(telefono=telefono):

                ventas = self.buscar_ventas(
                    telefono=telefono,
                )

                self.assertEqual(
                    ventas,
                    [venta],
                )

        self.comprobar_operacion_sin_consumo()

    def test_buscar_varias_ventas_del_mismo_cliente(self):

        venta1 = self.registrar_venta()

        venta2 = self.crear_venta_adicional(
            "PROCESO-VENTAS-002",
        )

        ventas = self.buscar_ventas()

        self.assertEqual(
            ventas,
            [venta2, venta1],
        )

        self.comprobar_operacion_sin_consumo()

    def test_buscar_sin_coincidencias(self):

        self.assertEqual(
            self.buscar_ventas(),
            [],
        )

        self.registrar_venta()

        self.assertEqual(
            self.buscar_ventas(
                telefono="6569876543",
            ),
            [],
        )

        self.comprobar_operacion_sin_consumo()

    def test_buscar_excluye_ventas_de_otra_unidad(self):

        venta = self.registrar_venta()

        venta_ajena = self.crear_venta_adicional(
            "PROCESO-VENTA-AJENA",
            unidad_venta=self.unidad_ajena,
        )

        self.assertEqual(
            self.buscar_ventas(),
            [venta],
        )

        self.assertEqual(
            self.buscar_ventas(
                usuario=self.usuario_ajeno,
            ),
            [venta_ajena],
        )

        self.comprobar_operacion_sin_consumo()

    def test_buscar_excluye_pagadas_y_canceladas(self):

        venta = self.registrar_venta()

        estados = [
            VentaFotografias.EstadoVenta.PAGADO,
            VentaFotografias.EstadoVenta.CANCELADO,
        ]

        for estado in estados:

            with self.subTest(estado=estado):

                venta.estado = estado

                if estado == (
                    VentaFotografias.EstadoVenta.PAGADO
                ):

                    venta.fecha_pago = timezone.now()
                    venta.confirmado_por = self.usuario

                else:

                    venta.fecha_pago = None
                    venta.confirmado_por = None

                venta.save()

                self.assertEqual(
                    self.buscar_ventas(),
                    [],
                )

    def test_buscar_excluye_operaciones_no_disponibles(self):

        venta = self.registrar_venta()

        paquete = PaqueteImagen.objects.filter(
            codigo_proceso=self.codigo_proceso,
        ).first()

        fecha_vencida = timezone.now() - timedelta(
            hours=settings.HORAS_CONSERVACION_IMAGENES,
            minutes=1,
        )

        casos = [
            {
                "fecha_fin_proceso": fecha_vencida,
            },
            {
                "fecha_fin_proceso": None,
            },
            {
                "estado": PaqueteImagen.EstadoPaquete.ERROR,
            },
            {
                "whatsapp_destino": "526569876543",
            },
        ]

        for datos in casos:

            with self.subTest(datos=datos):

                PaqueteImagen.objects.filter(
                    pk=paquete.pk,
                ).update(
                    estado=PaqueteImagen.EstadoPaquete.LISTO,
                    fecha_fin_proceso=timezone.now(),
                    whatsapp_destino=self.telefono_normalizado,
                )

                self.assertEqual(
                    self.buscar_ventas(),
                    [venta],
                )

                PaqueteImagen.objects.filter(
                    pk=paquete.pk,
                ).update(**datos)

                self.assertEqual(
                    self.buscar_ventas(),
                    [],
                )

    def test_buscar_rechaza_telefono_invalido(self):

        for telefono in ["", "12345", "abc"]:

            with self.subTest(telefono=telefono):

                with self.assertRaises(ValueError):

                    self.buscar_ventas(
                        telefono=telefono,
                    )

        self.comprobar_operacion_sin_consumo()

    def test_buscar_rechaza_usuario_sin_unidad(self):

        usuario = get_user_model().objects.create_user(
            username="usuario_sin_caja",
            password="Test12345!",
        )

        with self.assertRaises(PermissionDenied):

            self.buscar_ventas(
                usuario=usuario,
            )

class CajaViewTests(VentaPendienteBaseTests):

    def setUp(self):

        self.client.force_login(self.usuario)

        self.url = reverse("web:caja")

    def test_caja_muestra_formulario_inicial(self):

        respuesta = self.client.get(self.url)

        self.assertEqual(
            respuesta.status_code,
            200,
        )

        self.assertTemplateUsed(
            respuesta,
            "web/caja.html",
        )

        self.assertFalse(
            respuesta.context["busqueda_realizada"]
        )

        self.assertEqual(
            respuesta.context["ventas"],
            [],
        )

        self.assertContains(
            respuesta,
            "WhatsApp del cliente",
        )

    def test_caja_muestra_venta_pendiente(self):

        venta = self.registrar_venta()

        respuesta = self.client.get(
            self.url,
            {
                "telefono": self.telefono,
            },
        )

        self.assertEqual(
            respuesta.status_code,
            200,
        )

        self.assertTrue(
            respuesta.context["busqueda_realizada"]
        )

        self.assertEqual(
            respuesta.context["ventas"],
            [venta],
        )

        self.assertContains(
            respuesta,
            venta.codigo_proceso,
        )

        self.assertContains(
            respuesta,
            "Pendiente de pago",
        )

        self.assertContains(
            respuesta,
            reverse(
                "web:ver_imagenes",
                args=[venta.codigo_proceso],
            ),
        )

        self.comprobar_operacion_sin_consumo()

    def test_caja_muestra_busqueda_sin_resultados(self):

        respuesta = self.client.get(
            self.url,
            {
                "telefono": self.telefono,
            },
        )

        self.assertEqual(
            respuesta.status_code,
            200,
        )

        self.assertTrue(
            respuesta.context["busqueda_realizada"]
        )

        self.assertEqual(
            respuesta.context["ventas"],
            [],
        )

        self.assertContains(
            respuesta,
            "No se encontraron ventas pendientes de pago",
        )

    def test_caja_muestra_error_telefono_invalido(self):

        respuesta = self.client.get(
            self.url,
            {
                "telefono": "12345",
            },
        )

        self.assertEqual(
            respuesta.status_code,
            200,
        )

        self.assertTrue(
            respuesta.context["error_busqueda"]
        )

        self.assertEqual(
            respuesta.context["ventas"],
            [],
        )

        self.assertContains(
            respuesta,
            respuesta.context["error_busqueda"],
        )

    def test_caja_restringe_acceso(self):

        self.client.logout()

        respuesta = self.client.get(self.url)

        self.assertEqual(
            respuesta.status_code,
            302,
        )

        User = get_user_model()

        usuarios = [
            User.objects.create_user(
                username="usuario_sin_unidad",
                password="Test12345!",
            ),
            User.objects.create_user(
                username="staff_caja",
                password="Test12345!",
                is_staff=True,
            ),
            User.objects.create_superuser(
                username="admin_caja",
                password="Test12345!",
            ),
        ]

        for usuario in usuarios:

            with self.subTest(usuario=usuario.username):

                self.client.force_login(usuario)

                respuesta = self.client.get(self.url)

                self.assertEqual(
                    respuesta.status_code,
                    403,
                )

class CajaDashboardTests(VentaPendienteBaseTests):

    def setUp(self):

        self.client.force_login(self.usuario)

        self.url_inicio = reverse("web:inicio")
        self.url_caja = reverse("web:caja")

        self.url_recibir = reverse(
            "web:recibir_fotografia",
        )

    def test_caja_disponible_con_o_sin_creditos(self):

        venta = self.registrar_venta()

        for creditos_disponibles in [0, 1, 2]:

            with self.subTest(
                creditos=creditos_disponibles,
            ):

                Pago.objects.filter(
                    pk=self.pago.pk,
                ).update(
                    paquetes_pagados=(
                        2 + creditos_disponibles
                    ),
                    importe_pagado=Decimal(
                        200 + creditos_disponibles * 100
                    ),
                )

                respuesta = self.client.get(
                    self.url_inicio,
                )

                self.assertEqual(
                    respuesta.status_code,
                    200,
                )

                self.assertEqual(
                    respuesta.context[
                        "creditos_disponibles"
                    ],
                    creditos_disponibles,
                )

                self.assertContains(
                    respuesta,
                    f'href="{self.url_caja}"',
                )

                if creditos_disponibles > 0:

                    self.assertContains(
                        respuesta,
                        f'href="{self.url_recibir}"',
                    )

                else:

                    self.assertNotContains(
                        respuesta,
                        f'href="{self.url_recibir}"',
                    )

                respuesta_caja = self.client.get(
                    self.url_caja,
                    {
                        "telefono": self.telefono,
                    },
                )

                self.assertEqual(
                    respuesta_caja.status_code,
                    200,
                )

                self.assertEqual(
                    respuesta_caja.context["ventas"],
                    [venta],
                )

        self.comprobar_operacion_sin_consumo()

    def test_unidad_inactiva_puede_acceder_a_caja(self):

        venta = self.registrar_venta()

        self.unidad_venta.activo = False

        self.unidad_venta.save(
            update_fields=["activo"],
        )

        respuesta = self.client.get(
            self.url_inicio,
        )

        self.assertEqual(
            respuesta.status_code,
            200,
        )

        self.assertContains(
            respuesta,
            f'href="{self.url_caja}"',
        )

        self.assertNotContains(
            respuesta,
            f'href="{self.url_recibir}"',
        )

        respuesta_caja = self.client.get(
            self.url_caja,
            {
                "telefono": self.telefono,
            },
        )

        self.assertEqual(
            respuesta_caja.status_code,
            200,
        )

        self.assertEqual(
            respuesta_caja.context["ventas"],
            [venta],
        )

        self.comprobar_operacion_sin_consumo()

class ConfirmarPagoVentaTests(VentaPendienteBaseTests):

    def confirmar_pago(self, **kwargs):

        datos = {
            "usuario": self.usuario,
            "codigo_proceso": self.codigo_proceso,
        }

        datos.update(kwargs)

        return confirmar_pago_venta(**datos)

    def comprobar_pago_confirmado(
        self,
        venta,
        creditos_consumidos,
    ):

        venta.refresh_from_db()
        self.pago.refresh_from_db()

        self.assertEqual(
            venta.estado,
            VentaFotografias.EstadoVenta.PAGADO,
        )

        self.assertIsNotNone(venta.fecha_pago)

        self.assertEqual(
            venta.confirmado_por_id,
            self.usuario.pk,
        )

        self.assertEqual(
            self.pago.creditos_reservados,
            0,
        )

        self.assertEqual(
            self.pago.creditos_usados,
            creditos_consumidos,
        )

        paquetes = PaqueteImagen.objects.filter(
            codigo_proceso=self.codigo_proceso,
        )

        self.assertEqual(
            paquetes.filter(
                estado=PaqueteImagen.EstadoPaquete.CERRADO,
                fecha_cierre__isnull=False,
            ).count(),
            2,
        )

        self.assertEqual(
            paquetes.filter(
                estado_credito=(
                    PaqueteImagen.EstadoCredito.CONSUMIDO
                ),
            ).count(),
            creditos_consumidos,
        )

        self.assertEqual(
            paquetes.filter(
                estado_credito=(
                    PaqueteImagen.EstadoCredito.LIBERADO
                ),
                fecha_liberacion_credito__isnull=False,
            ).count(),
            2 - creditos_consumidos,
        )

    def test_confirmar_pago_consume_un_credito(self):

        venta = self.registrar_venta()

        seleccion_anterior = self.obtener_seleccion()

        resultado = self.confirmar_pago()

        self.assertEqual(resultado.pk, venta.pk)

        self.comprobar_pago_confirmado(
            venta,
            creditos_consumidos=1,
        )

        self.assertEqual(
            self.obtener_seleccion(),
            seleccion_anterior,
        )

        self.assertFalse(
            IntentoEntrega.objects.filter(
                codigo_proceso=self.codigo_proceso,
            ).exists()
        )

    def test_confirmar_pago_consume_dos_creditos(self):

        venta = self.registrar_venta(
            imagenes_ids=self.imagenes_ids,
        )

        self.confirmar_pago()

        self.comprobar_pago_confirmado(
            venta,
            creditos_consumidos=2,
        )

        self.assertEqual(
            self.obtener_seleccion(),
            set(self.imagenes_ids),
        )

    def test_confirmar_pago_es_idempotente(self):

        venta = self.registrar_venta()

        resultado1 = self.confirmar_pago()

        fecha_pago = resultado1.fecha_pago

        resultado2 = self.confirmar_pago()

        self.assertEqual(
            resultado1.pk,
            resultado2.pk,
        )

        self.assertEqual(
            resultado2.fecha_pago,
            fecha_pago,
        )

        self.comprobar_pago_confirmado(
            venta,
            creditos_consumidos=1,
        )

    def test_confirmar_pago_rechaza_operacion_ajena(self):

        venta = self.registrar_venta()

        with self.assertRaises(PermissionDenied):

            self.confirmar_pago(
                usuario=self.usuario_ajeno,
            )

        venta.refresh_from_db()

        self.assertEqual(
            venta.estado,
            VentaFotografias.EstadoVenta.PENDIENTE,
        )

        self.assertIsNone(venta.fecha_pago)

        self.comprobar_operacion_sin_consumo()

    def test_confirmar_pago_rechaza_vencida_y_cancelada(self):

        venta = self.registrar_venta()

        fecha_vencida = timezone.now() - timedelta(
            hours=settings.HORAS_CONSERVACION_IMAGENES,
            minutes=1,
        )

        paquetes = PaqueteImagen.objects.filter(
            codigo_proceso=self.codigo_proceso,
        )

        paquetes.update(
            fecha_fin_proceso=fecha_vencida,
        )

        with self.assertRaises(ValueError):

            self.confirmar_pago()

        venta.refresh_from_db()

        self.assertEqual(
            venta.estado,
            VentaFotografias.EstadoVenta.PENDIENTE,
        )

        self.assertIsNone(venta.fecha_pago)

        self.comprobar_operacion_sin_consumo()

        # Simular una venta cancelada para comprobar
        # la restricción comercial.

        paquetes.update(
            fecha_fin_proceso=timezone.now(),
        )

        venta.estado = (
            VentaFotografias.EstadoVenta.CANCELADO
        )

        venta.save(update_fields=["estado"])

        with self.assertRaises(ValueError):

            self.confirmar_pago()

        self.comprobar_operacion_sin_consumo()

    def test_error_entrega_revierte_confirmacion_pago(self):

        venta = self.registrar_venta()

        evento = self.registrar_autorizacion(venta)

        seleccion_anterior = self.obtener_seleccion()

        with patch(
            "web.services.ventas."
            "preparar_solicitud_envio_whatsapp",
            side_effect=RuntimeError(
                "Error simulado de preparación."
            ),
        ):

            with self.assertRaises(RuntimeError):

                self.confirmar_pago()

        venta.refresh_from_db()

        self.assertEqual(
            venta.estado,
            VentaFotografias.EstadoVenta.PENDIENTE,
        )

        self.assertIsNone(venta.fecha_pago)
        self.assertIsNone(venta.confirmado_por_id)

        self.assertEqual(
            venta.evento_solicitud_id,
            evento.pk,
        )

        self.assertEqual(
            self.obtener_seleccion(),
            seleccion_anterior,
        )

        self.comprobar_operacion_sin_consumo()

class CoordinadorEntregaVentaTests(VentaPendienteBaseTests):

    def confirmar_pago(self):

        return confirmar_pago_venta(
            usuario=self.usuario,
            codigo_proceso=self.codigo_proceso,
        )

    def programar_entrega(self):

        return programar_entrega_venta_si_autorizada(
            codigo_proceso=self.codigo_proceso,
        )

    @patch(
        "web.services.ventas."
        "preparar_solicitud_envio_whatsapp"
    )
    def test_venta_sin_pago_no_programa_entrega(
        self,
        preparar,
    ):

        venta = self.registrar_venta()

        self.registrar_autorizacion(venta)

        resultado = self.programar_entrega()

        self.assertIsNone(resultado)

        preparar.assert_not_called()

        self.comprobar_operacion_sin_consumo()

    @patch(
        "web.services.ventas."
        "preparar_solicitud_envio_whatsapp",
        return_value=(100, 3),
    )
    def test_autorizacion_antes_del_pago(
        self,
        preparar,
    ):

        venta = self.registrar_venta()

        self.registrar_autorizacion(venta)

        self.confirmar_pago()

        preparar.assert_called_once_with(
            codigo_proceso=self.codigo_proceso,
            destinatario=self.telefono_normalizado,
            clave_solicitud=(
                f"VENTA-{self.codigo_proceso}"
                f"-V{venta.version_autorizacion}"
            ),
        )

        # Una segunda confirmación no programa
        # nuevamente la entrega.

        self.confirmar_pago()

        self.assertEqual(
            preparar.call_count,
            1,
        )

        self.pago.refresh_from_db()

        self.assertEqual(
            self.pago.creditos_usados,
            1,
        )

    @patch(
        "web.services.ventas."
        "preparar_solicitud_envio_whatsapp",
        return_value=(100, 3),
    )
    def test_autorizacion_despues_del_pago(
        self,
        preparar,
    ):

        venta = self.registrar_venta()

        self.confirmar_pago()

        preparar.assert_not_called()

        venta.refresh_from_db()

        self.registrar_autorizacion(venta)

        resultado = self.programar_entrega()

        self.assertEqual(
            resultado,
            (100, 3),
        )

        preparar.assert_called_once_with(
            codigo_proceso=self.codigo_proceso,
            destinatario=self.telefono_normalizado,
            clave_solicitud=(
                f"VENTA-{self.codigo_proceso}"
                f"-V{venta.version_autorizacion}"
            ),
        )

        # Una vez vencida la conservación,
        # no se debe programar otra entrega.

        fecha_vencida = timezone.now() - timedelta(
            hours=settings.HORAS_CONSERVACION_IMAGENES,
            minutes=1,
        )

        PaqueteImagen.objects.filter(
            codigo_proceso=self.codigo_proceso,
        ).update(
            fecha_cierre=fecha_vencida,
        )

        self.assertIsNone(
            self.programar_entrega()
        )

        self.assertEqual(
            preparar.call_count,
            1,
        )

        self.pago.refresh_from_db()

        self.assertEqual(
            self.pago.creditos_usados,
            1,
        )

class ConfirmarPagoViewTests(VentaPendienteBaseTests):

    def setUp(self):

        self.client.force_login(self.usuario)

        self.url = reverse(
            "web:confirmar_pago",
            args=[self.codigo_proceso],
        )

    def test_caja_confirma_pago_por_post(self):

        venta = self.registrar_venta()

        respuesta = self.client.post(
            self.url,
            follow=True,
        )

        self.assertRedirects(
            respuesta,
            reverse("web:caja"),
        )

        self.assertContains(
            respuesta,
            "Pago confirmado correctamente.",
        )

        venta.refresh_from_db()

        self.assertEqual(
            venta.estado,
            VentaFotografias.EstadoVenta.PAGADO,
        )

        self.pago.refresh_from_db()

        self.assertEqual(
            self.pago.creditos_usados,
            1,
        )

        self.assertEqual(
            self.pago.creditos_reservados,
            0,
        )

        # La venta ya no debe aparecer en Caja.

        respuesta = self.client.get(
            reverse("web:caja"),
            {
                "telefono": self.telefono,
            },
        )

        self.assertEqual(
            respuesta.context["ventas"],
            [],
        )

    def test_caja_restringe_metodo_y_acceso(self):

        venta = self.registrar_venta()

        respuesta = self.client.get(self.url)

        self.assertEqual(
            respuesta.status_code,
            405,
        )

        self.client.force_login(
            self.usuario_ajeno,
        )

        respuesta = self.client.post(self.url)

        self.assertEqual(
            respuesta.status_code,
            403,
        )

        self.client.logout()

        respuesta = self.client.post(self.url)

        self.assertEqual(
            respuesta.status_code,
            302,
        )

        venta.refresh_from_db()

        self.assertEqual(
            venta.estado,
            VentaFotografias.EstadoVenta.PENDIENTE,
        )

        self.comprobar_operacion_sin_consumo()

@override_settings(
    IMAGE_ENGINE_WHATSAPP_NUMBER="526560000000",
)
class QRVentaPagadaTests(VentaPendienteBaseTests):

    def setUp(self):

        self.client.force_login(self.usuario)

        self.url = reverse(
            "web:ver_imagenes",
            args=[self.codigo_proceso],
        )

    def confirmar_pago(self):

        return confirmar_pago_venta(
            usuario=self.usuario,
            codigo_proceso=self.codigo_proceso,
        )

    def test_venta_pagada_sin_autorizacion_muestra_qr(self):

        venta = self.registrar_venta()

        self.confirmar_pago()

        respuesta = self.client.get(self.url)

        self.assertEqual(
            respuesta.status_code,
            200,
        )

        self.assertTrue(
            respuesta.context["venta_pagada"]
        )

        self.assertFalse(
            respuesta.context["puede_modificar_venta"]
        )

        self.assertTrue(
            respuesta.context["puede_generar_qr"]
        )

        self.assertTrue(
            respuesta.context["qr_whatsapp"]
        )

        self.assertContains(
            respuesta,
            'id="card-qr-whatsapp"',
        )

        self.assertNotContains(
            respuesta,
            'id="form-venta"',
        )

        venta.refresh_from_db()

        self.assertEqual(
            venta.version_autorizacion,
            1,
        )

    def test_venta_pagada_oculta_qr_autorizado_o_vencido(self):

        venta = self.registrar_venta()

        self.confirmar_pago()

        # Venta pagada y vigente sin autorización.

        respuesta = self.client.get(self.url)

        self.assertTrue(
            respuesta.context["puede_generar_qr"]
        )

        # Simular autorización recibida.

        venta.refresh_from_db()

        self.registrar_autorizacion(venta)

        respuesta = self.client.get(self.url)

        self.assertFalse(
            respuesta.context["puede_generar_qr"]
        )

        self.assertIsNone(
            respuesta.context["qr_whatsapp"]
        )

        self.assertNotContains(
            respuesta,
            'id="card-qr-whatsapp"',
        )

        # Simular una venta pagada sin autorización
        # cuyo plazo de conservación ha vencido.

        venta.evento_solicitud = None

        venta.save(
            update_fields=["evento_solicitud"],
        )

        fecha_vencida = timezone.now() - timedelta(
            hours=settings.HORAS_CONSERVACION_IMAGENES,
            minutes=1,
        )

        PaqueteImagen.objects.filter(
            codigo_proceso=self.codigo_proceso,
        ).update(
            fecha_cierre=fecha_vencida,
        )

        respuesta = self.client.get(self.url)

        self.assertTrue(
            respuesta.context["venta_pagada"]
        )

        self.assertTrue(
            respuesta.context["operacion_vencida"]
        )

        self.assertFalse(
            respuesta.context["puede_generar_qr"]
        )

        self.assertFalse(
            respuesta.context["puede_modificar_venta"]
        )

        self.assertNotContains(
            respuesta,
            'id="card-qr-whatsapp"',
        )

        self.assertContains(
            respuesta,
            "Pago confirmado.",
        )

@override_settings(
    WHATSAPP_EVENTOS_PROTEGIDOS=(),
    WHATSAPP_ENVIO_HABILITADO=False,
)
class IntegracionComercialWhatsAppTests(
    VentaPendienteBaseTests
):

    def crear_evento_solicitud(
        self,
        venta,
        *,
        numero=1,
        telefono=None,
        token=None,
        fecha_recepcion=None,
    ):
        if token is None:
            token = generar_token_whatsapp(
                venta.codigo_proceso,
                venta.version_autorizacion,
            )

        if telefono is None:
            telefono = self.telefono_normalizado

        return EventoWhatsApp.objects.create(
            clave_evento=f"INTEGRACION-WA-{numero}",
            tipo=EventoWhatsApp.Tipo.MENSAJE,
            mensaje_id=f"META-INTEGRACION-{numero}",
            telefono=telefono,
            contenido={
                "type": "text",
                "text": {
                    "body": (
                        "Hola, quiero recibir mis fotografías "
                        "de IMAGE ENGINE. "
                        f"Referencia: {token}"
                    ),
                },
            },
            fecha_recepcion=(
                fecha_recepcion or timezone.now()
            ),
        )

    def confirmar_pago(self):
        return confirmar_pago_venta(
            usuario=self.usuario,
            codigo_proceso=self.codigo_proceso,
        )

    def comprobar_pago_confirmado(self, venta):
        venta.refresh_from_db()
        self.pago.refresh_from_db()

        self.assertEqual(
            venta.estado,
            VentaFotografias.EstadoVenta.PAGADO,
        )

        self.assertIsNotNone(venta.fecha_pago)

        self.assertEqual(
            venta.confirmado_por_id,
            self.usuario.pk,
        )

        self.assertEqual(
            self.pago.creditos_reservados,
            0,
        )

        self.assertEqual(
            self.pago.creditos_usados,
            1,
        )

        paquetes = PaqueteImagen.objects.filter(
            codigo_proceso=self.codigo_proceso,
        )

        self.assertEqual(paquetes.count(), 2)

        self.assertFalse(
            paquetes.exclude(
                estado=PaqueteImagen.EstadoPaquete.CERRADO,
                fecha_cierre__isnull=False,
            ).exists()
        )

        self.assertEqual(
            paquetes.filter(
                estado_credito=(
                    PaqueteImagen.EstadoCredito.CONSUMIDO
                ),
            ).count(),
            1,
        )

        self.assertEqual(
            paquetes.filter(
                estado_credito=(
                    PaqueteImagen.EstadoCredito.LIBERADO
                ),
            ).count(),
            1,
        )

    def comprobar_entrega_preparada(self, venta):
        intentos = IntentoEntrega.objects.filter(
            codigo_proceso=self.codigo_proceso,
        )

        self.assertEqual(intentos.count(), 1)

        intento = intentos.get()

        self.assertEqual(
            intento.canal,
            IntentoEntrega.Canal.WHATSAPP,
        )

        self.assertEqual(
            intento.estado,
            IntentoEntrega.Estado.PENDIENTE,
        )

        self.assertEqual(
            intento.destinatario,
            self.telefono_normalizado,
        )

        self.assertEqual(
            intento.clave_idempotencia,
            (
                f"WHATSAPP-VENTA-{venta.codigo_proceso}"
                f"-V{venta.version_autorizacion}"
            ),
        )

        entregas = IntentoEntregaImagen.objects.filter(
            intento=intento,
        )

        self.assertEqual(entregas.count(), 3)

        self.assertEqual(
            set(
                entregas.values_list(
                    "imagen_id",
                    flat=True,
                )
            ),
            set(self.imagenes_ids[:3]),
        )

        self.assertFalse(
            entregas.exclude(
                estado=IntentoEntregaImagen.Estado.PENDIENTE,
            ).exists()
        )

        return intento

    def comprobar_evento_procesado(self, evento):
        evento.refresh_from_db()

        self.assertEqual(
            evento.estado_procesamiento,
            EventoWhatsApp.EstadoProcesamiento.PROCESADO,
        )

        self.assertIsNotNone(
            evento.fecha_procesamiento,
        )

    def test_solicitud_whatsapp_antes_del_pago(self):
        venta = self.registrar_venta()

        evento = self.crear_evento_solicitud(venta)

        resultado = procesar_mensaje_whatsapp(
            evento.pk,
        )

        self.assertTrue(resultado)

        venta.refresh_from_db()

        self.assertEqual(
            venta.estado,
            VentaFotografias.EstadoVenta.PENDIENTE,
        )

        self.assertEqual(
            venta.evento_solicitud_id,
            evento.pk,
        )

        self.comprobar_evento_procesado(evento)

        # Sin pago: no consumir créditos ni crear entrega.
        self.comprobar_operacion_sin_consumo()

        # Confirmar el pago con almacenamiento disponible.
        storage = Imagen._meta.get_field(
            "imagen_procesada"
        ).storage

        with patch.object(
            storage,
            "exists",
            return_value=True,
        ):
            self.confirmar_pago()

        self.comprobar_pago_confirmado(venta)
        self.comprobar_entrega_preparada(venta)

    def test_pago_antes_de_solicitud_whatsapp(self):
        venta = self.registrar_venta()

        self.confirmar_pago()

        self.comprobar_pago_confirmado(venta)

        self.assertIsNone(
            venta.evento_solicitud_id,
        )

        self.assertFalse(
            IntentoEntrega.objects.filter(
                codigo_proceso=self.codigo_proceso,
            ).exists()
        )

        evento = self.crear_evento_solicitud(venta)

        storage = Imagen._meta.get_field(
            "imagen_procesada"
        ).storage

        with patch.object(
            storage,
            "exists",
            return_value=True,
        ):
            resultado = procesar_mensaje_whatsapp(
                evento.pk,
            )

        self.assertTrue(resultado)

        venta.refresh_from_db()

        self.assertEqual(
            venta.evento_solicitud_id,
            evento.pk,
        )

        self.comprobar_evento_procesado(evento)
        self.comprobar_pago_confirmado(venta)
        self.comprobar_entrega_preparada(venta)

    def test_solicitud_duplicada_y_pago_repetido(self):
        venta = self.registrar_venta()

        evento_original = self.crear_evento_solicitud(
            venta,
            numero=1,
        )

        self.assertTrue(
            procesar_mensaje_whatsapp(
                evento_original.pk,
            )
        )

        storage = Imagen._meta.get_field(
            "imagen_procesada"
        ).storage

        with patch.object(
            storage,
            "exists",
            return_value=True,
        ):
            self.confirmar_pago()

            intento_original = (
                self.comprobar_entrega_preparada(venta)
            )

            venta.refresh_from_db()
            fecha_pago_original = venta.fecha_pago

            evento_duplicado = (
                self.crear_evento_solicitud(
                    venta,
                    numero=2,
                )
            )

            self.assertTrue(
                procesar_mensaje_whatsapp(
                    evento_duplicado.pk,
                )
            )

            # El mismo evento no debe procesarse nuevamente.
            self.assertFalse(
                procesar_mensaje_whatsapp(
                    evento_original.pk,
                )
            )

            # Una segunda confirmación no consume créditos.
            self.confirmar_pago()

        self.comprobar_pago_confirmado(venta)

        intento_final = (
            self.comprobar_entrega_preparada(venta)
        )

        self.assertEqual(
            intento_original.pk,
            intento_final.pk,
        )

        self.assertEqual(
            venta.fecha_pago,
            fecha_pago_original,
        )

        self.assertEqual(
            venta.evento_solicitud_id,
            evento_original.pk,
        )

        self.comprobar_evento_procesado(
            evento_duplicado,
        )

    def test_solicitud_de_remitente_no_autorizado(self):
        venta = self.registrar_venta()

        evento = self.crear_evento_solicitud(
            venta,
            telefono="526569999999",
        )

        resultado = procesar_mensaje_whatsapp(
            evento.pk,
        )

        self.assertFalse(resultado)

        venta.refresh_from_db()
        evento.refresh_from_db()

        self.assertEqual(
            venta.estado,
            VentaFotografias.EstadoVenta.PENDIENTE,
        )

        self.assertIsNone(
            venta.evento_solicitud_id,
        )

        self.assertEqual(
            evento.estado_procesamiento,
            EventoWhatsApp.EstadoProcesamiento.ERROR,
        )

        self.assertTrue(evento.mensaje_error)

        self.comprobar_operacion_sin_consumo()

    def test_rechazar_qr_de_version_anterior(self):
        venta = self.registrar_venta()

        version_original = venta.version_autorizacion

        token_original = generar_token_whatsapp(
            venta.codigo_proceso,
            version_original,
        )

        # Modificar la selección antes del pago.
        self.registrar_venta(
            imagenes_ids=self.imagenes_ids[:2],
        )

        venta.refresh_from_db()

        self.assertEqual(
            venta.version_autorizacion,
            version_original + 1,
        )

        evento = self.crear_evento_solicitud(
            venta,
            token=token_original,
        )

        self.assertFalse(
            procesar_mensaje_whatsapp(evento.pk)
        )

        venta.refresh_from_db()
        evento.refresh_from_db()

        self.assertIsNone(
            venta.evento_solicitud_id,
        )

        self.assertEqual(
            evento.estado_procesamiento,
            EventoWhatsApp.EstadoProcesamiento.ERROR,
        )

        self.assertTrue(evento.mensaje_error)

        self.assertEqual(
            self.obtener_seleccion(),
            set(self.imagenes_ids[:2]),
        )

        self.comprobar_operacion_sin_consumo()

    def test_qr_vigente_al_recibirlo_y_vencido_al_procesarlo(
        self,
    ):
        venta = self.registrar_venta()

        ahora = timezone.now()

        timestamp_emision = int(
            ahora.timestamp()
        ) - TOKEN_MAX_AGE - 60

        with patch(
            "django.core.signing.time.time",
            return_value=timestamp_emision,
        ):
            token = generar_token_whatsapp(
                venta.codigo_proceso,
                venta.version_autorizacion,
            )

        # El mensaje llegó 30 segundos antes
        # del vencimiento del QR.
        fecha_recepcion = datetime.fromtimestamp(
            timestamp_emision + TOKEN_MAX_AGE - 30,
            tz=datetime_timezone.utc,
        )

        evento = self.crear_evento_solicitud(
            venta,
            token=token,
            fecha_recepcion=fecha_recepcion,
        )

        # El token ya está vencido en el momento actual.
        with self.assertRaises(ValueError):
            validar_token_whatsapp(token)

        # Pero estaba vigente cuando llegó el mensaje.
        self.assertTrue(
            procesar_mensaje_whatsapp(evento.pk)
        )

        venta.refresh_from_db()

        self.assertEqual(
            venta.evento_solicitud_id,
            evento.pk,
        )

        self.comprobar_evento_procesado(evento)
        self.comprobar_operacion_sin_consumo()

        # La autorización sigue siendo válida para el pago.
        storage = Imagen._meta.get_field(
            "imagen_procesada"
        ).storage

        with patch.object(
            storage,
            "exists",
            return_value=True,
        ):
            self.confirmar_pago()

        self.comprobar_pago_confirmado(venta)
        self.comprobar_entrega_preparada(venta)

    def test_rechazar_qr_vencido_al_recibirlo(self):
        venta = self.registrar_venta()

        ahora = timezone.now()

        timestamp_emision = int(
            ahora.timestamp()
        ) - TOKEN_MAX_AGE - 120

        with patch(
            "django.core.signing.time.time",
            return_value=timestamp_emision,
        ):
            token = generar_token_whatsapp(
                venta.codigo_proceso,
                venta.version_autorizacion,
            )

        # El mensaje llegó 60 segundos después
        # del vencimiento del QR.
        fecha_recepcion = datetime.fromtimestamp(
            timestamp_emision + TOKEN_MAX_AGE + 60,
            tz=datetime_timezone.utc,
        )

        evento = self.crear_evento_solicitud(
            venta,
            token=token,
            fecha_recepcion=fecha_recepcion,
        )

        self.assertFalse(
            procesar_mensaje_whatsapp(evento.pk)
        )

        venta.refresh_from_db()
        evento.refresh_from_db()

        self.assertIsNone(
            venta.evento_solicitud_id,
        )

        self.assertEqual(
            evento.estado_procesamiento,
            EventoWhatsApp.EstadoProcesamiento.ERROR,
        )

        self.assertTrue(evento.mensaje_error)

        self.comprobar_operacion_sin_consumo()

    def test_recuperar_solicitud_por_error_temporal(self):
        venta = self.registrar_venta()

        self.confirmar_pago()
        self.comprobar_pago_confirmado(venta)

        fecha_pago_original = venta.fecha_pago

        evento = self.crear_evento_solicitud(venta)

        storage = Imagen._meta.get_field(
            "imagen_procesada"
        ).storage

        # Primer intento: almacenamiento no disponible.
        with patch.object(
            storage,
            "exists",
            side_effect=OSError(
                "Almacenamiento temporalmente no disponible."
            ),
        ):
            with self.assertLogs(
                "web.services.whatsapp_mensajes",
                level="ERROR",
            ):
                resultado = procesar_mensaje_whatsapp(
                    evento.pk,
                )

        self.assertFalse(resultado)

        venta.refresh_from_db()
        evento.refresh_from_db()

        # El pago anterior debe permanecer confirmado.
        self.comprobar_pago_confirmado(venta)

        self.assertEqual(
            venta.fecha_pago,
            fecha_pago_original,
        )

        # La preparación fallida debe revertirse.
        self.assertIsNone(
            venta.evento_solicitud_id,
        )

        self.assertFalse(
            IntentoEntrega.objects.filter(
                codigo_proceso=self.codigo_proceso,
            ).exists()
        )

        # El evento queda disponible para recuperación.
        self.assertEqual(
            evento.estado_procesamiento,
            EventoWhatsApp.EstadoProcesamiento.PENDIENTE,
        )

        self.assertEqual(
            evento.intentos_procesamiento,
            1,
        )

        self.assertIsNotNone(
            evento.fecha_proximo_intento,
        )

        # Simular que transcurrió el tiempo de espera.
        EventoWhatsApp.objects.filter(
            pk=evento.pk,
        ).update(
            fecha_proximo_intento=(
                timezone.now() - timedelta(seconds=1)
            ),
        )

        # Segundo intento: almacenamiento disponible.
        with patch.object(
            storage,
            "exists",
            return_value=True,
        ):
            resultado = procesar_mensaje_whatsapp(
                evento.pk,
            )

        self.assertTrue(resultado)

        venta.refresh_from_db()
        evento.refresh_from_db()

        self.assertEqual(
            venta.evento_solicitud_id,
            evento.pk,
        )

        self.assertEqual(
            evento.intentos_procesamiento,
            2,
        )

        self.assertEqual(
            venta.fecha_pago,
            fecha_pago_original,
        )

        self.comprobar_evento_procesado(evento)
        self.comprobar_pago_confirmado(venta)
        self.comprobar_entrega_preparada(venta)

    def generar_fotografia_prueba(self):
        buffer = BytesIO()

        with PILImage.new(
            "RGB",
            (800, 600),
            color="white",
        ) as fotografia:
            fotografia.save(
                buffer,
                format="JPEG",
                quality=95,
            )

        return buffer.getvalue()

    def preparar_venta_autorizada(self):
        venta = self.registrar_venta()

        evento = self.crear_evento_solicitud(venta)

        self.assertTrue(
            procesar_mensaje_whatsapp(evento.pk)
        )

        storage = Imagen._meta.get_field(
            "imagen_procesada"
        ).storage

        with patch.object(
            storage,
            "exists",
            return_value=True,
        ):
            self.confirmar_pago()

        self.comprobar_pago_confirmado(venta)

        intento = self.comprobar_entrega_preparada(
            venta,
        )

        return venta, intento

    def ejecutar_entrega(self, intento):
        return ejecutar_solicitud_whatsapp(
            intento_id=intento.pk,
            access_token="TOKEN-PRUEBA",
            phone_number_id="PHONE-ID-PRUEBA",
        )

    @override_settings(
        WHATSAPP_ENVIO_HABILITADO=True,
    )
    @patch(
        "web.services.whatsapp_entrega."
        "enviar_imagen_whatsapp_meta"
    )
    @patch(
        "web.services.whatsapp_entrega."
        "subir_imagen_whatsapp_meta"
    )
    @patch(
        "web.services.whatsapp_entrega."
        "leer_fotografia_whatsapp"
    )
    def test_ejecutar_entrega_pagada_y_autorizada(
        self,
        leer_fotografia,
        subir_imagen,
        enviar_imagen,
    ):
        venta, intento = (
            self.preparar_venta_autorizada()
        )

        fecha_pago_original = venta.fecha_pago

        leer_fotografia.return_value = (
            self.generar_fotografia_prueba(),
            "fotografia.jpg",
        )

        subir_imagen.side_effect = [
            "MEDIA-001",
            "MEDIA-002",
            "MEDIA-003",
        ]

        enviar_imagen.side_effect = [
            "META-001",
            "META-002",
            "META-003",
        ]

        storage = Imagen._meta.get_field(
            "imagen_procesada"
        ).storage

        with patch.object(
            storage,
            "exists",
            return_value=True,
        ):
            resultado = self.ejecutar_entrega(intento)

        print("\nRESULTADO DEL EJECUTOR:")
        print(resultado)

        print("\nDETALLE DE ENTREGAS:")

        for entrega in IntentoEntregaImagen.objects.filter(
            intento=intento,
        ):
            print(
                f"ID: {entrega.pk} | "
                f"Estado: {entrega.estado} | "
                f"Error: {entrega.mensaje_error}"
            )

        print("\nLLAMADAS A SERVICIOS:")
        print("Lectura:", leer_fotografia.call_count)
        print("Carga:", subir_imagen.call_count)
        print("Envio:", enviar_imagen.call_count)

        self.assertEqual(
            resultado,
            {
                "iniciado": True,
                "fotografias": 3,
                "aceptadas": 3,
                "fallidas": 0,
            },
        )

        intento.refresh_from_db()

        self.assertEqual(
            intento.estado,
            IntentoEntrega.Estado.ENVIADO,
        )

        self.assertIsNotNone(
            intento.fecha_inicio_envio,
        )

        self.assertIsNotNone(
            intento.fecha_envio,
        )

        entregas = IntentoEntregaImagen.objects.filter(
            intento=intento,
        )

        self.assertEqual(entregas.count(), 3)

        self.assertFalse(
            entregas.exclude(
                estado=(
                    IntentoEntregaImagen.Estado.ACEPTADA
                ),
                fecha_aceptacion__isnull=False,
            ).exists()
        )

        self.assertEqual(
            set(
                entregas.values_list(
                    "meta_message_id",
                    flat=True,
                )
            ),
            {
                "META-001",
                "META-002",
                "META-003",
            },
        )

        imagenes = Imagen.objects.filter(
            pk__in=self.imagenes_ids[:3],
        )

        self.assertEqual(imagenes.count(), 3)

        self.assertFalse(
            imagenes.exclude(
                estado_proceso=(
                    Imagen.EstadoProceso.ENVIADA
                ),
                fecha_envio__isnull=False,
            ).exists()
        )

        self.assertEqual(
            leer_fotografia.call_count,
            3,
        )

        self.assertEqual(
            subir_imagen.call_count,
            3,
        )

        self.assertEqual(
            enviar_imagen.call_count,
            3,
        )

        for llamada in enviar_imagen.call_args_list:
            self.assertEqual(
                llamada.kwargs["telefono_destino"],
                self.telefono_normalizado,
            )

        fecha_envio_original = intento.fecha_envio

        # Una segunda ejecución no debe enviar nada.
        resultado_repetido = self.ejecutar_entrega(
            intento,
        )

        self.assertEqual(
            resultado_repetido,
            {
                "iniciado": False,
                "fotografias": 0,
                "aceptadas": 0,
                "fallidas": 0,
            },
        )

        self.assertEqual(
            leer_fotografia.call_count,
            3,
        )

        self.assertEqual(
            subir_imagen.call_count,
            3,
        )

        self.assertEqual(
            enviar_imagen.call_count,
            3,
        )

        intento.refresh_from_db()

        self.assertEqual(
            intento.estado,
            IntentoEntrega.Estado.ENVIADO,
        )

        self.assertEqual(
            intento.fecha_envio,
            fecha_envio_original,
        )

        self.comprobar_pago_confirmado(venta)

        self.assertEqual(
            venta.fecha_pago,
            fecha_pago_original,
        )

    @override_settings(
        WHATSAPP_ENVIO_HABILITADO=True,
    )
    @patch(
        "web.services.whatsapp_entrega."
        "enviar_imagen_whatsapp_meta"
    )
    @patch(
        "web.services.whatsapp_entrega."
        "subir_imagen_whatsapp_meta"
    )
    @patch(
        "web.services.whatsapp_entrega."
        "leer_fotografia_whatsapp"
    )
    def test_bloquear_entrega_sin_autorizacion(
        self,
        leer_fotografia,
        subir_imagen,
        enviar_imagen,
    ):
        venta = self.registrar_venta()

        self.confirmar_pago()

        self.comprobar_pago_confirmado(venta)

        self.assertIsNone(
            venta.evento_solicitud_id,
        )

        self.assertFalse(
            IntentoEntrega.objects.filter(
                codigo_proceso=self.codigo_proceso,
            ).exists()
        )

        storage = Imagen._meta.get_field(
            "imagen_procesada"
        ).storage

        # Simular un intento creado fuera del
        # coordinador comercial autorizado.
        with patch.object(
            storage,
            "exists",
            return_value=True,
        ):
            intento_id, cantidad = (
                preparar_solicitud_envio_whatsapp(
                    codigo_proceso=self.codigo_proceso,
                    destinatario=self.telefono_normalizado,
                    clave_solicitud="PRUEBA-SIN-AUTORIZACION",
                )
            )

        self.assertEqual(cantidad, 3)

        intento = IntentoEntrega.objects.get(
            pk=intento_id,
        )

        resultado = self.ejecutar_entrega(intento)

        self.assertEqual(
            resultado,
            {
                "iniciado": False,
                "fotografias": 0,
                "aceptadas": 0,
                "fallidas": 0,
            },
        )

        intento.refresh_from_db()

        self.assertEqual(
            intento.estado,
            IntentoEntrega.Estado.ERROR,
        )

        self.assertIn(
            "autorización",
            intento.mensaje_error.lower(),
        )

        self.assertIsNone(
            intento.fecha_inicio_envio,
        )

        self.assertIsNone(
            intento.fecha_envio,
        )

        leer_fotografia.assert_not_called()
        subir_imagen.assert_not_called()
        enviar_imagen.assert_not_called()

        self.comprobar_pago_confirmado(venta)

        self.assertIsNone(
            venta.evento_solicitud_id,
        )

    @override_settings(
        WHATSAPP_ENVIO_HABILITADO=True,
    )
    @patch(
        "web.services.whatsapp_entrega."
        "enviar_imagen_whatsapp_meta"
    )
    @patch(
        "web.services.whatsapp_entrega."
        "subir_imagen_whatsapp_meta"
    )
    @patch(
        "web.services.whatsapp_entrega."
        "leer_fotografia_whatsapp"
    )
    def test_bloquear_entrega_vencida(
        self,
        leer_fotografia,
        subir_imagen,
        enviar_imagen,
    ):
        venta, intento = (
            self.preparar_venta_autorizada()
        )

        evento_original_id = venta.evento_solicitud_id

        fecha_pago_original = venta.fecha_pago

        fecha_vencida = timezone.now() - timedelta(
            hours=settings.HORAS_CONSERVACION_IMAGENES,
            seconds=1,
        )

        # Simular que transcurrió el plazo
        # de conservación de las fotografías.
        PaqueteImagen.objects.filter(
            codigo_proceso=self.codigo_proceso,
        ).update(
            fecha_cierre=fecha_vencida,
        )

        resultado = self.ejecutar_entrega(intento)

        self.assertEqual(
            resultado,
            {
                "iniciado": False,
                "fotografias": 0,
                "aceptadas": 0,
                "fallidas": 0,
            },
        )

        intento.refresh_from_db()

        self.assertEqual(
            intento.estado,
            IntentoEntrega.Estado.ERROR,
        )

        self.assertIn(
            "vencido",
            intento.mensaje_error.lower(),
        )

        self.assertIsNone(
            intento.fecha_inicio_envio,
        )

        self.assertIsNone(
            intento.fecha_envio,
        )

        leer_fotografia.assert_not_called()
        subir_imagen.assert_not_called()
        enviar_imagen.assert_not_called()

        self.comprobar_pago_confirmado(venta)

        self.assertEqual(
            venta.evento_solicitud_id,
            evento_original_id,
        )

        self.assertEqual(
            venta.fecha_pago,
            fecha_pago_original,
        )

    def test_confirmaciones_tardias_actualizan_fotografias(self):
        from datetime import timedelta

        from web.services.whatsapp_envios import (
            registrar_imagen_enviada_whatsapp,
            registrar_imagen_entregada_whatsapp,
            registrar_imagen_leida_whatsapp,
        )

        venta, intento = self.preparar_venta_autorizada()

        entregas = list(
            IntentoEntregaImagen.objects
            .filter(intento=intento)
            .order_by("pk")
        )

        self.assertEqual(len(entregas), 3)

        casos = [
            (
                registrar_imagen_enviada_whatsapp,
                IntentoEntregaImagen.Estado.ENVIADA,
            ),
            (
                registrar_imagen_entregada_whatsapp,
                IntentoEntregaImagen.Estado.ENTREGADA,
            ),
            (
                registrar_imagen_leida_whatsapp,
                IntentoEntregaImagen.Estado.LEIDA,
            ),
        ]

        fecha_confirmacion = timezone.now()

        for numero, (entrega, caso) in enumerate(
            zip(entregas, casos),
            start=1,
        ):
            funcion, estado_esperado = caso

            with self.subTest(funcion=funcion.__name__):

                meta_message_id = f"META-TARDIO-{numero:03d}"

                IntentoEntregaImagen.objects.filter(
                    pk=entrega.pk,
                ).update(
                    estado=IntentoEntregaImagen.Estado.INCIERTA,
                    meta_message_id=meta_message_id,
                    mensaje_error="Resultado incierto",
                )

                imagen = Imagen.objects.get(
                    pk=entrega.imagen_id,
                )

                self.assertEqual(
                    imagen.estado_proceso,
                    Imagen.EstadoProceso.PROCESADA,
                )

                self.assertIsNone(imagen.fecha_envio)

                with patch(
                    "web.services.whatsapp_envios.timezone.now",
                    return_value=fecha_confirmacion,
                ):
                    resultado = funcion(meta_message_id)

                self.assertTrue(resultado)

                entrega.refresh_from_db()
                imagen.refresh_from_db()

                self.assertEqual(
                    entrega.estado,
                    estado_esperado,
                )

                self.assertEqual(
                    entrega.mensaje_error,
                    "",
                )

                self.assertEqual(
                    imagen.estado_proceso,
                    Imagen.EstadoProceso.ENVIADA,
                )

                self.assertEqual(
                    imagen.fecha_envio,
                    fecha_confirmacion,
                )

        # Una confirmación posterior no modifica
        # la fecha original del envío.
        fecha_posterior = (
            fecha_confirmacion + timedelta(minutes=5)
        )

        with patch(
            "web.services.whatsapp_envios.timezone.now",
            return_value=fecha_posterior,
        ):
            resultado = registrar_imagen_leida_whatsapp(
                "META-TARDIO-001"
            )

        self.assertTrue(resultado)

        imagen = Imagen.objects.get(
            pk=entregas[0].imagen_id,
        )

        self.assertEqual(
            imagen.fecha_envio,
            fecha_confirmacion,
        )

        # Una notificación duplicada no modifica registros.
        resultado = registrar_imagen_leida_whatsapp(
            "META-TARDIO-001"
        )

        self.assertFalse(resultado)

        imagen.refresh_from_db()

        self.assertEqual(
            imagen.fecha_envio,
            fecha_confirmacion,
        )

        self.comprobar_pago_confirmado(venta)

class HistorialVentasTests(VentaPendienteBaseTests):

    @classmethod
    def setUpTestData(cls):

        super().setUpTestData()

        User = get_user_model()

        cls.usuario_sector = User.objects.create_user(
            username="sector_ventas",
            password="Test12345!",
        )

        cls.sector.usuario = cls.usuario_sector
        cls.sector.save(update_fields=["usuario"])

        cls.sector_ajeno = Sector.objects.create(
            ciudad=cls.ciudad,
            codigo_sector="JUAREZ002",
            nombre="Sector Externo",
            representante="Representante Externo",
            telefono1="6560000002",
        )

        cls.unidad_externa = UnidadVenta.objects.create(
            sector=cls.sector_ajeno,
            nombre="Unidad Externa",
            whatsapp="6560000002",
        )

        cls.venta_otra_unidad = (
            VentaFotografias.objects.create(
                codigo_proceso="VENTA-OTRA-UNIDAD",
                unidad_venta=cls.unidad_ajena,
                estado=(
                    VentaFotografias.EstadoVenta.CANCELADO
                ),
            )
        )

        cls.venta_externa = (
            VentaFotografias.objects.create(
                codigo_proceso="VENTA-EXTERNA",
                unidad_venta=cls.unidad_externa,
            )
        )

    def obtener_ids_ventas(self, ventas):

        return set(
            ventas.values_list("pk", flat=True)
        )

    # ==========================================
    # ALCANCE COMERCIAL
    # ==========================================

    def test_unidad_consulta_solo_sus_ventas(self):

        venta = self.registrar_venta()

        ventas = obtener_ventas_consultables(
            usuario=self.usuario,
        )

        self.assertEqual(
            self.obtener_ids_ventas(ventas),
            {venta.pk},
        )

        resultado = ventas.get()

        self.assertEqual(
            resultado.telefono_whatsapp,
            self.telefono_normalizado,
        )

        self.assertEqual(
            resultado.total_fotografias,
            3,
        )

        self.assertEqual(
            resultado.creditos_consumidos,
            0,
        )

    def test_sector_consulta_sus_unidades(self):

        venta = self.registrar_venta()

        self.unidad_ajena.activo = False

        self.unidad_ajena.save(
            update_fields=["activo"],
        )

        ventas = obtener_ventas_consultables(
            usuario=self.usuario_sector,
        )

        self.assertEqual(
            self.obtener_ids_ventas(ventas),
            {
                venta.pk,
                self.venta_otra_unidad.pk,
            },
        )

    def test_filtro_unidad_respeta_ambito(self):

        venta = self.registrar_venta()

        casos = (
            (
                self.usuario_sector,
                self.unidad_venta.pk,
                {venta.pk},
            ),
            (
                self.usuario_sector,
                self.unidad_ajena.pk,
                {self.venta_otra_unidad.pk},
            ),
            (
                self.usuario_sector,
                self.unidad_externa.pk,
                set(),
            ),
            (
                self.usuario,
                self.unidad_ajena.pk,
                set(),
            ),
            (
                self.usuario_sector,
                "invalido",
                set(),
            ),
            (
                self.usuario_sector,
                "-1",
                set(),
            ),
        )

        for usuario, unidad_id, esperadas in casos:

            with self.subTest(
                usuario=usuario.username,
                unidad_id=unidad_id,
            ):

                ventas = consultar_ventas(
                    usuario=usuario,
                    filtros={
                        "unidad_venta": str(unidad_id),
                    },
                )

                self.assertEqual(
                    self.obtener_ids_ventas(ventas),
                    esperadas,
                )

    # ==========================================
    # FILTROS
    # ==========================================

    def test_filtros_telefono_estado_y_fechas(self):

        venta = self.registrar_venta()

        hoy = timezone.localdate()

        ayer = hoy - timedelta(days=1)

        VentaFotografias.objects.filter(
            pk=self.venta_otra_unidad.pk,
        ).update(
            fecha_creacion=(
                timezone.now() - timedelta(days=1)
            ),
        )

        casos = (
            (
                {"telefono": self.telefono},
                {venta.pk},
            ),
            (
                {"telefono": self.telefono_normalizado},
                {venta.pk},
            ),
            (
                {"estado": "PENDIENTE"},
                {venta.pk},
            ),
            (
                {"estado": "CANCELADO"},
                {self.venta_otra_unidad.pk},
            ),
            (
                {"estado": "INVALIDO"},
                set(),
            ),
            (
                {
                    "fecha_desde": hoy,
                    "fecha_hasta": hoy,
                },
                {venta.pk},
            ),
            (
                {
                    "fecha_desde": ayer,
                    "fecha_hasta": ayer,
                },
                {self.venta_otra_unidad.pk},
            ),
            (
                {
                    "telefono": self.telefono,
                    "estado": "CANCELADO",
                },
                set(),
            ),
        )

        for filtros, esperadas in casos:

            with self.subTest(filtros=filtros):

                ventas = consultar_ventas(
                    usuario=self.usuario_sector,
                    filtros=filtros,
                )

                self.assertEqual(
                    self.obtener_ids_ventas(ventas),
                    esperadas,
                )

    # ==========================================
    # CONSERVACION DEL HISTORIAL
    # ==========================================

    def test_venta_consultable_sin_archivos(self):

        venta = self.registrar_venta()

        confirmar_pago_venta(
            usuario=self.usuario,
            codigo_proceso=self.codigo_proceso,
        )

        venta.refresh_from_db()

        fecha_pago = venta.fecha_pago

        Imagen.objects.filter(
            paquete__codigo_proceso=self.codigo_proceso,
        ).update(
            imagen_procesada=None,
        )

        resultado = obtener_ventas_consultables(
            usuario=self.usuario,
        ).get(
            pk=venta.pk,
        )

        self.assertEqual(
            resultado.estado,
            VentaFotografias.EstadoVenta.PAGADO,
        )

        self.assertEqual(
            resultado.fecha_pago,
            fecha_pago,
        )

        self.assertEqual(
            resultado.total_fotografias,
            3,
        )

        self.assertEqual(
            resultado.telefono_whatsapp,
            self.telefono_normalizado,
        )

        self.assertEqual(
            resultado.creditos_consumidos,
            1,
        )

    # ==========================================
    # AUTORIZACION
    # ==========================================

    def test_rechazar_usuarios_no_autorizados(self):

        User = get_user_model()

        administrador = User.objects.create_superuser(
            username="admin_historial",
            password="Test12345!",
        )

        staff = User.objects.create_user(
            username="staff_historial",
            password="Test12345!",
            is_staff=True,
        )

        sin_asignacion = User.objects.create_user(
            username="sin_asignacion_historial",
            password="Test12345!",
        )

        for usuario in (
            administrador,
            staff,
            sin_asignacion,
        ):

            with self.subTest(
                usuario=usuario.username,
            ):

                with self.assertRaises(PermissionDenied):

                    obtener_ambito_ventas(usuario)

                with self.assertRaises(PermissionDenied):

                    obtener_ventas_consultables(
                        usuario=usuario,
                    )

                self.client.force_login(usuario)

                respuesta = self.client.get(
                    reverse("web:historial_ventas"),
                )

                self.assertRedirects(
                    respuesta,
                    reverse("web:inicio"),
                    fetch_redirect_response=False,
                )

    # ==========================================
    # VISTA Y DASHBOARD
    # ==========================================

    def test_historial_unidad_venta(self):

        venta = self.registrar_venta()

        self.client.force_login(self.usuario)

        respuesta = self.client.get(
            reverse("web:historial_ventas"),
        )

        self.assertEqual(
            respuesta.status_code,
            200,
        )

        self.assertFalse(
            respuesta.context["es_sector"],
        )

        self.assertEqual(
            respuesta.context["total_registros"],
            1,
        )

        self.assertEqual(
            respuesta.context["filtros"]["fecha_desde"],
            timezone.localdate(),
        )

        self.assertEqual(
            respuesta.context["filtros"]["fecha_hasta"],
            timezone.localdate(),
        )

        self.assertContains(
            respuesta,
            venta.codigo_proceso,
        )

        self.assertContains(
            respuesta,
            "Ver imágenes",
        )

        self.assertNotContains(
            respuesta,
            'name="unidad_venta"',
        )

        self.assertNotContains(
            respuesta,
            self.venta_otra_unidad.codigo_proceso,
        )

        self.assertNotContains(
            respuesta,
            self.venta_externa.codigo_proceso,
        )

        # Venta pendiente: sin créditos consumidos.

        self.assertEqual(
            respuesta.context["total_creditos"],
            0,
        )

        # Confirmar el pago.

        confirmar_pago_venta(
            usuario=self.usuario,
            codigo_proceso=self.codigo_proceso,
        )

        respuesta = self.client.get(
            reverse("web:historial_ventas"),
        )

        self.assertEqual(
            respuesta.status_code,
            200,
        )

        self.assertEqual(
            respuesta.context["total_creditos"],
            1,
        )

        self.assertEqual(
            respuesta.context["ventas"][0].creditos_consumidos,
            1,
        )

        self.assertContains(
            respuesta,
            "Total de créditos consumidos",
        )

    def test_historial_sector(self):

        venta = self.registrar_venta()

        confirmar_pago_venta(
            usuario=self.usuario,
            codigo_proceso=self.codigo_proceso,
        )

        self.client.force_login(
            self.usuario_sector,
        )

        url = reverse("web:historial_ventas")

        respuesta = self.client.get(url)

        self.assertEqual(
            respuesta.status_code,
            200,
        )

        self.assertTrue(
            respuesta.context["es_sector"],
        )

        self.assertEqual(
            respuesta.context["total_registros"],
            2,
        )
        self.assertEqual(
            respuesta.context["total_creditos"],
            1,
        )
        self.assertEqual(
            respuesta.context["filtros"]["fecha_desde"],
            timezone.localdate(),
        )

        self.assertEqual(
            respuesta.context["filtros"]["fecha_hasta"],
            timezone.localdate(),
        )

        self.assertEqual(
            set(
                respuesta.context[
                    "unidades_venta"
                ].values_list("pk", flat=True)
            ),
            {
                self.unidad_venta.pk,
                self.unidad_ajena.pk,
            },
        )

        self.assertContains(
            respuesta,
            'name="unidad_venta"',
        )

        self.assertContains(
            respuesta,
            venta.codigo_proceso,
        )

        self.assertContains(
            respuesta,
            self.venta_otra_unidad.codigo_proceso,
        )

        self.assertNotContains(
            respuesta,
            self.venta_externa.codigo_proceso,
        )

        self.assertNotContains(
            respuesta,
            "Ver imágenes",
        )

        respuesta = self.client.get(
            url,
            {
                "unidad_venta": self.unidad_ajena.pk,
            },
        )

        self.assertEqual(
            respuesta.context["total_registros"],
            1,
        )
        self.assertEqual(
            respuesta.context["total_creditos"],
            0,
        )
        self.assertContains(
            respuesta,
            self.venta_otra_unidad.codigo_proceso,
        )

        respuesta = self.client.get(
            url,
            {
                "unidad_venta": self.unidad_externa.pk,
            },
        )

        self.assertEqual(
            respuesta.status_code,
            200,
        )

        self.assertEqual(
            respuesta.context["total_registros"],
            0,
        )
        self.assertEqual(
            respuesta.context["total_creditos"],
            0,
        )

    def test_dashboard_acceso_historial_ventas(self):

        for usuario in (
            self.usuario,
            self.usuario_sector,
        ):

            with self.subTest(
                usuario=usuario.username,
            ):

                self.client.force_login(usuario)

                respuesta = self.client.get(
                    reverse("web:inicio"),
                )

                self.assertEqual(
                    respuesta.status_code,
                    200,
                )

                self.assertContains(
                    respuesta,
                    reverse("web:historial_ventas"),
                )

                self.assertContains(
                    respuesta,
                    "Historial de ventas",
                )

    def test_historial_operaciones_estados_comerciales(self):

        self.client.force_login(self.usuario)

        url = reverse("web:historial_operaciones")

        # ======================================
        # 1. OPERACION LISTA SIN VENTA
        # ======================================

        respuesta = self.client.get(url)

        self.assertEqual(
            respuesta.status_code,
            200,
        )

        self.assertContains(
            respuesta,
            self.codigo_proceso,
        )

        self.assertContains(
            respuesta,
            "Lista para seleccionar",
        )

        # ======================================
        # 2. VENTA PENDIENTE DE PAGO
        # ======================================

        self.registrar_venta()

        respuesta = self.client.get(url)

        self.assertContains(
            respuesta,
            "Pendiente de pago",
        )

        # ======================================
        # 3. VENTA PAGADA
        # ======================================

        confirmar_pago_venta(
            usuario=self.usuario,
            codigo_proceso=self.codigo_proceso,
        )

        respuesta = self.client.get(url)

        self.assertContains(
            respuesta,
            "Pagada",
        )

        self.assertNotContains(
            respuesta,
            "Pendiente de pago",
        )

        # ======================================
        # 4. OPERACION HISTORICA SIN VENTA
        # ======================================

        codigo_historico = "OPERACION-HISTORICA-001"

        PaqueteImagen.objects.create(
            numero_paquete=1,
            unidad_venta=self.unidad_venta,
            codigo_proceso=codigo_historico,
            estado=(
                PaqueteImagen.EstadoPaquete.CERRADO
            ),
            estado_credito=(
                PaqueteImagen.EstadoCredito.CONSUMIDO
            ),
            fecha_fin_proceso=timezone.now(),
            fecha_cierre=timezone.now(),
        )

        respuesta = self.client.get(url)

        self.assertContains(
            respuesta,
            codigo_historico,
        )

        self.assertContains(
            respuesta,
            "Cerrada",
        )

        self.assertContains(
            respuesta,
            "Pagada",
        )

