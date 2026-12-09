import os
import sys
import subprocess

from io import StringIO

from django.conf import settings
from django.core.management import call_command
from threading import Event

from django.test import SimpleTestCase

import uuid
from unittest.mock import patch
from django.test import TestCase, override_settings
from django.utils import timezone
from django.core.files.base import ContentFile

from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from web.models import Fondo, Imagen
from web.services.procesamiento import procesar_variantes
from web.services.lease_procesamiento import (
    renovar_lease_procesamiento,
    HeartbeatProcesamiento,    
)
from web.services.limpieza_huerfanas import (
    es_archivo_huerfano,
)

from web.models import (
    Estado,
    Ciudad,
    Sector,
    UnidadVenta,
    Pago,
    PaqueteImagen,
    IntentoProcesamiento,
)
from web.services.incidencias import (
    puede_reintentar_procesamiento,
)


@override_settings(
    IMAGEN_LEASE_SEGUNDOS=300,
    IMAGEN_HEARTBEAT_SEGUNDOS=30,
    IMAGEN_PROCESAMIENTO_MAX_SEGUNDOS=900,
)
class LeaseProcesamientoTests(TestCase):

    @classmethod
    def setUpTestData(cls):

        estado = Estado.objects.create(
            nombre="Chihuahua",
            abreviacion="CHIH",
        )

        ciudad = Ciudad.objects.create(
            estado=estado,
            codigo_ciudad="000001",
            nombre="Ciudad Juárez",
        )

        sector = Sector.objects.create(
            ciudad=ciudad,
            codigo_sector="000001001",
            nombre="Sector Recuperación",
            representante="Representante Prueba",
            telefono1="6560000000",
        )

        cls.unidad = UnidadVenta.objects.create(
            sector=sector,
            nombre="Unidad Recuperación",
            whatsapp="6560000001",
        )

        cls.pago = Pago.objects.create(
            sector=sector,
            codigo_pago="TEST-RECUPERACION",
            anio=2026,
            semana=1,
            importe_pagado=Decimal("100.00"),
            paquetes_pagados=10,
            creditos_usados=0,
            creditos_reservados=2,
            precio_unitario=Decimal("10.00"),
        )

    def setUp(self):

        self.ahora = timezone.now()
        self.token = uuid.uuid4()
        self.codigo = "TEST-LEASE-001"

        self.paquete = PaqueteImagen.objects.create(
            numero_paquete=1,
            unidad_venta=self.unidad,
            pago=self.pago,
            codigo_proceso=self.codigo,
            estado=PaqueteImagen.EstadoPaquete.PROCESANDO,
            estado_credito=(
                PaqueteImagen.EstadoCredito.RESERVADO
            ),
            fecha_inicio_proceso=self.ahora,
            token_procesamiento=self.token,
            lease_procesamiento_hasta=(
                self.ahora + timedelta(seconds=60)
            ),
        )

    def test_renueva_lease_con_token_valido(self):

        vencimiento_anterior = (
            self.paquete.lease_procesamiento_hasta
        )

        resultado = renovar_lease_procesamiento(
            self.codigo,
            self.token,
        )

        self.assertTrue(resultado)

        self.paquete.refresh_from_db()

        self.assertGreater(
            self.paquete.lease_procesamiento_hasta,
            vencimiento_anterior,
        )

        self.assertEqual(
            self.paquete.token_procesamiento,
            self.token,
        )

    def test_rechaza_token_incorrecto(self):

        vencimiento_anterior = (
            self.paquete.lease_procesamiento_hasta
        )

        resultado = renovar_lease_procesamiento(
            self.codigo,
            uuid.uuid4(),
        )

        self.assertFalse(resultado)

        self.paquete.refresh_from_db()

        self.assertEqual(
            self.paquete.lease_procesamiento_hasta,
            vencimiento_anterior,
        )

    def test_rechaza_lease_vencido(self):

        vencimiento = (
            timezone.now() - timedelta(seconds=1)
        )

        PaqueteImagen.objects.filter(
            pk=self.paquete.pk,
        ).update(
            lease_procesamiento_hasta=vencimiento,
        )

        resultado = renovar_lease_procesamiento(
            self.codigo,
            self.token,
        )

        self.assertFalse(resultado)

        self.paquete.refresh_from_db()

        self.assertEqual(
            self.paquete.lease_procesamiento_hasta,
            vencimiento,
        )

    def test_rechaza_operacion_sin_token(self):

        PaqueteImagen.objects.filter(
            pk=self.paquete.pk,
        ).update(
            token_procesamiento=None,
        )

        resultado = renovar_lease_procesamiento(
            self.codigo,
            None,
        )

        self.assertFalse(resultado)

    def test_rechaza_operacion_finalizada(self):

        PaqueteImagen.objects.filter(
            pk=self.paquete.pk,
        ).update(
            estado=PaqueteImagen.EstadoPaquete.LISTO,
        )

        resultado = renovar_lease_procesamiento(
            self.codigo,
            self.token,
        )

        self.assertFalse(resultado)

    def test_renovacion_no_modifica_creditos(self):

        resultado = renovar_lease_procesamiento(
            self.codigo,
            self.token,
        )

        self.assertTrue(resultado)

        self.pago.refresh_from_db()
        self.paquete.refresh_from_db()

        self.assertEqual(
            self.pago.creditos_reservados,
            2,
        )

        self.assertEqual(
            self.pago.creditos_usados,
            0,
        )

        self.assertEqual(
            self.pago.creditos_disponibles,
            8,
        )

        self.assertEqual(
            self.paquete.estado_credito,
            PaqueteImagen.EstadoCredito.RESERVADO,
        )


    def test_renovacion_respeta_limite_maximo(self):

        fecha_inicio = self.ahora - timedelta(
            seconds=800
        )

        PaqueteImagen.objects.filter(
            pk=self.paquete.pk,
        ).update(
            fecha_inicio_proceso=fecha_inicio,
        )

        with patch(
            "web.services.lease_procesamiento.timezone.now",
            return_value=self.ahora,
        ):
            resultado = renovar_lease_procesamiento(
                self.codigo,
                self.token,
            )

        self.assertTrue(resultado)

        self.paquete.refresh_from_db()

        self.assertEqual(
            self.paquete.lease_procesamiento_hasta,
            fecha_inicio + timedelta(seconds=900),
        )

    def test_rechaza_renovacion_al_alcanzar_limite_maximo(self):

        PaqueteImagen.objects.filter(
            pk=self.paquete.pk,
        ).update(
            fecha_inicio_proceso=(
                self.ahora - timedelta(seconds=900)
            ),
        )

        with patch(
            "web.services.lease_procesamiento.timezone.now",
            return_value=self.ahora,
        ):
            resultado = renovar_lease_procesamiento(
                self.codigo,
                self.token,
            )

        self.assertFalse(resultado)

    def test_rechaza_renovacion_sin_fecha_inicio(self):

        PaqueteImagen.objects.filter(
            pk=self.paquete.pk,
        ).update(
            fecha_inicio_proceso=None,
        )

        resultado = renovar_lease_procesamiento(
            self.codigo,
            self.token,
        )

        self.assertFalse(resultado)

    def crear_segundo_paquete(self):

        return PaqueteImagen.objects.create(
            numero_paquete=2,
            unidad_venta=self.unidad,
            pago=self.pago,
            codigo_proceso=self.codigo,
            estado=PaqueteImagen.EstadoPaquete.PROCESANDO,
            estado_credito=(
                PaqueteImagen.EstadoCredito.RESERVADO
            ),
            fecha_inicio_proceso=self.ahora,
            token_procesamiento=self.token,
            lease_procesamiento_hasta=(
                self.ahora + timedelta(seconds=60)
            ),
        )

    def test_renueva_lease_de_dos_paquetes(self):

        segundo = self.crear_segundo_paquete()

        with patch(
            "web.services.lease_procesamiento.timezone.now",
            return_value=self.ahora,
        ):
            resultado = renovar_lease_procesamiento(
                self.codigo,
                self.token,
            )

        self.assertTrue(resultado)

        self.paquete.refresh_from_db()
        segundo.refresh_from_db()

        vencimiento_esperado = (
            self.ahora + timedelta(seconds=300)
        )

        self.assertEqual(
            self.paquete.lease_procesamiento_hasta,
            vencimiento_esperado,
        )

        self.assertEqual(
            segundo.lease_procesamiento_hasta,
            vencimiento_esperado,
        )

    def test_rechaza_dos_paquetes_con_tokens_diferentes(self):

        segundo = self.crear_segundo_paquete()

        PaqueteImagen.objects.filter(
            pk=segundo.pk,
        ).update(
            token_procesamiento=uuid.uuid4(),
        )

        vencimiento_anterior = (
            self.paquete.lease_procesamiento_hasta
        )

        resultado = renovar_lease_procesamiento(
            self.codigo,
            self.token,
        )

        self.assertFalse(resultado)

        self.paquete.refresh_from_db()
        segundo.refresh_from_db()

        self.assertEqual(
            self.paquete.lease_procesamiento_hasta,
            vencimiento_anterior,
        )

        self.assertEqual(
            segundo.lease_procesamiento_hasta,
            vencimiento_anterior,
        )

    def test_rechaza_renovacion_parcial_de_dos_paquetes(self):

        segundo = self.crear_segundo_paquete()

        vencimiento_anterior = (
            self.paquete.lease_procesamiento_hasta
        )

        vencimiento_segundo = (
            self.ahora - timedelta(seconds=1)
        )

        PaqueteImagen.objects.filter(
            pk=segundo.pk,
        ).update(
            lease_procesamiento_hasta=vencimiento_segundo,
        )

        resultado = renovar_lease_procesamiento(
            self.codigo,
            self.token,
        )

        self.assertFalse(resultado)

        self.paquete.refresh_from_db()
        segundo.refresh_from_db()

        self.assertEqual(
            self.paquete.lease_procesamiento_hasta,
            vencimiento_anterior,
        )

        self.assertEqual(
            segundo.lease_procesamiento_hasta,
            vencimiento_segundo,
        )


    def preparar_archivos_recuperacion(self):

        directorio = TemporaryDirectory()
        self.addCleanup(directorio.cleanup)

        configuracion = override_settings(
            MEDIA_ROOT=directorio.name,
        )

        configuracion.enable()
        self.addCleanup(configuracion.disable)

        self.paquete.imagen_original.save(
            "original.png",
            ContentFile(b"imagen original de prueba"),
            save=True,
        )

        for indice in range(1, 7):

            fondo = Fondo.objects.create(
                codigo_fondo=f"FONDO-{indice:02d}",
                activo=True,
            )

            fondo.imagen.save(
                f"fondo_{indice:02d}.png",
                ContentFile(b"fondo de prueba"),
                save=True,
            )

    def vencer_operacion(self):

        PaqueteImagen.objects.filter(
            codigo_proceso=self.codigo,
        ).update(
            fecha_inicio_proceso=(
                self.ahora - timedelta(seconds=600)
            ),
            lease_procesamiento_hasta=(
                self.ahora - timedelta(seconds=1)
            ),
        )

    def recuperar_operacion_vencida(self):

        with patch(
            "web.services.procesamiento.generar_variantes",
        ) as generar:

            resultado = procesar_variantes(self.codigo)

            generar.assert_not_called()

        self.assertEqual(resultado, [])

        paquetes = list(
            PaqueteImagen.objects.filter(
                codigo_proceso=self.codigo,
            )
        )

        self.assertIn(len(paquetes), (1, 2))

        for paquete in paquetes:

            self.assertEqual(
                paquete.estado,
                PaqueteImagen.EstadoPaquete.RECIBIDO,
            )

            self.assertEqual(
                paquete.estado_credito,
                PaqueteImagen.EstadoCredito.RESERVADO,
            )

            self.assertIsNone(
                paquete.token_procesamiento,
            )

            self.assertIsNone(
                paquete.lease_procesamiento_hasta,
            )

        # Estas operaciones simulan registros anteriores
        # a la implementación del historial de intentos.

        self.assertFalse(
            IntentoProcesamiento.objects.filter(
                codigo_proceso=self.codigo,
            ).exists()
        )

        self.assertTrue(
            puede_reintentar_procesamiento(
                self.codigo,
            )
        )

        self.assertFalse(
            Imagen.objects.filter(
                paquete__codigo_proceso=self.codigo,
            ).exists()
        )

    def test_recupera_operacion_vencida_un_paquete(self):

        self.preparar_archivos_recuperacion()

        self.pago.creditos_reservados = 1
        self.pago.save(
            update_fields=["creditos_reservados"],
        )

        self.vencer_operacion()
        self.recuperar_operacion_vencida()

        token_anterior = self.token
        tokens_detectados = []

        def generar_simulado(*args, **kwargs):

            self.paquete.refresh_from_db()

            tokens_detectados.append(
                self.paquete.token_procesamiento
            )

            self.assertEqual(
                self.paquete.estado,
                PaqueteImagen.EstadoPaquete.PROCESANDO,
            )

            return [b"variante de prueba"] * 3

        with patch(
            "web.services.procesamiento.generar_variantes",
            side_effect=generar_simulado,
        ) as generar:

            imagenes = procesar_variantes(self.codigo)

        generar.assert_called_once()

        self.assertEqual(len(imagenes), 3)
        self.assertEqual(len(tokens_detectados), 1)

        token_nuevo = tokens_detectados[0]

        self.assertIsNotNone(token_nuevo)
        self.assertNotEqual(token_nuevo, token_anterior)

        self.paquete.refresh_from_db()
        self.pago.refresh_from_db()

        self.assertEqual(
            self.paquete.estado,
            PaqueteImagen.EstadoPaquete.LISTO,
        )

        self.assertIsNone(
            self.paquete.token_procesamiento,
        )

        self.assertIsNone(
            self.paquete.lease_procesamiento_hasta,
        )

        self.assertIsNotNone(
            self.paquete.fecha_fin_proceso,
        )

        self.assertEqual(
            self.pago.creditos_reservados,
            1,
        )

        self.assertEqual(
            self.pago.creditos_usados,
            0,
        )

        for imagen in imagenes:

            nombre = Path(
                imagen.imagen_procesada.name
            ).name

            self.assertTrue(
                nombre.startswith(token_nuevo.hex)
            )

            self.assertTrue(
                imagen.imagen_procesada.storage.exists(
                    imagen.imagen_procesada.name
                )
            )

    def test_recupera_operacion_vencida_dos_paquetes(self):

        self.preparar_archivos_recuperacion()

        segundo = self.crear_segundo_paquete()

        segundo.imagen_original = (
            self.paquete.imagen_original.name
        )

        segundo.save(
            update_fields=["imagen_original"],
        )

        self.vencer_operacion()
        self.recuperar_operacion_vencida()

        with patch(
            "web.services.procesamiento.generar_variantes",
            return_value=[b"variante de prueba"] * 6,
        ) as generar:

            imagenes = procesar_variantes(self.codigo)

        generar.assert_called_once()

        self.assertEqual(len(imagenes), 6)

        self.paquete.refresh_from_db()
        segundo.refresh_from_db()
        self.pago.refresh_from_db()

        for paquete in (self.paquete, segundo):

            self.assertEqual(
                paquete.estado,
                PaqueteImagen.EstadoPaquete.LISTO,
            )

            self.assertEqual(
                paquete.estado_credito,
                PaqueteImagen.EstadoCredito.RESERVADO,
            )

            self.assertIsNone(
                paquete.token_procesamiento,
            )

            self.assertIsNone(
                paquete.lease_procesamiento_hasta,
            )

            self.assertIsNotNone(
                paquete.fecha_fin_proceso,
            )

            self.assertEqual(
                Imagen.objects.filter(
                    paquete=paquete,
                ).count(),
                3,
            )

        self.assertEqual(
            self.pago.creditos_reservados,
            2,
        )

        self.assertEqual(
            self.pago.creditos_usados,
            0,
        )

        self.assertEqual(
            self.pago.creditos_disponibles,
            8,
        )

    def test_no_recupera_operacion_con_lease_vigente(self):

        with patch(
            "web.services.procesamiento.generar_variantes",
        ) as generar:

            with self.assertRaises(ValueError):

                procesar_variantes(self.codigo)

        generar.assert_not_called()

        self.paquete.refresh_from_db()

        self.assertEqual(
            self.paquete.token_procesamiento,
            self.token,
        )

        self.assertEqual(
            self.paquete.estado,
            PaqueteImagen.EstadoPaquete.PROCESANDO,
        )

    def test_no_recupera_operacion_con_tokens_inconsistentes(self):

        segundo = self.crear_segundo_paquete()
        token_segundo = uuid.uuid4()

        PaqueteImagen.objects.filter(
            pk=segundo.pk,
        ).update(
            token_procesamiento=token_segundo,
        )

        self.vencer_operacion()

        with patch(
            "web.services.procesamiento.generar_variantes",
        ) as generar:

            with self.assertRaises(ValueError):

                procesar_variantes(self.codigo)

        generar.assert_not_called()

        self.paquete.refresh_from_db()
        segundo.refresh_from_db()

        self.assertEqual(
            self.paquete.token_procesamiento,
            self.token,
        )

        self.assertEqual(
            segundo.token_procesamiento,
            token_segundo,
        )

    def test_no_recupera_operacion_antigua_sin_lease(self):

        PaqueteImagen.objects.filter(
            pk=self.paquete.pk,
        ).update(
            token_procesamiento=None,
            lease_procesamiento_hasta=None,
        )

        with patch(
            "web.services.procesamiento.generar_variantes",
        ) as generar:

            with self.assertRaises(ValueError):

                procesar_variantes(self.codigo)

        generar.assert_not_called()

        self.paquete.refresh_from_db()

        self.assertEqual(
            self.paquete.estado,
            PaqueteImagen.EstadoPaquete.PROCESANDO,
        )

        self.assertIsNone(
            self.paquete.token_procesamiento,
        )


    def test_worker_anterior_no_puede_guardar_imagenes(self):

        self.preparar_archivos_recuperacion()
        self.vencer_operacion()
        self.recuperar_operacion_vencida()

        token_nuevo_worker = uuid.uuid4()

        nuevo_vencimiento = (
            timezone.now() + timedelta(seconds=300)
        )

        def generar_simulado(*args, **kwargs):

            # Simular que otro worker recuperó la operación
            # mientras el worker anterior generaba imágenes.
            PaqueteImagen.objects.filter(
                codigo_proceso=self.codigo,
            ).update(
                token_procesamiento=token_nuevo_worker,
                lease_procesamiento_hasta=nuevo_vencimiento,
            )

            return [b"variante de prueba"] * 3

        with patch(
            "web.services.procesamiento.generar_variantes",
            side_effect=generar_simulado,
        ):
            with self.assertRaisesRegex(
                ValueError,
                "Se perdió la propiedad",
            ):
                procesar_variantes(self.codigo)

        self.assertEqual(
            Imagen.objects.filter(
                paquete__codigo_proceso=self.codigo,
            ).count(),
            0,
        )

        self.paquete.refresh_from_db()

        self.assertEqual(
            self.paquete.estado,
            PaqueteImagen.EstadoPaquete.PROCESANDO,
        )

        self.assertEqual(
            self.paquete.token_procesamiento,
            token_nuevo_worker,
        )

        self.assertEqual(
            self.paquete.lease_procesamiento_hasta,
            nuevo_vencimiento,
        )

        self.assertIsNone(
            self.paquete.fecha_fin_proceso,
        )

    def test_error_worker_anterior_no_reinicia_operacion(self):

        self.preparar_archivos_recuperacion()
        self.vencer_operacion()
        self.recuperar_operacion_vencida()

        token_nuevo_worker = uuid.uuid4()

        nuevo_vencimiento = (
            timezone.now() + timedelta(seconds=300)
        )

        def generar_simulado(*args, **kwargs):

            PaqueteImagen.objects.filter(
                codigo_proceso=self.codigo,
            ).update(
                token_procesamiento=token_nuevo_worker,
                lease_procesamiento_hasta=nuevo_vencimiento,
            )

            raise RuntimeError(
                "Error de IA en worker anterior."
            )

        with patch(
            "web.services.procesamiento.generar_variantes",
            side_effect=generar_simulado,
        ):
            with self.assertRaisesRegex(
                RuntimeError,
                "Error de IA en worker anterior",
            ):
                procesar_variantes(self.codigo)

        self.paquete.refresh_from_db()
        self.pago.refresh_from_db()

        self.assertEqual(
            self.paquete.estado,
            PaqueteImagen.EstadoPaquete.PROCESANDO,
        )

        self.assertEqual(
            self.paquete.token_procesamiento,
            token_nuevo_worker,
        )

        self.assertEqual(
            self.paquete.lease_procesamiento_hasta,
            nuevo_vencimiento,
        )

        self.assertEqual(
            self.paquete.estado_credito,
            PaqueteImagen.EstadoCredito.RESERVADO,
        )

        self.assertEqual(
            self.pago.creditos_reservados,
            2,
        )

        self.assertEqual(
            self.pago.creditos_usados,
            0,
        )

    def test_worker_con_lease_vencido_no_finaliza(self):

        self.preparar_archivos_recuperacion()

        self.vencer_operacion()

        self.recuperar_operacion_vencida()

        tokens_detectados = []

        def generar_simulado(*args, **kwargs):

            self.paquete.refresh_from_db()

            tokens_detectados.append(
                self.paquete.token_procesamiento,
            )

            PaqueteImagen.objects.filter(
                codigo_proceso=self.codigo,
            ).update(
                lease_procesamiento_hasta=(
                    timezone.now() - timedelta(seconds=1)
                ),
            )

            return [b"variante de prueba"] * 3

        with patch(
            "web.services.procesamiento.generar_variantes",
            side_effect=generar_simulado,
        ) as generar:

            with self.assertRaisesRegex(
                ValueError,
                "Se perdió la propiedad",
            ):

                procesar_variantes(self.codigo)

            generar.assert_called_once()

        # FASE 1:
        # El trabajador anterior perdió su propiedad.
        # No puede finalizar ni reiniciar la operación.

        self.assertEqual(len(tokens_detectados), 1)

        token = tokens_detectados[0]

        self.assertIsNotNone(token)

        self.paquete.refresh_from_db()
        self.pago.refresh_from_db()

        self.assertEqual(
            self.paquete.estado,
            PaqueteImagen.EstadoPaquete.PROCESANDO,
        )

        self.assertEqual(
            self.paquete.token_procesamiento,
            token,
        )

        self.assertIsNotNone(
            self.paquete.lease_procesamiento_hasta,
        )

        self.assertLessEqual(
            self.paquete.lease_procesamiento_hasta,
            timezone.now(),
        )

        self.assertIsNone(
            self.paquete.fecha_fin_proceso,
        )

        self.assertEqual(
            self.paquete.estado_credito,
            PaqueteImagen.EstadoCredito.RESERVADO,
        )

        self.assertFalse(
            Imagen.objects.filter(
                paquete__codigo_proceso=self.codigo,
            ).exists()
        )

        intento = IntentoProcesamiento.objects.get(
            codigo_proceso=self.codigo,
            token_procesamiento=token,
        )

        self.assertEqual(
            intento.estado,
            IntentoProcesamiento.Estado.EN_PROCESO,
        )

        self.assertIsNone(intento.fecha_fin)

        self.assertEqual(
            self.pago.creditos_reservados,
            2,
        )

        self.assertEqual(
            self.pago.creditos_usados,
            0,
        )

        # FASE 2:
        # Una ejecución posterior recupera la operación
        # y registra el intento interrumpido.

        with patch(
            "web.services.procesamiento.generar_variantes",
        ) as generar:

            resultado = procesar_variantes(self.codigo)

            generar.assert_not_called()

        self.assertEqual(resultado, [])

        intento.refresh_from_db()
        self.paquete.refresh_from_db()
        self.pago.refresh_from_db()

        self.assertEqual(
            intento.estado,
            IntentoProcesamiento.Estado.INTERRUMPIDO,
        )

        self.assertEqual(
            intento.tipo_error,
            "LeaseVencido",
        )

        self.assertIsNotNone(intento.fecha_fin)

        self.assertEqual(
            intento.token_procesamiento,
            token,
        )

        self.assertEqual(
            self.paquete.estado,
            PaqueteImagen.EstadoPaquete.RECIBIDO,
        )

        self.assertIsNone(
            self.paquete.token_procesamiento,
        )

        self.assertIsNone(
            self.paquete.lease_procesamiento_hasta,
        )

        self.assertIsNone(
            self.paquete.fecha_fin_proceso,
        )

        self.assertEqual(
            self.paquete.estado_credito,
            PaqueteImagen.EstadoCredito.RESERVADO,
        )

        self.assertEqual(
            IntentoProcesamiento.objects.filter(
                codigo_proceso=self.codigo,
            ).count(),
            1,
        )

        self.assertFalse(
            Imagen.objects.filter(
                paquete__codigo_proceso=self.codigo,
            ).exists()
        )

        self.assertEqual(
            self.pago.creditos_reservados,
            2,
        )

        self.assertEqual(
            self.pago.creditos_usados,
            0,
        )

        self.assertTrue(
            self.paquete.imagen_original.storage.exists(
                self.paquete.imagen_original.name,
            )
        )

        # No debe permitirse un reintento inmediato
        # después de registrar la interrupción.

        self.assertFalse(
            puede_reintentar_procesamiento(
                self.codigo,
                ahora=intento.fecha_fin,
            )
        )

    def test_worker_anterior_no_puede_renovar_nuevo_lease(self):

        token_nuevo_worker = uuid.uuid4()

        nuevo_vencimiento = (
            timezone.now() + timedelta(seconds=300)
        )

        PaqueteImagen.objects.filter(
            codigo_proceso=self.codigo,
        ).update(
            token_procesamiento=token_nuevo_worker,
            lease_procesamiento_hasta=nuevo_vencimiento,
        )

        resultado = renovar_lease_procesamiento(
            self.codigo,
            self.token,
        )

        self.assertFalse(resultado)

        self.paquete.refresh_from_db()

        self.assertEqual(
            self.paquete.token_procesamiento,
            token_nuevo_worker,
        )

        self.assertEqual(
            self.paquete.lease_procesamiento_hasta,
            nuevo_vencimiento,
        )


    def crear_archivo_antiguo_recuperacion(self):

        storage = Imagen._meta.get_field(
            "imagen_procesada"
        ).storage

        nombre = storage.save(
            (
                "imagenes/procesadas/2026/11/"
                f"{self.token.hex}_01.png"
            ),
            ContentFile(b"imagen procesada de prueba"),
        )

        fecha = timezone.now() - timedelta(hours=48)
        timestamp = fecha.timestamp()

        os.utime(
            storage.path(nombre),
            (timestamp, timestamp),
        )

        return nombre

    def test_protege_archivo_con_token_vigente(self):

        self.preparar_archivos_recuperacion()

        nombre = self.crear_archivo_antiguo_recuperacion()

        self.assertFalse(
            es_archivo_huerfano(nombre)
        )

    def test_protege_archivo_con_token_vencido(self):

        self.preparar_archivos_recuperacion()
        self.vencer_operacion()

        nombre = self.crear_archivo_antiguo_recuperacion()

        self.assertFalse(
            es_archivo_huerfano(nombre)
        )

    def test_identifica_archivo_de_token_reemplazado(self):

        self.preparar_archivos_recuperacion()

        nombre = self.crear_archivo_antiguo_recuperacion()

        PaqueteImagen.objects.filter(
            pk=self.paquete.pk,
        ).update(
            token_procesamiento=uuid.uuid4(),
        )

        self.assertTrue(
            es_archivo_huerfano(nombre)
        )

    def test_protege_archivo_registrado_en_imagen(self):

        self.preparar_archivos_recuperacion()

        nombre = self.crear_archivo_antiguo_recuperacion()

        PaqueteImagen.objects.filter(
            pk=self.paquete.pk,
        ).update(
            estado=PaqueteImagen.EstadoPaquete.LISTO,
            token_procesamiento=None,
            lease_procesamiento_hasta=None,
            fecha_fin_proceso=timezone.now(),
        )

        fondo = Fondo.objects.order_by("pk").first()

        Imagen.objects.create(
            paquete=self.paquete,
            fondo=fondo,
            codigo_imagen=f"{self.codigo}-01",
            imagen_procesada=nombre,
            estado_proceso=(
                Imagen.EstadoProceso.PROCESADA
            ),
        )

        self.assertFalse(
            es_archivo_huerfano(nombre)
        )

    def test_comando_no_elimina_archivo_registrado(self):

        self.preparar_archivos_recuperacion()

        nombre = self.crear_archivo_antiguo_recuperacion()

        PaqueteImagen.objects.filter(
            pk=self.paquete.pk,
        ).update(
            estado=PaqueteImagen.EstadoPaquete.LISTO,
            token_procesamiento=None,
            lease_procesamiento_hasta=None,
            fecha_fin_proceso=timezone.now(),
        )

        fondo = Fondo.objects.order_by("pk").first()

        imagen = Imagen.objects.create(
            paquete=self.paquete,
            fondo=fondo,
            codigo_imagen=f"{self.codigo}-01",
            imagen_procesada=nombre,
            estado_proceso=(
                Imagen.EstadoProceso.PROCESADA
            ),
        )

        salida = StringIO()

        call_command(
            "limpiar_imagenes_huerfanas",
            "--eliminar",
            stdout=salida,
        )

        self.assertTrue(
            imagen.imagen_procesada.storage.exists(nombre)
        )

        self.assertTrue(
            Imagen.objects.filter(pk=imagen.pk).exists()
        )

        self.assertIn(
            "Candidatos: 0",
            salida.getvalue(),
        )

        self.assertIn(
            "Eliminados: 0",
            salida.getvalue(),
        )

        self.pago.refresh_from_db()

        self.assertEqual(
            self.pago.creditos_reservados,
            2,
        )

        self.assertEqual(
            self.pago.creditos_usados,
            0,
        )


    def ejecutar_procesar_pendientes(self):

        salida = StringIO()

        with patch(
            "web.management.commands.procesar_pendientes.subprocess.run"
        ) as ejecutar:

            call_command(
                "procesar_pendientes",
                stdout=salida,
            )

        return ejecutar, salida.getvalue()

    def marcar_operacion_recibida(self):

        PaqueteImagen.objects.filter(
            codigo_proceso=self.codigo,
        ).update(
            estado=PaqueteImagen.EstadoPaquete.RECIBIDO,
            token_procesamiento=None,
            lease_procesamiento_hasta=None,
            fecha_inicio_proceso=None,
        )

    def verificar_subproceso(self, ejecutar):

        ejecutar.assert_called_once_with(
            [
                sys.executable,
                str(Path(settings.BASE_DIR) / "manage.py"),
                "procesar_operacion",
                self.codigo,
            ],
            cwd=str(settings.BASE_DIR),
            timeout=settings.IMAGEN_SUBPROCESO_TIMEOUT_SEGUNDOS,
            check=True,
        )

    def test_worker_selecciona_operacion_recibida(self):

        self.marcar_operacion_recibida()

        ejecutar, salida = (
            self.ejecutar_procesar_pendientes()
        )

        self.verificar_subproceso(ejecutar)

        self.assertIn(
            "Operaciones pendientes: 1",
            salida,
        )

    def test_worker_selecciona_operacion_vencida(self):

        self.vencer_operacion()

        ejecutar, salida = (
            self.ejecutar_procesar_pendientes()
        )

        self.verificar_subproceso(ejecutar)

    def test_worker_ignora_operacion_con_lease_vigente(self):

        ejecutar, salida = (
            self.ejecutar_procesar_pendientes()
        )

        ejecutar.assert_not_called()

        self.assertIn(
            "No hay operaciones pendientes",
            salida,
        )

    def test_worker_selecciona_dos_paquetes_recibidos(self):

        self.crear_segundo_paquete()
        self.marcar_operacion_recibida()

        ejecutar, salida = (
            self.ejecutar_procesar_pendientes()
        )

        self.verificar_subproceso(ejecutar)

        self.assertIn(
            "Operaciones pendientes: 1",
            salida,
        )

    def test_worker_selecciona_dos_paquetes_vencidos(self):

        self.crear_segundo_paquete()
        self.vencer_operacion()

        ejecutar, salida = (
            self.ejecutar_procesar_pendientes()
        )

        self.verificar_subproceso(ejecutar)

    def test_worker_ignora_operacion_parcialmente_vencida(self):

        segundo = self.crear_segundo_paquete()

        PaqueteImagen.objects.filter(
            pk=segundo.pk,
        ).update(
            lease_procesamiento_hasta=(
                timezone.now() - timedelta(seconds=1)
            ),
        )

        ejecutar, salida = (
            self.ejecutar_procesar_pendientes()
        )

        ejecutar.assert_not_called()

    def test_worker_ignora_tokens_inconsistentes(self):

        segundo = self.crear_segundo_paquete()

        PaqueteImagen.objects.filter(
            pk=segundo.pk,
        ).update(
            token_procesamiento=uuid.uuid4(),
        )

        self.vencer_operacion()

        ejecutar, salida = (
            self.ejecutar_procesar_pendientes()
        )

        ejecutar.assert_not_called()

    def test_worker_ignora_operacion_antigua_sin_lease(self):

        PaqueteImagen.objects.filter(
            pk=self.paquete.pk,
        ).update(
            token_procesamiento=None,
            lease_procesamiento_hasta=None,
        )

        ejecutar, salida = (
            self.ejecutar_procesar_pendientes()
        )

        ejecutar.assert_not_called()

    def test_worker_ignora_operacion_sin_credito_reservado(self):

        self.marcar_operacion_recibida()

        PaqueteImagen.objects.filter(
            pk=self.paquete.pk,
        ).update(
            estado_credito=(
                PaqueteImagen.EstadoCredito.NUEVO
            ),
        )

        ejecutar, salida = (
            self.ejecutar_procesar_pendientes()
        )

        ejecutar.assert_not_called()

    def test_worker_ignora_operacion_finalizada(self):

        PaqueteImagen.objects.filter(
            pk=self.paquete.pk,
        ).update(
            estado=PaqueteImagen.EstadoPaquete.LISTO,
            token_procesamiento=None,
            lease_procesamiento_hasta=None,
            fecha_fin_proceso=timezone.now(),
        )

        ejecutar, salida = (
            self.ejecutar_procesar_pendientes()
        )

        ejecutar.assert_not_called()


    def crear_otra_operacion_pendiente(self):

        return PaqueteImagen.objects.create(
            numero_paquete=1,
            unidad_venta=self.unidad,
            pago=self.pago,
            codigo_proceso=f"{self.codigo}-B",
            estado=PaqueteImagen.EstadoPaquete.RECIBIDO,
            estado_credito=(
                PaqueteImagen.EstadoCredito.RESERVADO
            ),
        )

    def test_worker_controla_timeout_subproceso(self):

        self.marcar_operacion_recibida()

        salida = StringIO()
        errores = StringIO()

        with patch(
            "web.management.commands.procesar_pendientes.subprocess.run",
            side_effect=subprocess.TimeoutExpired(
                cmd="procesar_operacion",
                timeout=settings.IMAGEN_SUBPROCESO_TIMEOUT_SEGUNDOS,
            ),
        ) as ejecutar:

            call_command(
                "procesar_pendientes",
                stdout=salida,
                stderr=errores,
            )

        self.verificar_subproceso(ejecutar)

        self.assertIn(
            self.codigo,
            errores.getvalue(),
        )

        self.pago.refresh_from_db()

        self.assertEqual(
            self.pago.creditos_reservados,
            2,
        )

        self.assertEqual(
            self.pago.creditos_usados,
            0,
        )

    def test_worker_controla_error_subproceso(self):

        self.marcar_operacion_recibida()

        salida = StringIO()
        errores = StringIO()

        with patch(
            "web.management.commands.procesar_pendientes.subprocess.run",
            side_effect=subprocess.CalledProcessError(
                returncode=1,
                cmd="procesar_operacion",
            ),
        ) as ejecutar:

            call_command(
                "procesar_pendientes",
                stdout=salida,
                stderr=errores,
            )

        self.verificar_subproceso(ejecutar)

        self.assertIn(
            self.codigo,
            errores.getvalue(),
        )

    def test_worker_continua_despues_de_timeout(self):

        self.marcar_operacion_recibida()

        otra = self.crear_otra_operacion_pendiente()

        salida = StringIO()
        errores = StringIO()

        with patch(
            "web.management.commands.procesar_pendientes.subprocess.run",
            side_effect=[
                subprocess.TimeoutExpired(
                    cmd="procesar_operacion",
                    timeout=settings.IMAGEN_SUBPROCESO_TIMEOUT_SEGUNDOS,
                ),
                subprocess.CompletedProcess(
                    args=["procesar_operacion"],
                    returncode=0,
                ),
            ],
        ) as ejecutar:

            call_command(
                "procesar_pendientes",
                stdout=salida,
                stderr=errores,
            )

        self.assertEqual(
            ejecutar.call_count,
            2,
        )

        codigos_ejecutados = [
            llamada.args[0][-1]
            for llamada in ejecutar.call_args_list
        ]

        self.assertEqual(
            codigos_ejecutados,
            [
                self.codigo,
                otra.codigo_proceso,
            ],
        )

        self.assertIn(
            self.codigo,
            errores.getvalue(),
        )

        self.assertIn(
            f"Subproceso de operación {otra.codigo_proceso} finalizado.",
            salida.getvalue(),
        )

    def test_worker_continua_despues_de_error_subproceso(self):

        self.marcar_operacion_recibida()

        otra = self.crear_otra_operacion_pendiente()

        salida = StringIO()
        errores = StringIO()

        with patch(
            "web.management.commands.procesar_pendientes.subprocess.run",
            side_effect=[
                subprocess.CalledProcessError(
                    returncode=1,
                    cmd="procesar_operacion",
                ),
                subprocess.CompletedProcess(
                    args=["procesar_operacion"],
                    returncode=0,
                ),
            ],
        ) as ejecutar:

            call_command(
                "procesar_pendientes",
                stdout=salida,
                stderr=errores,
            )

        self.assertEqual(
            ejecutar.call_count,
            2,
        )

        self.assertIn(
            self.codigo,
            errores.getvalue(),
        )

        self.assertIn(
            f"Subproceso de operación {otra.codigo_proceso} finalizado.",
            salida.getvalue(),
        )

    def test_worker_continua_despues_de_error_inesperado(self):

        self.marcar_operacion_recibida()

        otra = self.crear_otra_operacion_pendiente()

        salida = StringIO()
        errores = StringIO()

        with patch(
            "web.management.commands.procesar_pendientes.subprocess.run",
            side_effect=[
                OSError("Error simulado al iniciar subproceso"),
                subprocess.CompletedProcess(
                    args=["procesar_operacion"],
                    returncode=0,
                ),
            ],
        ) as ejecutar:

            call_command(
                "procesar_pendientes",
                stdout=salida,
                stderr=errores,
            )

        self.assertEqual(
            ejecutar.call_count,
            2,
        )

        self.assertIn(
            self.codigo,
            errores.getvalue(),
        )

        self.assertIn(
            f"Subproceso de operación {otra.codigo_proceso} finalizado.",
            salida.getvalue(),
        )

    def test_timeout_conserva_operacion_para_recuperacion(self):

        self.marcar_operacion_recibida()

        token_subproceso = uuid.uuid4()

        vencimiento = (
            timezone.now() - timedelta(seconds=1)
        )

        def simular_timeout(*args, **kwargs):

            # Simular que el subproceso adquirió la
            # operación antes de ser terminado.

            PaqueteImagen.objects.filter(
                codigo_proceso=self.codigo,
            ).update(
                estado=(
                    PaqueteImagen.EstadoPaquete.PROCESANDO
                ),
                token_procesamiento=token_subproceso,
                lease_procesamiento_hasta=vencimiento,
                fecha_inicio_proceso=(
                    timezone.now() - timedelta(seconds=930)
                ),
            )

            raise subprocess.TimeoutExpired(
                cmd="procesar_operacion",
                timeout=settings.IMAGEN_SUBPROCESO_TIMEOUT_SEGUNDOS,
            )

        with patch(
            "web.management.commands.procesar_pendientes.subprocess.run",
            side_effect=simular_timeout,
        ):

            call_command(
                "procesar_pendientes",
                stdout=StringIO(),
                stderr=StringIO(),
            )

        self.paquete.refresh_from_db()
        self.pago.refresh_from_db()

        self.assertEqual(
            self.paquete.estado,
            PaqueteImagen.EstadoPaquete.PROCESANDO,
        )

        self.assertEqual(
            self.paquete.token_procesamiento,
            token_subproceso,
        )

        self.assertEqual(
            self.paquete.lease_procesamiento_hasta,
            vencimiento,
        )

        self.assertEqual(
            self.paquete.estado_credito,
            PaqueteImagen.EstadoCredito.RESERVADO,
        )

        self.assertEqual(
            self.pago.creditos_reservados,
            2,
        )

        self.assertEqual(
            self.pago.creditos_usados,
            0,
        )

        # Verificar que el siguiente ciclo del worker
        # vuelva a seleccionar la operación abandonada.

        ejecutar, salida = (
            self.ejecutar_procesar_pendientes()
        )

        self.verificar_subproceso(ejecutar)

