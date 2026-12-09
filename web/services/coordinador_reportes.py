from django.utils import timezone

from web.services.lectura_consistente import (
    lectura_consistente,
)

from web.services.consulta_balance_creditos import (
    consultar_balance_creditos_sector,
    consultar_movimientos_creditos_unidad,
)

from web.services.consulta_reportes import (
    consultar_reporte_consumo_sector,
)

from web.services.conciliacion_creditos import (
    consultar_conciliacion_creditos,
)


def generar_reporte_creditos_sector(
    *,
    usuario,
    filtros=None,
):
    """
    Genera el reporte integral de créditos por Sector.

    Ejecuta el balance, el consumo diario y la
    conciliación dentro de una misma transacción
    de lectura consistente.

    Comparte un único corte temporal entre los
    servicios que consultan movimientos históricos.

    No modifica registros financieros.
    """

    filtros = dict(filtros or {})

    with lectura_consistente():

        ahora = timezone.now()

        balance_periodo = (
            consultar_balance_creditos_sector(
                usuario=usuario,
                filtros=filtros,
                ahora=ahora,
            )
        )

        resultado = consultar_reporte_consumo_sector(
            usuario=usuario,
            filtros=filtros,
            ahora=ahora,
        )

        conciliacion = consultar_conciliacion_creditos(
            usuario=usuario,
            filtros=filtros,
        )

    return {
        "fecha_generacion": ahora,
        "balance_periodo": balance_periodo,
        "resultado": resultado,
        "conciliacion": conciliacion,
    }


def generar_reporte_creditos_unidad(
    *,
    usuario,
    filtros=None,
):
    """
    Genera el reporte de movimientos de créditos
    por Unidad de Venta dentro de una transacción
    de lectura consistente.

    No modifica registros financieros.
    """

    filtros = dict(filtros or {})

    with lectura_consistente():

        ahora = timezone.now()

        resultado = consultar_movimientos_creditos_unidad(
            usuario=usuario,
            filtros=filtros,
            ahora=ahora,
        )

    return {
        "fecha_generacion": ahora,
        "resultado": resultado,
    }
