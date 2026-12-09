from datetime import timedelta

from django.core.files.base import ContentFile
from django.test import TestCase

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.db import close_old_connections, connections
from django.test import (
    TransactionTestCase,
    skipUnlessDBFeature,
)
from django.utils import timezone

from web.models import (
    Ciudad, Estado,
    Pago, Precio,
    Sector, PaqueteImagen, UnidadVenta
)

from web.services.creditos import (
    CreditosInsuficientesError,
    reservar_creditos,
    consumir_creditos_reservados,
    cancelar_operacion,
    obtener_creditos_disponibles,
)

from web.services.pagos import (
    CoincidenciaEfectivoError,
    PagoDuplicadoError,
    preparar_pago_manual,
    registrar_pago_manual,
)


@skipUnlessDBFeature("has_select_for_update")
class ConcurrenciaPagosTests(TransactionTestCase):

    def setUp(self):

        User = get_user_model()

        self.admin = User.objects.create_superuser(
            username="admin_concurrencia",
            password="Prueba123",
        )

        self.otro_admin = User.objects.create_superuser(
            username="otro_admin_concurrencia",
            password="Prueba123",
        )

        self.estado = Estado.objects.create(
            nombre="Chihuahua",
            abreviacion="CHIH",
        )

        self.ciudad = Ciudad.objects.create(
            codigo_ciudad="000001",
            nombre="Ciudad Juárez",
            estado=self.estado,
        )

        self.sector = Sector.objects.create(
            codigo_sector="000001001",
            ciudad=self.ciudad,
            nombre="Sector Norte",
            representante="Representante Norte",
            telefono1="6561111111",
        )

        self.otro_sector = Sector.objects.create(
            codigo_sector="000001002",
            ciudad=self.ciudad,
            nombre="Sector Sur",
            representante="Representante Sur",
            telefono1="6562222222",
        )

        self.hoy = timezone.localdate()

        Precio.objects.create(
            fecha_inicio=self.hoy,
            precio_vigente=Decimal("10.00"),
        )

    def preparar(
        self,
        *,
        sector=None,
        usuario=None,
        referencia="SPEI-CONCURRENCIA-001",
        importe=Decimal("1000.00"),
        forma=Pago.FormaPago.TRANSFERENCIA,
    ):

        sector = sector or self.sector
        usuario = usuario or self.admin

        return preparar_pago_manual(
            usuario=usuario,
            sector_id=sector.pk,
            fecha_pago=self.hoy,
            forma_pago=forma,
            importe_pagado=importe,
            referencia_pago=referencia,
            observaciones="Prueba de concurrencia",
        )

    def ejecutar_simultaneamente(
        self,
        operaciones,
    ):

        barrera = Barrier(len(operaciones))

        def trabajador(operacion):

            close_old_connections()

            try:

                User = get_user_model()

                usuario = User.objects.get(
                    pk=operacion["usuario_id"]
                )

                barrera.wait(timeout=15)

                resultado = registrar_pago_manual(
                    usuario=usuario,
                    preparado=operacion["preparado"],
                    clave_idempotencia=operacion["clave"],
                    pago_confirmado=True,
                    confirmar_coincidencia_efectivo=(
                        operacion.get(
                            "confirmar_efectivo",
                            False,
                        )
                    ),
                )

                return {
                    "estado": "OK",
                    "pago_id": resultado.pago.pk,
                    "creado": resultado.creado,
                }

            except PagoDuplicadoError:

                return {
                    "estado": "DUPLICADO",
                }

            except CoincidenciaEfectivoError:

                return {
                    "estado": "RECONFIRMAR",
                }

            finally:

                connections.close_all()

        with ThreadPoolExecutor(
            max_workers=len(operaciones)
        ) as executor:

            futuros = [
                executor.submit(
                    trabajador,
                    operacion,
                )
                for operacion in operaciones
            ]

            return [
                futuro.result(timeout=60)
                for futuro in futuros
            ]

    def operacion(
        self,
        preparado,
        *,
        usuario=None,
        clave=None,
        confirmar_efectivo=False,
    ):

        usuario = usuario or self.admin

        return {
            "usuario_id": usuario.pk,
            "preparado": preparado,
            "clave": clave or uuid4(),
            "confirmar_efectivo": confirmar_efectivo,
        }

    # --------------------------------------------------
    # Idempotencia bajo concurrencia
    # --------------------------------------------------

    def test_mismo_uuid_registra_un_solo_pago(self):

        preparado = self.preparar()
        clave = uuid4()

        resultados = self.ejecutar_simultaneamente([
            self.operacion(
                preparado,
                clave=clave,
            ),
            self.operacion(
                preparado,
                clave=clave,
            ),
        ])

        self.assertEqual(
            [r["estado"] for r in resultados],
            ["OK", "OK"],
        )

        self.assertEqual(
            sum(r["creado"] for r in resultados),
            1,
        )

        self.assertEqual(
            resultados[0]["pago_id"],
            resultados[1]["pago_id"],
        )

        self.assertEqual(Pago.objects.count(), 1)

        self.assertEqual(
            obtener_creditos_disponibles(
                self.sector.pk
            ),
            100,
        )

    # --------------------------------------------------
    # Referencias duplicadas
    # --------------------------------------------------

    def test_misma_referencia_diferentes_uuid(self):

        preparado_1 = self.preparar()

        preparado_2 = self.preparar(
            usuario=self.otro_admin,
        )

        resultados = self.ejecutar_simultaneamente([
            self.operacion(preparado_1),
            self.operacion(
                preparado_2,
                usuario=self.otro_admin,
            ),
        ])

        self.assertCountEqual(
            [r["estado"] for r in resultados],
            ["OK", "DUPLICADO"],
        )

        self.assertEqual(Pago.objects.count(), 1)

        self.assertEqual(
            obtener_creditos_disponibles(
                self.sector.pk
            ),
            100,
        )

    def test_misma_referencia_diferentes_sectores(self):

        preparado_1 = self.preparar(
            sector=self.sector,
        )

        preparado_2 = self.preparar(
            sector=self.otro_sector,
            usuario=self.otro_admin,
        )

        resultados = self.ejecutar_simultaneamente([
            self.operacion(preparado_1),
            self.operacion(
                preparado_2,
                usuario=self.otro_admin,
            ),
        ])

        self.assertCountEqual(
            [r["estado"] for r in resultados],
            ["OK", "DUPLICADO"],
        )

        self.assertEqual(Pago.objects.count(), 1)

        saldo_1 = obtener_creditos_disponibles(
            self.sector.pk
        )

        saldo_2 = obtener_creditos_disponibles(
            self.otro_sector.pk
        )

        self.assertCountEqual(
            [saldo_1, saldo_2],
            [100, 0],
        )

    # --------------------------------------------------
    # Pagos independientes
    # --------------------------------------------------

    def test_pagos_distintos_mismo_sector(self):

        preparado_1 = self.preparar(
            referencia="SPEI-SIMULTANEO-001",
            importe=Decimal("1000.00"),
        )

        preparado_2 = self.preparar(
            usuario=self.otro_admin,
            referencia="SPEI-SIMULTANEO-002",
            importe=Decimal("500.00"),
        )

        resultados = self.ejecutar_simultaneamente([
            self.operacion(preparado_1),
            self.operacion(
                preparado_2,
                usuario=self.otro_admin,
            ),
        ])

        self.assertEqual(
            [r["estado"] for r in resultados],
            ["OK", "OK"],
        )

        self.assertTrue(
            all(r["creado"] for r in resultados)
        )

        self.assertEqual(Pago.objects.count(), 2)

        self.assertEqual(
            obtener_creditos_disponibles(
                self.sector.pk
            ),
            150,
        )

    def test_pagos_distintos_diferentes_sectores(self):

        preparado_1 = self.preparar(
            sector=self.sector,
            referencia="SPEI-SECTOR-001",
            importe=Decimal("1000.00"),
        )

        preparado_2 = self.preparar(
            sector=self.otro_sector,
            usuario=self.otro_admin,
            referencia="SPEI-SECTOR-002",
            importe=Decimal("500.00"),
        )

        resultados = self.ejecutar_simultaneamente([
            self.operacion(preparado_1),
            self.operacion(
                preparado_2,
                usuario=self.otro_admin,
            ),
        ])

        self.assertEqual(
            [r["estado"] for r in resultados],
            ["OK", "OK"],
        )

        self.assertEqual(Pago.objects.count(), 2)

        self.assertEqual(
            obtener_creditos_disponibles(
                self.sector.pk
            ),
            100,
        )

        self.assertEqual(
            obtener_creditos_disponibles(
                self.otro_sector.pk
            ),
            50,
        )

    # --------------------------------------------------
    # Coincidencias de efectivo
    # --------------------------------------------------

    def test_pagos_efectivo_simultaneos_reconfirman(self):

        preparado_1 = self.preparar(
            forma=Pago.FormaPago.EFECTIVO,
            referencia=None,
        )

        preparado_2 = self.preparar(
            usuario=self.otro_admin,
            forma=Pago.FormaPago.EFECTIVO,
            referencia=None,
        )

        self.assertFalse(
            preparado_1.coincidencias_efectivo
        )

        self.assertFalse(
            preparado_2.coincidencias_efectivo
        )

        resultados = self.ejecutar_simultaneamente([
            self.operacion(preparado_1),
            self.operacion(
                preparado_2,
                usuario=self.otro_admin,
            ),
        ])

        self.assertCountEqual(
            [r["estado"] for r in resultados],
            ["OK", "RECONFIRMAR"],
        )

        self.assertEqual(Pago.objects.count(), 1)

        self.assertEqual(
            obtener_creditos_disponibles(
                self.sector.pk
            ),
            100,
        )

    def test_mismo_uuid_efectivo_no_duplica(self):

        preparado = self.preparar(
            forma=Pago.FormaPago.EFECTIVO,
            referencia=None,
        )

        clave = uuid4()

        resultados = self.ejecutar_simultaneamente([
            self.operacion(
                preparado,
                clave=clave,
            ),
            self.operacion(
                preparado,
                clave=clave,
            ),
        ])

        self.assertEqual(
            [r["estado"] for r in resultados],
            ["OK", "OK"],
        )

        self.assertEqual(
            sum(r["creado"] for r in resultados),
            1,
        )

        self.assertEqual(
            resultados[0]["pago_id"],
            resultados[1]["pago_id"],
        )

        self.assertEqual(Pago.objects.count(), 1)

        self.assertEqual(
            obtener_creditos_disponibles(
                self.sector.pk
            ),
            100,
        )

    def test_pago_y_reserva_simultaneos(self):

        preparado_inicial = self.preparar(
            referencia="SPEI-INICIAL",
        )

        resultado_inicial = registrar_pago_manual(
            usuario=self.admin,
            preparado=preparado_inicial,
            clave_idempotencia=uuid4(),
            pago_confirmado=True,
        )

        unidad = UnidadVenta.objects.create(
            sector=self.sector,
            nombre="Unidad Concurrencia",
            whatsapp="6563333333",
        )

        preparado_nuevo = self.preparar(
            referencia="SPEI-NUEVO",
            importe=Decimal("500.00"),
        )

        barrera = Barrier(2)

        clave = uuid4()
        codigo = uuid4().hex

        usuario_id = self.admin.pk
        unidad_id = unidad.pk

        def trabajador_pago():

            close_old_connections()

            try:

                usuario = get_user_model().objects.get(
                    pk=usuario_id,
                )

                barrera.wait(timeout=15)

                resultado = registrar_pago_manual(
                    usuario=usuario,
                    preparado=preparado_nuevo,
                    clave_idempotencia=clave,
                    pago_confirmado=True,
                )

                return resultado.pago.pk

            finally:

                connections.close_all()

        def trabajador_reserva():

            close_old_connections()

            try:

                imagen = ContentFile(
                    b"contenido-de-prueba",
                    name="original.jpg",
                )

                barrera.wait(timeout=15)

                paquetes = reservar_creditos(
                    unidad_venta_id=unidad_id,
                    codigo_proceso=codigo,
                    imagen_original=imagen,
                )

                return len(paquetes)

            finally:

                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as executor:

            futuro_pago = executor.submit(
                trabajador_pago,
            )

            futuro_reserva = executor.submit(
                trabajador_reserva,
            )

            nuevo_pago_id = futuro_pago.result(
                timeout=60,
            )

            cantidad_reservada = futuro_reserva.result(
                timeout=60,
            )

        self.assertEqual(cantidad_reservada, 2)

        self.assertEqual(Pago.objects.count(), 2)

        pago_inicial = resultado_inicial.pago
        pago_inicial.refresh_from_db()

        pago_nuevo = Pago.objects.get(
            pk=nuevo_pago_id,
        )

        self.assertEqual(
            pago_inicial.creditos_reservados,
            2,
        )

        self.assertEqual(
            pago_inicial.creditos_disponibles,
            98,
        )

        self.assertEqual(
            pago_nuevo.creditos_disponibles,
            50,
        )

        self.assertEqual(
            pago_nuevo.creditos_reservados,
            0,
        )

        self.assertEqual(
            obtener_creditos_disponibles(
                self.sector.pk,
            ),
            148,
        )

        self.assertEqual(
            PaqueteImagen.objects.filter(
                codigo_proceso=codigo,
                pago=pago_inicial,
                estado_credito=PaqueteImagen.EstadoCredito.RESERVADO,
            ).count(),
            2,
        )

