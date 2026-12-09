from django.db.models import Count, F, Q
from django.db.models import BigIntegerField
from django.db.models.functions import Cast

from web.models import Pago, PaqueteImagen

from web.services.creditos import (
    expresion_creditos_disponibles,
)

from web.services.permisos_reportes import (
    REPORTE_CONSUMO_SECTOR,
    validar_permiso_reporte,
    obtener_sectores_reportes,
)

def _obtener_pagos_conciliacion(*, sectores):

    return (
        Pago.objects.filter(
            sector_id__in=sectores,
        )
        .annotate(
            paquetes_consumidos=Count(
                "paquetes",
                filter=Q(
                    paquetes__estado_credito=(
                        PaqueteImagen.EstadoCredito.CONSUMIDO
                    ),
                ),
            ),
            paquetes_reservados=Count(
                "paquetes",
                filter=Q(
                    paquetes__estado_credito=(
                        PaqueteImagen.EstadoCredito.RESERVADO
                    ),
                ),
            ),
        )
        .annotate(
            diferencia_consumidos=(
                Cast(
                    F("creditos_usados"),
                    output_field=BigIntegerField(),
                )
                - Cast(
                    F("paquetes_consumidos"),
                    output_field=BigIntegerField(),
                )
            ),
            diferencia_reservados=(
                Cast(
                    F("creditos_reservados"),
                    output_field=BigIntegerField(),
                )
                - Cast(
                    F("paquetes_reservados"),
                    output_field=BigIntegerField(),
                )
            ),
            disponibles=(
                expresion_creditos_disponibles()
            ),
        )
    )


def _crear_incidencia(
    *,
    codigo,
    descripcion,
    cantidad,
    categoria,
):

    return {
        "codigo": codigo,
        "descripcion": descripcion,
        "cantidad": cantidad,
        "categoria": categoria,
    }