#***

@override_settings(
    IMAGEN_HUERFANAS_MIN_HORAS=24,
)
class LimpiezaHuerfanasTests(TestCase):

    def setUp(self):

        directorio = TemporaryDirectory()
        self.addCleanup(directorio.cleanup)

        configuracion = override_settings(
            MEDIA_ROOT=directorio.name,
        )

        configuracion.enable()
        self.addCleanup(configuracion.disable)

        self.storage = Imagen._meta.get_field(
            "imagen_procesada"
        ).storage

        self.token = uuid.uuid4()

    def crear_archivo(self, nombre=None, horas=25):

        if nombre is None:
            nombre = (
                "imagenes/procesadas/2026/11/"
                f"{self.token.hex}_01.png"
            )

        nombre = self.storage.save(
            nombre,
            ContentFile(b"imagen de prueba"),
        )

        fecha = timezone.now() - timedelta(
            hours=horas
        )

        timestamp = fecha.timestamp()

        os.utime(
            self.storage.path(nombre),
            (timestamp, timestamp),
        )

        return nombre

    def test_identifica_archivo_huerfano_antiguo(self):

        nombre = self.crear_archivo(horas=25)

        self.assertTrue(
            es_archivo_huerfano(nombre)
        )

        self.assertTrue(
            self.storage.exists(nombre)
        )

    def test_protege_archivo_reciente(self):

        nombre = self.crear_archivo(horas=2)

        self.assertFalse(
            es_archivo_huerfano(nombre)
        )

    def test_protege_archivo_con_nombre_antiguo(self):

        nombre = self.crear_archivo(
            nombre=(
                "imagenes/procesadas/2026/11/"
                "OPERACION-001_01.png"
            ),
            horas=48,
        )

        self.assertFalse(
            es_archivo_huerfano(nombre)
        )

    def test_protege_imagen_original(self):

        nombre = self.crear_archivo(
            nombre=(
                "imagenes/originales/2026/11/"
                f"{self.token.hex}_01.png"
            ),
            horas=48,
        )

        self.assertFalse(
            es_archivo_huerfano(nombre)
        )

    def test_rechaza_archivo_inexistente(self):

        nombre = (
            "imagenes/procesadas/2026/11/"
            f"{self.token.hex}_01.png"
        )

        self.assertFalse(
            es_archivo_huerfano(nombre)
        )

    def test_simulacion_no_elimina_archivo(self):

        nombre = self.crear_archivo(horas=25)

        salida = StringIO()

        call_command(
            "limpiar_imagenes_huerfanas",
            "--dry-run",
            stdout=salida,
        )

        self.assertTrue(
            self.storage.exists(nombre)
        )

        self.assertIn(
            "Candidatos: 1",
            salida.getvalue(),
        )

        self.assertIn(
            "Eliminados: 0",
            salida.getvalue(),
        )

    def test_comando_elimina_archivo_huerfano(self):

        nombre = self.crear_archivo(horas=25)

        salida = StringIO()

        call_command(
            "limpiar_imagenes_huerfanas",
            "--eliminar",
            stdout=salida,
        )

        self.assertFalse(
            self.storage.exists(nombre)
        )

        self.assertIn(
            "Eliminados: 1",
            salida.getvalue(),
        )

    def test_simulacion_prevalece_sobre_eliminacion(self):

        nombre = self.crear_archivo(horas=25)

        salida = StringIO()

        call_command(
            "limpiar_imagenes_huerfanas",
            "--dry-run",
            "--eliminar",
            stdout=salida,
        )

        self.assertTrue(
            self.storage.exists(nombre)
        )

        self.assertIn(
            "Eliminados: 0",
            salida.getvalue(),
        )

    def test_comando_protege_archivo_reciente(self):

        nombre = self.crear_archivo(horas=2)

        salida = StringIO()

        call_command(
            "limpiar_imagenes_huerfanas",
            "--eliminar",
            stdout=salida,
        )

        self.assertTrue(
            self.storage.exists(nombre)
        )

        self.assertIn(
            "Candidatos: 0",
            salida.getvalue(),
        )

