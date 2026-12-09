from django.db.models import (
    Count,
    Sum,
    Q,
    F,
    IntegerField,
)

from web.models import (
    Pago,
    PaqueteImagen,
)

from web.services.creditos import (
    expresion_creditos_disponibles,
)

from web.services.permisos_reportes import (
    REPORTE_CONSUMO_SECTOR,
    REPORTE_CONSUMO_UNIDAD,
    validar_permiso_reporte,
    obtener_sectores_reportes,
    obtener_unidades_venta_reportes,
    restringir_paquetes_reportes,
)


def _crear_balance():

    return {
        "creditos_pagados": 0,
        "creditos_consumidos": 0,
        "creditos_reservados": 0,
        "creditos_comprometidos": 0,
        "creditos_disponibles": 0,
    }


def _crear_distribucion():

    return {
        "creditos_consumidos": 0,
        "creditos_reservados": 0,
        "creditos_comprometidos": 0,
    }


def _obtener_distribucion_unidades(
    *,
    ambito,
    unidades,
):
    """
    Obtiene la distribución actual de créditos
    de las Unidades de Venta autorizadas.

    No aplica filtros por fecha.
    """

    paquetes = restringir_paquetes_reportes(
        paquetes=PaqueteImagen.objects.all(),
        ambito=ambito,
    )

    paquetes = paquetes.filter(
        unidad_venta_id__in=unidades.values("pk"),
        pago__sector_id=F("unidad_venta__sector_id"),
        estado_credito__in=[
            PaqueteImagen.EstadoCredito.CONSUMIDO,
            PaqueteImagen.EstadoCredito.RESERVADO,
        ],
    )

    registros = (
        paquetes
        .order_by()
        .values("unidad_venta_id")
        .annotate(
            creditos_consumidos=Count(
                "pk",
                filter=Q(
                    estado_credito=(
                        PaqueteImagen.EstadoCredito.CONSUMIDO
                    )
                ),
            ),
            creditos_reservados=Count(
                "pk",
                filter=Q(
                    estado_credito=(
                        PaqueteImagen.EstadoCredito.RESERVADO
                    )
                ),
            ),
        )
    )

    distribucion = {}

    for registro in registros:

        consumidos = registro["creditos_consumidos"]
        reservados = registro["creditos_reservados"]

        distribucion[registro["unidad_venta_id"]] = {
            "creditos_consumidos": consumidos,
            "creditos_reservados": reservados,
            "creditos_comprometidos": (
                consumidos + reservados
            ),
        }

    return distribucion

def _obtener_distribucion_sin_atribucion(
    *,
    sectores,
):
    """
    Identifica créditos consumidos y reservados
    cuyo Pago pertenece a un Sector autorizado,
    pero cuya Unidad de Venta pertenece a otro.

    No devuelve identificadores ni nombres
    de Unidades de Venta ajenas.
    """

    registros = (
        PaqueteImagen.objects
        .filter(
            pago__sector_id__in=sectores.values("pk"),
            estado_credito__in=[
                PaqueteImagen.EstadoCredito.CONSUMIDO,
                PaqueteImagen.EstadoCredito.RESERVADO,
            ],
        )
        .exclude(
            unidad_venta__sector_id=F(
                "pago__sector_id"
            ),
        )
        .order_by()
        .values("pago__sector_id")
        .annotate(
            creditos_consumidos=Count(
                "pk",
                filter=Q(
                    estado_credito=(
                        PaqueteImagen.EstadoCredito.CONSUMIDO
                    ),
                ),
            ),
            creditos_reservados=Count(
                "pk",
                filter=Q(
                    estado_credito=(
                        PaqueteImagen.EstadoCredito.RESERVADO
                    ),
                ),
            ),
        )
    )

    resultado = {}

    for registro in registros:

        consumidos = registro["creditos_consumidos"]
        reservados = registro["creditos_reservados"]

        resultado[registro["pago__sector_id"]] = {
            "creditos_consumidos": consumidos,
            "creditos_reservados": reservados,
            "creditos_comprometidos": (
                consumidos + reservados
            ),
        }

    return resultado

