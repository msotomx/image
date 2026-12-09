from datetime import date, datetime
from decimal import Decimal
from io import BytesIO

from web.models import Pago, PaqueteImagen
from web.tests_reportes import DatosReportesMixin

from django.test import SimpleTestCase
from django.test import TestCase
from django.utils import timezone
from django.test import TransactionTestCase
from django.urls import reverse

from openpyxl import load_workbook

from web.services.exportacion_excel import (
    CONTENT_TYPE_EXCEL,
    FORMATO_ENTERO,
    FORMATO_MONEDA,
    FORMATO_FECHA,
    FORMATO_FECHA_HORA,
    crear_libro_excel,
    escribir_celda,
    escribir_titulo,
    escribir_encabezados,
    escribir_fila,
    escribir_totales,
    configurar_hoja,
    generar_respuesta_excel,
)


class InfraestructuraExcelTests(SimpleTestCase):

    def setUp(self):

        self.libro = crear_libro_excel(
            titulo="Reporte de prueba",
        )

        self.hoja = self.libro.active
        self.hoja.title = "Resumen"

    def _recuperar_libro(self):

        with BytesIO() as archivo:

            self.libro.save(archivo)
            archivo.seek(0)

            return load_workbook(archivo)

    # ==========================================
    # EX01 - ARCHIVO EXCEL VALIDO
    # ==========================================

    def test_generar_archivo_excel(self):

        escribir_celda(
            hoja=self.hoja,
            fila=1,
            columna=1,
            valor="IMAGE ENGINE",
        )

        respuesta = generar_respuesta_excel(
            libro=self.libro,
            nombre_archivo="reporte_prueba.xlsx",
        )

        self.assertEqual(
            respuesta.status_code,
            200,
        )

        self.assertEqual(
            respuesta["Content-Type"],
            CONTENT_TYPE_EXCEL,
        )

        self.assertEqual(
            respuesta["Content-Disposition"],
            'attachment; filename="reporte_prueba.xlsx"',
        )

        self.assertEqual(
            respuesta["Cache-Control"],
            "private, no-store",
        )

        self.assertEqual(
            respuesta["X-Content-Type-Options"],
            "nosniff",
        )

        libro = load_workbook(
            BytesIO(respuesta.content),
        )

        self.assertEqual(
            libro.properties.creator,
            "IMAGE ENGINE",
        )

        self.assertEqual(
            libro.properties.title,
            "Reporte de prueba",
        )

        self.assertEqual(
            libro["Resumen"]["A1"].value,
            "IMAGE ENGINE",
        )

        libro.close()

    # ==========================================
    # EX02 - TIPOS DE DATOS
    # ==========================================

    def test_conservar_tipos_de_datos(self):

        fecha_hora = timezone.make_aware(
            datetime(2025, 2, 10, 15, 30),
        )

        escribir_fila(
            hoja=self.hoja,
            fila=1,
            valores=[
                "000001",
                100,
                Decimal("1250.50"),
                date(2025, 2, 10),
                fecha_hora,
                None,
                0,
                -10,
            ],
            formatos={
                2: FORMATO_ENTERO,
                3: FORMATO_MONEDA,
                4: FORMATO_FECHA,
                5: FORMATO_FECHA_HORA,
                7: FORMATO_ENTERO,
                8: FORMATO_ENTERO,
            },
        )

        libro = self._recuperar_libro()
        hoja = libro["Resumen"]

        # Conservar ceros iniciales.

        self.assertEqual(
            hoja["A1"].value,
            "000001",
        )

        self.assertEqual(
            hoja["A1"].data_type,
            "s",
        )

        # Creditos e importes numericos.

        self.assertEqual(hoja["B1"].value, 100)
        self.assertEqual(hoja["B1"].data_type, "n")

        self.assertEqual(
            hoja["C1"].value,
            1250.50,
        )

        self.assertEqual(
            hoja["C1"].data_type,
            "n",
        )

        # Fechas nativas de Excel.

        self.assertEqual(
            hoja["D1"].value.date(),
            date(2025, 2, 10),
        )

        self.assertEqual(
            hoja["E1"].value,
            datetime(2025, 2, 10, 15, 30),
        )

        # Un saldo desconocido no es cero.

        self.assertIsNone(
            hoja["F1"].value,
        )

        self.assertEqual(
            hoja["G1"].value,
            0,
        )

        # Conservar movimientos negativos.

        self.assertEqual(
            hoja["H1"].value,
            -10,
        )

        libro.close()

    # ==========================================
    # EX03 - PROTECCION CONTRA FORMULAS
    # ==========================================

    def test_textos_no_se_interpretan_como_formulas(self):

        textos = [
            "=1+1",
            "+100",
            "-100",
            "@SUM(A1:A2)",
            '=HYPERLINK("https://example.com","Abrir")',
            "#REF!",
            "000001",
        ]

        escribir_fila(
            hoja=self.hoja,
            fila=1,
            valores=textos,
        )

        libro = self._recuperar_libro()
        hoja = libro["Resumen"]

        for columna, texto in enumerate(
            textos,
            start=1,
        ):

            with self.subTest(texto=texto):

                celda = hoja.cell(
                    row=1,
                    column=columna,
                )

                self.assertEqual(
                    celda.value,
                    texto,
                )

                self.assertEqual(
                    celda.data_type,
                    "s",
                )

        libro.close()

    # ==========================================
    # EX04 - CONFIGURACION Y FORMATOS
    # ==========================================

    def test_configuracion_hoja_excel(self):

        escribir_titulo(
            hoja=self.hoja,
            titulo="IMAGE ENGINE | Reporte",
            total_columnas=3,
        )

        escribir_encabezados(
            hoja=self.hoja,
            fila=5,
            encabezados=[
                "Sector",
                "Creditos",
                "Importe",
            ],
        )

        escribir_fila(
            hoja=self.hoja,
            fila=6,
            valores=[
                "Sector 01",
                100,
                Decimal("1000.00"),
            ],
            formatos={
                2: FORMATO_ENTERO,
                3: FORMATO_MONEDA,
            },
        )

        escribir_totales(
            hoja=self.hoja,
            fila=7,
            valores=[
                "TOTAL",
                100,
                Decimal("1000.00"),
            ],
            formatos={
                2: FORMATO_ENTERO,
                3: FORMATO_MONEDA,
            },
        )

        configurar_hoja(
            hoja=self.hoja,
            anchos_columnas=[35, 18, 20],
            fila_encabezados=5,
            ultima_fila_datos=6,
        )

        libro = self._recuperar_libro()
        hoja = libro["Resumen"]

        self.assertEqual(
            hoja.freeze_panes,
            "A6",
        )

        # El total queda fuera del autofiltro.

        self.assertEqual(
            hoja.auto_filter.ref,
            "A5:C6",
        )

        self.assertFalse(
            hoja.sheet_view.showGridLines,
        )

        self.assertIn(
            "A1:C1",
            str(hoja.merged_cells),
        )

        self.assertEqual(
            hoja.column_dimensions["A"].width,
            35,
        )

        self.assertEqual(
            hoja["B6"].number_format,
            FORMATO_ENTERO,
        )

        self.assertEqual(
            hoja["C6"].number_format,
            FORMATO_MONEDA,
        )

        self.assertTrue(
            hoja["A7"].font.bold,
        )

        self.assertEqual(
            hoja["B7"].value,
            100,
        )

        self.assertEqual(
            hoja["C7"].value,
            1000,
        )

        self.assertEqual(
            hoja.page_setup.orientation,
            "landscape",
        )

        self.assertEqual(
            hoja.page_setup.fitToWidth,
            1,
        )

        libro.close()

