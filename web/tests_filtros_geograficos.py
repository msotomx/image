from django.test import TestCase

from web.forms_reportes import ReporteFiltroForm

from web.services.permisos_reportes import (
    REPORTE_PAGOS_SECTOR,
    REPORTE_CONSUMO_SECTOR,
    REPORTE_CONSUMO_UNIDAD,
)

from web.tests_reportes import DatosReportesMixin


class FiltrosGeograficosTests(
    DatosReportesMixin,
    TestCase,
):

    @classmethod
    def setUpTestData(cls):

        cls.preparar_datos_reportes()

    def _obtener_relaciones(
        self,
        usuario,
        reporte=REPORTE_CONSUMO_UNIDAD,
    ):

        formulario = ReporteFiltroForm(
            usuario=usuario,
            reporte=reporte,
        )

        return formulario.relaciones_geograficas

    def _sectores_esperados(self):

        return {
            str(self.sector1.pk): str(self.ciudad1.pk),
            str(self.sector2.pk): str(self.ciudad2.pk),
        }

    def _unidades_esperadas(self):

        return {
            str(self.unidad1.pk): {
                "sector_id": str(self.sector1.pk),
                "ciudad_id": str(self.ciudad1.pk),
            },
            str(self.unidad2.pk): {
                "sector_id": str(self.sector1.pk),
                "ciudad_id": str(self.ciudad1.pk),
            },
            str(self.unidad3.pk): {
                "sector_id": str(self.sector2.pk),
                "ciudad_id": str(self.ciudad2.pk),
            },
        }

    # ==========================================
    # FG01 - ADMINISTRADOR: SECTORES
    # ==========================================

    def test_administrador_relaciones_sectores(self):

        relaciones = self._obtener_relaciones(
            self.admin,
        )

        self.assertEqual(
            relaciones["sectores"],
            self._sectores_esperados(),
        )

    # ==========================================
    # FG02 - ADMINISTRADOR: UNIDADES
    # ==========================================

    def test_administrador_relaciones_unidades(self):

        relaciones = self._obtener_relaciones(
            self.admin,
        )

        self.assertEqual(
            relaciones["unidades"],
            self._unidades_esperadas(),
        )

        # Las unidades inactivas deben permanecer
        # disponibles para consultas historicas.

        self.assertFalse(
            self.unidad2.activo
        )

        self.assertIn(
            str(self.unidad2.pk),
            relaciones["unidades"],
        )

    # ==========================================
    # FG03 - STAFF OPERATIVO
    # ==========================================

    def test_staff_relaciones_globales(self):

        relaciones = self._obtener_relaciones(
            self.staff,
        )

        self.assertEqual(
            relaciones["sectores"],
            self._sectores_esperados(),
        )

        self.assertEqual(
            relaciones["unidades"],
            self._unidades_esperadas(),
        )

    # ==========================================
    # FG04 - USUARIO DE SECTOR
    # ==========================================

    def test_sector_relaciones_autorizadas(self):

        relaciones = self._obtener_relaciones(
            self.usuario_sector,
        )

        unidades = self._unidades_esperadas()

        self.assertEqual(
            relaciones["sectores"],
            {
                str(self.sector1.pk):
                    str(self.ciudad1.pk),
            },
        )

        self.assertEqual(
            relaciones["unidades"],
            {
                str(self.unidad1.pk):
                    unidades[str(self.unidad1.pk)],

                str(self.unidad2.pk):
                    unidades[str(self.unidad2.pk)],
            },
        )

        self.assertNotIn(
            str(self.sector2.pk),
            relaciones["sectores"],
        )

        self.assertNotIn(
            str(self.unidad3.pk),
            relaciones["unidades"],
        )

    # ==========================================
    # FG05 - USUARIO DE UNIDAD DE VENTA
    # ==========================================

    def test_unidad_relaciones_autorizadas(self):

        relaciones = self._obtener_relaciones(
            self.usuario_unidad,
        )

        unidades = self._unidades_esperadas()

        self.assertEqual(
            relaciones["sectores"],
            {
                str(self.sector1.pk):
                    str(self.ciudad1.pk),
            },
        )

        self.assertEqual(
            relaciones["unidades"],
            {
                str(self.unidad1.pk):
                    unidades[str(self.unidad1.pk)],
            },
        )

        self.assertNotIn(
            str(self.unidad2.pk),
            relaciones["unidades"],
        )

        self.assertNotIn(
            str(self.unidad3.pk),
            relaciones["unidades"],
        )

    # ==========================================
    # FG06 - REPORTES SIN FILTRO DE UNIDAD
    # ==========================================

    def test_reportes_sector_sin_relaciones_unidades(
        self,
    ):

        reportes = (
            REPORTE_PAGOS_SECTOR,
            REPORTE_CONSUMO_SECTOR,
        )

        for reporte in reportes:

            with self.subTest(reporte=reporte):

                formulario = ReporteFiltroForm(
                    usuario=self.admin,
                    reporte=reporte,
                )

                self.assertNotIn(
                    "unidad_venta",
                    formulario.fields,
                )

                self.assertEqual(
                    formulario.relaciones_geograficas[
                        "unidades"
                    ],
                    {},
                )

                self.assertEqual(
                    formulario.relaciones_geograficas[
                        "sectores"
                    ],
                    self._sectores_esperados(),
                )
