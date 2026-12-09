from datetime import date
from unittest.mock import patch

from django.test import SimpleTestCase

from web.forms_comunes import PeriodoFiltroForm


class PeriodosAnterioresTests(SimpleTestCase):

    def _validar_periodo(
        self,
        *,
        hoy,
        periodo,
        fecha_desde,
        fecha_hasta,
    ):

        with patch(
            "web.forms_comunes.timezone.localdate",
            return_value=hoy,
        ):

            formulario = PeriodoFiltroForm(
                data={
                    "periodo": periodo,
                }
            )

            self.assertTrue(
                formulario.is_valid(),
                formulario.errors.as_json(),
            )

            datos = formulario.cleaned_data

            self.assertEqual(
                datos["periodo"],
                periodo,
            )

            self.assertEqual(
                datos["fecha_desde"],
                fecha_desde,
            )

            self.assertEqual(
                datos["fecha_hasta"],
                fecha_hasta,
            )

    # ==========================================
    # FP01 - SEMANA ANTERIOR
    # ==========================================

    def test_semana_anterior(self):

        # Validar todos los dias de la semana actual.

        for dia in range(7, 14):

            with self.subTest(dia=dia):

                self._validar_periodo(
                    hoy=date(2026, 12, dia),
                    periodo="SEMANA_ANTERIOR",
                    fecha_desde=date(2026, 11, 30),
                    fecha_hasta=date(2026, 12, 6),
                )

    # ==========================================
    # FP02 - SEMANA ANTERIOR CAMBIO DE ANIO
    # ==========================================

    def test_semana_anterior_cambio_anio(self):

        escenarios = [
            (
                date(2027, 1, 1),
                date(2026, 12, 21),
                date(2026, 12, 27),
            ),
            (
                date(2027, 1, 4),
                date(2026, 12, 28),
                date(2027, 1, 3),
            ),
        ]

        for hoy, desde, hasta in escenarios:

            with self.subTest(hoy=hoy):

                self._validar_periodo(
                    hoy=hoy,
                    periodo="SEMANA_ANTERIOR",
                    fecha_desde=desde,
                    fecha_hasta=hasta,
                )

    # ==========================================
    # FP03 - MES ANTERIOR
    # ==========================================

    def test_mes_anterior(self):

        escenarios = [
            (
                date(2026, 12, 1),
                date(2026, 11, 1),
                date(2026, 11, 30),
            ),
            (
                date(2026, 12, 9),
                date(2026, 11, 1),
                date(2026, 11, 30),
            ),
            (
                date(2026, 12, 31),
                date(2026, 11, 1),
                date(2026, 11, 30),
            ),
            (
                date(2026, 8, 15),
                date(2026, 7, 1),
                date(2026, 7, 31),
            ),
        ]

        for hoy, desde, hasta in escenarios:

            with self.subTest(hoy=hoy):

                self._validar_periodo(
                    hoy=hoy,
                    periodo="MES_ANTERIOR",
                    fecha_desde=desde,
                    fecha_hasta=hasta,
                )

    # ==========================================
    # FP04 - MES ANTERIOR CAMBIO DE ANIO
    # ==========================================

    def test_mes_anterior_cambio_anio(self):

        self._validar_periodo(
            hoy=date(2027, 1, 1),
            periodo="MES_ANTERIOR",
            fecha_desde=date(2026, 12, 1),
            fecha_hasta=date(2026, 12, 31),
        )

    # ==========================================
    # FP05 - FEBRERO BISIESTO
    # ==========================================

    def test_mes_anterior_anio_bisiesto(self):

        self._validar_periodo(
            hoy=date(2028, 3, 1),
            periodo="MES_ANTERIOR",
            fecha_desde=date(2028, 2, 1),
            fecha_hasta=date(2028, 2, 29),
        )

    # ==========================================
    # FP06 - FEBRERO NO BISIESTO
    # ==========================================

    def test_mes_anterior_anio_no_bisiesto(self):

        self._validar_periodo(
            hoy=date(2027, 3, 1),
            periodo="MES_ANTERIOR",
            fecha_desde=date(2027, 2, 1),
            fecha_hasta=date(2027, 2, 28),
        )