class ExportacionPagosSectorTests(
    DatosReportesMixin,
    TestCase,
):

    @classmethod
    def setUpTestData(cls):

        cls.preparar_datos_reportes()

    def setUp(self):

        super().setUp()

        self.fijar_reloj_reportes()

    def _solicitar_excel(
        self,
        *,
        usuario,
        filtros=None,
    ):

        self.client.force_login(usuario)

        parametros = {
            **self.filtros_diciembre,
            "formato": "excel",
        }

        if filtros:

            parametros.update(filtros)

        return self.client.get(
            self.url_pagos_sector,
            parametros,
        )

    def _abrir_excel(self, respuesta):

        self.assertEqual(
            respuesta.status_code,
            200,
        )

        self.assertEqual(
            respuesta["Content-Type"],
            CONTENT_TYPE_EXCEL,
        )

        libro = load_workbook(
            BytesIO(respuesta.content),
        )

        self.addCleanup(libro.close)

        return libro

    def _obtener_filas_tabla(self, hoja):

        fila_encabezados = None

        for fila in hoja.iter_rows():

            if any(
                celda.value == "Créditos adquiridos"
                for celda in fila
            ):

                fila_encabezados = fila[0].row

                break

        self.assertIsNotNone(
            fila_encabezados,
            "No se encontraron los encabezados.",
        )

        filas = []

        for valores in hoja.iter_rows(
            min_row=fila_encabezados + 1,
            values_only=True,
        ):

            if valores[0] == "TOTAL GENERAL":

                return filas, valores

            filas.append(valores)

        self.fail(
            "No se encontró la fila de totales."
        )

    # ==========================================
    # EP01 - DESCARGA Y TOTALES GENERALES
    # ==========================================

    def test_excel_pagos_estructura_y_totales(self):

        respuesta = self._solicitar_excel(
            usuario=self.admin,
        )

        self.assertEqual(
            respuesta["Content-Disposition"],
            'attachment; filename="pagos_sector.xlsx"',
        )

        self.assertIn(
            "no-store",
            respuesta["Cache-Control"],
        )

        libro = self._abrir_excel(respuesta)

        self.assertEqual(
            libro.sheetnames,
            [
                "Resumen",
                "Detalle de pagos",
            ],
        )

        resumen, total_resumen = (
            self._obtener_filas_tabla(
                libro["Resumen"]
            )
        )

        detalle, total_detalle = (
            self._obtener_filas_tabla(
                libro["Detalle de pagos"]
            )
        )

        self.assertEqual(len(resumen), 2)

        self.assertEqual(len(detalle), 3)

        self.assertEqual(total_resumen[2], 3)

        self.assertEqual(total_resumen[3], 350)

        self.assertEqual(total_resumen[4], 3500)

        self.assertEqual(total_detalle[6], 350)

        self.assertEqual(total_detalle[7], 3500)

        # Validar que el detalle coincide
        # con los totales exportados.

        self.assertEqual(
            sum(fila[6] for fila in detalle),
            total_detalle[6],
        )

        self.assertEqual(
            sum(fila[7] for fila in detalle),
            total_detalle[7],
        )

    # ==========================================
    # EP02 - PAGOS NO ELEGIBLES
    # ==========================================

    def test_excel_excluye_pagos_no_elegibles(self):

        respuesta = self._solicitar_excel(
            usuario=self.admin,
        )

        libro = self._abrir_excel(respuesta)

        detalle, _ = self._obtener_filas_tabla(
            libro["Detalle de pagos"]
        )

        codigos = {
            fila[3]
            for fila in detalle
        }

        self.assertEqual(
            codigos,
            {
                self.pago_real1.codigo_pago,
                self.pago_real2.codigo_pago,
                self.pago_real3.codigo_pago,
            },
        )

        pagos_excluidos = [
            self.pago_prueba,
            self.pago_historico,
            self.pago_cancelado,
            self.pago_noviembre,
        ]

        for pago in pagos_excluidos:

            with self.subTest(
                codigo=pago.codigo_pago
            ):

                self.assertNotIn(
                    pago.codigo_pago,
                    codigos,
                )

        # Un pago real consumido sigue siendo
        # un ingreso valido.

        self.assertTrue(
            self.pago_real2.pago_consumido
        )

        self.assertIn(
            self.pago_real2.codigo_pago,
            codigos,
        )

    # ==========================================
    # EP03 - FILTROS DEL REPORTE
    # ==========================================

    def test_excel_pagos_aplica_filtros(self):

        escenarios = [
            (
                "Ciudad",
                {
                    "ciudad": self.ciudad1.pk,
                },
                [
                    self.pago_real1,
                    self.pago_real2,
                ],
            ),
            (
                "Sector",
                {
                    "sector": self.sector2.pk,
                },
                [
                    self.pago_real3,
                ],
            ),
            (
                "Forma de pago",
                {
                    "forma_pago": (
                        Pago.FormaPago.EFECTIVO
                    ),
                },
                [
                    self.pago_real2,
                ],
            ),
            (
                "Periodo personalizado",
                {
                    "periodo": "PERSONALIZADO",
                    "fecha_desde": "2026-12-01",
                    "fecha_hasta": "2026-12-02",
                },
                [
                    self.pago_real1,
                ],
            ),
        ]

        for nombre, filtros, pagos in escenarios:

            with self.subTest(filtro=nombre):

                respuesta = self._solicitar_excel(
                    usuario=self.admin,
                    filtros=filtros,
                )

                libro = self._abrir_excel(
                    respuesta
                )

                detalle, total = (
                    self._obtener_filas_tabla(
                        libro["Detalle de pagos"]
                    )
                )

                codigos = {
                    fila[3]
                    for fila in detalle
                }

                self.assertEqual(
                    codigos,
                    {
                        pago.codigo_pago
                        for pago in pagos
                    },
                )

                self.assertEqual(
                    len(detalle),
                    len(pagos),
                )

                self.assertEqual(
                    total[6],
                    sum(
                        pago.paquetes_pagados
                        for pago in pagos
                    ),
                )

                self.assertEqual(
                    Decimal(str(total[7])),
                    sum(
                        pago.importe_pagado
                        for pago in pagos
                    ),
                )

    # ==========================================
    # EP04 - AISLAMIENTO POR SECTOR
    # ==========================================

    def test_excel_pagos_aislamiento_sector(self):

        escenarios = [
            (
                "Consulta normal",
                {},
            ),
            (
                "Manipulacion de filtros",
                {
                    "ciudad": self.ciudad2.pk,
                    "sector": self.sector2.pk,
                },
            ),
        ]

        for nombre, filtros in escenarios:

            with self.subTest(escenario=nombre):

                respuesta = self._solicitar_excel(
                    usuario=self.usuario_sector,
                    filtros=filtros,
                )

                libro = self._abrir_excel(
                    respuesta
                )

                resumen, total_resumen = (
                    self._obtener_filas_tabla(
                        libro["Resumen"]
                    )
                )

                detalle, total_detalle = (
                    self._obtener_filas_tabla(
                        libro["Detalle de pagos"]
                    )
                )

                self.assertEqual(
                    len(resumen),
                    1,
                )

                self.assertEqual(
                    resumen[0][1],
                    self.sector1.nombre,
                )

                self.assertEqual(
                    len(detalle),
                    2,
                )

                self.assertEqual(
                    {
                        fila[3]
                        for fila in detalle
                    },
                    {
                        self.pago_real1.codigo_pago,
                        self.pago_real2.codigo_pago,
                    },
                )

                self.assertEqual(
                    total_resumen[2],
                    2,
                )

                self.assertEqual(
                    total_detalle[6],
                    150,
                )

                self.assertEqual(
                    total_detalle[7],
                    1500,
                )

                # Verificar que tampoco se
                # exporten datos ajenos en metadatos.

                for hoja in libro.worksheets:

                    valores = [
                        celda.value
                        for fila in hoja.iter_rows()
                        for celda in fila
                    ]

                    self.assertNotIn(
                        self.sector2.nombre,
                        valores,
                    )

                    self.assertNotIn(
                        self.pago_real3.codigo_pago,
                        valores,
                    )

    # ==========================================
    # EP05 - PERMISOS DE DESCARGA
    # ==========================================

    def test_excel_pagos_permisos(self):

        # Staff operativo autorizado.

        respuesta = self._solicitar_excel(
            usuario=self.staff,
        )

        libro = self._abrir_excel(respuesta)

        detalle, _ = self._obtener_filas_tabla(
            libro["Detalle de pagos"]
        )

        self.assertEqual(
            len(detalle),
            3,
        )

        # Las Unidades de Venta no tienen
        # acceso al reporte de pagos.

        usuarios_no_autorizados = [
            self.usuario_unidad,
            self.usuario_unidad_inactiva,
        ]

        for usuario in usuarios_no_autorizados:

            with self.subTest(
                usuario=usuario.pk
            ):

                respuesta = self._solicitar_excel(
                    usuario=usuario,
                )

                self.assertEqual(
                    respuesta.status_code,
                    403,
                )

                self.assertNotEqual(
                    respuesta.get("Content-Type"),
                    CONTENT_TYPE_EXCEL,
                )

                self.assertFalse(
                    respuesta.has_header(
                        "Content-Disposition"
                    )
                )

        # Usuario no autenticado.

        self.client.logout()

        respuesta = self.client.get(
            self.url_pagos_sector,
            {
                **self.filtros_diciembre,
                "formato": "excel",
            },
        )

        self.assertEqual(
            respuesta.status_code,
            302,
        )

        self.assertFalse(
            respuesta.has_header(
                "Content-Disposition"
            )
        )

    # ==========================================
    # EP06 - FILTROS INVALIDOS Y SIN RESULTADOS
    # ==========================================

    def test_excel_pagos_filtros_invalidos_y_vacio(self):

        # ======================================
        # FILTROS INVALIDOS
        # ======================================

        escenarios_invalidos = [
            (
                "Fechas invertidas",
                {
                    "periodo": "PERSONALIZADO",
                    "fecha_desde": "2026-12-20",
                    "fecha_hasta": "2026-12-01",
                },
            ),
            (
                "Ciudad y Sector incompatibles",
                {
                    "ciudad": self.ciudad1.pk,
                    "sector": self.sector2.pk,
                },
            ),
            (
                "Forma de pago inexistente",
                {
                    "forma_pago": "INVALIDA",
                },
            ),
        ]

        for nombre, filtros in escenarios_invalidos:

            with self.subTest(escenario=nombre):

                respuesta = self._solicitar_excel(
                    usuario=self.admin,
                    filtros=filtros,
                )

                self.assertEqual(
                    respuesta.status_code,
                    200,
                )

                self.assertNotEqual(
                    respuesta.get("Content-Type"),
                    CONTENT_TYPE_EXCEL,
                )

                self.assertFalse(
                    respuesta.has_header(
                        "Content-Disposition"
                    )
                )

                self.assertTrue(
                    respuesta.context[
                        "formulario"
                    ].errors
                )

                self.assertIsNone(
                    respuesta.context["resultado"]
                )

        # ======================================
        # PERIODO VALIDO SIN PAGOS
        # ======================================

        respuesta = self._solicitar_excel(
            usuario=self.admin,
            filtros={
                "periodo": "PERSONALIZADO",
                "fecha_desde": "2026-10-01",
                "fecha_hasta": "2026-10-31",
            },
        )

        libro = self._abrir_excel(respuesta)

        resumen, total_resumen = (
            self._obtener_filas_tabla(
                libro["Resumen"]
            )
        )

        detalle, total_detalle = (
            self._obtener_filas_tabla(
                libro["Detalle de pagos"]
            )
        )

        self.assertEqual(resumen, [])

        self.assertEqual(detalle, [])

        self.assertEqual(total_resumen[2], 0)

        self.assertEqual(total_resumen[3], 0)

        self.assertEqual(total_resumen[4], 0)

        self.assertEqual(total_detalle[6], 0)

        self.assertEqual(total_detalle[7], 0)

# ==============================================
# EXPORTACION EXCEL - CREDITOS POR SECTOR
# ==============================================

