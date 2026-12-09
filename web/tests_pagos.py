from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from web.models import Ciudad, Estado, Pago, Precio, Sector

from web.services.creditos import obtener_creditos_disponibles

from web.services.pagos import (
    CoincidenciaEfectivoError,
    ConfirmacionPagoError,
    PagoDuplicadoError,
    calcular_creditos_pago,
    normalizar_referencia_pago,
    obtener_precio_aplicable,
    preparar_pago_manual,
    registrar_pago_manual,
)


class PagosManualesTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()

        cls.admin = User.objects.create_superuser(
            username="admin_pagos",
            email="admin@example.com",
            password="Prueba123!",
        )

        cls.usuario = User.objects.create_user(
            username="usuario_pagos",
            password="Prueba123!",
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

        cls.sector = Sector.objects.create(
            ciudad=cls.ciudad,
            codigo_sector="000001001",
            nombre="Sector Norte",
            representante="Representante Norte",
            telefono1="6560000001",
        )

        cls.otro_sector = Sector.objects.create(
            ciudad=cls.ciudad,
            codigo_sector="000001002",
            nombre="Sector Sur",
            representante="Representante Sur",
            telefono1="6560000002",
        )

        cls.hoy = timezone.localdate()

        Precio.objects.create(
            fecha_inicio=cls.hoy - timedelta(days=30),
            precio_vigente=Decimal("8.00"),
        )

        Precio.objects.create(
            fecha_inicio=cls.hoy - timedelta(days=10),
            precio_vigente=Decimal("10.00"),
        )

        Precio.objects.create(
            fecha_inicio=cls.hoy + timedelta(days=10),
            precio_vigente=Decimal("12.00"),
        )

    def preparar(self, **cambios):
        datos = {
            "usuario": self.admin,
            "sector_id": self.sector.pk,
            "fecha_pago": self.hoy,
            "forma_pago": Pago.FormaPago.TRANSFERENCIA,
            "importe_pagado": Decimal("1000.00"),
            "referencia_pago": "SPEI-001",
            "observaciones": "Pago verificado",
        }

        datos.update(cambios)

        return preparar_pago_manual(**datos)

    def registrar(self, preparado=None, **cambios):
        if preparado is None:
            preparado = self.preparar()

        datos = {
            "usuario": self.admin,
            "preparado": preparado,
            "clave_idempotencia": uuid4(),
            "pago_confirmado": True,
        }

        datos.update(cambios)

        return registrar_pago_manual(**datos)

    # ==================================================
    # PRECIOS, FECHAS E IMPORTES
    # ==================================================

    def test_precio_aplicable_por_fecha(self):
        casos = [
            (self.hoy, Decimal("10.00")),
            (
                self.hoy - timedelta(days=10),
                Decimal("10.00"),
            ),
            (
                self.hoy - timedelta(days=20),
                Decimal("8.00"),
            ),
        ]

        for fecha, esperado in casos:
            with self.subTest(fecha=fecha):
                self.assertEqual(
                    obtener_precio_aplicable(fecha),
                    esperado,
                )

    def test_fecha_futura_o_sin_precio(self):
        fechas = [
            self.hoy + timedelta(days=1),
            self.hoy - timedelta(days=60),
        ]

        for fecha in fechas:
            with self.subTest(fecha=fecha):
                with self.assertRaises(ValidationError):
                    obtener_precio_aplicable(fecha)

    def test_calculo_exacto_de_creditos(self):
        casos = [
            ("10.00", "10.00", 1),
            ("1000.00", "10.00", 100),
            ("100.00", "2.50", 40),
            ("30.00", "10.00", 3),
            ("200000.00", "10.00", 20000),
        ]

        for importe, precio, esperado in casos:
            with self.subTest(importe=importe, precio=precio):
                self.assertEqual(
                    calcular_creditos_pago(
                        Decimal(importe),
                        Decimal(precio),
                    ),
                    esperado,
                )

    def test_importes_invalidos(self):
        importes = [
            Decimal("0.00"),
            Decimal("-10.00"),
            Decimal("9.00"),
            Decimal("1005.00"),
            Decimal("10.001"),
            Decimal("NaN"),
            Decimal("Infinity"),
            Decimal("10000000000.00"),
            100.50,
            True,
            None,
            "importe-invalido",
        ]

        for importe in importes:
            with self.subTest(importe=importe):
                with self.assertRaises(ValidationError):
                    calcular_creditos_pago(
                        importe,
                        Decimal("10.00"),
                    )

        self.assertEqual(Pago.objects.count(), 0)

    # ==================================================
    # REFERENCIAS Y FORMAS DE PAGO
    # ==================================================

    def test_normalizacion_referencias(self):
        casos = [
            ("  spei-001  ", "SPEI-001"),
            (" deposito-002 ", "DEPOSITO-002"),
            ("   ", None),
            ("", None),
            (None, None),
        ]

        for referencia, esperado in casos:
            with self.subTest(referencia=referencia):
                self.assertEqual(
                    normalizar_referencia_pago(referencia),
                    esperado,
                )

        with self.assertRaises(ValidationError):
            normalizar_referencia_pago("A" * 151)

    def test_formas_y_referencias_invalidas(self):
        casos = [
            (Pago.FormaPago.TRANSFERENCIA, None),
            (Pago.FormaPago.DEPOSITO, ""),
            (Pago.FormaPago.TRANSFERENCIA, "   "),
            ("TARJETA", "REF-001"),
            ("", "REF-001"),
        ]

        for forma, referencia in casos:
            with self.subTest(forma=forma):
                with self.assertRaises(ValidationError):
                    self.preparar(
                        forma_pago=forma,
                        referencia_pago=referencia,
                    )

        self.assertEqual(Pago.objects.count(), 0)

    def test_referencia_duplicada_global(self):
        self.registrar()

        for sector in [self.sector, self.otro_sector]:
            with self.subTest(sector=sector.pk):
                with self.assertRaises(PagoDuplicadoError):
                    self.preparar(
                        sector_id=sector.pk,
                        referencia_pago="  spei-001 ",
                    )

        self.assertEqual(Pago.objects.count(), 1)

    # ==================================================
    # PREPARACION Y REGISTRO
    # ==================================================

    def test_preparar_pago_no_modifica_base_de_datos(self):
        preparado = self.preparar()

        self.assertEqual(
            preparado.precio_unitario,
            Decimal("10.00"),
        )

        self.assertEqual(
            preparado.cantidad_creditos,
            100,
        )

        self.assertEqual(preparado.saldo_actual, 0)
        self.assertEqual(preparado.saldo_estimado, 100)

        self.assertEqual(Pago.objects.count(), 0)

        self.assertEqual(
            obtener_creditos_disponibles(self.sector.pk),
            0,
        )

    def test_registro_correcto_y_auditoria(self):
        resultado = self.registrar()
        pago = Pago.objects.get(pk=resultado.pago.pk)

        anio, semana, _ = self.hoy.isocalendar()

        self.assertTrue(resultado.creado)
        self.assertTrue(pago.codigo_pago.startswith("MAN-"))

        self.assertEqual(pago.sector_id, self.sector.pk)
        self.assertEqual(pago.anio, anio)
        self.assertEqual(pago.semana, semana)

        self.assertEqual(
            timezone.localtime(pago.fecha_pago).date(),
            self.hoy,
        )

        self.assertEqual(
            pago.importe_pagado,
            Decimal("1000.00"),
        )

        self.assertEqual(
            pago.precio_unitario,
            Decimal("10.00"),
        )

        self.assertEqual(pago.paquetes_pagados, 100)
        self.assertEqual(pago.creditos_usados, 0)
        self.assertEqual(pago.creditos_reservados, 0)
        self.assertEqual(pago.creditos_disponibles, 100)

        self.assertFalse(pago.pago_consumido)
        self.assertFalse(pago.cancelado)

        self.assertEqual(
            pago.forma_pago,
            Pago.FormaPago.TRANSFERENCIA,
        )

        self.assertEqual(pago.referencia_pago, "SPEI-001")
        self.assertEqual(pago.observaciones, "Pago verificado")
        self.assertEqual(pago.registrado_por_id, self.admin.pk)

        self.assertIsNotNone(pago.fecha_registro)
        self.assertIsNotNone(pago.clave_idempotencia)
        self.assertIsNone(pago.pago_origen_id)

        self.assertEqual(resultado.saldo_disponible, 100)

    def test_pago_historico_conserva_precio_aplicable(self):
        preparado = self.preparar(
            fecha_pago=self.hoy - timedelta(days=20),
            importe_pagado=Decimal("800.00"),
        )

        resultado = self.registrar(preparado)

        self.assertEqual(
            resultado.pago.precio_unitario,
            Decimal("8.00"),
        )

        self.assertEqual(
            resultado.pago.paquetes_pagados,
            100,
        )

        Precio.objects.filter(
            fecha_inicio=self.hoy - timedelta(days=30)
        ).update(
            precio_vigente=Decimal("9.00")
        )

        resultado.pago.refresh_from_db()

        self.assertEqual(
            resultado.pago.precio_unitario,
            Decimal("8.00"),
        )

    def test_acumulacion_de_creditos_por_sector(self):
        self.registrar()

        preparado = self.preparar(
            forma_pago=Pago.FormaPago.DEPOSITO,
            importe_pagado=Decimal("500.00"),
            referencia_pago="DEP-002",
        )

        self.assertEqual(preparado.saldo_actual, 100)
        self.assertEqual(preparado.saldo_estimado, 150)

        resultado = self.registrar(preparado)

        self.assertEqual(resultado.saldo_disponible, 150)

        self.assertEqual(
            obtener_creditos_disponibles(self.sector.pk),
            150,
        )

        self.assertEqual(
            obtener_creditos_disponibles(self.otro_sector.pk),
            0,
        )

    def test_confirmacion_obligatoria(self):
        with self.assertRaises(ConfirmacionPagoError):
            self.registrar(pago_confirmado=False)

        self.assertEqual(Pago.objects.count(), 0)

    def test_cambio_precio_requiere_nueva_confirmacion(self):
        preparado = self.preparar()

        Precio.objects.filter(
            fecha_inicio=self.hoy - timedelta(days=10)
        ).update(
            precio_vigente=Decimal("20.00")
        )

        with self.assertRaises(ConfirmacionPagoError):
            self.registrar(preparado)

        self.assertEqual(Pago.objects.count(), 0)

    # ==================================================
    # PERMISOS
    # ==================================================

    def test_permisos_de_captura_y_registro(self):
        preparado = self.preparar()

        usuarios = [
            self.usuario,
            None,
        ]

        for usuario in usuarios:
            with self.subTest(usuario=usuario):
                with self.assertRaises(PermissionDenied):
                    self.preparar(usuario=usuario)

                with self.assertRaises(PermissionDenied):
                    self.registrar(
                        preparado,
                        usuario=usuario,
                    )

        for campo in ["is_active", "is_staff", "is_superuser"]:
            with self.subTest(campo=campo):
                setattr(self.admin, campo, False)

                try:
                    with self.assertRaises(PermissionDenied):
                        self.preparar()

                    with self.assertRaises(PermissionDenied):
                        self.registrar(preparado)
                finally:
                    setattr(self.admin, campo, True)

        self.assertEqual(Pago.objects.count(), 0)

    # ==================================================
    # IDEMPOTENCIA
    # ==================================================

    def test_idempotencia_transferencia_y_efectivo(self):
        formas = [
            Pago.FormaPago.TRANSFERENCIA,
            Pago.FormaPago.EFECTIVO,
        ]

        for forma in formas:
            with self.subTest(forma=forma):
                preparado = self.preparar(
                    forma_pago=forma,
                    referencia_pago=(
                        "SPEI-IDEMP"
                        if forma == Pago.FormaPago.TRANSFERENCIA
                        else None
                    ),
                )

                clave = uuid4()
                cantidad_anterior = Pago.objects.count()

                primero = self.registrar(
                    preparado,
                    clave_idempotencia=clave,
                )

                segundo = self.registrar(
                    preparado,
                    clave_idempotencia=clave,
                )

                self.assertTrue(primero.creado)
                self.assertFalse(segundo.creado)

                self.assertEqual(
                    primero.pago.pk,
                    segundo.pago.pk,
                )

                self.assertEqual(
                    Pago.objects.count(),
                    cantidad_anterior + 1,
                )

        self.assertEqual(
            obtener_creditos_disponibles(self.sector.pk),
            200,
        )

    def test_idempotencia_rechaza_datos_distintos(self):
        preparado = self.preparar()
        clave = uuid4()

        self.registrar(
            preparado,
            clave_idempotencia=clave,
        )

        alterado = replace(
            preparado,
            importe_pagado=Decimal("2000.00"),
            cantidad_creditos=200,
        )

        with self.assertRaises(PagoDuplicadoError):
            self.registrar(
                alterado,
                clave_idempotencia=clave,
            )

        self.assertEqual(Pago.objects.count(), 1)

    def test_clave_idempotencia_invalida(self):
        preparado = self.preparar()

        for clave in [None, "", "clave-invalida"]:
            with self.subTest(clave=clave):
                with self.assertRaises(ValidationError):
                    self.registrar(
                        preparado,
                        clave_idempotencia=clave,
                    )

        self.assertEqual(Pago.objects.count(), 0)

    def test_referencia_duplicada_despues_de_preparar(self):
        primero = self.preparar()
        segundo = self.preparar(
            sector_id=self.otro_sector.pk,
        )

        self.registrar(primero)

        with self.assertRaises(PagoDuplicadoError):
            self.registrar(segundo)

        self.assertEqual(Pago.objects.count(), 1)

    # ==================================================
    # PAGOS EN EFECTIVO
    # ==================================================

    def test_efectivo_requiere_confirmar_coincidencia(self):
        datos = {
            "forma_pago": Pago.FormaPago.EFECTIVO,
            "referencia_pago": None,
        }

        primero = self.registrar(self.preparar(**datos))
        segundo = self.preparar(**datos)

        self.assertEqual(
            segundo.coincidencias_efectivo,
            (primero.pago.pk,),
        )

        with self.assertRaises(CoincidenciaEfectivoError):
            self.registrar(segundo)

        self.assertEqual(Pago.objects.count(), 1)

        resultado = self.registrar(
            segundo,
            confirmar_coincidencia_efectivo=True,
        )

        self.assertTrue(resultado.creado)
        self.assertIsNone(resultado.pago.referencia_pago)
        self.assertEqual(resultado.saldo_disponible, 200)

        self.assertEqual(Pago.objects.count(), 2)

    def test_nueva_coincidencia_efectivo_exige_reconfirmar(self):
        datos = {
            "forma_pago": Pago.FormaPago.EFECTIVO,
            "referencia_pago": None,
        }

        primero = self.preparar(**datos)
        segundo = self.preparar(**datos)

        self.registrar(primero)

        with self.assertRaises(CoincidenciaEfectivoError):
            self.registrar(
                segundo,
                confirmar_coincidencia_efectivo=True,
            )

        self.assertEqual(Pago.objects.count(), 1)

    # ==================================================
    # ATOMICIDAD E INTEGRIDAD
    # ==================================================

    def test_registro_atomico_ante_error_posterior(self):
        preparado = self.preparar()

        with patch(
            "web.services.pagos._resultado_pago",
            side_effect=RuntimeError("Error simulado"),
        ):
            with self.assertRaises(RuntimeError):
                self.registrar(preparado)

        self.assertEqual(Pago.objects.count(), 0)

        self.assertEqual(
            obtener_creditos_disponibles(self.sector.pk),
            0,
        )

    def test_restricciones_base_de_datos(self):
        pago = self.registrar().pago

        casos = [
            {"importe_pagado": Decimal("0.00")},
            {"precio_unitario": Decimal("0.00")},
            {"forma_pago": "INVALIDA"},
            {"referencia_pago": None},
            {"registrado_por": None},
            {"fecha_registro": None},
            {"clave_idempotencia": None},
            {"cancelado": True},
            {"creditos_usados": 101},
            {"semana": 54},
        ]

        for cambios in casos:
            with self.subTest(cambios=cambios):
                with self.assertRaises(IntegrityError):
                    with transaction.atomic():
                        Pago.objects.filter(
                            pk=pago.pk
                        ).update(**cambios)

        pago.refresh_from_db()

        self.assertEqual(pago.creditos_disponibles, 100)
        self.assertFalse(pago.cancelado)
        self.assertEqual(Pago.objects.count(), 1)