def consultar_distribucion_creditos_sector(
    *,
    usuario,
    filtros=None,
):
    """
    Situación actual de créditos por Sector.

    Incluye:
    - Balance operativo.
    - Distribución por Unidad de Venta.
    - Conciliación de consumidos y reservados.

    No aplica filtros por fecha.
    """

    ambito = validar_permiso_reporte(
        usuario=usuario,
        reporte=REPORTE_CONSUMO_SECTOR,
    )

    filtros = filtros or {}

    ciudad = filtros.get("ciudad")
    sector = filtros.get("sector")

    # ==========================================
    # SECTORES AUTORIZADOS
    # ==========================================

    sectores = obtener_sectores_reportes(
        ambito=ambito,
    )

    if ciudad:

        sectores = sectores.filter(
            ciudad_id=ciudad.pk,
        )

    if sector:

        sectores = sectores.filter(
            pk=sector.pk,
        )

    sectores = sectores.order_by(
        "ciudad__nombre",
        "ciudad_id",
        "nombre",
        "pk",
    )

    # ==========================================
    # BALANCE OPERATIVO POR SECTOR
    # ==========================================

    registros_pagos = (
        Pago.objects
        .filter(
            sector_id__in=sectores.values("pk"),
        )
        .order_by()
        .values("sector_id")
        .annotate(
            total_pagados=Sum(
                "paquetes_pagados",
                default=0,
            ),
            total_consumidos=Sum(
                "creditos_usados",
                default=0,
            ),
            total_reservados=Sum(
                "creditos_reservados",
                default=0,
            ),
            total_disponibles=Sum(
                expresion_creditos_disponibles(),
                output_field=IntegerField(),
                default=0,
            ),
        )
    )

    balances = {}

    for registro in registros_pagos:

        balance = _crear_balance()

        balance.update({
            "creditos_pagados": (
                registro["total_pagados"]
            ),
            "creditos_consumidos": (
                registro["total_consumidos"]
            ),
            "creditos_reservados": (
                registro["total_reservados"]
            ),
            "creditos_disponibles": (
                registro["total_disponibles"]
            ),
        })

        balance["creditos_comprometidos"] = (
            balance["creditos_consumidos"]
            + balance["creditos_reservados"]
        )

        balances[registro["sector_id"]] = balance

    # ==========================================
    # UNIDADES DE VENTA AUTORIZADAS
    # ==========================================

    unidades = obtener_unidades_venta_reportes(
        ambito=ambito,
    ).filter(
        sector_id__in=sectores.values("pk"),
    )

    unidades = unidades.order_by(
        "sector_id",
        "nombre",
        "pk",
    )

    distribucion = _obtener_distribucion_unidades(
        ambito=ambito,
        unidades=unidades,
    )

    distribucion_sin_atribucion = (
        _obtener_distribucion_sin_atribucion(
            sectores=sectores,
        )
    )

    # ==========================================
    # PREPARAR RESULTADOS POR SECTOR
    # ==========================================

    resultado_sectores = {}

    for registro in sectores:

        resultado_sectores[registro.pk] = {
            "sector_id": registro.pk,
            "sector_nombre": registro.nombre,
            "ciudad_id": registro.ciudad_id,
            "ciudad_nombre": registro.ciudad.nombre,
            "balance": balances.get(
                registro.pk,
                _crear_balance(),
            ),
            "distribucion": _crear_distribucion(),
            "sin_atribucion_operativa": (
                distribucion_sin_atribucion.get(
                    registro.pk,
                    _crear_distribucion(),
                )
            ),
            "unidades": [],
            "total_unidades": 0,
        }

    # ==========================================
    # DISTRIBUCION POR UNIDAD DE VENTA
    # ==========================================

    for unidad in unidades:

        creditos = distribucion.get(
            unidad.pk,
            _crear_distribucion(),
        )

        grupo = resultado_sectores[unidad.sector_id]

        grupo["unidades"].append({
            "unidad_venta_id": unidad.pk,
            "unidad_venta_nombre": unidad.nombre,
            "activa": unidad.activo,
            **creditos,
        })

        grupo["total_unidades"] += 1

        for campo in creditos:

            grupo["distribucion"][campo] += (
                creditos[campo]
            )

    # ==========================================
    # CONCILIACION Y TOTALES GENERALES
    # ==========================================

    totales_balance = _crear_balance()

    totales_distribucion = _crear_distribucion()

    totales_sin_atribucion = _crear_distribucion()

    total_unidades = 0

    sectores_con_diferencias = 0

    sectores_sin_atribucion_valida = 0

    for grupo in resultado_sectores.values():

        balance = grupo["balance"]

        distribucion_sector = grupo["distribucion"]

        sin_atribucion = grupo[
            "sin_atribucion_operativa"
        ]

        # Distribución financiera completa.

        distribucion_financiera = {
            campo: (
                distribucion_sector[campo]
                + sin_atribucion[campo]
            )
            for campo in distribucion_sector
        }

        grupo["distribucion_financiera"] = (
            distribucion_financiera
        )

        # Comparar los contadores del Pago
        # contra todos sus paquetes.

        diferencia_consumidos = (
            balance["creditos_consumidos"]
            - distribucion_financiera[
                "creditos_consumidos"
            ]
        )

        diferencia_reservados = (
            balance["creditos_reservados"]
            - distribucion_financiera[
                "creditos_reservados"
            ]
        )

        conciliacion_contable = (
            diferencia_consumidos == 0
            and diferencia_reservados == 0
        )

        atribucion_valida = (
            sin_atribucion[
                "creditos_comprometidos"
            ] == 0
        )

        conciliado = (
            conciliacion_contable
            and atribucion_valida
        )

        grupo["conciliacion"] = {
            "conciliado": conciliado,

            "conciliacion_contable": (
                conciliacion_contable
            ),

            "atribucion_valida": (
                atribucion_valida
            ),

            "diferencia_consumidos": (
                diferencia_consumidos
            ),

            "diferencia_reservados": (
                diferencia_reservados
            ),
        }

        if not conciliado:

            sectores_con_diferencias += 1

        if not atribucion_valida:

            sectores_sin_atribucion_valida += 1

        for campo in totales_balance:

            totales_balance[campo] += (
                balance[campo]
            )

        for campo in totales_distribucion:

            totales_distribucion[campo] += (
                distribucion_sector[campo]
            )

            totales_sin_atribucion[campo] += (
                sin_atribucion[campo]
            )

        total_unidades += grupo["total_unidades"]

    totales_distribucion_financiera = {
        campo: (
            totales_distribucion[campo]
            + totales_sin_atribucion[campo]
        )
        for campo in totales_distribucion
    }

    return {
        "sectores": list(
            resultado_sectores.values()
        ),

        "total_sectores": len(resultado_sectores),

        "total_unidades": total_unidades,

        "balance": totales_balance,

        "distribucion": totales_distribucion,

        "distribucion_financiera": (
            totales_distribucion_financiera
        ),

        "sin_atribucion_operativa": (
            totales_sin_atribucion
        ),

        "sectores_con_diferencias": (
            sectores_con_diferencias
        ),

        "sectores_sin_atribucion_valida": (
            sectores_sin_atribucion_valida
        ),

        "conciliado": (
            sectores_con_diferencias == 0
        ),
    }

def consultar_distribucion_creditos_unidad(
    *,
    usuario,
    unidad_venta,
):
    """
    Situación actual de créditos de una
    Unidad de Venta autorizada.

    No expone el saldo general del Sector.
    """

    from django.core.exceptions import PermissionDenied

    ambito = validar_permiso_reporte(
        usuario=usuario,
        reporte=REPORTE_CONSUMO_UNIDAD,
    )

    unidades = obtener_unidades_venta_reportes(
        ambito=ambito,
    ).filter(
        pk=unidad_venta.pk,
    )

    unidad = unidades.first()

    if unidad is None:

        raise PermissionDenied(
            "No tiene permiso para consultar "
            "esta Unidad de Venta."
        )

    distribucion = _obtener_distribucion_unidades(
        ambito=ambito,
        unidades=unidades,
    )

    creditos = distribucion.get(
        unidad.pk,
        _crear_distribucion(),
    )

    return {
        "unidad_venta_id": unidad.pk,
        "unidad_venta_nombre": unidad.nombre,
        "sector_id": unidad.sector_id,
        "sector_nombre": unidad.sector.nombre,
        "activa": unidad.activo,
        **creditos,
    }