class ExportacionCreditosSectorTests(
    DatosReportesMixin,
    TransactionTestCase,
):

    def setUp(self):

        super().setUp()

        self.fijar_reloj_reportes()

        self.preparar_datos_reportes()

        self.url_creditos_sector = reverse(
            "web:reporte_consumo_sector"
        )

    def _solicitar_excel(
        self,
        *,
        usuario,
        filtros=None,
    ):

        self.client.force_login(usuario)

        parametros = {
            **self.filtros_diciembre,
            "formato": "excel",
        }

        if filtros:
            parametros.update(filtros)

        return self.client.get(
            self.url_creditos_sector,
            parametros,
        )

    def _abrir_excel(self, respuesta):

        self.assertEqual(
            respuesta.status_code,
            200,
        )

        self.assertEqual(
            respuesta["Content-Type"],
            CONTENT_TYPE_EXCEL,
        )

        libro = load_workbook(
            BytesIO(respuesta.content),
        )

        self.addCleanup(libro.close)

        return libro

    def _obtener_indicador(
        self,
        hoja,
        nombre,
    ):

        for valores in hoja.iter_rows(
            values_only=True,
        ):

            if valores[0] == nombre:
                return valores

        self.fail(
            f"No se encontró el indicador: {nombre}"
        )

    def _obtener_filas_tabla(
        self,
        hoja,
        encabezados,
    ):

        fila_encabezados = None

        for fila in hoja.iter_rows():

            valores = tuple(
                celda.value
                for celda in fila[:len(encabezados)]
            )

            if valores == tuple(encabezados):

                fila_encabezados = fila[0].row

                break

        self.assertIsNotNone(
            fila_encabezados,
            f"No se encontraron: {encabezados}",
        )

        filas = []

        for valores in hoja.iter_rows(
            min_row=fila_encabezados + 1,
            values_only=True,
        ):

            if valores[0] == "TOTAL GENERAL":

                return filas, valores

            filas.append(valores)

        self.fail(
            "No se encontró la fila de totales."
        )

    def _obtener_valores_libro(self, libro):

        return [
            celda.value
            for hoja in libro.worksheets
            for fila in hoja.iter_rows()
            for celda in fila
        ]

    # ==========================================
    # EC01 - ESTRUCTURA DEL ARCHIVO EXCEL
    # ==========================================

    def test_excel_creditos_sector_estructura(self):

        respuesta = self._solicitar_excel(
            usuario=self.admin,
        )

        self.assertEqual(
            respuesta["Content-Disposition"],
            'attachment; filename="creditos_sector.xlsx"',
        )

        self.assertIn(
            "no-store",
            respuesta["Cache-Control"],
        )

        self.assertIn(
            "private",
            respuesta["Cache-Control"],
        )

        self.assertEqual(
            respuesta["X-Content-Type-Options"],
            "nosniff",
        )

        libro = self._abrir_excel(respuesta)

        self.assertEqual(
            libro.sheetnames,
            [
                "Resumen",
                "Balance por Sector",
                "Consumo diario",
                "Por Unidad de Venta",
                "Conciliación",
            ],
        )

        self.assertEqual(
            libro.properties.creator,
            "IMAGE ENGINE",
        )

        self.assertEqual(
            libro.properties.title,
            "Control de créditos por Sector",
        )

        fechas_generacion = set()

        fechas_corte = set()

        for hoja in libro.worksheets:

            with self.subTest(hoja=hoja.title):

                self.assertTrue(
                    hoja["A1"].value.startswith(
                        "IMAGE ENGINE"
                    )
                )

                self.assertFalse(
                    hoja.sheet_view.showGridLines
                )

                self.assertIsNotNone(
                    hoja.freeze_panes
                )

                self.assertEqual(
                    hoja.page_setup.orientation,
                    "landscape",
                )

                periodo = self._obtener_indicador(
                    hoja,
                    "Periodo",
                )

                self.assertEqual(
                    periodo[1],
                    "01/12/2026 al 31/12/2026",
                )

                generacion = (
                    self._obtener_indicador(
                        hoja,
                        "Fecha de generación",
                    )
                )

                corte = self._obtener_indicador(
                    hoja,
                    "Fecha de corte",
                )

                fechas_generacion.add(
                    generacion[1]
                )

                fechas_corte.add(
                    corte[1]
                )

        # Todas las hojas comparten la misma
        # fecha de generación y corte financiero.

        self.assertEqual(
            len(fechas_generacion),
            1,
        )

        self.assertEqual(
            len(fechas_corte),
            1,
        )

    # ==========================================
    # EC02 - BALANCE FINANCIERO Y RESERVAS
    # ==========================================

    def test_excel_creditos_sector_balance(self):

        self._preparar_consumos_reporte()

        self.client.force_login(self.admin)

        respuesta_html = self.client.get(
            self.url_creditos_sector,
            self.filtros_diciembre,
        )

        self.assertEqual(
            respuesta_html.status_code,
            200,
        )

        balance_periodo = (
            respuesta_html.context["balance_periodo"]
        )

        balance = balance_periodo["balance"]

        respuesta = self._solicitar_excel(
            usuario=self.admin,
        )

        libro = self._abrir_excel(respuesta)

        hoja_resumen = libro["Resumen"]

        indicadores = [
            (
                "Créditos disponibles previos",
                "creditos_disponibles_previos",
            ),
            (
                "Créditos pagados",
                "creditos_pagados",
            ),
            (
                "Créditos consumidos",
                "creditos_consumidos",
            ),
            (
                "Reservas iniciales",
                "creditos_reservados_iniciales",
            ),
            (
                "Reservas finales",
                "creditos_reservados_finales",
            ),
            (
                "Reservas netas",
                "creditos_reservados",
            ),
            (
                "Créditos disponibles finales",
                "creditos_disponibles_finales",
            ),
        ]

        for nombre, campo in indicadores:

            with self.subTest(indicador=nombre):

                fila = self._obtener_indicador(
                    hoja_resumen,
                    nombre,
                )

                self.assertEqual(
                    fila[1],
                    balance[campo],
                )

        # Validar el detalle por Sector.

        hoja_balance = libro["Balance por Sector"]

        filas, total = self._obtener_filas_tabla(
            hoja_balance,
            [
                "Ciudad",
                "Sector",
                "Disponibles previos",
                "Pagados",
                "Consumidos",
            ],
        )

        self.assertEqual(
            len(filas),
            len(balance_periodo["sectores"]),
        )

        sectores_exportados = {
            (fila[0], fila[1]): fila
            for fila in filas
        }

        campos = [
            "creditos_disponibles_previos",
            "creditos_pagados",
            "creditos_consumidos",
            "creditos_reservados_iniciales",
            "creditos_reservados_finales",
            "creditos_reservados",
            "creditos_disponibles_finales",
        ]

        for sector in balance_periodo["sectores"]:

            fila = sectores_exportados[
                (
                    sector["ciudad_nombre"],
                    sector["sector_nombre"],
                )
            ]

            self.assertEqual(
                fila[2:9],
                tuple(
                    sector["balance"][campo]
                    for campo in campos
                ),
            )

        self.assertEqual(
            total[2:9],
            tuple(
                balance[campo]
                for campo in campos
            ),
        )

        # Ecuación financiera.

        self.assertTrue(
            balance["balance_exacto"]
        )

        disponibles_previos = total[2]

        pagados = total[3]

        consumidos = total[4]

        reservas_iniciales = total[5]

        reservas_finales = total[6]

        reservas_netas = total[7]

        disponibles_finales = total[8]

        self.assertEqual(
            reservas_netas,
            reservas_finales - reservas_iniciales,
        )

        self.assertEqual(
            disponibles_finales,
            disponibles_previos
            + pagados
            - consumidos
            - reservas_netas,
        )

        self.assertIsNotNone(
            hoja_balance.auto_filter.ref
        )

    # ==========================================
    # EC03 - CONSUMO DIARIO Y DISTRIBUCION
    # ==========================================

    def test_excel_creditos_sector_consumo_diario(self):

        self._preparar_consumos_reporte()

        self.client.force_login(self.admin)

        respuesta_html = self.client.get(
            self.url_creditos_sector,
            self.filtros_diciembre,
        )

        self.assertEqual(
            respuesta_html.status_code,
            200,
        )

        resultado = respuesta_html.context[
            "resultado"
        ]

        respuesta = self._solicitar_excel(
            usuario=self.admin,
        )

        libro = self._abrir_excel(respuesta)

        hoja = libro["Consumo diario"]

        filas, total = self._obtener_filas_tabla(
            hoja,
            [
                "Fecha",
                "Ciudad",
                "Sector",
                "Unidad de Venta",
                "Atribución válida",
                "Créditos consumidos",
            ],
        )

        esperados = []

        for sector in resultado["sectores"]:

            for dia in sector["dias"]:

                for unidad in dia["unidades"]:

                    esperados.append(
                        (
                            dia["fecha"],
                            sector["ciudad_nombre"],
                            sector["sector_nombre"],
                            unidad["unidad_venta_nombre"],
                            (
                                "Sí"
                                if unidad["atribucion_valida"]
                                else "No"
                            ),
                            unidad["creditos_consumidos"],
                        )
                    )

        exportados = []

        for fila in filas:

            self.assertIsInstance(
                fila[0],
                datetime,
            )

            self.assertIsInstance(
                fila[5],
                int,
            )

            exportados.append(
                (
                    fila[0].date(),
                    *fila[1:6],
                )
            )

        self.assertCountEqual(
            exportados,
            esperados,
        )

        self.assertGreater(
            len(exportados),
            0,
        )

        self.assertEqual(
            total[5],
            resultado["total_creditos"],
        )

        self.assertEqual(
            sum(fila[5] for fila in filas),
            total[5],
        )

        # Los subtotales no forman parte
        # del rango de autofiltro.

        rango = hoja[hoja.auto_filter.ref]

        self.assertEqual(
            len(rango),
            len(filas) + 1,
        )

        # Validar subtotales diarios.

        filas_excel = list(
            hoja.iter_rows(values_only=True)
        )

        inicio_subtotales = next(
            indice
            for indice, fila in enumerate(filas_excel)
            if fila[0] == "Subtotales diarios por Sector"
        )

        subtotales_esperados = [
            (
                dia["fecha"],
                sector["ciudad_nombre"],
                sector["sector_nombre"],
                dia["total_creditos"],
            )
            for sector in resultado["sectores"]
            for dia in sector["dias"]
        ]

        subtotales_exportados = []

        for fila in filas_excel[
            inicio_subtotales + 2:
        ]:

            if fila[0] is None:
                break

            subtotales_exportados.append(
                (
                    fila[0].date(),
                    fila[1],
                    fila[2],
                    fila[3],
                )
            )

        self.assertCountEqual(
            subtotales_exportados,
            subtotales_esperados,
        )

        # Validar distribución financiera.

        hoja_unidades = libro["Por Unidad de Venta"]

        filas_unidades, total_unidades = (
            self._obtener_filas_tabla(
                hoja_unidades,
                [
                    "Ciudad",
                    "Sector",
                    "Unidad de Venta",
                    "Estado",
                    "Consumidos",
                    "Reserva inicial",
                    "Reserva final",
                    "Reserva neta",
                ],
            )
        )

        balance_periodo = (
            respuesta_html.context["balance_periodo"]
        )

        balance = balance_periodo["balance"]

        self.assertEqual(
            total_unidades[4:8],
            (
                balance["creditos_consumidos"],
                balance["creditos_reservados_iniciales"],
                balance["creditos_reservados_finales"],
                balance["creditos_reservados"],
            ),
        )

        self.assertGreater(
            len(filas_unidades),
            0,
        )

        # Las unidades inactivas también
        # conservan su historial financiero.

        self.assertTrue(
            any(
                fila[2] == self.unidad2.nombre
                and fila[3] == "Inactiva"
                for fila in filas_unidades
            )
        )

        # Acumulado de consumos conocidos.

        acumulados, total_acumulado = (
            self._obtener_filas_tabla(
                hoja_unidades,
                [
                    "Ciudad",
                    "Sector",
                    "Unidad de Venta",
                    "Atribución válida",
                    "Créditos consumidos",
                ],
            )
        )

        self.assertEqual(
            sum(fila[4] for fila in acumulados),
            resultado["total_creditos"],
        )

        self.assertEqual(
            total_acumulado[4],
            resultado["total_creditos"],
        )

    # ==========================================
    # EC04 - INCERTIDUMBRE HISTORICA
    # ==========================================

    def test_excel_creditos_sector_incertidumbre(self):

        self._preparar_consumos_reporte()

        self._crear_paquete_consumo_reporte(
            codigo="EC04-SIN-FECHA",
            unidad=self.unidad1,
            pago=self.pago_real1,
            fecha=None,
        )

        self.client.force_login(self.admin)

        respuesta_html = self.client.get(
            self.url_creditos_sector,
            self.filtros_diciembre,
        )

        self.assertEqual(
            respuesta_html.status_code,
            200,
        )

        balance = respuesta_html.context[
            "balance_periodo"
        ]["balance"]

        resultado = respuesta_html.context[
            "resultado"
        ]

        self.assertFalse(
            balance["balance_exacto"]
        )

        self.assertEqual(
            resultado["consumidos_sin_fecha"],
            1,
        )

        respuesta = self._solicitar_excel(
            usuario=self.admin,
        )

        libro = self._abrir_excel(respuesta)

        hoja = libro["Resumen"]

        # Los valores desconocidos permanecen
        # como celdas vacias.

        consumidos = self._obtener_indicador(
            hoja,
            "Créditos consumidos",
        )

        self.assertIsNone(
            consumidos[1]
        )

        disponibles_previos = (
            self._obtener_indicador(
                hoja,
                "Créditos disponibles previos",
            )
        )

        disponibles_finales = (
            self._obtener_indicador(
                hoja,
                "Créditos disponibles finales",
            )
        )

        self.assertEqual(
            disponibles_previos[1:4],
            (
                balance["creditos_disponibles_previos"],
                balance["disponibles_previos_minimo"],
                balance["disponibles_previos_maximo"],
            ),
        )

        self.assertEqual(
            disponibles_finales[1:4],
            (
                balance["creditos_disponibles_finales"],
                balance["disponibles_finales_minimo"],
                balance["disponibles_finales_maximo"],
            ),
        )

        self.assertEqual(
            self._obtener_indicador(
                hoja,
                "Balance histórico exacto",
            )[1],
            "No",
        )

        self.assertEqual(
            self._obtener_indicador(
                hoja,
                "Consumidos sin fecha en ámbito consultado",
            )[1],
            1,
        )

        # El consumo con fecha identificada
        # conserva su valor numerico.

        self.assertEqual(
            self._obtener_indicador(
                hoja,
                "Consumo con fecha identificada",
            )[1],
            resultado["total_creditos"],
        )

        # Validar advertencias exportadas.

        valores = self._obtener_valores_libro(
            libro
        )

        self.assertTrue(
            any(
                isinstance(valor, str)
                and "Información histórica incompleta" in valor
                for valor in valores
            )
        )

        self.assertTrue(
            any(
                isinstance(valor, str)
                and "créditos consumidos sin fecha de cierre" in valor
                for valor in valores
            )
        )

        # Validar incertidumbre en el balance
        # detallado por Sector.

        filas, total = self._obtener_filas_tabla(
            libro["Balance por Sector"],
            [
                "Ciudad",
                "Sector",
                "Disponibles previos",
                "Pagados",
                "Consumidos",
            ],
        )

        sector_afectado = next(
            fila
            for fila in filas
            if fila[1] == self.sector1.nombre
        )

        self.assertIsNone(
            sector_afectado[4]
        )

        self.assertEqual(
            sector_afectado[9],
            "No",
        )

        self.assertEqual(
            total[9],
            "No",
        )

        # Los rangos permanecen numericos.

        for valor in total[10:14]:

            self.assertIsInstance(
                valor,
                int,
            )

    # ==========================================
    # EC05 - CONCILIACION Y ATRIBUCION
    # ==========================================

    def test_excel_creditos_sector_atribucion(self):

        self._preparar_consumos_reporte()

        self._crear_paquete_consumo_reporte(
            codigo="EC05-ATRIBUCION",
            unidad=self.unidad3,
            pago=self.pago_real1,
            fecha=date(2026, 12, 10),
        )

        respuesta = self._solicitar_excel(
            usuario=self.usuario_sector,
        )

        libro = self._abrir_excel(respuesta)

        resumen = libro["Resumen"]

        self.assertEqual(
            self._obtener_indicador(
                resumen,
                "Consumos sin atribución operativa",
            )[1],
            1,
        )

        self.assertEqual(
            self._obtener_indicador(
                resumen,
                "Conciliación actual correcta",
            )[1],
            "No",
        )

        # Validar atribucion financiera
        # en el detalle diario.

        filas, total = self._obtener_filas_tabla(
            libro["Consumo diario"],
            [
                "Fecha",
                "Ciudad",
                "Sector",
                "Unidad de Venta",
                "Atribución válida",
                "Créditos consumidos",
            ],
        )

        filas_invalidas = [
            fila
            for fila in filas
            if fila[4] == "No"
        ]

        self.assertEqual(
            len(filas_invalidas),
            1,
        )

        fila = filas_invalidas[0]

        self.assertEqual(
            fila[0].date(),
            date(2026, 12, 10),
        )

        self.assertEqual(
            fila[2],
            self.sector1.nombre,
        )

        self.assertEqual(
            fila[3],
            "Consumo sin atribución operativa válida",
        )

        self.assertEqual(
            fila[5],
            1,
        )

        self.assertEqual(
            total[5],
            5,
        )

        # Validar distribucion financiera.

        filas_unidades, total_unidades = (
            self._obtener_filas_tabla(
                libro["Por Unidad de Venta"],
                [
                    "Ciudad",
                    "Sector",
                    "Unidad de Venta",
                    "Estado",
                    "Consumidos",
                    "Reserva inicial",
                    "Reserva final",
                    "Reserva neta",
                ],
            )
        )

        sin_atribucion = [
            fila
            for fila in filas_unidades
            if fila[3] == "Inconsistencia"
        ]

        self.assertEqual(
            len(sin_atribucion),
            1,
        )

        self.assertEqual(
            sin_atribucion[0][2],
            "Sin atribución operativa válida",
        )

        self.assertEqual(
            sin_atribucion[0][4],
            1,
        )

        self.assertEqual(
            total_unidades[4],
            5,
        )

        # Validar incidencia C05.

        hoja_conciliacion = libro["Conciliación"]

        incidencias = [
            fila
            for fila in hoja_conciliacion.iter_rows(
                values_only=True,
            )
            if fila[1] == "C05"
        ]

        self.assertEqual(
            len(incidencias),
            1,
        )

        self.assertEqual(
            incidencias[0][0],
            "Contable",
        )

        self.assertEqual(
            incidencias[0][3],
            1,
        )

        self.assertEqual(
            self._obtener_indicador(
                hoja_conciliacion,
                "Conciliación contable correcta",
            )[1],
            "No",
        )

        # No revelar datos de la Unidad de Venta
        # perteneciente al otro Sector.

        valores = self._obtener_valores_libro(
            libro
        )

        self.assertNotIn(
            self.unidad3.nombre,
            valores,
        )

        self.assertNotIn(
            self.sector2.nombre,
            valores,
        )

        self.assertNotIn(
            self.ciudad2.nombre,
            valores,
        )

    # ==========================================
    # EC06 - AISLAMIENTO FINANCIERO
    # ==========================================

    def test_excel_creditos_sector_aislamiento(self):

        self._preparar_consumos_reporte()

        escenarios = [
            (
                "Consulta normal",
                {},
            ),
            (
                "Manipulacion de filtros",
                {
                    "ciudad": self.ciudad2.pk,
                    "sector": self.sector2.pk,
                },
            ),
        ]

        for nombre, filtros in escenarios:

            with self.subTest(escenario=nombre):

                respuesta = self._solicitar_excel(
                    usuario=self.usuario_sector,
                    filtros=filtros,
                )

                libro = self._abrir_excel(
                    respuesta
                )

                filas, total = (
                    self._obtener_filas_tabla(
                        libro["Balance por Sector"],
                        [
                            "Ciudad",
                            "Sector",
                            "Disponibles previos",
                            "Pagados",
                            "Consumidos",
                        ],
                    )
                )

                self.assertEqual(
                    len(filas),
                    1,
                )

                self.assertEqual(
                    filas[0][0],
                    self.ciudad1.nombre,
                )

                self.assertEqual(
                    filas[0][1],
                    self.sector1.nombre,
                )

                self.assertEqual(
                    total[4],
                    4,
                )

                # Validar consumo diario.

                detalle, total_consumo = (
                    self._obtener_filas_tabla(
                        libro["Consumo diario"],
                        [
                            "Fecha",
                            "Ciudad",
                            "Sector",
                            "Unidad de Venta",
                            "Atribución válida",
                            "Créditos consumidos",
                        ],
                    )
                )

                self.assertTrue(
                    all(
                        fila[2] == self.sector1.nombre
                        for fila in detalle
                    )
                )

                self.assertEqual(
                    total_consumo[5],
                    4,
                )

                # Validar distribucion por Unidad.

                unidades, total_unidades = (
                    self._obtener_filas_tabla(
                        libro["Por Unidad de Venta"],
                        [
                            "Ciudad",
                            "Sector",
                            "Unidad de Venta",
                            "Estado",
                            "Consumidos",
                            "Reserva inicial",
                            "Reserva final",
                            "Reserva neta",
                        ],
                    )
                )

                self.assertEqual(
                    {
                        fila[2]
                        for fila in unidades
                    },
                    {
                        self.unidad1.nombre,
                        self.unidad2.nombre,
                    },
                )

                self.assertEqual(
                    total_unidades[4],
                    4,
                )

                # Revisar todas las hojas,
                # incluidos los metadatos.

                valores = (
                    self._obtener_valores_libro(
                        libro
                    )
                )

                for valor_no_autorizado in [
                    self.ciudad2.nombre,
                    self.sector2.nombre,
                    self.unidad3.nombre,
                    self.pago_real3.codigo_pago,
                ]:

                    self.assertNotIn(
                        valor_no_autorizado,
                        valores,
                    )

                for hoja in libro.worksheets:

                    self.assertEqual(
                        self._obtener_indicador(
                            hoja,
                            "Ciudad",
                        )[1],
                        self.ciudad1.nombre,
                    )

                    self.assertEqual(
                        self._obtener_indicador(
                            hoja,
                            "Sector",
                        )[1],
                        self.sector1.nombre,
                    )

                # La conciliacion tambien queda
                # limitada al Sector autorizado.

                self.assertEqual(
                    self._obtener_indicador(
                        libro["Conciliación"],
                        "Sectores consultados",
                    )[1],
                    1,
                )

    # ==========================================
    # EC07 - PERMISOS DE EXPORTACION
    # ==========================================

    def test_excel_creditos_sector_permisos(self):

        self._preparar_consumos_reporte()

        # Staff operativo autorizado.

        respuesta = self._solicitar_excel(
            usuario=self.staff,
        )

        libro = self._abrir_excel(respuesta)

        filas, total = self._obtener_filas_tabla(
            libro["Balance por Sector"],
            [
                "Ciudad",
                "Sector",
                "Disponibles previos",
                "Pagados",
                "Consumidos",
            ],
        )

        self.assertEqual(
            len(filas),
            2,
        )

        self.assertEqual(
            total[4],
            5,
        )

        # Usuarios sin permiso para consultar
        # el reporte financiero por Sector.

        usuarios_no_autorizados = [
            self.usuario_unidad,
            self.usuario_unidad_inactiva,
            self.usuario_sin_asignacion,
        ]

        for usuario in usuarios_no_autorizados:

            with self.subTest(usuario=usuario.pk):

                respuesta = self._solicitar_excel(
                    usuario=usuario,
                )

                self.assertEqual(
                    respuesta.status_code,
                    403,
                )

                self.assertNotEqual(
                    respuesta.get("Content-Type"),
                    CONTENT_TYPE_EXCEL,
                )

                self.assertFalse(
                    respuesta.has_header(
                        "Content-Disposition"
                    )
                )

        # Usuario no autenticado.

        self.client.logout()

        respuesta = self.client.get(
            self.url_creditos_sector,
            {
                **self.filtros_diciembre,
                "formato": "excel",
            },
        )

        self.assertEqual(
            respuesta.status_code,
            302,
        )

        self.assertFalse(
            respuesta.has_header(
                "Content-Disposition"
            )
        )

    # ==========================================
    # EC08 - FILTROS INVALIDOS Y PERIODO VACIO
    # ==========================================

    def test_excel_creditos_sector_filtros_y_vacio(self):

        self._preparar_consumos_reporte()

        escenarios_invalidos = [
            (
                "Fechas invertidas",
                {
                    "periodo": "PERSONALIZADO",
                    "fecha_desde": "2026-12-20",
                    "fecha_hasta": "2026-12-01",
                },
            ),
            (
                "Ciudad y Sector incompatibles",
                {
                    "ciudad": self.ciudad1.pk,
                    "sector": self.sector2.pk,
                },
            ),
            (
                "Periodo inexistente",
                {
                    "periodo": "INVALIDO",
                },
            ),
            (
                "Periodo futuro",
                {
                    "periodo": "PERSONALIZADO",
                    "fecha_desde": "2027-01-01",
                    "fecha_hasta": "2027-01-31",
                },
            ),
        ]

        for nombre, filtros in escenarios_invalidos:

            with self.subTest(escenario=nombre):

                respuesta = self._solicitar_excel(
                    usuario=self.admin,
                    filtros=filtros,
                )

                self.assertEqual(
                    respuesta.status_code,
                    200,
                )

                self.assertNotEqual(
                    respuesta.get("Content-Type"),
                    CONTENT_TYPE_EXCEL,
                )

                self.assertFalse(
                    respuesta.has_header(
                        "Content-Disposition"
                    )
                )

                self.assertTrue(
                    respuesta.context[
                        "formulario"
                    ].errors
                )

                self.assertIsNone(
                    respuesta.context["resultado"]
                )

                self.assertIsNone(
                    respuesta.context["balance_periodo"]
                )

                self.assertIsNone(
                    respuesta.context["conciliacion"]
                )

        # ======================================
        # PERIODO VALIDO SIN MOVIMIENTOS
        # ======================================

        respuesta = self._solicitar_excel(
            usuario=self.admin,
            filtros={
                "periodo": "PERSONALIZADO",
                "fecha_desde": "2026-10-01",
                "fecha_hasta": "2026-10-31",
            },
        )

        libro = self._abrir_excel(respuesta)

        self.assertEqual(
            len(libro.sheetnames),
            5,
        )

        resumen = libro["Resumen"]

        indicadores_cero = [
            "Créditos disponibles previos",
            "Créditos pagados",
            "Créditos consumidos",
            "Reservas iniciales",
            "Reservas finales",
            "Reservas netas",
            "Créditos disponibles finales",
            "Consumo con fecha identificada",
            "Sectores con consumo",
            "Unidades de Venta con consumo",
        ]

        for indicador in indicadores_cero:

            with self.subTest(indicador=indicador):

                self.assertEqual(
                    self._obtener_indicador(
                        resumen,
                        indicador,
                    )[1],
                    0,
                )

        # Sin consumo diario.

        filas, total = self._obtener_filas_tabla(
            libro["Consumo diario"],
            [
                "Fecha",
                "Ciudad",
                "Sector",
                "Unidad de Venta",
                "Atribución válida",
                "Créditos consumidos",
            ],
        )

        self.assertEqual(
            filas,
            [],
        )

        self.assertEqual(
            total[5],
            0,
        )

        # Los Sectores siguen apareciendo
        # aunque no tengan movimientos.

        filas_balance, total_balance = (
            self._obtener_filas_tabla(
                libro["Balance por Sector"],
                [
                    "Ciudad",
                    "Sector",
                    "Disponibles previos",
                    "Pagados",
                    "Consumidos",
                ],
            )
        )

        self.assertEqual(
            len(filas_balance),
            2,
        )

        self.assertEqual(
            total_balance[2:9],
            (0, 0, 0, 0, 0, 0, 0),
        )

        # La conciliacion corresponde al estado
        # actual, no al periodo de octubre.

        conciliacion = libro["Conciliación"]

        self.assertEqual(
            self._obtener_indicador(
                conciliacion,
                "Total de pagos",
            )[1],
            Pago.objects.count(),
        )

        self.assertGreater(
            self._obtener_indicador(
                conciliacion,
                "Créditos pagados",
            )[1],
            0,
        )

        self.assertEqual(
            self._obtener_indicador(
                conciliacion,
                "Alcance temporal",
            )[1],
            "Estado actual de los registros",
        )