def consultar_conciliacion_creditos(
    *,
    usuario,
    filtros=None,
):

    # ======================================
    # PERMISOS Y ALCANCE
    # ======================================

    ambito = validar_permiso_reporte(
        usuario=usuario,
        reporte=REPORTE_CONSUMO_SECTOR,
    )

    filtros = filtros or {}

    sectores = obtener_sectores_reportes(
        ambito=ambito,
    )

    ciudad = filtros.get("ciudad")
    sector = filtros.get("sector")

    if ciudad:
        sectores = sectores.filter(
            ciudad_id=ciudad.pk,
        )

    if sector:
        sectores = sectores.filter(
            pk=sector.pk,
        )

    sectores_ids = list(
        sectores.values_list(
            "pk",
            flat=True,
        )
    )

    # ======================================
    # PAGOS
    # ======================================

    pagos = _obtener_pagos_conciliacion(
        sectores=sectores_ids,
    )

    registros_pagos = list(
        pagos.values(
            "pk",
            "sector_id",
            "paquetes_pagados",
            "creditos_usados",
            "creditos_reservados",
            "pago_consumido",
            "diferencia_consumidos",
            "diferencia_reservados",
            "disponibles",
        )
    )

    total_pagados = 0
    total_consumidos = 0
    total_reservados = 0
    total_disponibles = 0

    pagos_con_diferencias = 0

    c01 = 0
    c02 = 0
    c03 = 0
    c04 = 0

    for pago in registros_pagos:

        total_pagados += pago["paquetes_pagados"]

        total_consumidos += pago["creditos_usados"]

        total_reservados += pago["creditos_reservados"]

        total_disponibles += pago["disponibles"]

        diferencia_consumidos = (
            pago["diferencia_consumidos"] != 0
        )

        diferencia_reservados = (
            pago["diferencia_reservados"] != 0
        )

        saldo_negativo = (
            pago["disponibles"] < 0
        )

        pago_consumido_esperado = (
            pago["creditos_usados"]
            == pago["paquetes_pagados"]
        )

        indicador_incorrecto = (
            pago["pago_consumido"]
            != pago_consumido_esperado
        )

        c01 += int(diferencia_consumidos)
        c02 += int(diferencia_reservados)
        c03 += int(saldo_negativo)
        c04 += int(indicador_incorrecto)

        if (
            diferencia_consumidos
            or diferencia_reservados
            or saldo_negativo
            or indicador_incorrecto
        ):

            pagos_con_diferencias += 1

    # ======================================
    # PAQUETES
    # ======================================

    estados_movimiento = [
        PaqueteImagen.EstadoCredito.RESERVADO,
        PaqueteImagen.EstadoCredito.CONSUMIDO,
        PaqueteImagen.EstadoCredito.LIBERADO,
    ]

    paquetes = PaqueteImagen.objects.filter(
        Q(
            pago__sector_id__in=sectores_ids,
        )
        | Q(
            unidad_venta__sector_id__in=sectores_ids,
        )
    )

    # C05: Sector del Pago diferente
    # al Sector actual de la Unidad de Venta.

    condicion_c05 = (
        Q(pago__isnull=False)
        & ~Q(
            pago__sector_id=F(
                "unidad_venta__sector_id"
            ),
        )
    )

    # C06: Movimiento sin Pago.

    condicion_c06 = Q(
        pago__isnull=True,
        estado_credito__in=estados_movimiento,
    )

    # C07: Consumo sin fecha.

    condicion_c07 = Q(
        estado_credito=(
            PaqueteImagen.EstadoCredito.CONSUMIDO
        ),
        fecha_cierre__isnull=True,
    )

    # C08: Liberación sin fecha.

    condicion_c08 = Q(
        estado_credito=(
            PaqueteImagen.EstadoCredito.LIBERADO
        ),
        fecha_liberacion_credito__isnull=True,
    )

    # C09: Movimientos anteriores
    # a la creación del paquete.

    condicion_c09 = (
        Q(
            fecha_cierre__lt=F("fecha_creacion"),
        )
        | Q(
            fecha_liberacion_credito__lt=F(
                "fecha_creacion"
            ),
        )
    )

    # C10: Reserva anterior al Pago.

    condicion_c10 = Q(
        pago__isnull=False,
        estado_credito__in=estados_movimiento,
        fecha_creacion__lt=F("pago__fecha_pago"),
    )

    resumen_paquetes = paquetes.aggregate(

        c05=Count(
            "pk",
            filter=condicion_c05,
        ),

        c06=Count(
            "pk",
            filter=condicion_c06,
        ),

        c07=Count(
            "pk",
            filter=condicion_c07,
        ),

        c08=Count(
            "pk",
            filter=condicion_c08,
        ),

        c09=Count(
            "pk",
            filter=condicion_c09,
        ),

        c10=Count(
            "pk",
            filter=condicion_c10,
        ),

        paquetes_con_incidencias=Count(
            "pk",
            filter=(
                condicion_c05
                | condicion_c06
                | condicion_c07
                | condicion_c08
                | condicion_c09
                | condicion_c10
            ),
        ),
    )

    # ======================================
    # CATALOGO DE INCIDENCIAS
    # ======================================

    validaciones = [

        (
            "C01",
            "Diferencias en créditos consumidos",
            c01,
            "CONTABLE",
        ),

        (
            "C02",
            "Diferencias en créditos reservados",
            c02,
            "CONTABLE",
        ),

        (
            "C03",
            "Pagos con saldo negativo",
            c03,
            "CONTABLE",
        ),

        (
            "C04",
            "Indicador de Pago consumido incorrecto",
            c04,
            "CONTABLE",
        ),

        (
            "C05",
            "Paquetes con Sector diferente al Pago",
            resumen_paquetes["c05"],
            "CONTABLE",
        ),

        (
            "C06",
            "Paquetes con movimientos sin Pago",
            resumen_paquetes["c06"],
            "CONTABLE",
        ),

        (
            "C07",
            "Créditos consumidos sin fecha de cierre",
            resumen_paquetes["c07"],
            "HISTORICA",
        ),

        (
            "C08",
            "Créditos liberados sin fecha de liberación",
            resumen_paquetes["c08"],
            "HISTORICA",
        ),

        (
            "C09",
            "Movimientos anteriores a la creación",
            resumen_paquetes["c09"],
            "HISTORICA",
        ),

        (
            "C10",
            "Reservas anteriores a la fecha del Pago",
            resumen_paquetes["c10"],
            "HISTORICA",
        ),
    ]

    incidencias = [

        _crear_incidencia(
            codigo=codigo,
            descripcion=descripcion,
            cantidad=cantidad,
            categoria=categoria,
        )

        for (
            codigo,
            descripcion,
            cantidad,
            categoria,
        ) in validaciones

        if cantidad > 0
    ]

    incidencias_contables = [

        incidencia
        for incidencia in incidencias

        if incidencia["categoria"] == "CONTABLE"
    ]

    incidencias_historicas = [

        incidencia
        for incidencia in incidencias

        if incidencia["categoria"] == "HISTORICA"
    ]

    # ======================================
    # RESULTADO
    # ======================================

    return {

        "total_sectores": len(sectores_ids),

        "total_pagos": len(registros_pagos),

        "pagos_con_diferencias": (
            pagos_con_diferencias
        ),

        "pagos_conciliados": (
            len(registros_pagos)
            - pagos_con_diferencias
        ),

        "paquetes_con_incidencias": (
            resumen_paquetes[
                "paquetes_con_incidencias"
            ]
        ),

        "creditos_pagados": total_pagados,

        "creditos_consumidos": total_consumidos,

        "creditos_reservados": total_reservados,

        "creditos_disponibles": total_disponibles,

        "conciliacion_contable": (
            not incidencias_contables
        ),

        "integridad_historica": (
            not incidencias_historicas
        ),

        "conciliado": not incidencias,

        "total_tipos_incidencia": len(incidencias),

        "incidencias_contables": (
            incidencias_contables
        ),

        "incidencias_historicas": (
            incidencias_historicas
        ),

        "incidencias": incidencias,
    }