# ***
class IntegracionPagosCreditosTests(TestCase):

    @classmethod
    def setUpTestData(cls):

        User = get_user_model()

        cls.admin = User.objects.create_superuser(
            username="admin_integracion",
            password="Prueba123",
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

        cls.sector = Sector.objects.create(
            codigo_sector="000001001",
            ciudad=cls.ciudad,
            nombre="Sector Norte",
            representante="Representante Norte",
            telefono1="6561111111",
        )

        cls.otro_sector = Sector.objects.create(
            codigo_sector="000001002",
            ciudad=cls.ciudad,
            nombre="Sector Sur",
            representante="Representante Sur",
            telefono1="6562222222",
        )

        cls.unidad_1 = UnidadVenta.objects.create(
            sector=cls.sector,
            nombre="Unidad Norte 1",
            whatsapp="6563333333",
        )

        cls.unidad_2 = UnidadVenta.objects.create(
            sector=cls.sector,
            nombre="Unidad Norte 2",
            whatsapp="6564444444",
        )

        cls.otra_unidad = UnidadVenta.objects.create(
            sector=cls.otro_sector,
            nombre="Unidad Sur 1",
            whatsapp="6565555555",
        )

        cls.hoy = timezone.localdate()

        Precio.objects.create(
            fecha_inicio=cls.hoy - timedelta(days=30),
            precio_vigente=Decimal("10.00"),
        )

    def registrar_pago(
        self,
        *,
        importe=Decimal("1000.00"),
        referencia="SPEI-INTEGRACION-001",
        sector=None,
        fecha=None,
    ):

        sector = sector or self.sector
        fecha = fecha or self.hoy

        preparado = preparar_pago_manual(
            usuario=self.admin,
            sector_id=sector.pk,
            fecha_pago=fecha,
            forma_pago=Pago.FormaPago.TRANSFERENCIA,
            importe_pagado=importe,
            referencia_pago=referencia,
            observaciones="Prueba de integración",
        )

        resultado = registrar_pago_manual(
            usuario=self.admin,
            preparado=preparado,
            clave_idempotencia=uuid4(),
            pago_confirmado=True,
        )

        return resultado.pago

    def reservar(
        self,
        *,
        unidad=None,
        codigo=None,
    ):

        unidad = unidad or self.unidad_1
        codigo = codigo or uuid4().hex

        imagen = ContentFile(
            b"contenido-de-prueba",
            name="original.jpg",
        )

        paquetes = reservar_creditos(
            unidad_venta_id=unidad.pk,
            codigo_proceso=codigo,
            imagen_original=imagen,
        )

        return codigo, paquetes

    def verificar_pago(
        self,
        pago,
        *,
        adquiridos,
        usados,
        reservados,
        disponibles,
    ):

        pago.refresh_from_db()

        self.assertEqual(
            pago.paquetes_pagados,
            adquiridos,
        )

        self.assertEqual(
            pago.creditos_usados,
            usados,
        )

        self.assertEqual(
            pago.creditos_reservados,
            reservados,
        )

        self.assertEqual(
            pago.creditos_disponibles,
            disponibles,
        )

        self.assertEqual(
            adquiridos,
            usados + reservados + disponibles,
        )

        self.assertEqual(
            pago.pago_consumido,
            usados == adquiridos,
        )

    # --------------------------------------------------
    # Adquisición y reserva
    # --------------------------------------------------

    def test_pago_manual_incrementa_saldo_sector(self):

        self.assertEqual(
            obtener_creditos_disponibles(
                self.sector.pk
            ),
            0,
        )

        pago = self.registrar_pago()

        self.verificar_pago(
            pago,
            adquiridos=100,
            usados=0,
            reservados=0,
            disponibles=100,
        )

        self.assertEqual(
            obtener_creditos_disponibles(
                self.sector.pk
            ),
            100,
        )

    def test_reserva_utiliza_pago_manual(self):

        pago = self.registrar_pago()

        codigo, paquetes = self.reservar()

        self.assertEqual(len(paquetes), 2)

        for paquete in paquetes:

            self.assertEqual(
                paquete.pago_id,
                pago.pk,
            )

            self.assertEqual(
                paquete.codigo_proceso,
                codigo,
            )

            self.assertEqual(
                paquete.estado_credito,
                PaqueteImagen.EstadoCredito.RESERVADO,
            )

        self.verificar_pago(
            pago,
            adquiridos=100,
            usados=0,
            reservados=2,
            disponibles=98,
        )

    # --------------------------------------------------
    # Consumo y liberación
    # --------------------------------------------------

    def test_consumir_un_credito_y_liberar_otro(self):

        pago = self.registrar_pago()

        codigo, paquetes = self.reservar()

        consumir_creditos_reservados(
            codigo_proceso=codigo,
            numero_imagenes=3,
        )

        self.verificar_pago(
            pago,
            adquiridos=100,
            usados=1,
            reservados=0,
            disponibles=99,
        )

        estados = list(
            PaqueteImagen.objects.filter(
                codigo_proceso=codigo
            ).values_list(
                "estado_credito",
                flat=True,
            )
        )

        self.assertCountEqual(
            estados,
            [
                PaqueteImagen.EstadoCredito.CONSUMIDO,
                PaqueteImagen.EstadoCredito.LIBERADO,
            ],
        )

    def test_consumir_dos_creditos(self):

        pago = self.registrar_pago()

        codigo, _ = self.reservar()

        consumir_creditos_reservados(
            codigo_proceso=codigo,
            numero_imagenes=6,
        )

        self.verificar_pago(
            pago,
            adquiridos=100,
            usados=2,
            reservados=0,
            disponibles=98,
        )

    def test_consumo_no_puede_repetirse(self):

        pago = self.registrar_pago()

        codigo, _ = self.reservar()

        consumir_creditos_reservados(
            codigo_proceso=codigo,
            numero_imagenes=3,
        )

        with self.assertRaises(ValueError):

            consumir_creditos_reservados(
                codigo_proceso=codigo,
                numero_imagenes=3,
            )

        self.verificar_pago(
            pago,
            adquiridos=100,
            usados=1,
            reservados=0,
            disponibles=99,
        )

    # --------------------------------------------------
    # Créditos individuales
    # --------------------------------------------------

    def test_pago_de_un_credito(self):

        pago = self.registrar_pago(
            importe=Decimal("10.00"),
        )

        codigo, paquetes = self.reservar()

        self.assertEqual(len(paquetes), 1)

        self.verificar_pago(
            pago,
            adquiridos=1,
            usados=0,
            reservados=1,
            disponibles=0,
        )

        consumir_creditos_reservados(
            codigo_proceso=codigo,
            numero_imagenes=3,
        )

        self.verificar_pago(
            pago,
            adquiridos=1,
            usados=1,
            reservados=0,
            disponibles=0,
        )

    def test_sector_sin_creditos_no_puede_reservar(self):

        with self.assertRaises(
            CreditosInsuficientesError
        ):

            self.reservar()

        self.assertEqual(
            PaqueteImagen.objects.count(),
            0,
        )

    def test_no_permite_consumir_mas_de_lo_reservado(self):

        pago = self.registrar_pago(
            importe=Decimal("10.00"),
        )

        codigo, _ = self.reservar()

        with self.assertRaises(ValueError):

            consumir_creditos_reservados(
                codigo_proceso=codigo,
                numero_imagenes=4,
            )

        self.verificar_pago(
            pago,
            adquiridos=1,
            usados=0,
            reservados=1,
            disponibles=0,
        )

    # --------------------------------------------------
    # Saldo compartido por Unidades de Venta
    # --------------------------------------------------

    def test_unidades_comparten_saldo_sector(self):

        pago = self.registrar_pago(
            importe=Decimal("30.00"),
        )

        _, paquetes_1 = self.reservar(
            unidad=self.unidad_1,
        )

        _, paquetes_2 = self.reservar(
            unidad=self.unidad_2,
        )

        self.assertEqual(len(paquetes_1), 2)
        self.assertEqual(len(paquetes_2), 1)

        self.verificar_pago(
            pago,
            adquiridos=3,
            usados=0,
            reservados=3,
            disponibles=0,
        )

        with self.assertRaises(
            CreditosInsuficientesError
        ):

            self.reservar(
                unidad=self.unidad_2,
            )

    def test_otro_sector_no_utiliza_creditos_ajenos(self):

        pago = self.registrar_pago()

        with self.assertRaises(
            CreditosInsuficientesError
        ):

            self.reservar(
                unidad=self.otra_unidad,
            )

        self.verificar_pago(
            pago,
            adquiridos=100,
            usados=0,
            reservados=0,
            disponibles=100,
        )

    # --------------------------------------------------
    # Consumo FIFO
    # --------------------------------------------------

    def test_reserva_utiliza_pago_mas_antiguo(self):

        pago_nuevo = self.registrar_pago(
            referencia="SPEI-NUEVO",
        )

        pago_antiguo = self.registrar_pago(
            referencia="SPEI-ANTIGUO",
            fecha=self.hoy - timedelta(days=5),
        )

        _, paquetes = self.reservar()

        self.assertTrue(
            all(
                paquete.pago_id == pago_antiguo.pk
                for paquete in paquetes
            )
        )

        self.verificar_pago(
            pago_antiguo,
            adquiridos=100,
            usados=0,
            reservados=2,
            disponibles=98,
        )

        self.verificar_pago(
            pago_nuevo,
            adquiridos=100,
            usados=0,
            reservados=0,
            disponibles=100,
        )

    def test_reserva_creditos_de_diferentes_pagos(self):

        pago_antiguo = self.registrar_pago(
            importe=Decimal("10.00"),
            referencia="SPEI-ANTIGUO",
            fecha=self.hoy - timedelta(days=5),
        )

        pago_nuevo = self.registrar_pago(
            importe=Decimal("10.00"),
            referencia="SPEI-NUEVO",
        )

        codigo, paquetes = self.reservar()

        self.assertEqual(len(paquetes), 2)

        self.assertEqual(
            paquetes[0].pago_id,
            pago_antiguo.pk,
        )

        self.assertEqual(
            paquetes[1].pago_id,
            pago_nuevo.pk,
        )

        consumir_creditos_reservados(
            codigo_proceso=codigo,
            numero_imagenes=3,
        )

        self.verificar_pago(
            pago_antiguo,
            adquiridos=1,
            usados=1,
            reservados=0,
            disponibles=0,
        )

        self.verificar_pago(
            pago_nuevo,
            adquiridos=1,
            usados=0,
            reservados=0,
            disponibles=1,
        )

    # --------------------------------------------------
    # Nuevos pagos durante operaciones abiertas
    # --------------------------------------------------

    def test_nuevo_pago_con_creditos_reservados(self):

        pago_1 = self.registrar_pago()

        codigo, _ = self.reservar()

        pago_2 = self.registrar_pago(
            importe=Decimal("500.00"),
            referencia="SPEI-INTEGRACION-002",
        )

        self.assertEqual(
            obtener_creditos_disponibles(
                self.sector.pk
            ),
            148,
        )

        consumir_creditos_reservados(
            codigo_proceso=codigo,
            numero_imagenes=3,
        )

        self.verificar_pago(
            pago_1,
            adquiridos=100,
            usados=1,
            reservados=0,
            disponibles=99,
        )

        self.verificar_pago(
            pago_2,
            adquiridos=50,
            usados=0,
            reservados=0,
            disponibles=50,
        )

        self.assertEqual(
            obtener_creditos_disponibles(
                self.sector.pk
            ),
            149,
        )

    def test_cancelacion_restaura_saldo(self):

        pago = self.registrar_pago()

        codigo, _ = self.reservar()

        PaqueteImagen.objects.filter(
            codigo_proceso=codigo,
        ).update(
            estado=PaqueteImagen.EstadoPaquete.LISTO,
        )

        cancelar_operacion(
            codigo_proceso=codigo,
        )

        self.verificar_pago(
            pago,
            adquiridos=100,
            usados=0,
            reservados=0,
            disponibles=100,
        )

        self.assertEqual(
            PaqueteImagen.objects.filter(
                codigo_proceso=codigo,
                estado=PaqueteImagen.EstadoPaquete.CANCELADO,
                estado_credito=PaqueteImagen.EstadoCredito.LIBERADO,
            ).count(),
            2,
        )

        self.assertEqual(
            obtener_creditos_disponibles(self.sector.pk),
            100,
        )

    def test_cancelacion_repetida_no_duplica_creditos(self):

        pago = self.registrar_pago()

        codigo, _ = self.reservar()

        PaqueteImagen.objects.filter(
            codigo_proceso=codigo,
        ).update(
            estado=PaqueteImagen.EstadoPaquete.LISTO,
        )

        cancelar_operacion(codigo_proceso=codigo)
        cancelar_operacion(codigo_proceso=codigo)

        self.verificar_pago(
            pago,
            adquiridos=100,
            usados=0,
            reservados=0,
            disponibles=100,
        )

    def test_cancelacion_invalida_conserva_reservas(self):

        pago = self.registrar_pago()

        codigo, _ = self.reservar()

        with self.assertRaises(ValueError):

            cancelar_operacion(
                codigo_proceso=codigo,
            )

        self.verificar_pago(
            pago,
            adquiridos=100,
            usados=0,
            reservados=2,
            disponibles=98,
        )

        self.assertEqual(
            PaqueteImagen.objects.filter(
                codigo_proceso=codigo,
                estado_credito=PaqueteImagen.EstadoCredito.RESERVADO,
            ).count(),
            2,
        )