# ==============================================
# EXPORTACION EXCEL - CREDITOS POR UNIDAD
# ==============================================

class ExportacionCreditosUnidadTests(
    DatosReportesMixin,
    TransactionTestCase,
):

    def setUp(self):

        super().setUp()

        self.fijar_reloj_reportes()

        self.preparar_datos_reportes()

        self.url_creditos_unidad = reverse(
            "web:reporte_consumo_unidad"
        )

        self.secuencia_excel = 0

    def _solicitar_excel(
        self,
        *,
        usuario,
        filtros=None,
    ):

        self.client.force_login(usuario)

        parametros = {
            **self.filtros_diciembre,
            "unidad_venta": self.unidad1.pk,
            "formato": "excel",
        }

        if filtros:
            parametros.update(filtros)

        return self.client.get(
            self.url_creditos_unidad,
            parametros,
        )

    def _abrir_excel(self, respuesta):

        self.assertEqual(
            respuesta.status_code,
            200,
        )

        self.assertEqual(
            respuesta["Content-Type"],
            CONTENT_TYPE_EXCEL,
        )

        libro = load_workbook(
            BytesIO(respuesta.content),
        )

        self.addCleanup(libro.close)

        return libro

    def _obtener_indicador(
        self,
        hoja,
        nombre,
    ):

        for valores in hoja.iter_rows(
            values_only=True,
        ):

            if valores[0] == nombre:
                return valores

        self.fail(
            f"No se encontró el indicador: {nombre}"
        )

    def _obtener_movimientos(self, hoja):

        encabezados = (
            "Fecha",
            "Reserva inicial",
            "Nuevas reservas",
            "Consumidos",
            "Liberados",
            "Reserva final",
        )

        fila_encabezados = None

        for fila in hoja.iter_rows():

            valores = tuple(
                celda.value
                for celda in fila[:6]
            )

            if valores == encabezados:

                fila_encabezados = fila[0].row

                break

        self.assertIsNotNone(
            fila_encabezados,
            "No se encontraron los encabezados.",
        )

        movimientos = []

        for valores in hoja.iter_rows(
            min_row=fila_encabezados + 1,
            values_only=True,
        ):

            if valores[0] == "TOTAL DEL PERIODO":

                return movimientos, valores

            movimientos.append(valores)

        self.fail(
            "No se encontró el total del periodo."
        )

    def _obtener_valores_libro(self, libro):

        return [
            celda.value
            for hoja in libro.worksheets
            for fila in hoja.iter_rows()
            for celda in fila
        ]

    @staticmethod
    def _fecha_excel(
        mes,
        dia,
        hora=12,
    ):

        return timezone.make_aware(
            datetime(
                2026,
                mes,
                dia,
                hora,
            )
        )

    # ==========================================
    # DATOS AUXILIARES DE MOVIMIENTOS
    # ==========================================

    def _crear_movimientos_excel(
        self,
        *,
        cantidad,
        fecha_creacion,
        fecha_cierre=None,
        fecha_liberacion=None,
        unidad=None,
        pago=None,
    ):

        if fecha_cierre and fecha_liberacion:

            raise ValueError(
                "Un crédito no puede estar consumido "
                "y liberado simultáneamente."
            )

        if unidad is None:
            unidad = self.unidad1

        if pago is None:
            pago = self.pago_noviembre

        if fecha_cierre:

            estado_credito = (
                PaqueteImagen.EstadoCredito.CONSUMIDO
            )

            estado = (
                PaqueteImagen.EstadoPaquete.CERRADO
            )

        elif fecha_liberacion:

            estado_credito = (
                PaqueteImagen.EstadoCredito.LIBERADO
            )

            estado = (
                PaqueteImagen.EstadoPaquete.CANCELADO
            )

        else:

            estado_credito = (
                PaqueteImagen.EstadoCredito.RESERVADO
            )

            estado = (
                PaqueteImagen.EstadoPaquete.LISTO
            )

        paquetes = []

        for _ in range(cantidad):

            self.secuencia_excel += 1

            paquete = PaqueteImagen.objects.create(
                codigo_proceso=(
                    f"EU-PROC-{self.secuencia_excel}"
                ),
                numero_paquete=1,
                unidad_venta=unidad,
                pago=pago,
                fecha_creacion=fecha_creacion,
                fecha_cierre=fecha_cierre,
                fecha_liberacion_credito=fecha_liberacion,
                estado=estado,
                estado_credito=estado_credito,
            )

            paquetes.append(paquete)

        return paquetes

    def _preparar_movimientos_combinados(self):

        Pago.objects.filter(
            pk=self.pago_noviembre.pk,
        ).update(
            creditos_usados=6,
            creditos_reservados=2,
            pago_consumido=False,
        )

        # ======================================
        # RESERVAS ANTERIORES AL PERIODO
        # ======================================

        self._crear_movimientos_excel(
            cantidad=1,
            fecha_creacion=self._fecha_excel(11, 30, 18),
            fecha_cierre=self._fecha_excel(12, 1),
        )

        self._crear_movimientos_excel(
            cantidad=1,
            fecha_creacion=self._fecha_excel(11, 30, 18),
            fecha_cierre=self._fecha_excel(12, 3),
        )

        self._crear_movimientos_excel(
            cantidad=2,
            fecha_creacion=self._fecha_excel(11, 30, 18),
            fecha_liberacion=self._fecha_excel(12, 7),
        )

        # ======================================
        # NUEVAS RESERVAS DEL 1/DIC
        # ======================================

        self._crear_movimientos_excel(
            cantidad=1,
            fecha_creacion=self._fecha_excel(12, 1),
            fecha_cierre=self._fecha_excel(12, 3),
        )

        self._crear_movimientos_excel(
            cantidad=1,
            fecha_creacion=self._fecha_excel(12, 1),
            fecha_liberacion=self._fecha_excel(12, 3),
        )

        # ======================================
        # NUEVAS RESERVAS DEL 3/DIC
        # ======================================

        self._crear_movimientos_excel(
            cantidad=1,
            fecha_creacion=self._fecha_excel(12, 3),
            fecha_cierre=self._fecha_excel(12, 7),
        )

        self._crear_movimientos_excel(
            cantidad=2,
            fecha_creacion=self._fecha_excel(12, 3),
        )

        # ======================================
        # NUEVAS RESERVAS DEL 10/DIC
        # ======================================

        self._crear_movimientos_excel(
            cantidad=2,
            fecha_creacion=self._fecha_excel(12, 10, 10),
            fecha_cierre=self._fecha_excel(12, 10, 15),
        )

    # ==========================================
    # EU01 - ESTRUCTURA DEL ARCHIVO EXCEL
    # ==========================================

    def test_excel_creditos_unidad_estructura(self):

        respuesta = self._solicitar_excel(
            usuario=self.admin,
        )

        self.assertEqual(
            respuesta["Content-Disposition"],
            'attachment; filename="creditos_unidad_venta.xlsx"',
        )

        self.assertIn(
            "no-store",
            respuesta["Cache-Control"],
        )

        self.assertIn(
            "private",
            respuesta["Cache-Control"],
        )

        self.assertEqual(
            respuesta["X-Content-Type-Options"],
            "nosniff",
        )

        libro = self._abrir_excel(respuesta)

        self.assertEqual(
            libro.sheetnames,
            [
                "Resumen",
                "Movimientos diarios",
                "Integridad",
            ],
        )

        self.assertEqual(
            libro.properties.creator,
            "IMAGE ENGINE",
        )

        self.assertEqual(
            libro.properties.title,
            "Control de créditos por Unidad de Venta",
        )

        fechas_generacion = set()

        fechas_corte = set()

        for hoja in libro.worksheets:

            with self.subTest(hoja=hoja.title):

                self.assertTrue(
                    hoja["A1"].value.startswith(
                        "IMAGE ENGINE"
                    )
                )

                self.assertFalse(
                    hoja.sheet_view.showGridLines
                )

                self.assertIsNotNone(
                    hoja.freeze_panes
                )

                self.assertEqual(
                    hoja.page_setup.orientation,
                    "landscape",
                )

                self.assertEqual(
                    self._obtener_indicador(
                        hoja,
                        "Periodo",
                    )[1],
                    "01/12/2026 al 31/12/2026",
                )

                self.assertEqual(
                    self._obtener_indicador(
                        hoja,
                        "Unidad de Venta",
                    )[1],
                    self.unidad1.nombre,
                )

                self.assertEqual(
                    self._obtener_indicador(
                        hoja,
                        "Estado de la Unidad de Venta",
                    )[1],
                    "Activa",
                )

                self.assertEqual(
                    self._obtener_indicador(
                        hoja,
                        "Origen de créditos",
                    )[1],
                    "Todos los orígenes",
                )

                fechas_generacion.add(
                    self._obtener_indicador(
                        hoja,
                        "Fecha de generación",
                    )[1]
                )

                fechas_corte.add(
                    self._obtener_indicador(
                        hoja,
                        "Fecha de corte",
                    )[1]
                )

        self.assertEqual(
            len(fechas_generacion),
            1,
        )

        self.assertEqual(
            len(fechas_corte),
            1,
        )

        # Los saldos disponibles y los créditos
        # pagados pertenecen al Sector.

        valores = self._obtener_valores_libro(
            libro
        )

        for indicador in [
            "Créditos pagados",
            "Créditos disponibles",
            "Créditos disponibles previos",
            "Créditos disponibles finales",
        ]:

            self.assertNotIn(
                indicador,
                valores,
            )

    # ==========================================
    # EU02 - INDICADORES Y TOTALES
    # ==========================================

    def test_excel_creditos_unidad_totales(self):

        self._preparar_movimientos_combinados()

        respuesta = self._solicitar_excel(
            usuario=self.admin,
        )

        libro = self._abrir_excel(respuesta)

        resumen = libro["Resumen"]

        indicadores = {
            "Créditos consumidos": 6,
            "Reservados iniciales": 4,
            "Reservados finales": 2,
            "Reservados netos": -2,
            "Nuevas reservas": 7,
            "Créditos liberados": 3,
            "Días con movimientos": 4,
            "Días con consumo": 4,
        }

        for nombre, esperado in indicadores.items():

            with self.subTest(indicador=nombre):

                fila = self._obtener_indicador(
                    resumen,
                    nombre,
                )

                self.assertEqual(
                    fila[1],
                    esperado,
                )

                self.assertIsInstance(
                    fila[1],
                    int,
                )

        # ======================================
        # TOTALES DEL PERIODO
        # ======================================

        movimientos, total = (
            self._obtener_movimientos(
                libro["Movimientos diarios"]
            )
        )

        self.assertEqual(
            total,
            (
                "TOTAL DEL PERIODO",
                4,
                7,
                6,
                3,
                2,
            ),
        )

        # Ecuacion de reservas.

        self.assertEqual(
            total[1]
            + total[2]
            - total[3]
            - total[4],
            total[5],
        )

        # Los movimientos son acumulables.

        for columna in [2, 3, 4]:

            self.assertEqual(
                sum(
                    fila[columna]
                    for fila in movimientos
                ),
                total[columna],
            )

        # Las reservas iniciales y finales
        # son saldos, no movimientos acumulables.

        self.assertEqual(
            movimientos[0][1],
            total[1],
        )

        self.assertEqual(
            movimientos[-1][5],
            total[5],
        )

        # ======================================
        # INTEGRIDAD
        # ======================================

        integridad = libro["Integridad"]

        indicadores_integridad = {
            "Historial completo": "Sí",
            "Movimientos conciliados": "Sí",
            "Atribución financiera válida": "Sí",
            "Consumidos sin fecha": 0,
            "Liberados sin fecha": 0,
            "Diferencia de reservas": 0,
            "Saldo negativo detectado": "No",
            "Paquetes sin atribución válida": 0,
            "Resultado de la revisión": "Correcto",
        }

        for nombre, esperado in (
            indicadores_integridad.items()
        ):

            with self.subTest(indicador=nombre):

                self.assertEqual(
                    self._obtener_indicador(
                        integridad,
                        nombre,
                    )[1],
                    esperado,
                )

    # ==========================================
    # EU03 - MOVIMIENTOS DIARIOS Y FORMATOS
    # ==========================================

    def test_excel_creditos_unidad_movimientos(self):

        self._preparar_movimientos_combinados()

        respuesta = self._solicitar_excel(
            usuario=self.admin,
        )

        libro = self._abrir_excel(respuesta)

        hoja = libro["Movimientos diarios"]

        movimientos, total = (
            self._obtener_movimientos(hoja)
        )

        esperados = [
            (
                date(2026, 12, 1),
                4, 2, 1, 0, 5,
            ),
            (
                date(2026, 12, 3),
                5, 3, 2, 1, 5,
            ),
            (
                date(2026, 12, 7),
                5, 0, 1, 2, 2,
            ),
            (
                date(2026, 12, 10),
                2, 2, 2, 0, 2,
            ),
        ]

        exportados = []

        for fila in movimientos:

            self.assertIsInstance(
                fila[0],
                datetime,
            )

            for valor in fila[1:6]:

                self.assertIsInstance(
                    valor,
                    int,
                )

            exportados.append(
                (
                    fila[0].date(),
                    *fila[1:6],
                )
            )

            # Ecuacion financiera diaria.

            self.assertEqual(
                fila[1]
                + fila[2]
                - fila[3]
                - fila[4],
                fila[5],
            )

        self.assertEqual(
            exportados,
            esperados,
        )

        self.assertEqual(
            len(movimientos),
            4,
        )

        # Continuidad de las reservas.

        for anterior, siguiente in zip(
            movimientos,
            movimientos[1:],
        ):

            self.assertEqual(
                anterior[5],
                siguiente[1],
            )

        # ======================================
        # AUTOFILTRO
        # ======================================

        self.assertIsNotNone(
            hoja.auto_filter.ref
        )

        rango = hoja[
            hoja.auto_filter.ref
        ]

        self.assertEqual(
            len(rango),
            5,
        )

        self.assertEqual(
            rango[0][0].value,
            "Fecha",
        )

        self.assertEqual(
            rango[-1][0].value.date(),
            date(2026, 12, 10),
        )

        # La fila de totales queda fuera
        # del autofiltro.

        fila_total = rango[-1][0].row + 1

        self.assertEqual(
            hoja.cell(
                row=fila_total,
                column=1,
            ).value,
            "TOTAL DEL PERIODO",
        )

        self.assertTrue(
            hoja.cell(
                row=fila_total,
                column=1,
            ).font.bold
        )

        # ======================================
        # FORMATOS NATIVOS DE EXCEL
        # ======================================

        for fila in rango[1:]:

            self.assertEqual(
                fila[0].number_format,
                FORMATO_FECHA,
            )

            self.assertEqual(
                fila[0].data_type,
                "d",
            )

            for celda in fila[1:6]:

                self.assertEqual(
                    celda.number_format,
                    FORMATO_ENTERO,
                )

                self.assertEqual(
                    celda.data_type,
                    "n",
                )

        # Encabezados inmovilizados.

        primera_fila_datos = (
            rango[0][0].row + 1
        )

        self.assertEqual(
            hoja.freeze_panes,
            f"A{primera_fila_datos}",
        )

    # ==========================================
    # EU04 - INCERTIDUMBRE HISTORICA
    # ==========================================

    def test_excel_creditos_unidad_incertidumbre(self):

        self._preparar_movimientos_combinados()

        consumido = self._crear_movimientos_excel(
            cantidad=1,
            fecha_creacion=self._fecha_excel(11, 30, 18),
            fecha_cierre=self._fecha_excel(12, 5),
        )[0]

        liberado = self._crear_movimientos_excel(
            cantidad=1,
            fecha_creacion=self._fecha_excel(11, 30, 18),
            fecha_liberacion=self._fecha_excel(12, 6),
        )[0]

        Pago.objects.filter(
            pk=self.pago_noviembre.pk,
        ).update(
            creditos_usados=7,
        )

        # Simular informacion historica incompleta.

        PaqueteImagen.objects.filter(
            pk=consumido.pk,
        ).update(
            fecha_cierre=None,
        )

        PaqueteImagen.objects.filter(
            pk=liberado.pk,
        ).update(
            fecha_liberacion_credito=None,
        )

        respuesta = self._solicitar_excel(
            usuario=self.admin,
        )

        libro = self._abrir_excel(respuesta)

        resumen = libro["Resumen"]

        integridad = libro["Integridad"]

        # ======================================
        # VALORES DESCONOCIDOS
        # ======================================

        for nombre in [
            "Créditos consumidos",
            "Créditos liberados",
            "Reservados iniciales",
            "Reservados netos",
        ]:

            with self.subTest(indicador=nombre):

                self.assertIsNone(
                    self._obtener_indicador(
                        resumen,
                        nombre,
                    )[1]
                )

        # Los movimientos conocidos se conservan.

        self.assertEqual(
            self._obtener_indicador(
                resumen,
                "Nuevas reservas",
            )[1],
            7,
        )

        self.assertEqual(
            self._obtener_indicador(
                resumen,
                "Días con movimientos",
            )[1],
            4,
        )

        # ======================================
        # INTEGRIDAD HISTORICA
        # ======================================

        indicadores = {
            "Historial completo": "No",
            "Movimientos conciliados": "No",
            "Atribución financiera válida": "Sí",
            "Consumidos sin fecha": 1,
            "Liberados sin fecha": 1,
            "Paquetes sin atribución válida": 0,
        }

        for nombre, esperado in indicadores.items():

            with self.subTest(indicador=nombre):

                self.assertEqual(
                    self._obtener_indicador(
                        integridad,
                        nombre,
                    )[1],
                    esperado,
                )

        # ======================================
        # DETALLE DE MOVIMIENTOS CONOCIDOS
        # ======================================

        movimientos, total = (
            self._obtener_movimientos(
                libro["Movimientos diarios"]
            )
        )

        self.assertEqual(
            len(movimientos),
            4,
        )

        self.assertEqual(
            sum(fila[3] for fila in movimientos),
            6,
        )

        self.assertEqual(
            sum(fila[4] for fila in movimientos),
            3,
        )

        self.assertIsNone(total[1])

        self.assertIsNone(total[3])

        self.assertIsNone(total[4])

        for fila in movimientos:

            self.assertIsNone(fila[1])

            self.assertIsNone(fila[5])

        # ======================================
        # ADVERTENCIAS
        # ======================================

        for hoja in libro.worksheets:

            textos = " ".join(
                celda.value
                for fila in hoja.iter_rows()
                for celda in fila
                if isinstance(celda.value, str)
            )

            self.assertIn(
                "Información histórica incompleta",
                textos,
            )

            self.assertIn(
                "Consumidos sin fecha: 1",
                textos,
            )

            self.assertIn(
                "Liberados sin fecha: 1",
                textos,
            )

    # ==========================================
    # EU05 - ATRIBUCION FINANCIERA INCORRECTA
    # ==========================================

    def test_excel_creditos_unidad_atribucion(self):

        self._preparar_movimientos_combinados()

        # Paquete asociado a un pago de otro Sector.

        self._crear_movimientos_excel(
            cantidad=1,
            fecha_creacion=self._fecha_excel(12, 12),
            fecha_cierre=self._fecha_excel(12, 13),
            unidad=self.unidad1,
            pago=self.pago_real3,
        )

        # Paquete consumido sin pago asociado.

        huerfano = self._crear_movimientos_excel(
            cantidad=1,
            fecha_creacion=self._fecha_excel(12, 14),
            fecha_cierre=self._fecha_excel(12, 15),
        )[0]

        PaqueteImagen.objects.filter(
            pk=huerfano.pk,
        ).update(
            pago=None,
        )

        respuesta = self._solicitar_excel(
            usuario=self.usuario_unidad,
        )

        libro = self._abrir_excel(respuesta)

        resumen = libro["Resumen"]

        integridad = libro["Integridad"]

        # ======================================
        # LOS MOVIMIENTOS INVALIDOS SE EXCLUYEN
        # ======================================

        indicadores = {
            "Créditos consumidos": 6,
            "Nuevas reservas": 7,
            "Créditos liberados": 3,
            "Reservados iniciales": 4,
            "Reservados finales": 2,
            "Reservados netos": -2,
            "Días con movimientos": 4,
        }

        for nombre, esperado in indicadores.items():

            with self.subTest(indicador=nombre):

                self.assertEqual(
                    self._obtener_indicador(
                        resumen,
                        nombre,
                    )[1],
                    esperado,
                )

        movimientos, total = (
            self._obtener_movimientos(
                libro["Movimientos diarios"]
            )
        )

        self.assertEqual(
            len(movimientos),
            4,
        )

        self.assertEqual(
            total,
            (
                "TOTAL DEL PERIODO",
                4, 7, 6, 3, 2,
            ),
        )

        # ======================================
        # INTEGRIDAD DE ATRIBUCION
        # ======================================

        self.assertEqual(
            self._obtener_indicador(
                integridad,
                "Atribución financiera válida",
            )[1],
            "No",
        )

        self.assertEqual(
            self._obtener_indicador(
                integridad,
                "Paquetes sin atribución válida",
            )[1],
            2,
        )

        # ======================================
        # ADVERTENCIAS
        # ======================================

        valores = self._obtener_valores_libro(
            libro
        )

        textos = " ".join(
            valor
            for valor in valores
            if isinstance(valor, str)
        )

        self.assertIn(
            "Movimientos sin atribución financiera válida",
            textos,
        )

        self.assertIn(
            "Paquetes afectados: 2",
            textos,
        )

        self.assertIn(
            "Los resultados requieren revisión",
            textos,
        )

        # ======================================
        # NO EXPONER INFORMACION DE OTRO SECTOR
        # ======================================

        for valor in [
            self.sector2.nombre,
            self.ciudad2.nombre,
            self.unidad3.nombre,
            self.pago_real3.codigo_pago,
        ]:

            self.assertNotIn(
                valor,
                textos,
            )

    # ==========================================
    # EU06 - AISLAMIENTO ENTRE UNIDADES
    # ==========================================

    def test_excel_creditos_unidad_aislamiento(self):

        self._preparar_movimientos_combinados()

        # Movimientos de otra Unidad del mismo Sector.

        self._crear_movimientos_excel(
            cantidad=3,
            fecha_creacion=self._fecha_excel(12, 15),
            fecha_cierre=self._fecha_excel(12, 16),
            unidad=self.unidad2,
        )

        Pago.objects.filter(
            pk=self.pago_noviembre.pk,
        ).update(
            creditos_usados=9,
        )

        # Movimientos de una Unidad de otro Sector.

        self._crear_movimientos_excel(
            cantidad=5,
            fecha_creacion=self._fecha_excel(12, 31, 13),
            fecha_cierre=self._fecha_excel(12, 31, 15),
            unidad=self.unidad3,
            pago=self.pago_real3,
        )

        Pago.objects.filter(
            pk=self.pago_real3.pk,
        ).update(
            creditos_usados=5,
        )

        escenarios = [
            (
                "Consulta normal",
                {},
            ),
            (
                "Manipulacion de Unidad del mismo Sector",
                {
                    "unidad_venta": self.unidad2.pk,
                },
            ),
            (
                "Manipulacion de Ciudad, Sector y Unidad",
                {
                    "ciudad": self.ciudad2.pk,
                    "sector": self.sector2.pk,
                    "unidad_venta": self.unidad3.pk,
                },
            ),
        ]

        for nombre, filtros in escenarios:

            with self.subTest(escenario=nombre):

                respuesta = self._solicitar_excel(
                    usuario=self.usuario_unidad,
                    filtros=filtros,
                )

                libro = self._abrir_excel(
                    respuesta
                )

                resumen = libro["Resumen"]

                self.assertEqual(
                    self._obtener_indicador(
                        resumen,
                        "Créditos consumidos",
                    )[1],
                    6,
                )

                movimientos, total = (
                    self._obtener_movimientos(
                        libro["Movimientos diarios"]
                    )
                )

                self.assertEqual(
                    len(movimientos),
                    4,
                )

                self.assertEqual(
                    total[3],
                    6,
                )

                for hoja in libro.worksheets:

                    metadatos = {
                        "Ciudad": self.ciudad1.nombre,
                        "Sector": self.sector1.nombre,
                        "Unidad de Venta": self.unidad1.nombre,
                    }

                    for campo, esperado in (
                        metadatos.items()
                    ):

                        self.assertEqual(
                            self._obtener_indicador(
                                hoja,
                                campo,
                            )[1],
                            esperado,
                        )

                valores = (
                    self._obtener_valores_libro(
                        libro
                    )
                )

                textos = " ".join(
                    valor
                    for valor in valores
                    if isinstance(valor, str)
                )

                for valor in [
                    self.unidad2.nombre,
                    self.unidad3.nombre,
                    self.sector2.nombre,
                    self.ciudad2.nombre,
                    self.pago_real3.codigo_pago,
                ]:

                    self.assertNotIn(
                        valor,
                        textos,
                    )

    # ==========================================
    # EU07 - PERMISOS POR PERFIL
    # ==========================================

    def test_excel_creditos_unidad_permisos(self):

        self._preparar_movimientos_combinados()

        # ======================================
        # PERFILES AUTORIZADOS
        # ======================================

        escenarios = [
            (
                self.admin,
                self.unidad1,
                self.unidad1,
            ),
            (
                self.admin,
                self.unidad3,
                self.unidad3,
            ),
            (
                self.staff,
                self.unidad3,
                self.unidad3,
            ),
            (
                self.usuario_sector,
                self.unidad1,
                self.unidad1,
            ),
            (
                self.usuario_sector,
                self.unidad2,
                self.unidad2,
            ),
            (
                self.usuario_unidad,
                self.unidad1,
                self.unidad1,
            ),
            (
                self.usuario_unidad_inactiva,
                self.unidad2,
                self.unidad2,
            ),
        ]

        for usuario, solicitada, esperada in escenarios:

            with self.subTest(
                usuario=usuario.username,
                unidad=solicitada.nombre,
            ):

                respuesta = self._solicitar_excel(
                    usuario=usuario,
                    filtros={
                        "unidad_venta": solicitada.pk,
                    },
                )

                libro = self._abrir_excel(
                    respuesta
                )

                resumen = libro["Resumen"]

                self.assertEqual(
                    self._obtener_indicador(
                        resumen,
                        "Unidad de Venta",
                    )[1],
                    esperada.nombre,
                )

                self.assertEqual(
                    self._obtener_indicador(
                        resumen,
                        "Estado de la Unidad de Venta",
                    )[1],
                    (
                        "Activa"
                        if esperada.activo
                        else "Inactiva"
                    ),
                )

        # ======================================
        # SECTOR INTENTA CONSULTAR OTRA UNIDAD
        # ======================================

        respuesta = self._solicitar_excel(
            usuario=self.usuario_sector,
            filtros={
                "unidad_venta": self.unidad3.pk,
            },
        )

        self.assertEqual(
            respuesta.status_code,
            200,
        )

        self.assertNotIn(
            "Content-Disposition",
            respuesta.headers,
        )

        self.assertTrue(
            respuesta.context["formulario"].errors
        )

        self.assertIsNone(
            respuesta.context["resultado"]
        )

        # ======================================
        # USUARIO SIN ASIGNACION
        # ======================================

        respuesta = self._solicitar_excel(
            usuario=self.usuario_sin_asignacion,
        )

        self.assertEqual(
            respuesta.status_code,
            403,
        )

        self.assertNotIn(
            "Content-Disposition",
            respuesta.headers,
        )

        # ======================================
        # USUARIO INACTIVO
        # ======================================

        respuesta = self._solicitar_excel(
            usuario=self.usuario_inactivo,
        )

        self.assertIn(
            respuesta.status_code,
            [302, 403],
        )

        self.assertNotIn(
            "Content-Disposition",
            respuesta.headers,
        )

        # ======================================
        # USUARIO NO AUTENTICADO
        # ======================================

        self.client.logout()

        respuesta = self.client.get(
            self.url_creditos_unidad,
            {
                **self.filtros_diciembre,
                "unidad_venta": self.unidad1.pk,
                "formato": "excel",
            },
        )

        self.assertEqual(
            respuesta.status_code,
            302,
        )

        self.assertNotIn(
            "Content-Disposition",
            respuesta.headers,
        )

    # ==========================================
    # EU08 - FILTROS Y PERIODOS SIN MOVIMIENTOS
    # ==========================================

    def test_excel_creditos_unidad_filtros_y_vacio(self):

        # ======================================
        # FILTROS INVALIDOS
        # ======================================

        filtros_invalidos = [
            {
                "periodo": "PERSONALIZADO",
                "fecha_desde": "2026-12-20",
                "fecha_hasta": "2026-12-01",
            },
            {
                "periodo": "INVALIDO",
            },
            {
                "unidad_venta": "",
            },
            {
                "ciudad": self.ciudad2.pk,
                "sector": self.sector1.pk,
            },
            {
                "sector": self.sector2.pk,
                "unidad_venta": self.unidad1.pk,
            },
            {
                "periodo": "PERSONALIZADO",
                "fecha_desde": "2027-01-01",
                "fecha_hasta": "2027-01-31",
            },
        ]

        for filtros in filtros_invalidos:

            with self.subTest(filtros=filtros):

                respuesta = self._solicitar_excel(
                    usuario=self.admin,
                    filtros=filtros,
                )

                self.assertEqual(
                    respuesta.status_code,
                    200,
                )

                self.assertNotIn(
                    "Content-Disposition",
                    respuesta.headers,
                )

                self.assertTrue(
                    respuesta.context["formulario"].errors
                )

                self.assertIsNone(
                    respuesta.context["resultado"]
                )

                self.assertIsNone(
                    respuesta.context["fecha_generacion"]
                )

        # ======================================
        # PERIODO COMPLETAMENTE VACIO
        # ======================================

        respuesta = self._solicitar_excel(
            usuario=self.admin,
        )

        libro = self._abrir_excel(respuesta)

        resumen = libro["Resumen"]

        indicadores = [
            "Créditos consumidos",
            "Reservados iniciales",
            "Reservados finales",
            "Reservados netos",
            "Nuevas reservas",
            "Créditos liberados",
            "Días con movimientos",
            "Días con consumo",
        ]

        for nombre in indicadores:

            with self.subTest(indicador=nombre):

                self.assertEqual(
                    self._obtener_indicador(
                        resumen,
                        nombre,
                    )[1],
                    0,
                )

        hoja = libro["Movimientos diarios"]

        movimientos, total = (
            self._obtener_movimientos(hoja)
        )

        self.assertEqual(
            movimientos,
            [],
        )

        self.assertEqual(
            total,
            (
                "TOTAL DEL PERIODO",
                0, 0, 0, 0, 0,
            ),
        )

        self.assertIsNone(
            hoja.auto_filter.ref
        )

        # ======================================
        # RESERVAS ANTERIORES SIN MOVIMIENTOS
        # ======================================

        self._crear_movimientos_excel(
            cantidad=2,
            fecha_creacion=self._fecha_excel(11, 30, 18),
        )

        Pago.objects.filter(
            pk=self.pago_noviembre.pk,
        ).update(
            creditos_reservados=2,
        )

        respuesta = self._solicitar_excel(
            usuario=self.admin,
        )

        libro = self._abrir_excel(respuesta)

        resumen = libro["Resumen"]

        indicadores = {
            "Créditos consumidos": 0,
            "Reservados iniciales": 2,
            "Reservados finales": 2,
            "Reservados netos": 0,
            "Nuevas reservas": 0,
            "Créditos liberados": 0,
            "Días con movimientos": 0,
            "Días con consumo": 0,
        }

        for nombre, esperado in indicadores.items():

            with self.subTest(indicador=nombre):

                self.assertEqual(
                    self._obtener_indicador(
                        resumen,
                        nombre,
                    )[1],
                    esperado,
                )

        hoja = libro["Movimientos diarios"]

        movimientos, total = (
            self._obtener_movimientos(hoja)
        )

        self.assertEqual(
            movimientos,
            [],
        )

        self.assertEqual(
            total,
            (
                "TOTAL DEL PERIODO",
                2, 0, 0, 0, 2,
            ),
        )

        self.assertIsNone(
            hoja.auto_filter.ref
        )

        # ======================================
        # INTEGRIDAD DE RESERVAS PENDIENTES
        # ======================================

        integridad = libro["Integridad"]

        indicadores_integridad = {
            "Historial completo": "Sí",
            "Movimientos conciliados": "Sí",
            "Atribución financiera válida": "Sí",
            "Diferencia de reservas": 0,
            "Resultado de la revisión": "Correcto",
        }

        for nombre, esperado in (
            indicadores_integridad.items()
        ):

            with self.subTest(indicador=nombre):

                self.assertEqual(
                    self._obtener_indicador(
                        integridad,
                        nombre,
                    )[1],
                    esperado,
                )

        valores = self._obtener_valores_libro(
            libro
        )

        textos = " ".join(
            valor
            for valor in valores
            if isinstance(valor, str)
        )

        self.assertIn(
            "No se registraron movimientos de créditos "
            "durante el periodo seleccionado.",
            textos,
        )

