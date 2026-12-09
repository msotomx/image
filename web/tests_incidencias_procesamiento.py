from datetime import timedelta
from decimal import Decimal
from io import StringIO
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4
from threading import Barrier
from concurrent.futures import ThreadPoolExecutor

from django.core.exceptions import PermissionDenied
from django.contrib.auth import get_user_model
from django.db.models.fields.files import FieldFile
from django.db import connections
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.test import TransactionTestCase
from django.test import skipUnlessDBFeature
from django.utils import timezone

from web.models import (
    Estado,
    Ciudad,
    Sector,
    UnidadVenta,
    Pago,
    PaqueteImagen,
    Fondo,
    Imagen,
    IntentoProcesamiento,
)

from web.services.procesamiento import (
    procesar_variantes,
)
from web.services.incidencias import (
    puede_reintentar_procesamiento,
    autorizar_reintento_procesamiento,
    obtener_total_intentos_automaticos,
    cancelar_incidencia,
    cancelar_incidencia_vencida,
    IncidenciaNoElegible,
)
from web.services.creditos import (
    cerrar_operacion,
    cancelar_operacion,
    consumir_creditos_reservados,
)
from web.services.limpieza import (
    identificar_incidencias_vencidas,
    eliminar_archivos_operacion,
)


@override_settings(
    IMAGEN_INTENTOS_AUTOMATICOS_MAX=3,
    IMAGEN_REINTENTO_INTERVALO_SEGUNDOS=60,
    IMAGEN_LEASE_SEGUNDOS=300,
    IMAGEN_HEARTBEAT_SEGUNDOS=30,
    IMAGEN_PROCESAMIENTO_MAX_SEGUNDOS=900,
    HORAS_CONSERVACION_IMAGENES=12,
)
class IncidenciasProcesamientoTests(TestCase):

    @classmethod
    def setUpTestData(cls):

        estado = Estado.objects.create(
            nombre="Chihuahua",
            abreviacion="CHIH",
        )

        ciudad = Ciudad.objects.create(
            estado=estado,
            codigo_ciudad="000001",
            nombre="Ciudad Juarez",
        )

        cls.sector = Sector.objects.create(
            ciudad=ciudad,
            codigo_sector="000001001",
            nombre="Sector Incidencias",
            representante="Representante Prueba",
            telefono1="6560000000",
        )

        cls.unidad = UnidadVenta.objects.create(
            sector=cls.sector,
            nombre="Unidad Incidencias",
            whatsapp="6560000001",
        )

        cls.pago = Pago.objects.create(
            sector=cls.sector,
            codigo_pago="TEST-INCIDENCIAS",
            anio=2026,
            semana=1,
            importe_pagado=Decimal("100.00"),
            paquetes_pagados=10,
            creditos_usados=0,
            creditos_reservados=2,
            precio_unitario=Decimal("10.00"),
        )

    def setUp(self):

        directorio = TemporaryDirectory()
        self.addCleanup(directorio.cleanup)

        configuracion = override_settings(
            MEDIA_ROOT=directorio.name,
        )

        configuracion.enable()
        self.addCleanup(configuracion.disable)

        self.codigo = "TEST-INCIDENCIA-001"

        self.paquete = PaqueteImagen.objects.create(
            numero_paquete=1,
            unidad_venta=self.unidad,
            pago=self.pago,
            codigo_proceso=self.codigo,
            estado=PaqueteImagen.EstadoPaquete.RECIBIDO,
            estado_credito=(
                PaqueteImagen.EstadoCredito.RESERVADO
            ),
        )

        self.paquete.imagen_original.save(
            "original.png",
            ContentFile(b"imagen original de prueba"),
            save=True,
        )

        self.original = (
            self.paquete.imagen_original.name
        )

        self.segundo_paquete = (
            PaqueteImagen.objects.create(
                numero_paquete=2,
                unidad_venta=self.unidad,
                pago=self.pago,
                codigo_proceso=self.codigo,
                imagen_original=self.original,
                estado=(
                    PaqueteImagen.EstadoPaquete.RECIBIDO
                ),
                estado_credito=(
                    PaqueteImagen.EstadoCredito.RESERVADO
                ),
            )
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

        # Evitar conexiones de BD desde otro hilo.
        # El heartbeat tiene sus propias pruebas.

        heartbeat = patch(
            "web.services.procesamiento.HeartbeatProcesamiento"
        )

        heartbeat_simulado = heartbeat.start()

        self.addCleanup(heartbeat.stop)

        heartbeat_simulado.return_value.propiedad_perdida = (
            False
        )

    # ==========================================
    # Funciones auxiliares
    # ==========================================

    def obtener_intentos(self):

        return list(
            IntentoProcesamiento.objects.filter(
                codigo_proceso=self.codigo,
            ).order_by(
                "numero_intento",
                "pk",
            )
        )

    def verificar_estado_paquetes(
        self,
        estado_esperado,
    ):

        paquetes = list(
            PaqueteImagen.objects.filter(
                codigo_proceso=self.codigo,
            )
        )

        self.assertEqual(len(paquetes), 2)

        for paquete in paquetes:

            self.assertEqual(
                paquete.estado,
                estado_esperado,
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

    def verificar_creditos_reservados(self):

        self.pago.refresh_from_db()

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

    def verificar_original_conservado(self):

        self.paquete.refresh_from_db()
        self.segundo_paquete.refresh_from_db()

        self.assertEqual(
            self.paquete.imagen_original.name,
            self.original,
        )

        self.assertEqual(
            self.segundo_paquete.imagen_original.name,
            self.original,
        )

        self.assertTrue(
            self.paquete.imagen_original.storage.exists(
                self.original,
            )
        )

    def ejecutar_fallo_procesamiento(self):

        with patch(
            "web.services.procesamiento.generar_variantes",
            side_effect=RuntimeError(
                "Fallo controlado de procesamiento"
            ),
        ) as generar:

            with self.assertRaisesRegex(
                RuntimeError,
                "Fallo controlado de procesamiento",
            ):

                procesar_variantes(self.codigo)

            generar.assert_called_once()

    def habilitar_siguiente_intento(self):

        ultimo = self.obtener_intentos()[-1]

        fecha_fin = (
            timezone.now() - timedelta(seconds=61)
        )

        IntentoProcesamiento.objects.filter(
            pk=ultimo.pk,
        ).update(
            fecha_inicio=(
                fecha_fin - timedelta(seconds=1)
            ),
            fecha_fin=fecha_fin,
        )

        self.assertTrue(
            puede_reintentar_procesamiento(
                self.codigo,
            )
        )

    def ejecutar_tres_fallos(self):

        self.ejecutar_fallo_procesamiento()

        self.habilitar_siguiente_intento()

        self.ejecutar_fallo_procesamiento()

        self.habilitar_siguiente_intento()

        self.ejecutar_fallo_procesamiento()

    def crear_usuario_administrador(self):

        return get_user_model().objects.create_superuser(
            username="admin_incidencias",
            password="Prueba-Admin-2026",
            email="admin@example.com",
        )

    def verificar_operacion_cancelada(self):

        paquetes = list(
            PaqueteImagen.objects.filter(
                codigo_proceso=self.codigo,
            )
        )

        self.assertEqual(len(paquetes), 2)

        for paquete in paquetes:

            self.assertEqual(
                paquete.estado,
                PaqueteImagen.EstadoPaquete.CANCELADO,
            )

            self.assertEqual(
                paquete.estado_credito,
                PaqueteImagen.EstadoCredito.LIBERADO,
            )

            self.assertIsNone(
                paquete.token_procesamiento,
            )

            self.assertIsNone(
                paquete.lease_procesamiento_hasta,
            )

    def verificar_creditos_liberados(self):

        self.pago.refresh_from_db()

        self.assertEqual(
            self.pago.creditos_reservados,
            0,
        )

        self.assertEqual(
            self.pago.creditos_usados,
            0,
        )

        self.assertEqual(
            self.pago.creditos_disponibles,
            10,
        )

    def verificar_original_eliminado(self):

        self.paquete.refresh_from_db()
        self.segundo_paquete.refresh_from_db()

        self.assertFalse(
            self.paquete.imagen_original,
        )

        self.assertFalse(
            self.segundo_paquete.imagen_original,
        )

        self.assertFalse(
            self.paquete.imagen_original.storage.exists(
                self.original,
            )
        )

    def establecer_fecha_ultimo_fallo(
        self,
        fecha_fin,
    ):

        intentos = self.obtener_intentos()

        self.assertEqual(len(intentos), 3)

        for indice, intento in enumerate(intentos):

            intentos_posteriores = (
                len(intentos) - indice - 1
            )

            fin_intento = (
                fecha_fin
                - timedelta(
                    seconds=62 * intentos_posteriores,
                )
            )

            inicio_intento = (
                fin_intento - timedelta(seconds=1)
            )

            IntentoProcesamiento.objects.filter(
                pk=intento.pk,
            ).update(
                fecha_creacion=inicio_intento,
                fecha_inicio=inicio_intento,
                fecha_fin=fin_intento,
            )

        ultimo = intentos[-1]

        ultimo.refresh_from_db()

        self.assertEqual(
            ultimo.fecha_fin,
            fecha_fin,
        )

        return ultimo

    def test_inc_02_primer_fallo_automatico(self):

        self.ejecutar_fallo_procesamiento()

        intentos = self.obtener_intentos()

        self.assertEqual(len(intentos), 1)

        intento = intentos[0]

        self.assertEqual(
            intento.numero_intento,
            1,
        )

        self.assertEqual(
            intento.estado,
            IntentoProcesamiento.Estado.ERROR,
        )

        self.assertEqual(
            intento.tipo_error,
            "RuntimeError",
        )

        self.assertTrue(
            intento.mensaje_error,
        )

        self.assertIsNotNone(
            intento.fecha_fin,
        )

        self.assertIsNotNone(
            intento.token_procesamiento,
        )

        self.verificar_estado_paquetes(
            PaqueteImagen.EstadoPaquete.RECIBIDO,
        )

        self.assertFalse(
            Imagen.objects.filter(
                paquete__codigo_proceso=self.codigo,
            ).exists()
        )

        self.verificar_creditos_reservados()

        self.verificar_original_conservado()

    def test_inc_03_respeta_intervalo_reintento(self):

        self.ejecutar_fallo_procesamiento()

        intento = self.obtener_intentos()[0]

        self.assertFalse(
            puede_reintentar_procesamiento(
                self.codigo,
                ahora=(
                    intento.fecha_fin
                    + timedelta(seconds=59)
                ),
            )
        )

        self.assertTrue(
            puede_reintentar_procesamiento(
                self.codigo,
                ahora=(
                    intento.fecha_fin
                    + timedelta(seconds=60)
                ),
            )
        )

        with patch(
            "web.services.procesamiento.generar_variantes"
        ) as generar:

            resultado = procesar_variantes(
                self.codigo,
            )

            self.assertEqual(resultado, [])

            generar.assert_not_called()

        with patch(
            "web.management.commands."
            "procesar_pendientes.subprocess.run"
        ) as ejecutar:

            call_command(
                "procesar_pendientes",
                stdout=StringIO(),
            )

            ejecutar.assert_not_called()

        self.assertEqual(
            len(self.obtener_intentos()),
            1,
        )

        self.habilitar_siguiente_intento()

        with patch(
            "web.management.commands."
            "procesar_pendientes.subprocess.run"
        ) as ejecutar:

            call_command(
                "procesar_pendientes",
                stdout=StringIO(),
            )

            ejecutar.assert_called_once()

            self.assertEqual(
                ejecutar.call_args.args[0][-1],
                self.codigo,
            )

        self.verificar_creditos_reservados()

    def test_inc_04_segundo_fallo_automatico(self):

        self.ejecutar_fallo_procesamiento()

        self.habilitar_siguiente_intento()

        self.ejecutar_fallo_procesamiento()

        intentos = self.obtener_intentos()

        self.assertEqual(
            [i.numero_intento for i in intentos],
            [1, 2],
        )

        self.assertTrue(
            all(
                intento.estado
                == IntentoProcesamiento.Estado.ERROR
                for intento in intentos
            )
        )

        self.assertNotEqual(
            intentos[0].token_procesamiento,
            intentos[1].token_procesamiento,
        )

        self.verificar_estado_paquetes(
            PaqueteImagen.EstadoPaquete.RECIBIDO,
        )

        self.assertFalse(
            puede_reintentar_procesamiento(
                self.codigo,
            )
        )

        self.verificar_creditos_reservados()

        self.verificar_original_conservado()

    def test_inc_05_suspension_tercer_fallo(self):

        self.ejecutar_tres_fallos()

        intentos = self.obtener_intentos()

        self.assertEqual(
            [i.numero_intento for i in intentos],
            [1, 2, 3],
        )

        self.assertTrue(
            all(
                intento.estado
                == IntentoProcesamiento.Estado.ERROR
                for intento in intentos
            )
        )

        self.assertEqual(
            len({
                intento.token_procesamiento
                for intento in intentos
            }),
            3,
        )

        self.verificar_estado_paquetes(
            PaqueteImagen.EstadoPaquete.ERROR,
        )

        self.assertFalse(
            puede_reintentar_procesamiento(
                self.codigo,
                ahora=(
                    timezone.now()
                    + timedelta(hours=24)
                ),
            )
        )

        with patch(
            "web.management.commands."
            "procesar_pendientes.subprocess.run"
        ) as ejecutar:

            call_command(
                "procesar_pendientes",
                stdout=StringIO(),
            )

            ejecutar.assert_not_called()

        self.assertEqual(
            len(self.obtener_intentos()),
            3,
        )

        self.verificar_creditos_reservados()

        self.verificar_original_conservado()

    def test_inc_06_conservacion_creditos_reservados(self):

        for numero in range(1, 4):

            with self.subTest(
                numero_intento=numero,
            ):

                if numero > 1:

                    self.habilitar_siguiente_intento()

                self.ejecutar_fallo_procesamiento()

                self.verificar_creditos_reservados()

                self.verificar_original_conservado()

                self.assertEqual(
                    PaqueteImagen.objects.filter(
                        codigo_proceso=self.codigo,
                        estado_credito=(
                            PaqueteImagen.EstadoCredito.RESERVADO
                        ),
                        pago=self.pago,
                    ).count(),
                    2,
                )

                self.assertFalse(
                    Imagen.objects.filter(
                        paquete__codigo_proceso=self.codigo,
                    ).exists()
                )

        self.verificar_estado_paquetes(
            PaqueteImagen.EstadoPaquete.ERROR,
        )

        self.assertEqual(
            len(self.obtener_intentos()),
            3,
        )

    def crear_usuario_staff(self):

        return get_user_model().objects.create_user(
            username="staff_incidencias",
            password="Prueba-Staff-2026",
            is_staff=True,
            is_active=True,
        )

    def autorizar_intento_manual(self):

        usuario = self.crear_usuario_staff()

        intento = autorizar_reintento_procesamiento(
            codigo_proceso=self.codigo,
            usuario=usuario,
            motivo="Autorización de prueba.",
        )

        return usuario, intento

    def test_inc_07_recupera_lease_vencido(self):

        ahora = timezone.now()

        token = uuid4()

        inicio = ahora - timedelta(seconds=600)

        vencimiento = ahora - timedelta(seconds=1)

        PaqueteImagen.objects.filter(
            codigo_proceso=self.codigo,
        ).update(
            estado=PaqueteImagen.EstadoPaquete.PROCESANDO,
            fecha_inicio_proceso=inicio,
            token_procesamiento=token,
            lease_procesamiento_hasta=vencimiento,
        )

        intento = IntentoProcesamiento.objects.create(
            codigo_proceso=self.codigo,
            numero_intento=1,
            token_procesamiento=token,
            estado=IntentoProcesamiento.Estado.EN_PROCESO,
            fecha_inicio=inicio,
        )

        with patch(
            "web.services.procesamiento.generar_variantes",
        ) as generador:

            resultado = procesar_variantes(self.codigo)

            self.assertEqual(resultado, [])

            generador.assert_not_called()

        intento.refresh_from_db()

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
            len(self.obtener_intentos()),
            1,
        )

        self.verificar_estado_paquetes(
            PaqueteImagen.EstadoPaquete.RECIBIDO,
        )

        self.verificar_creditos_reservados()

        self.verificar_original_conservado()

        self.assertFalse(
            puede_reintentar_procesamiento(
                self.codigo,
            )
        )

        self.habilitar_siguiente_intento()

        with patch(
            "web.services.procesamiento.generar_variantes",
            return_value=[b"variante recuperada"] * 6,
        ) as generador:

            imagenes = procesar_variantes(self.codigo)

            generador.assert_called_once()

        self.assertEqual(len(imagenes), 6)

        intentos = self.obtener_intentos()

        self.assertEqual(len(intentos), 2)

        self.assertEqual(
            intentos[1].estado,
            IntentoProcesamiento.Estado.EXITOSO,
        )

        self.assertNotEqual(
            intentos[1].token_procesamiento,
            token,
        )

        self.verificar_estado_paquetes(
            PaqueteImagen.EstadoPaquete.LISTO,
        )

        self.verificar_creditos_reservados()

    def test_inc_08_staff_autoriza_reintento(self):

        self.ejecutar_tres_fallos()

        usuario, intento = (
            self.autorizar_intento_manual()
        )

        self.assertEqual(
            intento.numero_intento,
            4,
        )

        self.assertEqual(
            intento.estado,
            IntentoProcesamiento.Estado.PENDIENTE,
        )

        self.assertEqual(
            intento.autorizado_por_id,
            usuario.pk,
        )

        self.assertIsNotNone(
            intento.fecha_autorizacion,
        )

        self.assertEqual(
            intento.motivo_autorizacion,
            "Autorización de prueba.",
        )

        self.assertIsNone(
            intento.token_procesamiento,
        )

        self.assertIsNone(intento.fecha_inicio)

        self.assertIsNone(intento.fecha_fin)

        self.assertEqual(
            obtener_total_intentos_automaticos(
                self.codigo,
            ),
            3,
        )

        self.assertTrue(
            puede_reintentar_procesamiento(
                self.codigo,
            )
        )

        self.verificar_estado_paquetes(
            PaqueteImagen.EstadoPaquete.RECIBIDO,
        )

        self.verificar_creditos_reservados()

        self.verificar_original_conservado()

        self.assertEqual(
            len(self.obtener_intentos()),
            4,
        )

    def test_inc_09_impide_autorizacion_duplicada(self):

        self.ejecutar_tres_fallos()

        usuario, intento = (
            self.autorizar_intento_manual()
        )

        fecha_autorizacion = intento.fecha_autorizacion

        with self.assertRaises(ValueError):

            autorizar_reintento_procesamiento(
                codigo_proceso=self.codigo,
                usuario=usuario,
                motivo="Segunda autorización.",
            )

        intento.refresh_from_db()

        self.assertEqual(
            len(self.obtener_intentos()),
            4,
        )

        self.assertEqual(
            intento.estado,
            IntentoProcesamiento.Estado.PENDIENTE,
        )

        self.assertEqual(
            intento.fecha_autorizacion,
            fecha_autorizacion,
        )

        self.assertEqual(
            intento.motivo_autorizacion,
            "Autorización de prueba.",
        )

        self.verificar_estado_paquetes(
            PaqueteImagen.EstadoPaquete.RECIBIDO,
        )

        self.verificar_creditos_reservados()

        self.verificar_original_conservado()

    def test_inc_10_reintento_manual_exitoso(self):

        self.ejecutar_tres_fallos()

        usuario, intento = (
            self.autorizar_intento_manual()
        )

        intento_id = intento.pk

        with patch(
            "web.services.procesamiento.generar_variantes",
            return_value=[b"variante manual"] * 6,
        ) as generador:

            imagenes = procesar_variantes(self.codigo)

            generador.assert_called_once()

        self.assertEqual(len(imagenes), 6)

        intento.refresh_from_db()

        self.assertEqual(intento.pk, intento_id)

        self.assertEqual(
            intento.numero_intento,
            4,
        )

        self.assertEqual(
            intento.estado,
            IntentoProcesamiento.Estado.EXITOSO,
        )

        self.assertEqual(
            intento.autorizado_por_id,
            usuario.pk,
        )

        self.assertIsNotNone(
            intento.token_procesamiento,
        )

        self.assertIsNotNone(intento.fecha_inicio)

        self.assertIsNotNone(intento.fecha_fin)

        self.assertEqual(
            len(self.obtener_intentos()),
            4,
        )

        self.assertEqual(
            obtener_total_intentos_automaticos(
                self.codigo,
            ),
            3,
        )

        self.assertEqual(
            Imagen.objects.filter(
                paquete__codigo_proceso=self.codigo,
                estado_proceso=(
                    Imagen.EstadoProceso.PROCESADA
                ),
            ).count(),
            6,
        )

        for imagen in imagenes:

            self.assertTrue(
                imagen.imagen_procesada.storage.exists(
                    imagen.imagen_procesada.name,
                )
            )

        self.verificar_estado_paquetes(
            PaqueteImagen.EstadoPaquete.LISTO,
        )

        self.verificar_creditos_reservados()

        self.verificar_original_conservado()

        # Una nueva ejecución no debe generar
        # fotografías ni intentos adicionales.

        with patch(
            "web.services.procesamiento.generar_variantes",
        ) as generador:

            imagenes_repetidas = procesar_variantes(
                self.codigo,
            )

            generador.assert_not_called()

        self.assertEqual(
            len(imagenes_repetidas),
            6,
        )

        self.assertEqual(
            len(self.obtener_intentos()),
            4,
        )

    def test_inc_11_reintento_manual_fallido(self):

        self.ejecutar_tres_fallos()

        usuario, intento = (
            self.autorizar_intento_manual()
        )

        self.ejecutar_fallo_procesamiento()

        intento.refresh_from_db()

        self.assertEqual(
            intento.numero_intento,
            4,
        )

        self.assertEqual(
            intento.estado,
            IntentoProcesamiento.Estado.ERROR,
        )

        self.assertEqual(
            intento.autorizado_por_id,
            usuario.pk,
        )

        self.assertIsNotNone(intento.fecha_fin)

        self.assertEqual(
            len(self.obtener_intentos()),
            4,
        )

        self.assertEqual(
            obtener_total_intentos_automaticos(
                self.codigo,
            ),
            3,
        )

        self.verificar_estado_paquetes(
            PaqueteImagen.EstadoPaquete.ERROR,
        )

        self.verificar_creditos_reservados()

        self.verificar_original_conservado()

        self.assertFalse(
            puede_reintentar_procesamiento(
                self.codigo,
                ahora=(
                    timezone.now()
                    + timedelta(hours=24)
                ),
            )
        )

        with patch(
            "web.management.commands."
            "procesar_pendientes.subprocess.run",
        ) as subproceso:

            call_command(
                "procesar_pendientes",
                stdout=StringIO(),
            )

            subproceso.assert_not_called()

        # Una nueva autorización explícita sí permite
        # una ejecución adicional.

        nuevo_intento = (
            autorizar_reintento_procesamiento(
                codigo_proceso=self.codigo,
                usuario=usuario,
                motivo="Nueva autorización controlada.",
            )
        )

        self.assertEqual(
            nuevo_intento.numero_intento,
            5,
        )

        self.assertEqual(
            nuevo_intento.estado,
            IntentoProcesamiento.Estado.PENDIENTE,
        )

        self.verificar_estado_paquetes(
            PaqueteImagen.EstadoPaquete.RECIBIDO,
        )

        self.verificar_creditos_reservados()

    def test_lease_vence_durante_almacenamiento(self):

        guardar_original = FieldFile.save

        archivos_generados = []

        desfase = timedelta(0)

        reloj_original = timezone.now

        def reloj_controlado():

            return reloj_original() + desfase

        def guardar_controlado(
            archivo,
            nombre,
            contenido,
            *args,
            **kwargs,
        ):

            nonlocal desfase

            resultado = guardar_original(
                archivo,
                nombre,
                contenido,
                *args,
                **kwargs,
            )

            if archivo.field.name == "imagen_procesada":

                archivos_generados.append(
                    archivo.name,
                )

                # Simular que el lease vence después
                # de almacenar la última variante.

                if len(archivos_generados) == 6:

                    desfase = timedelta(seconds=301)

            return resultado

        with patch(
            "web.services.procesamiento.generar_variantes",
            return_value=[b"variante de prueba"] * 6,
        ):

            with patch.object(
                FieldFile,
                "save",
                guardar_controlado,
            ):

                with patch(
                    "web.services.procesamiento.timezone.now",
                    side_effect=reloj_controlado,
                ):

                    with self.assertRaisesRegex(
                        ValueError,
                        "El lease venció durante",
                    ):

                        procesar_variantes(self.codigo)

                    self.assertEqual(
                        len(archivos_generados),
                        6,
                    )

                    self.assertFalse(
                        Imagen.objects.filter(
                            paquete__codigo_proceso=self.codigo,
                        ).exists()
                    )

                    intento = self.obtener_intentos()[0]

                    self.assertEqual(
                        intento.estado,
                        IntentoProcesamiento.Estado.EN_PROCESO,
                    )

                    storage = Imagen._meta.get_field(
                        "imagen_procesada",
                    ).storage

                    for nombre in archivos_generados:

                        self.assertFalse(
                            storage.exists(nombre),
                        )

                    # Recuperar la operación vencida.

                    resultado = procesar_variantes(
                        self.codigo,
                    )

                    self.assertEqual(resultado, [])

        intento.refresh_from_db()

        self.assertEqual(
            intento.estado,
            IntentoProcesamiento.Estado.INTERRUMPIDO,
        )

        self.assertEqual(
            len(self.obtener_intentos()),
            1,
        )

        self.verificar_estado_paquetes(
            PaqueteImagen.EstadoPaquete.RECIBIDO,
        )

        self.verificar_creditos_reservados()

        self.verificar_original_conservado()

    # ==========================================
    # BLOQUE C
    # Cancelacion definitiva de incidencias
    # ==========================================

    def test_inc_13_staff_no_puede_cancelar(self):

        self.ejecutar_tres_fallos()

        usuario = self.crear_usuario_staff()

        with self.assertRaises(PermissionDenied):

            cancelar_incidencia(
                codigo_proceso=self.codigo,
                usuario=usuario,
                motivo="Cancelación no autorizada.",
            )

        self.verificar_estado_paquetes(
            PaqueteImagen.EstadoPaquete.ERROR,
        )

        self.verificar_creditos_reservados()
        self.verificar_original_conservado()

        intentos = self.obtener_intentos()

        self.assertEqual(len(intentos), 3)

        for intento in intentos:

            self.assertIsNone(
                intento.fecha_cancelacion,
            )

            self.assertIsNone(
                intento.cancelado_por_id,
            )

            self.assertEqual(
                intento.origen_cancelacion,
                "",
            )

    def test_inc_14_administrador_cancela_incidencia(self):

        self.ejecutar_tres_fallos()

        administrador = (
            self.crear_usuario_administrador()
        )

        ultimo = self.obtener_intentos()[-1]

        fecha_fin_original = ultimo.fecha_fin

        motivo = "Cancelación administrativa de prueba."

        cancelado = cancelar_incidencia(
            codigo_proceso=self.codigo,
            usuario=administrador,
            motivo=motivo,
        )

        self.assertEqual(
            cancelado.pk,
            ultimo.pk,
        )

        self.verificar_operacion_cancelada()

        intentos = self.obtener_intentos()

        self.assertEqual(len(intentos), 3)

        ultimo = intentos[-1]

        self.assertEqual(
            ultimo.estado,
            IntentoProcesamiento.Estado.ERROR,
        )

        self.assertEqual(
            ultimo.origen_cancelacion,
            IntentoProcesamiento.OrigenCancelacion.ADMINISTRATIVA,
        )

        self.assertEqual(
            ultimo.cancelado_por_id,
            administrador.pk,
        )

        self.assertIsNotNone(
            ultimo.fecha_cancelacion,
        )

        self.assertEqual(
            ultimo.motivo_cancelacion,
            motivo,
        )

        self.assertEqual(
            ultimo.fecha_fin,
            fecha_fin_original,
        )

        for intento in intentos[:-1]:

            self.assertIsNone(
                intento.fecha_cancelacion,
            )

            self.assertEqual(
                intento.origen_cancelacion,
                "",
            )

        self.verificar_original_conservado()

    def test_inc_15_cancelacion_libera_todos_los_creditos(self):

        self.ejecutar_tres_fallos()

        self.verificar_creditos_reservados()

        administrador = (
            self.crear_usuario_administrador()
        )

        cancelacion = cancelar_incidencia(
            codigo_proceso=self.codigo,
            usuario=administrador,
            motivo="Liberación de créditos reservados.",
        )

        self.verificar_operacion_cancelada()
        self.verificar_creditos_liberados()
        self.verificar_original_conservado()

        self.assertEqual(
            len(self.obtener_intentos()),
            3,
        )

        # Validar fecha efectiva de cancelación.
        self.assertIsNotNone(
            cancelacion.fecha_cancelacion
        )

        paquetes = list(
            PaqueteImagen.objects.filter(
                codigo_proceso=self.codigo,
            )
        )

        self.assertTrue(paquetes)

        # Todos los créditos deben registrar
        # la fecha efectiva de liberación.
        for paquete in paquetes:

            self.assertEqual(
                paquete.estado_credito,
                PaqueteImagen.EstadoCredito.LIBERADO,
            )

            self.assertIsNotNone(
                paquete.fecha_liberacion_credito
            )

        # Todos los paquetes deben tener
        # la misma fecha de liberación.
        self.assertEqual(
            len({
                paquete.fecha_liberacion_credito
                for paquete in paquetes
            }),
            1,
        )

    def test_inc_16_cancelacion_administrativa_idempotente(self):

        self.ejecutar_tres_fallos()

        administrador = (
            self.crear_usuario_administrador()
        )

        primera_cancelacion = cancelar_incidencia(
            codigo_proceso=self.codigo,
            usuario=administrador,
            motivo="Primera cancelación.",
        )

        fecha_cancelacion = (
            primera_cancelacion.fecha_cancelacion
        )

        # Guardar las fechas originales de liberación.
        fechas_liberacion_originales = dict(
            PaqueteImagen.objects.filter(
                codigo_proceso=self.codigo,
            ).values_list(
                "pk",
                "fecha_liberacion_credito",
            )
        )

        self.assertTrue(
            fechas_liberacion_originales
        )

        for fecha in fechas_liberacion_originales.values():

            self.assertIsNotNone(fecha)

        with patch(
            "django.utils.timezone.now",
            return_value=timezone.now() + timedelta(hours=1),
        ):
            segunda_cancelacion = cancelar_incidencia(
                codigo_proceso=self.codigo,
                usuario=administrador,
                motivo="Segunda solicitud de cancelación.",
            )

        self.assertEqual(
            segunda_cancelacion.pk,
            primera_cancelacion.pk,
        )

        self.verificar_operacion_cancelada()
        self.verificar_creditos_liberados()
        self.verificar_original_conservado()

        intentos = self.obtener_intentos()

        self.assertEqual(len(intentos), 3)

        ultimo = intentos[-1]

        self.assertEqual(
            ultimo.fecha_cancelacion,
            fecha_cancelacion,
        )

        self.assertEqual(
            ultimo.motivo_cancelacion,
            "Primera cancelación.",
        )

        self.assertEqual(
            ultimo.cancelado_por_id,
            administrador.pk,
        )

        cancelaciones = [
            intento
            for intento in intentos
            if intento.fecha_cancelacion is not None
        ]

        self.assertEqual(
            len(cancelaciones),
            1,
        )

        # La segunda cancelación no debe modificar
        # las fechas originales de liberación.
        fechas_liberacion_actuales = dict(
            PaqueteImagen.objects.filter(
                codigo_proceso=self.codigo,
            ).values_list(
                "pk",
                "fecha_liberacion_credito",
            )
        )

        self.assertEqual(
            fechas_liberacion_actuales,
            fechas_liberacion_originales,
        )

    def test_inc_18_cancelacion_conserva_vencimiento_original(self):

        self.ejecutar_tres_fallos()

        administrador = (
            self.crear_usuario_administrador()
        )

        ahora = timezone.now()

        fecha_fallo = (
            ahora - timedelta(hours=11)
        )

        ultimo = self.establecer_fecha_ultimo_fallo(
            fecha_fallo,
        )

        with patch(
            "web.services.incidencias.timezone.now",
            return_value=ahora,
        ):

            cancelar_incidencia(
                codigo_proceso=self.codigo,
                usuario=administrador,
                motivo="Cancelación anticipada.",
            )

        self.verificar_operacion_cancelada()
        self.verificar_creditos_liberados()
        self.verificar_original_conservado()

        ultimo.refresh_from_db()

        self.assertEqual(
            ultimo.fecha_fin,
            fecha_fallo,
        )

        self.assertEqual(
            ultimo.fecha_cancelacion,
            ahora,
        )

        vencimiento = (
            fecha_fallo + timedelta(hours=12)
        )

        # Un segundo antes del vencimiento.
        with patch(
            "web.services.limpieza.timezone.now",
            return_value=(
                vencimiento - timedelta(seconds=1)
            ),
        ):

            with self.assertRaises(ValueError):

                eliminar_archivos_operacion(
                    self.codigo,
                )

        self.verificar_original_conservado()

        # Exactamente al cumplirse las 12 horas
        # desde el último fallo.
        with patch(
            "web.services.limpieza.timezone.now",
            return_value=vencimiento,
        ):

            resultado = eliminar_archivos_operacion(
                self.codigo,
                resultado_detallado=True,
            )

        self.assertTrue(
            resultado.operacion_limpiada,
        )

        self.assertEqual(
            resultado.archivos_eliminados,
            1,
        )

        self.verificar_original_eliminado()
        self.verificar_operacion_cancelada()
        self.verificar_creditos_liberados()

        self.assertEqual(
            len(self.obtener_intentos()),
            3,
        )

        ultimo.refresh_from_db()

        self.assertEqual(
            ultimo.fecha_cancelacion,
            ahora,
        )

        self.assertEqual(
            ultimo.fecha_fin,
            fecha_fallo,
        )

    def test_inc_17_operacion_error_no_puede_cerrarse(self):

        self.ejecutar_tres_fallos()

        intentos_antes = list(
            IntentoProcesamiento.objects.filter(
                codigo_proceso=self.codigo,
            ).order_by("numero_intento", "pk").values()
        )

        with self.assertRaisesMessage(
            ValueError,
            "Solo se pueden cerrar operaciones "
            "que hayan concluido su procesamiento.",
        ):
            cerrar_operacion(
                codigo_proceso=self.codigo,
                imagenes_ids=[],
            )

        self.verificar_estado_paquetes(
            PaqueteImagen.EstadoPaquete.ERROR,
        )

        self.verificar_creditos_reservados()
        self.verificar_original_conservado()

        intentos_despues = list(
            IntentoProcesamiento.objects.filter(
                codigo_proceso=self.codigo,
            ).order_by("numero_intento", "pk").values()
        )

        self.assertEqual(
            intentos_antes,
            intentos_despues,
        )

    def test_ca_01_incidencia_no_vencida(self):

        self.ejecutar_tres_fallos()

        ahora = timezone.now()

        self.establecer_fecha_ultimo_fallo(
            ahora - timedelta(hours=11),
        )

        limite = ahora - timedelta(hours=12)

        with patch(
            "web.services.incidencias.timezone.now",
            return_value=ahora,
        ):

            candidatos = identificar_incidencias_vencidas(
                limite,
            )

            self.assertNotIn(
                self.codigo,
                candidatos,
            )

            with self.assertRaises(IncidenciaNoElegible):

                cancelar_incidencia_vencida(
                    self.codigo,
                )

        self.verificar_estado_paquetes(
            PaqueteImagen.EstadoPaquete.ERROR,
        )

        self.verificar_creditos_reservados()
        self.verificar_original_conservado()

        ultimo = self.obtener_intentos()[-1]

        self.assertIsNone(
            ultimo.fecha_cancelacion,
        )

        self.assertEqual(
            ultimo.origen_cancelacion,
            "",
        )

    def test_ca_02_comando_cancela_y_limpia_incidencia(self):

        from io import StringIO

        from django.core.management import call_command

        self.ejecutar_tres_fallos()

        ahora = timezone.now()

        self.establecer_fecha_ultimo_fallo(
            ahora - timedelta(hours=13),
        )

        salida = StringIO()
        salida_errores = StringIO()

        with patch(
            "web.management.commands.limpiar_imagenes.timezone.now",
            return_value=ahora,
        ):

            call_command(
                "limpiar_imagenes",
                verbosity=0,
                stdout=salida,
                stderr=salida_errores,
                no_color=True,
            )

        self.verificar_operacion_cancelada()
        self.verificar_creditos_liberados()
        self.verificar_original_eliminado()

        reporte = salida.getvalue()

        self.assertIn(
            "Incidencias canceladas: 1.",
            reporte,
        )

        self.assertIn(
            "Operaciones limpiadas: 1.",
            reporte,
        )

        self.assertIn(
            "Archivos eliminados: 1.",
            reporte,
        )

        self.assertIn(
            "Errores: 0.",
            reporte,
        )

        self.assertEqual(
            salida_errores.getvalue(),
            "",
        )

    def test_ca_03_auditoria_cancelacion_automatica(self):

        self.ejecutar_tres_fallos()

        ahora = timezone.now()

        fecha_fallo = (
            ahora - timedelta(hours=13)
        )

        ultimo = self.establecer_fecha_ultimo_fallo(
            fecha_fallo,
        )

        with patch(
            "web.services.incidencias.timezone.now",
            return_value=ahora,
        ):

            resultado = cancelar_incidencia_vencida(
                self.codigo,
            )

        self.assertIs(
            resultado,
            True,
        )

        ultimo.refresh_from_db()

        self.assertEqual(
            ultimo.origen_cancelacion,
            IntentoProcesamiento.OrigenCancelacion.AUTOMATICA,
        )

        self.assertIsNone(
            ultimo.cancelado_por_id,
        )

        self.assertEqual(
            ultimo.fecha_cancelacion,
            ahora,
        )

        self.assertTrue(
            ultimo.motivo_cancelacion.strip(),
        )

        self.assertEqual(
            ultimo.fecha_fin,
            fecha_fallo,
        )

        self.assertEqual(
            ultimo.estado,
            IntentoProcesamiento.Estado.ERROR,
        )

        self.verificar_operacion_cancelada()
        self.verificar_creditos_liberados()

        # El servicio cancela, pero no elimina archivos.
        self.verificar_original_conservado()

    def test_ca_04_cancelacion_conserva_historial(self):

        self.ejecutar_tres_fallos()

        ahora = timezone.now()

        self.establecer_fecha_ultimo_fallo(
            ahora - timedelta(hours=13),
        )

        intentos_antes = list(
            IntentoProcesamiento.objects.filter(
                codigo_proceso=self.codigo,
            ).order_by("numero_intento", "pk").values()
        )

        self.assertEqual(
            len(intentos_antes),
            3,
        )

        cancelar_incidencia_vencida(
            self.codigo,
        )

        eliminar_archivos_operacion(
            self.codigo,
        )

        intentos_despues = list(
            IntentoProcesamiento.objects.filter(
                codigo_proceso=self.codigo,
            ).order_by("numero_intento", "pk").values()
        )

        self.assertEqual(
            len(intentos_despues),
            3,
        )

        # Los intentos anteriores deben permanecer
        # completamente intactos.
        self.assertEqual(
            intentos_antes[:-1],
            intentos_despues[:-1],
        )

        campos_cancelacion = {
            "origen_cancelacion",
            "cancelado_por_id",
            "fecha_cancelacion",
            "motivo_cancelacion",
        }

        # En el último intento únicamente pueden
        # cambiar los campos de auditoría de cancelación.
        for campo, valor in intentos_antes[-1].items():

            if campo not in campos_cancelacion:

                self.assertEqual(
                    intentos_despues[-1][campo],
                    valor,
                    msg=f"Campo histórico modificado: {campo}",
                )

        self.assertEqual(
            intentos_despues[-1]["origen_cancelacion"],
            IntentoProcesamiento.OrigenCancelacion.AUTOMATICA,
        )

        self.verificar_operacion_cancelada()
        self.verificar_creditos_liberados()
        self.verificar_original_eliminado()

    @override_settings(
        HORAS_CONSERVACION_IMAGENES=24,
    )
    def test_ca_05_respeta_periodo_configurable(self):

        self.ejecutar_tres_fallos()

        ahora = timezone.now()

        fecha_fallo = (
            ahora - timedelta(hours=13)
        )

        self.establecer_fecha_ultimo_fallo(
            fecha_fallo,
        )

        with patch(
            "web.services.incidencias.timezone.now",
            return_value=ahora,
        ):

            candidatos = identificar_incidencias_vencidas(
                ahora - timedelta(hours=24),
            )

            self.assertNotIn(
                self.codigo,
                candidatos,
            )

            with self.assertRaises(IncidenciaNoElegible):

                cancelar_incidencia_vencida(
                    self.codigo,
                )

        self.verificar_estado_paquetes(
            PaqueteImagen.EstadoPaquete.ERROR,
        )

        self.verificar_creditos_reservados()
        self.verificar_original_conservado()

        vencimiento = (
            fecha_fallo + timedelta(hours=24)
        )

        with patch(
            "web.services.incidencias.timezone.now",
            return_value=vencimiento,
        ):

            candidatos = identificar_incidencias_vencidas(
                vencimiento - timedelta(hours=24),
            )

            self.assertIn(
                self.codigo,
                candidatos,
            )

            self.assertIs(
                cancelar_incidencia_vencida(
                    self.codigo,
                ),
                True,
            )

            resultado = eliminar_archivos_operacion(
                self.codigo,
                resultado_detallado=True,
            )

        self.assertTrue(
            resultado.operacion_limpiada,
        )

        self.assertEqual(
            resultado.archivos_eliminados,
            1,
        )

        self.verificar_operacion_cancelada()
        self.verificar_creditos_liberados()
        self.verificar_original_eliminado()

    def test_ca_06_cancelacion_en_limite_exacto(self):

        self.ejecutar_tres_fallos()

        ahora = timezone.now()

        fecha_fallo = (
            ahora - timedelta(hours=12)
        )

        self.establecer_fecha_ultimo_fallo(
            fecha_fallo,
        )

        vencimiento = (
            fecha_fallo + timedelta(hours=12)
        )

        antes_vencimiento = (
            vencimiento - timedelta(seconds=1)
        )

        # Todavía no debe ser elegible.
        with patch(
            "web.services.incidencias.timezone.now",
            return_value=antes_vencimiento,
        ):

            candidatos = identificar_incidencias_vencidas(
                antes_vencimiento - timedelta(hours=12),
            )

            self.assertNotIn(
                self.codigo,
                candidatos,
            )

            with self.assertRaises(IncidenciaNoElegible):

                cancelar_incidencia_vencida(
                    self.codigo,
                )

        self.verificar_creditos_reservados()
        self.verificar_original_conservado()

        # Exactamente al cumplirse el periodo.
        with patch(
            "web.services.incidencias.timezone.now",
            return_value=vencimiento,
        ):

            candidatos = identificar_incidencias_vencidas(
                vencimiento - timedelta(hours=12),
            )

            self.assertIn(
                self.codigo,
                candidatos,
            )

            self.assertIs(
                cancelar_incidencia_vencida(
                    self.codigo,
                ),
                True,
            )

        self.verificar_operacion_cancelada()
        self.verificar_creditos_liberados()

        ultimo = self.obtener_intentos()[-1]

        self.assertEqual(
            ultimo.fecha_cancelacion,
            vencimiento,
        )

    def test_ca_07_reintento_manual_fuera_de_plazo(self):

        self.ejecutar_tres_fallos()

        usuario = self.crear_usuario_staff()

        ahora = timezone.now()

        self.establecer_fecha_ultimo_fallo(
            ahora - timedelta(hours=12),
        )

        intentos_antes = list(
            IntentoProcesamiento.objects.filter(
                codigo_proceso=self.codigo,
            ).order_by("numero_intento", "pk").values()
        )

        with patch(
            "web.services.incidencias.timezone.now",
            return_value=ahora,
        ):

            with self.assertRaises(ValueError):

                autorizar_reintento_procesamiento(
                    codigo_proceso=self.codigo,
                    usuario=usuario,
                    motivo="Reintento fuera de plazo.",
                )

        self.verificar_estado_paquetes(
            PaqueteImagen.EstadoPaquete.ERROR,
        )

        self.verificar_creditos_reservados()
        self.verificar_original_conservado()

        intentos_despues = list(
            IntentoProcesamiento.objects.filter(
                codigo_proceso=self.codigo,
            ).order_by("numero_intento", "pk").values()
        )

        self.assertEqual(
            intentos_antes,
            intentos_despues,
        )

        self.assertEqual(
            len(intentos_despues),
            3,
        )

    def test_ca_08_fallo_manual_reinicia_conservacion(self):

        self.ejecutar_tres_fallos()

        ahora = timezone.now()

        fecha_fallo_automatico = (
            ahora - timedelta(hours=11)
        )

        tercer_intento = self.establecer_fecha_ultimo_fallo(
            fecha_fallo_automatico,
        )

        usuario, intento_manual = (
            self.autorizar_intento_manual()
        )

        self.ejecutar_fallo_procesamiento()

        intento_manual.refresh_from_db()

        self.assertEqual(
            intento_manual.numero_intento,
            4,
        )

        self.assertEqual(
            intento_manual.estado,
            IntentoProcesamiento.Estado.ERROR,
        )

        self.assertEqual(
            intento_manual.autorizado_por_id,
            usuario.pk,
        )

        self.assertIsNotNone(
            intento_manual.fecha_fin,
        )

        fecha_fallo_manual = intento_manual.fecha_fin

        self.assertGreater(
            fecha_fallo_manual,
            fecha_fallo_automatico,
        )

        self.verificar_estado_paquetes(
            PaqueteImagen.EstadoPaquete.ERROR,
        )

        self.verificar_creditos_reservados()
        self.verificar_original_conservado()

        vencimiento_anterior = (
            fecha_fallo_automatico
            + timedelta(hours=12)
        )

        nuevo_vencimiento = (
            fecha_fallo_manual
            + timedelta(hours=12)
        )

        self.assertGreater(
            nuevo_vencimiento,
            vencimiento_anterior,
        )

        # El vencimiento anterior ya no es válido.
        with patch(
            "web.services.incidencias.timezone.now",
            return_value=vencimiento_anterior,
        ):

            candidatos = identificar_incidencias_vencidas(
                vencimiento_anterior
                - timedelta(hours=12),
            )

            self.assertNotIn(
                self.codigo,
                candidatos,
            )

            with self.assertRaises(IncidenciaNoElegible):

                cancelar_incidencia_vencida(
                    self.codigo,
                )

        self.verificar_creditos_reservados()
        self.verificar_original_conservado()

        # Al cumplirse el nuevo vencimiento,
        # la incidencia puede cancelarse.
        with patch(
            "web.services.incidencias.timezone.now",
            return_value=nuevo_vencimiento,
        ):

            candidatos = identificar_incidencias_vencidas(
                nuevo_vencimiento
                - timedelta(hours=12),
            )

            self.assertIn(
                self.codigo,
                candidatos,
            )

            self.assertIs(
                cancelar_incidencia_vencida(
                    self.codigo,
                ),
                True,
            )

        self.verificar_operacion_cancelada()
        self.verificar_creditos_liberados()

        tercer_intento.refresh_from_db()
        intento_manual.refresh_from_db()

        self.assertIsNone(
            tercer_intento.fecha_cancelacion,
        )

        self.assertEqual(
            intento_manual.fecha_cancelacion,
            nuevo_vencimiento,
        )

        self.assertEqual(
            intento_manual.origen_cancelacion,
            IntentoProcesamiento.OrigenCancelacion.AUTOMATICA,
        )

        self.assertEqual(
            intento_manual.fecha_fin,
            fecha_fallo_manual,
        )

        self.assertEqual(
            intento_manual.autorizado_por_id,
            usuario.pk,
        )

        self.assertEqual(
            len(self.obtener_intentos()),
            4,
        )

    def test_ca_09_cancelacion_creditos_pagos_distintos(self):

        self.ejecutar_tres_fallos()

        segundo_pago = Pago.objects.create(
            codigo_pago="TEST-INCIDENCIAS-PAGO-02",
            sector_id=self.pago.sector_id,
            anio=2026,
            semana=1,
            importe_pagado=100,
            paquetes_pagados=10,
            creditos_usados=0,
            creditos_reservados=1,
            precio_unitario=10,
        )

        Pago.objects.filter(
            pk=self.pago.pk,
        ).update(
            creditos_reservados=1,
        )

        PaqueteImagen.objects.filter(
            pk=self.segundo_paquete.pk,
        ).update(
            pago=segundo_pago,
        )

        self.pago.refresh_from_db()
        segundo_pago.refresh_from_db()

        self.assertEqual(
            self.pago.creditos_reservados,
            1,
        )

        self.assertEqual(
            segundo_pago.creditos_reservados,
            1,
        )

        ahora = timezone.now()

        self.establecer_fecha_ultimo_fallo(
            ahora - timedelta(hours=13),
        )

        self.assertIs(
            cancelar_incidencia_vencida(
                self.codigo,
            ),
            True,
        )

        self.verificar_operacion_cancelada()

        self.pago.refresh_from_db()
        segundo_pago.refresh_from_db()

        for pago in (
            self.pago,
            segundo_pago,
        ):

            self.assertEqual(
                pago.creditos_reservados,
                0,
            )

            self.assertEqual(
                pago.creditos_usados,
                0,
            )

            self.assertEqual(
                pago.creditos_disponibles,
                10,
            )

            self.assertFalse(
                pago.pago_consumido,
            )

        # Las relaciones originales con los pagos
        # deben permanecer intactas.
        self.paquete.refresh_from_db()
        self.segundo_paquete.refresh_from_db()

        self.assertEqual(
            self.paquete.pago_id,
            self.pago.pk,
        )

        self.assertEqual(
            self.segundo_paquete.pago_id,
            segundo_pago.pk,
        )

        self.verificar_original_conservado()

        self.assertEqual(
            len(self.obtener_intentos()),
            3,
        )

    def test_ca_10_rollback_cancelacion_inconsistencia_financiera(self):

        self.ejecutar_tres_fallos()

        ahora = timezone.now()

        self.establecer_fecha_ultimo_fallo(
            ahora - timedelta(hours=13),
        )

        # Generar una inconsistencia financiera
        # controlada exclusivamente para esta prueba.
        Pago.objects.filter(
            pk=self.pago.pk,
        ).update(
            creditos_reservados=1,
        )

        intentos_antes = list(
            IntentoProcesamiento.objects.filter(
                codigo_proceso=self.codigo,
            ).order_by("numero_intento", "pk").values()
        )

        paquetes_antes = list(
            PaqueteImagen.objects.filter(
                codigo_proceso=self.codigo,
            ).order_by("pk").values()
        )

        pago_antes = Pago.objects.filter(
            pk=self.pago.pk,
        ).values().get()

        with self.assertRaisesMessage(
            ValueError,
            "Reserva inconsistente.",
        ):
            cancelar_incidencia_vencida(
                self.codigo,
            )

        intentos_despues = list(
            IntentoProcesamiento.objects.filter(
                codigo_proceso=self.codigo,
            ).order_by("numero_intento", "pk").values()
        )

        paquetes_despues = list(
            PaqueteImagen.objects.filter(
                codigo_proceso=self.codigo,
            ).order_by("pk").values()
        )

        pago_despues = Pago.objects.filter(
            pk=self.pago.pk,
        ).values().get()

        self.assertEqual(
            intentos_antes,
            intentos_despues,
        )

        self.assertEqual(
            paquetes_antes,
            paquetes_despues,
        )

        self.assertEqual(
            pago_antes,
            pago_despues,
        )

        self.verificar_estado_paquetes(
            PaqueteImagen.EstadoPaquete.ERROR,
        )

        self.verificar_original_conservado()

        ultimo = self.obtener_intentos()[-1]

        self.assertIsNone(
            ultimo.fecha_cancelacion,
        )

        self.assertIsNone(
            ultimo.cancelado_por_id,
        )

        self.assertEqual(
            ultimo.origen_cancelacion,
            "",
        )

        self.assertEqual(
            ultimo.motivo_cancelacion,
            "",
        )

        # Corregir la inconsistencia y comprobar
        # que la operación puede cancelarse.
        Pago.objects.filter(
            pk=self.pago.pk,
        ).update(
            creditos_reservados=2,
        )

        self.assertIs(
            cancelar_incidencia_vencida(
                self.codigo,
            ),
            True,
        )

        self.verificar_operacion_cancelada()
        self.verificar_creditos_liberados()
        self.verificar_original_conservado()

    def test_ca_11_cancelacion_automatica_idempotente(self):

        self.ejecutar_tres_fallos()

        ahora = timezone.now()

        self.establecer_fecha_ultimo_fallo(
            ahora - timedelta(hours=13),
        )

        primera_cancelacion = cancelar_incidencia_vencida(
            self.codigo,
        )

        self.assertIs(
            primera_cancelacion,
            True,
        )

        self.verificar_operacion_cancelada()
        self.verificar_creditos_liberados()

        intentos_antes = list(
            IntentoProcesamiento.objects.filter(
                codigo_proceso=self.codigo,
            ).order_by("numero_intento", "pk").values()
        )

        paquetes_antes = list(
            PaqueteImagen.objects.filter(
                codigo_proceso=self.codigo,
            ).order_by("pk").values()
        )

        # Validar las fechas de liberación
        # registradas por la cancelación automática.
        self.assertTrue(paquetes_antes)

        fechas_liberacion = set()

        for paquete in paquetes_antes:

            self.assertEqual(
                paquete["estado_credito"],
                PaqueteImagen.EstadoCredito.LIBERADO,
            )

            self.assertIsNotNone(
                paquete["fecha_liberacion_credito"]
            )

            fechas_liberacion.add(
                paquete["fecha_liberacion_credito"]
            )

        # Todos los créditos de la operación deben
        # liberarse en el mismo momento.
        self.assertEqual(
            len(fechas_liberacion),
            1,
        )

        pago_antes = Pago.objects.filter(
            pk=self.pago.pk,
        ).values().get()

        with patch(
            "django.utils.timezone.now",
            return_value=timezone.now() + timedelta(hours=1),
        ):
            segunda_cancelacion = cancelar_incidencia_vencida(
                self.codigo,
            )

        self.assertIs(
            segunda_cancelacion,
            False,
        )

        intentos_despues = list(
            IntentoProcesamiento.objects.filter(
                codigo_proceso=self.codigo,
            ).order_by("numero_intento", "pk").values()
        )

        paquetes_despues = list(
            PaqueteImagen.objects.filter(
                codigo_proceso=self.codigo,
            ).order_by("pk").values()
        )

        pago_despues = Pago.objects.filter(
            pk=self.pago.pk,
        ).values().get()

        self.assertEqual(
            intentos_antes,
            intentos_despues,
        )

        self.assertEqual(
            paquetes_antes,
            paquetes_despues,
        )

        self.assertEqual(
            pago_antes,
            pago_despues,
        )

        self.verificar_operacion_cancelada()
        self.verificar_creditos_liberados()
        self.verificar_original_conservado()

        cancelaciones = IntentoProcesamiento.objects.filter(
            codigo_proceso=self.codigo,
            fecha_cancelacion__isnull=False,
        )

        self.assertEqual(
            cancelaciones.count(),
            1,
        )

        candidatos = identificar_incidencias_vencidas(
            timezone.now() - timedelta(hours=12),
        )

        self.assertNotIn(
            self.codigo,
            candidatos,
        )

    def preparar_incidencia_cancelada_para_limpieza(self):

        self.ejecutar_tres_fallos()

        self.establecer_fecha_ultimo_fallo(
            timezone.now() - timedelta(hours=13),
        )

        self.assertIs(
            cancelar_incidencia_vencida(
                self.codigo,
            ),
            True,
        )

        self.verificar_operacion_cancelada()
        self.verificar_creditos_liberados()
        self.verificar_original_conservado()

    def crear_paquete_externo_limpieza(
        self,
        imagen_original="",
    ):

        return PaqueteImagen.objects.create(
            numero_paquete=1,
            unidad_venta=self.unidad,
            codigo_proceso="TEST-OPERACION-EXTERNA",
            imagen_original=imagen_original,
            estado=PaqueteImagen.EstadoPaquete.RECIBIDO,
            estado_credito=PaqueteImagen.EstadoCredito.NUEVO,
        )

    def crear_variante_para_limpieza(
        self,
        paquete,
        codigo_imagen,
        archivo_existente=None,
    ):

        fondo = Fondo.objects.get(
            codigo_fondo="FONDO-01",
        )

        imagen = Imagen.objects.create(
            paquete=paquete,
            codigo_imagen=codigo_imagen,
            fondo=fondo,
            estado_proceso=(
                Imagen.EstadoProceso.PROCESADA
            ),
        )

        if archivo_existente is None:

            imagen.imagen_procesada.save(
                f"{codigo_imagen}.png",
                ContentFile(
                    b"variante procesada de prueba"
                ),
                save=True,
            )

        else:

            imagen.imagen_procesada = (
                archivo_existente
            )

            imagen.save(
                update_fields=[
                    "imagen_procesada",
                ],
            )

        return imagen

    def obtener_registros_para_limpieza(self):

        return {
            "paquetes": list(
                PaqueteImagen.objects.all()
                .order_by("pk")
                .values()
            ),
            "imagenes": list(
                Imagen.objects.all()
                .order_by("pk")
                .values()
            ),
            "intentos": list(
                IntentoProcesamiento.objects.all()
                .order_by("pk")
                .values()
            ),
            "pagos": list(
                Pago.objects.all()
                .order_by("pk")
                .values()
            ),
        }

    def test_af_02_protege_original_compartido_externo(self):

        self.preparar_incidencia_cancelada_para_limpieza()

        paquete_externo = (
            self.crear_paquete_externo_limpieza(
                imagen_original=self.original,
            )
        )

        registros_antes = (
            self.obtener_registros_para_limpieza()
        )

        with self.assertRaises(ValueError):

            eliminar_archivos_operacion(
                self.codigo,
            )

        self.assertEqual(
            registros_antes,
            self.obtener_registros_para_limpieza(),
        )

        self.verificar_original_conservado()
        self.verificar_operacion_cancelada()
        self.verificar_creditos_liberados()

        paquete_externo.refresh_from_db()

        self.assertEqual(
            paquete_externo.imagen_original.name,
            self.original,
        )

        self.assertTrue(
            paquete_externo.imagen_original.storage.exists(
                self.original,
            )
        )

    def test_af_03_protege_variante_compartida_externa(self):

        self.preparar_incidencia_cancelada_para_limpieza()

        variante = self.crear_variante_para_limpieza(
            paquete=self.paquete,
            codigo_imagen="TEST-VARIANTE-INTERNA",
        )

        nombre_variante = (
            variante.imagen_procesada.name
        )

        paquete_externo = (
            self.crear_paquete_externo_limpieza()
        )

        variante_externa = (
            self.crear_variante_para_limpieza(
                paquete=paquete_externo,
                codigo_imagen="TEST-VARIANTE-EXTERNA",
                archivo_existente=nombre_variante,
            )
        )

        registros_antes = (
            self.obtener_registros_para_limpieza()
        )

        with self.assertRaises(ValueError):

            eliminar_archivos_operacion(
                self.codigo,
            )

        self.assertEqual(
            registros_antes,
            self.obtener_registros_para_limpieza(),
        )

        self.verificar_original_conservado()
        self.verificar_operacion_cancelada()
        self.verificar_creditos_liberados()

        variante.refresh_from_db()
        variante_externa.refresh_from_db()

        for imagen in (
            variante,
            variante_externa,
        ):

            self.assertEqual(
                imagen.imagen_procesada.name,
                nombre_variante,
            )

            self.assertTrue(
                imagen.imagen_procesada.storage.exists(
                    nombre_variante,
                )
            )

    def test_af_04a_original_referenciado_como_variante(self):

        self.preparar_incidencia_cancelada_para_limpieza()

        paquete_externo = (
            self.crear_paquete_externo_limpieza()
        )

        variante_externa = (
            self.crear_variante_para_limpieza(
                paquete=paquete_externo,
                codigo_imagen="TEST-REFERENCIA-CRUZADA-A",
                archivo_existente=self.original,
            )
        )

        registros_antes = (
            self.obtener_registros_para_limpieza()
        )

        with self.assertRaises(ValueError):

            eliminar_archivos_operacion(
                self.codigo,
            )

        self.assertEqual(
            registros_antes,
            self.obtener_registros_para_limpieza(),
        )

        self.verificar_original_conservado()
        self.verificar_operacion_cancelada()
        self.verificar_creditos_liberados()

        variante_externa.refresh_from_db()

        self.assertEqual(
            variante_externa.imagen_procesada.name,
            self.original,
        )

        self.assertTrue(
            variante_externa.imagen_procesada.storage.exists(
                self.original,
            )
        )

    def test_af_04b_variante_referenciada_como_original(self):

        self.preparar_incidencia_cancelada_para_limpieza()

        variante = self.crear_variante_para_limpieza(
            paquete=self.paquete,
            codigo_imagen="TEST-REFERENCIA-CRUZADA-B",
        )

        nombre_variante = (
            variante.imagen_procesada.name
        )

        paquete_externo = (
            self.crear_paquete_externo_limpieza(
                imagen_original=nombre_variante,
            )
        )

        registros_antes = (
            self.obtener_registros_para_limpieza()
        )

        with self.assertRaises(ValueError):

            eliminar_archivos_operacion(
                self.codigo,
            )

        self.assertEqual(
            registros_antes,
            self.obtener_registros_para_limpieza(),
        )

        self.verificar_original_conservado()
        self.verificar_operacion_cancelada()
        self.verificar_creditos_liberados()

        paquete_externo.refresh_from_db()
        variante.refresh_from_db()

        self.assertEqual(
            paquete_externo.imagen_original.name,
            nombre_variante,
        )

        self.assertEqual(
            variante.imagen_procesada.name,
            nombre_variante,
        )

        self.assertTrue(
            variante.imagen_procesada.storage.exists(
                nombre_variante,
            )
        )

    def test_af_08_limpieza_despues_corregir_referencia(self):

        self.preparar_incidencia_cancelada_para_limpieza()

        variante = self.crear_variante_para_limpieza(
            paquete=self.paquete,
            codigo_imagen="TEST-VARIANTE-AF08",
        )

        nombre_variante = (
            variante.imagen_procesada.name
        )

        paquete_externo = (
            self.crear_paquete_externo_limpieza(
                imagen_original=self.original,
            )
        )

        registros_antes = (
            self.obtener_registros_para_limpieza()
        )

        # Primer intento: debe rechazarse porque
        # existe una referencia externa.
        with self.assertRaises(ValueError):

            eliminar_archivos_operacion(
                self.codigo,
            )

        self.assertEqual(
            registros_antes,
            self.obtener_registros_para_limpieza(),
        )

        self.verificar_original_conservado()

        self.assertTrue(
            variante.imagen_procesada.storage.exists(
                nombre_variante,
            )
        )

        # Corregir la referencia externa incorrecta.
        paquete_externo.imagen_original = ""

        paquete_externo.save(
            update_fields=[
                "imagen_original",
            ],
        )

        registros_corregidos = (
            self.obtener_registros_para_limpieza()
        )

        # Segundo intento: debe completar la limpieza.
        resultado = eliminar_archivos_operacion(
            self.codigo,
            resultado_detallado=True,
        )

        self.assertTrue(
            resultado.operacion_limpiada,
        )

        self.assertEqual(
            resultado.archivos_eliminados,
            2,
        )

        self.verificar_original_eliminado()
        self.verificar_operacion_cancelada()
        self.verificar_creditos_liberados()

        variante.refresh_from_db()

        self.assertFalse(
            variante.imagen_procesada,
        )

        self.assertFalse(
            variante.imagen_procesada.storage.exists(
                nombre_variante,
            )
        )

        registros_despues = (
            self.obtener_registros_para_limpieza()
        )

        self.assertEqual(
            registros_corregidos["intentos"],
            registros_despues["intentos"],
        )

        self.assertEqual(
            registros_corregidos["pagos"],
            registros_despues["pagos"],
        )

        paquete_externo.refresh_from_db()

        self.assertFalse(
            paquete_externo.imagen_original,
        )

        self.assertEqual(
            paquete_externo.estado,
            PaqueteImagen.EstadoPaquete.RECIBIDO,
        )

        self.assertEqual(
            paquete_externo.estado_credito,
            PaqueteImagen.EstadoCredito.NUEVO,
        )

    def test_af_09_recuperacion_fallo_parcial_almacenamiento(self):

        self.preparar_incidencia_cancelada_para_limpieza()

        variante = self.crear_variante_para_limpieza(
            paquete=self.paquete,
            codigo_imagen="TEST-VARIANTE-AF09",
        )

        nombre_original = self.original

        nombre_variante = (
            variante.imagen_procesada.name
        )

        storage_original = (
            self.paquete.imagen_original.storage
        )

        storage_variante = (
            variante.imagen_procesada.storage
        )

        self.assertTrue(
            storage_original.exists(
                nombre_original,
            )
        )

        self.assertTrue(
            storage_variante.exists(
                nombre_variante,
            )
        )

        registros_antes = (
            self.obtener_registros_para_limpieza()
        )

        eliminacion_real = storage_original.delete

        archivos_eliminados = []

        def eliminar_con_fallo(nombre):

            if archivos_eliminados:

                raise OSError(
                    "Fallo parcial de almacenamiento."
                )

            eliminacion_real(nombre)

            archivos_eliminados.append(nombre)

        # Los dos campos utilizan el mismo almacenamiento.
        self.assertIs(
            storage_original,
            storage_variante,
        )

        # Primer intento: eliminar físicamente un archivo
        # y provocar un fallo al eliminar el siguiente.
        with patch.object(
            storage_original,
            "delete",
            side_effect=eliminar_con_fallo,
        ) as eliminar:

            with self.assertRaisesMessage(
                OSError,
                "Fallo parcial de almacenamiento.",
            ):

                eliminar_archivos_operacion(
                    self.codigo,
                    resultado_detallado=True,
                )

            self.assertEqual(
                eliminar.call_count,
                2,
            )

        self.assertEqual(
            len(archivos_eliminados),
            1,
        )

        # La base de datos debe permanecer intacta.
        self.assertEqual(
            registros_antes,
            self.obtener_registros_para_limpieza(),
        )

        self.verificar_operacion_cancelada()
        self.verificar_creditos_liberados()

        # Exactamente uno de los archivos debe
        # continuar existiendo físicamente.
        existencia_original = (
            storage_original.exists(
                nombre_original,
            )
        )

        existencia_variante = (
            storage_variante.exists(
                nombre_variante,
            )
        )

        self.assertEqual(
            sum([
                existencia_original,
                existencia_variante,
            ]),
            1,
        )

        self.assertFalse(
            storage_original.exists(
                archivos_eliminados[0],
            )
        )

        # Segundo intento: almacenamiento funcionando.
        resultado = eliminar_archivos_operacion(
            self.codigo,
            resultado_detallado=True,
        )

        self.assertTrue(
            resultado.operacion_limpiada,
        )

        # Solo debe contabilizarse el archivo
        # que todavía existía físicamente.
        self.assertEqual(
            resultado.archivos_eliminados,
            1,
        )

        self.verificar_original_eliminado()
        self.verificar_operacion_cancelada()
        self.verificar_creditos_liberados()

        variante.refresh_from_db()

        self.assertFalse(
            variante.imagen_procesada,
        )

        self.assertFalse(
            storage_original.exists(
                nombre_original,
            )
        )

        self.assertFalse(
            storage_variante.exists(
                nombre_variante,
            )
        )

        registros_despues = (
            self.obtener_registros_para_limpieza()
        )

        self.assertEqual(
            registros_antes["intentos"],
            registros_despues["intentos"],
        )

        self.assertEqual(
            registros_antes["pagos"],
            registros_despues["pagos"],
        )

        # Tercer intento: limpieza idempotente.
        resultado_repetido = eliminar_archivos_operacion(
            self.codigo,
            resultado_detallado=True,
        )

        self.assertFalse(
            resultado_repetido.operacion_limpiada,
        )

        self.assertEqual(
            resultado_repetido.archivos_eliminados,
            0,
        )

        self.assertEqual(
            registros_despues,
            self.obtener_registros_para_limpieza(),
        )

    def test_cl_01_dry_run_incidencia_no_modifica_datos(self):

        from io import StringIO

        from django.core.management import call_command

        self.ejecutar_tres_fallos()

        ahora = timezone.now()

        self.establecer_fecha_ultimo_fallo(
            ahora - timedelta(hours=13),
        )

        registros_antes = (
            self.obtener_registros_para_limpieza()
        )

        salida = StringIO()
        salida_errores = StringIO()

        with patch(
            "web.management.commands.limpiar_imagenes.timezone.now",
            return_value=ahora,
        ):

            call_command(
                "limpiar_imagenes",
                dry_run=True,
                verbosity=0,
                stdout=salida,
                stderr=salida_errores,
                no_color=True,
            )

        self.assertEqual(
            registros_antes,
            self.obtener_registros_para_limpieza(),
        )

        self.verificar_estado_paquetes(
            PaqueteImagen.EstadoPaquete.ERROR,
        )

        self.verificar_creditos_reservados()
        self.verificar_original_conservado()

        reporte = salida.getvalue()

        self.assertIn(
            "[SIMULACIÓN] Se cancelaría automáticamente "
            f"la incidencia: {self.codigo}",
            reporte,
        )

        self.assertIn(
            "Incidencias por cancelar: 1.",
            reporte,
        )

        self.assertIn(
            "Operaciones actualmente elegibles "
            "para limpieza: 0.",
            reporte,
        )

        self.assertIn(
            "Operaciones elegibles para limpieza "
            "después de cancelar: 1.",
            reporte,
        )

        self.assertIn(
            "No se realizaron cambios.",
            reporte,
        )

        self.assertEqual(
            salida_errores.getvalue(),
            "",
        )

    def test_cl_06_limpieza_referencias_archivos_inexistentes(self):

        from io import StringIO

        from django.core.management import call_command

        self.preparar_incidencia_cancelada_para_limpieza()

        variante = self.crear_variante_para_limpieza(
            paquete=self.paquete,
            codigo_imagen="TEST-VARIANTE-CL06",
        )

        nombre_original = self.original

        nombre_variante = (
            variante.imagen_procesada.name
        )

        storage_original = (
            self.paquete.imagen_original.storage
        )

        storage_variante = (
            variante.imagen_procesada.storage
        )

        # Eliminar físicamente los archivos,
        # conservando las referencias en la BD.
        storage_original.delete(
            nombre_original,
        )

        storage_variante.delete(
            nombre_variante,
        )

        self.assertFalse(
            storage_original.exists(
                nombre_original,
            )
        )

        self.assertFalse(
            storage_variante.exists(
                nombre_variante,
            )
        )

        self.paquete.refresh_from_db()
        self.segundo_paquete.refresh_from_db()
        variante.refresh_from_db()

        self.assertEqual(
            self.paquete.imagen_original.name,
            nombre_original,
        )

        self.assertEqual(
            self.segundo_paquete.imagen_original.name,
            nombre_original,
        )

        self.assertEqual(
            variante.imagen_procesada.name,
            nombre_variante,
        )

        registros_antes = (
            self.obtener_registros_para_limpieza()
        )

        salida = StringIO()
        salida_errores = StringIO()

        call_command(
            "limpiar_imagenes",
            verbosity=0,
            stdout=salida,
            stderr=salida_errores,
            no_color=True,
        )

        self.verificar_original_eliminado()
        self.verificar_operacion_cancelada()
        self.verificar_creditos_liberados()

        variante.refresh_from_db()

        self.assertFalse(
            variante.imagen_procesada,
        )

        registros_despues = (
            self.obtener_registros_para_limpieza()
        )

        self.assertEqual(
            registros_antes["intentos"],
            registros_despues["intentos"],
        )

        self.assertEqual(
            registros_antes["pagos"],
            registros_despues["pagos"],
        )

        reporte = salida.getvalue()

        self.assertIn(
            "Operaciones canceladas: 0.",
            reporte,
        )

        self.assertIn(
            "Incidencias canceladas: 0.",
            reporte,
        )

        self.assertIn(
            "Operaciones limpiadas: 1.",
            reporte,
        )

        self.assertIn(
            "Limpiezas omitidas: 0.",
            reporte,
        )

        self.assertIn(
            "Archivos eliminados: 0.",
            reporte,
        )

        self.assertIn(
            "Errores: 0.",
            reporte,
        )

        self.assertEqual(
            salida_errores.getvalue(),
            "",
        )

    def test_inc_19_cancelacion_error_requiere_auditoria(self):

        self.ejecutar_tres_fallos()

        self.establecer_fecha_ultimo_fallo(
            timezone.now() - timedelta(hours=13),
        )

        registros_antes = (
            self.obtener_registros_para_limpieza()
        )

        with self.assertRaisesMessage(
            ValueError,
            "La operación no tiene una cancelación "
            "debidamente registrada.",
        ):

            cancelar_operacion(
                codigo_proceso=self.codigo,
                cancelar_por_error=True,
            )

        self.assertEqual(
            registros_antes,
            self.obtener_registros_para_limpieza(),
        )

        self.verificar_estado_paquetes(
            PaqueteImagen.EstadoPaquete.ERROR,
        )

        self.verificar_creditos_reservados()
        self.verificar_original_conservado()

        self.assertEqual(
            len(self.obtener_intentos()),
            3,
        )

        self.assertFalse(
            IntentoProcesamiento.objects.filter(
                codigo_proceso=self.codigo,
                fecha_cancelacion__isnull=False,
            ).exists()
        )

    def test_inc_20_operacion_error_no_puede_consumir_creditos(self):

        self.ejecutar_tres_fallos()

        self.verificar_estado_paquetes(
            PaqueteImagen.EstadoPaquete.ERROR,
        )

        self.verificar_creditos_reservados()

        registros_antes = (
            self.obtener_registros_para_limpieza()
        )

        with self.assertRaisesMessage(
            ValueError,
            "No se pueden consumir créditos "
            "de una operación suspendida.",
        ):

            consumir_creditos_reservados(
                codigo_proceso=self.codigo,
                numero_imagenes=3,
            )

        self.assertEqual(
            registros_antes,
            self.obtener_registros_para_limpieza(),
        )

        self.verificar_estado_paquetes(
            PaqueteImagen.EstadoPaquete.ERROR,
        )

        self.verificar_creditos_reservados()
        self.verificar_original_conservado()

        self.assertEqual(
            len(self.obtener_intentos()),
            3,
        )


class IncidenciasConcurrenciaTests(TransactionTestCase):

    def setUp(self):

        directorio = TemporaryDirectory()

        self.addCleanup(directorio.cleanup)

        configuracion = override_settings(
            MEDIA_ROOT=directorio.name,
            IMAGEN_INTENTOS_AUTOMATICOS_MAX=3,
            IMAGEN_REINTENTO_INTERVALO_SEGUNDOS=60,
            HORAS_CONSERVACION_IMAGENES=12,
        )

        configuracion.enable()

        self.addCleanup(configuracion.disable)

        estado = Estado.objects.create(
            nombre="Chihuahua",
            abreviacion="CHIH",
        )

        ciudad = Ciudad.objects.create(
            codigo_ciudad="000001",
            estado=estado,
            nombre="Ciudad Juárez",
        )

        sector = Sector.objects.create(
            ciudad=ciudad,
            codigo_sector="000001001",
            nombre="Sector Concurrencia",
            representante="Representante Prueba",
            telefono1="6560000000",
        )

        unidad = UnidadVenta.objects.create(
            sector=sector,
            nombre="Unidad Concurrencia",
            whatsapp="6560000000",
        )

        self.pago = Pago.objects.create(
            sector=sector,
            codigo_pago="TEST-INC-CONCURRENCIA",
            anio=2026,
            semana=1,
            importe_pagado=Decimal("100.00"),
            paquetes_pagados=10,
            creditos_usados=0,
            creditos_reservados=2,
            precio_unitario=Decimal("10.00"),
        )

        self.codigo = "TEST-INC-CONCURRENCIA-001"

        paquete = PaqueteImagen.objects.create(
            unidad_venta=unidad,
            pago=self.pago,
            codigo_proceso=self.codigo,
            numero_paquete=1,
            estado=PaqueteImagen.EstadoPaquete.ERROR,
            estado_credito=(
                PaqueteImagen.EstadoCredito.RESERVADO
            ),
        )

        paquete.imagen_original.save(
            "original.png",
            ContentFile(b"fotografia original"),
            save=True,
        )

        self.original = paquete.imagen_original.name

        PaqueteImagen.objects.create(
            unidad_venta=unidad,
            pago=self.pago,
            codigo_proceso=self.codigo,
            numero_paquete=2,
            imagen_original=self.original,
            estado=PaqueteImagen.EstadoPaquete.ERROR,
            estado_credito=(
                PaqueteImagen.EstadoCredito.RESERVADO
            ),
        )

        ahora = timezone.now()

        # Preparar una operación suspendida después
        # de tres intentos automáticos fallidos.

        for numero in range(1, 4):

            inicio = ahora - timedelta(
                minutes=(4 - numero) * 5,
            )

            IntentoProcesamiento.objects.create(
                codigo_proceso=self.codigo,
                numero_intento=numero,
                token_procesamiento=uuid4(),
                estado=IntentoProcesamiento.Estado.ERROR,
                fecha_creacion=inicio,
                fecha_inicio=inicio,
                fecha_fin=inicio + timedelta(seconds=10),
                tipo_error="ErrorControlado",
                mensaje_error="Fallo de prueba.",
            )

        User = get_user_model()

        self.staff_a = User.objects.create_user(
            username="staff_concurrencia_a",
            is_staff=True,
            is_active=True,
        )

        self.staff_b = User.objects.create_user(
            username="staff_concurrencia_b",
            is_staff=True,
            is_active=True,
        )

    @skipUnlessDBFeature("has_select_for_update")
    def test_autorizaciones_simultaneas_no_duplican_intento(self):

        barrera = Barrier(2)

        def autorizar(usuario_id, motivo):

            connections.close_all()

            try:

                usuario = get_user_model().objects.get(
                    pk=usuario_id,
                )

                # Las dos conexiones deben estar listas
                # antes de solicitar la autorización.

                barrera.wait(timeout=10)

                try:

                    intento = (
                        autorizar_reintento_procesamiento(
                            codigo_proceso=self.codigo,
                            usuario=usuario,
                            motivo=motivo,
                        )
                    )

                    return (
                        "AUTORIZADO",
                        intento.pk,
                        usuario_id,
                        motivo,
                    )

                except ValueError as exc:

                    return (
                        "RECHAZADO",
                        str(exc),
                        usuario_id,
                        motivo,
                    )

            finally:

                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as executor:

            futuro_a = executor.submit(
                autorizar,
                self.staff_a.pk,
                "Autorización concurrente A.",
            )

            futuro_b = executor.submit(
                autorizar,
                self.staff_b.pk,
                "Autorización concurrente B.",
            )

            resultados = [
                futuro_a.result(timeout=20),
                futuro_b.result(timeout=20),
            ]

        autorizados = [
            resultado
            for resultado in resultados
            if resultado[0] == "AUTORIZADO"
        ]

        rechazados = [
            resultado
            for resultado in resultados
            if resultado[0] == "RECHAZADO"
        ]

        self.assertEqual(len(autorizados), 1)

        self.assertEqual(len(rechazados), 1)

        self.assertIn(
            "no está suspendida",
            rechazados[0][1],
        )

        intentos = list(
            IntentoProcesamiento.objects.filter(
                codigo_proceso=self.codigo,
            ).order_by("numero_intento")
        )

        self.assertEqual(len(intentos), 4)

        self.assertEqual(
            [intento.numero_intento for intento in intentos],
            [1, 2, 3, 4],
        )

        for intento in intentos[:3]:

            self.assertEqual(
                intento.estado,
                IntentoProcesamiento.Estado.ERROR,
            )

            self.assertIsNone(
                intento.autorizado_por_id,
            )

        ultimo = intentos[-1]

        self.assertEqual(
            ultimo.estado,
            IntentoProcesamiento.Estado.PENDIENTE,
        )

        self.assertEqual(
            ultimo.pk,
            autorizados[0][1],
        )

        self.assertEqual(
            ultimo.autorizado_por_id,
            autorizados[0][2],
        )

        self.assertEqual(
            ultimo.motivo_autorizacion,
            autorizados[0][3],
        )

        self.assertIsNotNone(
            ultimo.fecha_autorizacion,
        )

        self.assertIsNone(
            ultimo.token_procesamiento,
        )

        self.assertIsNone(ultimo.fecha_inicio)

        self.assertIsNone(ultimo.fecha_fin)

        paquetes = list(
            PaqueteImagen.objects.filter(
                codigo_proceso=self.codigo,
            )
        )

        self.assertEqual(len(paquetes), 2)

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

            self.assertEqual(
                paquete.imagen_original.name,
                self.original,
            )

            self.assertTrue(
                paquete.imagen_original.storage.exists(
                    self.original,
                )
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

        self.assertEqual(
            self.pago.creditos_disponibles,
            8,
        )

        self.assertFalse(
            Imagen.objects.filter(
                paquete__codigo_proceso=self.codigo,
            ).exists()
        )

        self.assertEqual(
            obtener_total_intentos_automaticos(
                self.codigo,
            ),
            3,
        )

        self.assertTrue(
            puede_reintentar_procesamiento(
                self.codigo,
            )
        )

    def preparar_vencimiento_incidencia(
        self,
        fecha_fin,
    ):

        intentos = list(
            IntentoProcesamiento.objects.filter(
                codigo_proceso=self.codigo,
            ).order_by(
                "numero_intento",
                "pk",
            )
        )

        self.assertEqual(len(intentos), 3)

        for indice, intento in enumerate(intentos):

            intentos_posteriores = (
                len(intentos) - indice - 1
            )

            fin_intento = (
                fecha_fin
                - timedelta(
                    seconds=62 * intentos_posteriores,
                )
            )

            inicio_intento = (
                fin_intento - timedelta(seconds=1)
            )

            IntentoProcesamiento.objects.filter(
                pk=intento.pk,
            ).update(
                fecha_creacion=inicio_intento,
                fecha_inicio=inicio_intento,
                fecha_fin=fin_intento,
            )

        ultimo = intentos[-1]

        ultimo.refresh_from_db()

        self.assertEqual(
            ultimo.fecha_fin,
            fecha_fin,
        )

        return ultimo

    def ejecutar_solicitudes_concurrentes(
        self,
        solicitud_a,
        solicitud_b,
        ahora,
    ):

        barrera = Barrier(2)

        def ejecutar(solicitud):

            connections.close_all()

            try:

                barrera.wait(timeout=10)

                return solicitud()

            finally:

                connections.close_all()

        with patch(
            "web.services.incidencias.timezone.now",
            return_value=ahora,
        ):

            with ThreadPoolExecutor(
                max_workers=2,
            ) as executor:

                futuro_a = executor.submit(
                    ejecutar,
                    solicitud_a,
                )

                futuro_b = executor.submit(
                    ejecutar,
                    solicitud_b,
                )

                return (
                    futuro_a.result(timeout=20),
                    futuro_b.result(timeout=20),
                )

    def solicitar_autorizacion_concurrente(self):

        usuario = get_user_model().objects.get(
            pk=self.staff_a.pk,
        )

        try:

            intento = autorizar_reintento_procesamiento(
                codigo_proceso=self.codigo,
                usuario=usuario,
                motivo="Autorización manual concurrente.",
            )

            return (
                "AUTORIZADO",
                intento.pk,
            )

        except ValueError as exc:

            return (
                "RECHAZADO",
                str(exc),
            )

    def solicitar_cancelacion_concurrente(self):

        try:

            resultado = cancelar_incidencia_vencida(
                self.codigo,
            )

            if resultado is True:

                return (
                    "CANCELADO",
                    True,
                )

            if resultado is False:

                return (
                    "OMITIDO",
                    False,
                )

            raise AssertionError(
                "Resultado inesperado de cancelación."
            )

        except IncidenciaNoElegible as exc:

            return (
                "NO_ELEGIBLE",
                str(exc),
            )

    def verificar_cancelacion_concurrente(
        self,
        ahora,
    ):

        paquetes = list(
            PaqueteImagen.objects.filter(
                codigo_proceso=self.codigo,
            )
        )

        self.assertEqual(
            len(paquetes),
            2,
        )

        for paquete in paquetes:

            self.assertEqual(
                paquete.estado,
                PaqueteImagen.EstadoPaquete.CANCELADO,
            )

            self.assertEqual(
                paquete.estado_credito,
                PaqueteImagen.EstadoCredito.LIBERADO,
            )

            self.assertIsNone(
                paquete.token_procesamiento,
            )

            self.assertIsNone(
                paquete.lease_procesamiento_hasta,
            )

            self.assertEqual(
                paquete.imagen_original.name,
                self.original,
            )

            self.assertTrue(
                paquete.imagen_original.storage.exists(
                    self.original,
                )
            )

        self.pago.refresh_from_db()

        self.assertEqual(
            self.pago.creditos_reservados,
            0,
        )

        self.assertEqual(
            self.pago.creditos_usados,
            0,
        )

        self.assertEqual(
            self.pago.creditos_disponibles,
            10,
        )

        intentos = list(
            IntentoProcesamiento.objects.filter(
                codigo_proceso=self.codigo,
            ).order_by("numero_intento")
        )

        self.assertEqual(
            len(intentos),
            3,
        )

        for intento in intentos:

            self.assertEqual(
                intento.estado,
                IntentoProcesamiento.Estado.ERROR,
            )

            self.assertIsNone(
                intento.autorizado_por_id,
            )

        cancelaciones = [
            intento
            for intento in intentos
            if intento.fecha_cancelacion is not None
        ]

        self.assertEqual(
            len(cancelaciones),
            1,
        )

        ultimo = intentos[-1]

        self.assertEqual(
            cancelaciones[0].pk,
            ultimo.pk,
        )

        self.assertEqual(
            ultimo.origen_cancelacion,
            IntentoProcesamiento.OrigenCancelacion.AUTOMATICA,
        )

        self.assertIsNone(
            ultimo.cancelado_por_id,
        )

        self.assertEqual(
            ultimo.fecha_cancelacion,
            ahora,
        )

        self.assertTrue(
            ultimo.motivo_cancelacion.strip(),
        )

        self.assertFalse(
            puede_reintentar_procesamiento(
                self.codigo,
            )
        )

    @skipUnlessDBFeature("has_select_for_update")
    def test_ca_12a_concurrencia_antes_vencimiento(self):

        ahora = timezone.now()

        self.preparar_vencimiento_incidencia(
            ahora - timedelta(hours=11),
        )

        autorizacion, cancelacion = (
            self.ejecutar_solicitudes_concurrentes(
                self.solicitar_autorizacion_concurrente,
                self.solicitar_cancelacion_concurrente,
                ahora,
            )
        )

        self.assertEqual(
            autorizacion[0],
            "AUTORIZADO",
        )

        self.assertEqual(
            cancelacion[0],
            "NO_ELEGIBLE",
        )

        intentos = list(
            IntentoProcesamiento.objects.filter(
                codigo_proceso=self.codigo,
            ).order_by("numero_intento")
        )

        self.assertEqual(
            len(intentos),
            4,
        )

        ultimo = intentos[-1]

        self.assertEqual(
            ultimo.pk,
            autorizacion[1],
        )

        self.assertEqual(
            ultimo.numero_intento,
            4,
        )

        self.assertEqual(
            ultimo.estado,
            IntentoProcesamiento.Estado.PENDIENTE,
        )

        self.assertEqual(
            ultimo.autorizado_por_id,
            self.staff_a.pk,
        )

        self.assertEqual(
            ultimo.fecha_autorizacion,
            ahora,
        )

        for intento in intentos:

            self.assertIsNone(
                intento.fecha_cancelacion,
            )

            self.assertEqual(
                intento.origen_cancelacion,
                "",
            )

        paquetes = list(
            PaqueteImagen.objects.filter(
                codigo_proceso=self.codigo,
            )
        )

        self.assertEqual(
            len(paquetes),
            2,
        )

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

            self.assertEqual(
                paquete.imagen_original.name,
                self.original,
            )

            self.assertTrue(
                paquete.imagen_original.storage.exists(
                    self.original,
                )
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

        self.assertEqual(
            self.pago.creditos_disponibles,
            8,
        )

        self.assertTrue(
            puede_reintentar_procesamiento(
                self.codigo,
            )
        )

    @skipUnlessDBFeature("has_select_for_update")
    def test_ca_12b_concurrencia_al_vencimiento(self):

        ahora = timezone.now()

        self.preparar_vencimiento_incidencia(
            ahora - timedelta(hours=12),
        )

        autorizacion, cancelacion = (
            self.ejecutar_solicitudes_concurrentes(
                self.solicitar_autorizacion_concurrente,
                self.solicitar_cancelacion_concurrente,
                ahora,
            )
        )

        self.assertEqual(
            autorizacion[0],
            "RECHAZADO",
        )

        self.assertEqual(
            cancelacion[0],
            "CANCELADO",
        )

        self.assertIs(
            cancelacion[1],
            True,
        )

        self.verificar_cancelacion_concurrente(
            ahora,
        )

    @skipUnlessDBFeature("has_select_for_update")
    def test_ca_12c_cancelaciones_simultaneas(self):

        ahora = timezone.now()

        self.preparar_vencimiento_incidencia(
            ahora - timedelta(hours=13),
        )

        resultado_a, resultado_b = (
            self.ejecutar_solicitudes_concurrentes(
                self.solicitar_cancelacion_concurrente,
                self.solicitar_cancelacion_concurrente,
                ahora,
            )
        )

        self.assertCountEqual(
            [
                resultado_a,
                resultado_b,
            ],
            [
                ("CANCELADO", True),
                ("OMITIDO", False),
            ],
        )

        self.verificar_cancelacion_concurrente(
            ahora,
        )