#***


@override_settings(
    IMAGEN_HEARTBEAT_SEGUNDOS=0.01,
)
class HeartbeatProcesamientoTests(SimpleTestCase):

    def setUp(self):

        self.codigo = "TEST-HEARTBEAT-001"
        self.token = uuid.uuid4()

        self.heartbeat = HeartbeatProcesamiento(
            codigo_proceso=self.codigo,
            token_procesamiento=self.token,
        )

        self.addCleanup(self.heartbeat.detener)

    @patch(
        "web.services.lease_procesamiento.connections.close_all"
    )
    @patch(
        "web.services.lease_procesamiento.close_old_connections"
    )
    @patch(
        "web.services.lease_procesamiento.renovar_lease_procesamiento"
    )
    def test_heartbeat_renueva_lease(
        self,
        renovar,
        cerrar_obsoletas,
        cerrar_conexiones,
    ):

        renovacion_realizada = Event()

        def renovar_simulado(*args, **kwargs):

            renovacion_realizada.set()

            return True

        renovar.side_effect = renovar_simulado

        self.heartbeat.iniciar()

        self.assertTrue(
            renovacion_realizada.wait(timeout=3)
        )

        self.heartbeat.detener()

        renovar.assert_called_with(
            codigo_proceso=self.codigo,
            token_procesamiento=self.token,
        )

        self.assertFalse(
            self.heartbeat.propiedad_perdida
        )

        self.assertFalse(
            self.heartbeat._hilo.is_alive()
        )

        cerrar_obsoletas.assert_called()
        cerrar_conexiones.assert_called_once()

    @patch(
        "web.services.lease_procesamiento.connections.close_all"
    )
    @patch(
        "web.services.lease_procesamiento.close_old_connections"
    )
    @patch(
        "web.services.lease_procesamiento.renovar_lease_procesamiento",
        return_value=False,
    )
    def test_heartbeat_detecta_perdida_de_propiedad(
        self,
        renovar,
        cerrar_obsoletas,
        cerrar_conexiones,
    ):

        self.heartbeat.iniciar()

        self.heartbeat._hilo.join(timeout=3)

        self.assertFalse(
            self.heartbeat._hilo.is_alive()
        )

        self.assertTrue(
            self.heartbeat.propiedad_perdida
        )

        renovar.assert_called_once()
        cerrar_conexiones.assert_called_once()

    @patch(
        "web.services.lease_procesamiento.connections.close_all"
    )
    @patch(
        "web.services.lease_procesamiento.close_old_connections"
    )
    @patch(
        "web.services.lease_procesamiento.renovar_lease_procesamiento",
        side_effect=RuntimeError("Error simulado de BD"),
    )
    def test_heartbeat_detecta_error_de_base_de_datos(
        self,
        renovar,
        cerrar_obsoletas,
        cerrar_conexiones,
    ):

        self.heartbeat.iniciar()

        self.heartbeat._hilo.join(timeout=3)

        self.assertFalse(
            self.heartbeat._hilo.is_alive()
        )

        self.assertTrue(
            self.heartbeat.propiedad_perdida
        )

        renovar.assert_called_once()
        cerrar_conexiones.assert_called_once()

    @override_settings(
        IMAGEN_HEARTBEAT_SEGUNDOS=30,
    )
    @patch(
        "web.services.lease_procesamiento.connections.close_all"
    )
    @patch(
        "web.services.lease_procesamiento.renovar_lease_procesamiento"
    )
    def test_heartbeat_se_detiene_sin_esperar_intervalo(
        self,
        renovar,
        cerrar_conexiones,
    ):

        self.heartbeat.iniciar()

        self.heartbeat.detener()

        self.assertFalse(
            self.heartbeat._hilo.is_alive()
        )

        self.assertFalse(
            self.heartbeat.propiedad_perdida
        )

        renovar.assert_not_called()
        cerrar_conexiones.assert_called_once()

    @override_settings(
        IMAGEN_HEARTBEAT_SEGUNDOS=30,
    )
    @patch(
        "web.services.lease_procesamiento.connections.close_all"
    )
    def test_heartbeat_no_permite_doble_inicio(
        self,
        cerrar_conexiones,
    ):

        self.heartbeat.iniciar()

        with self.assertRaisesRegex(
            RuntimeError,
            "El heartbeat ya fue iniciado",
        ):
            self.heartbeat.iniciar()

        self.heartbeat.detener()

        self.assertFalse(
            self.heartbeat._hilo.is_alive()
        )

    def test_heartbeat_puede_detenerse_sin_iniciar(self):

        self.heartbeat.detener()

        self.assertIsNone(
            self.heartbeat._hilo
        )

        self.assertFalse(
            self.heartbeat.propiedad_perdida
        )