class BotonesExportacionReportesTests(
    DatosReportesMixin,
    TransactionTestCase,
):

    def setUp(self):

        super().setUp()

        self.fijar_reloj_reportes()

        self.preparar_datos_reportes()

        self.client.force_login(self.admin)

        self.url_creditos_sector = reverse(
            "web:reporte_consumo_sector"
        )

        self.url_creditos_unidad = reverse(
            "web:reporte_consumo_unidad"
        )

    def _obtener_formulario_exportacion(
        self,
        respuesta,
    ):

        contenido = respuesta.content.decode(
            respuesta.charset
        )

        self.assertIn(
            'class="m-0"',
            contenido,
        )

        formulario = contenido.split(
            'class="m-0">',
            1,
        )[1].split(
            "</form>",
            1,
        )[0]

        self.assertIn(
            'id="btn-exportar-excel"',
            formulario,
        )

        return formulario

    def _validar_campo_oculto(
        self,
        formulario,
        nombre,
        valor,
    ):

        self.assertInHTML(
            (
                '<input type="hidden" '
                f'name="{nombre}" '
                f'value="{valor}">'
            ),
            formulario,
        )

    def _obtener_escenarios_reportes(self):

        return [
            (
                self.url_pagos_sector,
                {},
            ),
            (
                self.url_creditos_sector,
                {},
            ),
            (
                self.url_creditos_unidad,
                {
                    "unidad_venta": self.unidad1.pk,
                },
            ),
        ]

    # ==========================================
    # BE01 - DISPONIBILIDAD DEL BOTON
    # ==========================================

    def test_boton_excel_en_tres_reportes(self):

        for url, adicionales in (
            self._obtener_escenarios_reportes()
        ):

            with self.subTest(url=url):

                respuesta = self.client.get(
                    url,
                    {
                        **self.filtros_diciembre,
                        **adicionales,
                    },
                )

                self.assertEqual(
                    respuesta.status_code,
                    200,
                )

                self.assertIsNotNone(
                    respuesta.context["resultado"]
                )

                self.assertTemplateUsed(
                    respuesta,
                    "web/reportes/acciones.html",
                )

                self.assertContains(
                    respuesta,
                    'id="btn-exportar-excel"',
                    count=1,
                )

                formulario = (
                    self._obtener_formulario_exportacion(
                        respuesta
                    )
                )

                self._validar_campo_oculto(
                    formulario,
                    "formato",
                    "excel",
                )

    # ==========================================
    # BE02 - CONSERVACION DE FILTROS
    # ==========================================

    def test_boton_excel_conserva_filtros(self):

        escenarios = [
            (
                self.url_pagos_sector,
                {
                    "ciudad": self.ciudad1.pk,
                    "sector": self.sector1.pk,
                    "forma_pago": (
                        Pago.FormaPago.TRANSFERENCIA
                    ),
                },
            ),
            (
                self.url_creditos_sector,
                {
                    "ciudad": self.ciudad1.pk,
                    "sector": self.sector1.pk,
                },
            ),
            (
                self.url_creditos_unidad,
                {
                    "ciudad": self.ciudad1.pk,
                    "sector": self.sector1.pk,
                    "unidad_venta": self.unidad1.pk,
                },
            ),
        ]

        for url, filtros in escenarios:

            with self.subTest(url=url):

                respuesta = self.client.get(
                    url,
                    {
                        **self.filtros_diciembre,
                        **filtros,
                    },
                )

                self.assertEqual(
                    respuesta.status_code,
                    200,
                )

                self.assertIsNotNone(
                    respuesta.context["resultado"]
                )

                formulario = (
                    self._obtener_formulario_exportacion(
                        respuesta
                    )
                )

                for nombre, valor in filtros.items():

                    self._validar_campo_oculto(
                        formulario,
                        nombre,
                        valor,
                    )

        # ======================================
        # UNIDAD DE VENTA CON FILTROS MANIPULADOS
        # ======================================

        self.client.force_login(
            self.usuario_unidad
        )

        respuesta = self.client.get(
            self.url_creditos_unidad,
            {
                **self.filtros_diciembre,
                "ciudad": self.ciudad2.pk,
                "sector": self.sector2.pk,
                "unidad_venta": self.unidad3.pk,
            },
        )

        self.assertEqual(
            respuesta.status_code,
            200,
        )

        self.assertIsNotNone(
            respuesta.context["resultado"]
        )

        formulario = (
            self._obtener_formulario_exportacion(
                respuesta
            )
        )

        filtros_autorizados = {
            "ciudad": self.ciudad1.pk,
            "sector": self.sector1.pk,
            "unidad_venta": self.unidad1.pk,
        }

        for nombre, valor in (
            filtros_autorizados.items()
        ):

            self._validar_campo_oculto(
                formulario,
                nombre,
                valor,
            )

    # ==========================================
    # BE03 - CONSERVACION DE FECHAS EXACTAS
    # ==========================================

    def test_boton_excel_conserva_fechas(self):

        escenarios = [
            (
                {"periodo": "HOY"},
                "2026-12-31",
                "2026-12-31",
            ),
            (
                {"periodo": "SEMANA"},
                "2026-12-28",
                "2027-01-03",
            ),
            (
                {"periodo": "SEMANA_ANTERIOR"},
                "2026-12-21",
                "2026-12-27",
            ),
            (
                {"periodo": "MES"},
                "2026-12-01",
                "2026-12-31",
            ),
            (
                {"periodo": "MES_ANTERIOR"},
                "2026-11-01",
                "2026-11-30",
            ),
            (
                {"periodo": "ANIO"},
                "2026-01-01",
                "2026-12-31",
            ),
            (
                {
                    "periodo": "PERSONALIZADO",
                    "fecha_desde": "2026-12-05",
                    "fecha_hasta": "2026-12-15",
                },
                "2026-12-05",
                "2026-12-15",
            ),
        ]

        for filtros, desde, hasta in escenarios:

            with self.subTest(
                periodo=filtros["periodo"]
            ):

                respuesta = self.client.get(
                    self.url_pagos_sector,
                    filtros,
                )

                self.assertEqual(
                    respuesta.status_code,
                    200,
                )

                self.assertIsNotNone(
                    respuesta.context["resultado"]
                )

                formulario = (
                    self._obtener_formulario_exportacion(
                        respuesta
                    )
                )

                self._validar_campo_oculto(
                    formulario,
                    "periodo",
                    "PERSONALIZADO",
                )

                self._validar_campo_oculto(
                    formulario,
                    "fecha_desde",
                    desde,
                )

                self._validar_campo_oculto(
                    formulario,
                    "fecha_hasta",
                    hasta,
                )

    # ==========================================
    # BE04 - CONSULTAS INVALIDAS
    # ==========================================

    def test_boton_excel_no_aparece_con_errores(self):

        for url, adicionales in (
            self._obtener_escenarios_reportes()
        ):

            with self.subTest(url=url):

                respuesta = self.client.get(
                    url,
                    {
                        "periodo": "PERSONALIZADO",
                        "fecha_desde": "2026-12-20",
                        "fecha_hasta": "2026-12-01",
                        **adicionales,
                    },
                )

                self.assertEqual(
                    respuesta.status_code,
                    200,
                )

                self.assertTrue(
                    respuesta.context["formulario"].errors
                )

                self.assertIsNone(
                    respuesta.context["resultado"]
                )

                self.assertNotContains(
                    respuesta,
                    'id="btn-exportar-excel"',
                )

                self.assertTemplateNotUsed(
                    respuesta,
                    "web/reportes/acciones.html",
                )

        # ======================================
        # CONSULTA SIN UNIDAD SELECCIONADA
        # ======================================

        respuesta = self.client.get(
            self.url_creditos_unidad
        )

        self.assertEqual(
            respuesta.status_code,
            200,
        )

        self.assertIsNone(
            respuesta.context["resultado"]
        )

        self.assertNotContains(
            respuesta,
            'id="btn-exportar-excel"',
        )

    # ==========================================
    # BE05 - CONSULTAS SIN MOVIMIENTOS
    # ==========================================

    def test_boton_excel_en_reportes_vacios(self):

        for url, adicionales in (
            self._obtener_escenarios_reportes()
        ):

            with self.subTest(url=url):

                respuesta = self.client.get(
                    url,
                    {
                        "periodo": "PERSONALIZADO",
                        "fecha_desde": "2026-10-01",
                        "fecha_hasta": "2026-10-31",
                        **adicionales,
                    },
                )

                self.assertEqual(
                    respuesta.status_code,
                    200,
                )

                self.assertFalse(
                    respuesta.context["formulario"].errors
                )

                resultado = respuesta.context[
                    "resultado"
                ]

                self.assertIsNotNone(resultado)

                if url == self.url_pagos_sector:

                    self.assertEqual(
                        resultado["totales"]["total_pagos"],
                        0,
                    )

                else:

                    self.assertEqual(
                        resultado["total_creditos"],
                        0,
                    )

                self.assertTemplateUsed(
                    respuesta,
                    "web/reportes/acciones.html",
                )

                self.assertContains(
                    respuesta,
                    'id="btn-exportar-excel"',
                    count=1,
                )

                formulario = (
                    self._obtener_formulario_exportacion(
                        respuesta
                    )
                )

                self._validar_campo_oculto(
                    formulario,
                    "fecha_desde",
                    "2026-10-01",
                )

                self._validar_campo_oculto(
                    formulario,
                    "fecha_hasta",
                    "2026-10-31",
                )

