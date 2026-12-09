from decimal import Decimal
from django.db.models import (
    Case,
    CharField,
    Count,
    F,
    IntegerField,
    Value,
    When,
)
from django.db.models.functions import TruncDate
from django.utils import timezone
from datetime import timedelta
from django.core.exceptions import PermissionDenied

from web.models import PaqueteImagen
from web.services.consulta_pagos import (
    consultar_pagos,
)
from web.services.consulta_balance_creditos import (
    _obtener_limites_periodo,
)
from web.services.permisos_reportes import (
    REPORTE_PAGOS_SECTOR,
    REPORTE_CONSUMO_SECTOR,
    REPORTE_CONSUMO_UNIDAD,
    validar_permiso_reporte,
    restringir_pagos_reportes,
    restringir_paquetes_reportes,
    obtener_unidades_venta_reportes,
    obtener_sectores_reportes,
)


def _crear_totales_pagos():

    return {
        "total_pagos": 0,
        "creditos_adquiridos": 0,
        "importe_recibido": Decimal("0.00"),
    }


def _acumular_totales_pago(*, totales, pago):

    totales["total_pagos"] += 1

    totales["creditos_adquiridos"] += (
        pago.paquetes_pagados
    )

    totales["importe_recibido"] += (
        pago.importe_pagado
    )


def consultar_reporte_pagos_sector(
    *,
    usuario,
    filtros=None,
):
    """
    Consulta los pagos reales no cancelados,
    agrupados por Sector.

    Aplica las restricciones correspondientes
    al perfil del usuario.

    Retorna el resumen por Sector, el detalle
    de pagos y los totales generales.

    No modifica pagos ni créditos.
    """

    ambito = validar_permiso_reporte(
        usuario=usuario,
        reporte=REPORTE_PAGOS_SECTOR,
    )

    filtros = filtros or {}

    filtros_pagos = {
        "tipo_registro": "REALES",
        "ciudad": filtros.get("ciudad"),
        "sector": filtros.get("sector"),
        "fecha_desde": filtros.get("fecha_desde"),
        "fecha_hasta": filtros.get("fecha_hasta"),
        "forma_pago": filtros.get("forma_pago"),
    }

    pagos = consultar_pagos(
        filtros=filtros_pagos
    )

    pagos = restringir_pagos_reportes(
        pagos=pagos,
        ambito=ambito,
    )

    pagos = pagos.order_by(
        "sector__ciudad__nombre",
        "sector__ciudad_id",
        "sector__nombre",
        "sector_id",
        "fecha_pago",
        "pk",
    )

    sectores = {}

    totales = _crear_totales_pagos()

    for pago in pagos.iterator():

        sector_id = pago.sector_id

        if sector_id not in sectores:

            sectores[sector_id] = {
                "sector_id": sector_id,
                "sector_nombre": pago.sector.nombre,
                "ciudad_id": pago.sector.ciudad_id,
                "ciudad_nombre": (
                    pago.sector.ciudad.nombre
                ),
                "totales": _crear_totales_pagos(),
                "pagos": [],
            }

        grupo = sectores[sector_id]

        grupo["pagos"].append(pago)

        _acumular_totales_pago(
            totales=grupo["totales"],
            pago=pago,
        )

        _acumular_totales_pago(
            totales=totales,
            pago=pago,
        )

    return {
        "sectores": list(sectores.values()),
        "total_sectores": len(sectores),
        "totales": totales,
    }

def _obtener_paquetes_consumidos_reportes(
    *,
    usuario,
    reporte,
    filtros=None,
    ahora=None,
):
    """
    Consulta base de créditos consumidos.

    Para el reporte por Sector utiliza
    la propiedad financiera del Pago.

    Para el reporte por Unidad de Venta
    conserva el ámbito operativo autorizado.

    Incluye todos los orígenes de Pago.
    """

    ambito = validar_permiso_reporte(
        usuario=usuario,
        reporte=reporte,
    )

    filtros = filtros or {}

    paquetes = PaqueteImagen.objects.filter(
        estado_credito=(
            PaqueteImagen.EstadoCredito.CONSUMIDO
        ),
    )

    ciudad = filtros.get("ciudad")
    sector = filtros.get("sector")
    unidad_venta = filtros.get("unidad_venta")

    # ======================================
    # ATRIBUCION FINANCIERA POR SECTOR
    # ======================================

    if reporte == REPORTE_CONSUMO_SECTOR:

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

        paquetes = paquetes.filter(
            pago__sector_id__in=sectores.values("pk"),
        )

    # ======================================
    # ATRIBUCION OPERATIVA POR UNIDAD
    # ======================================

    else:

        paquetes = restringir_paquetes_reportes(
            paquetes=paquetes,
            ambito=ambito,
        )

        if ciudad:

            paquetes = paquetes.filter(
                unidad_venta__sector__ciudad_id=ciudad.pk,
            )

        if sector:

            paquetes = paquetes.filter(
                unidad_venta__sector_id=sector.pk,
            )

        if unidad_venta:

            paquetes = paquetes.filter(
                unidad_venta_id=unidad_venta.pk,
            )

    # ======================================
    # CORTE TEMPORAL FINANCIERO
    # ======================================

    if reporte == REPORTE_CONSUMO_SECTOR:

        if ahora is None:
            ahora = timezone.now()

        inicio, fin = _obtener_limites_periodo(
            fecha_desde=filtros.get("fecha_desde"),
            fecha_hasta=filtros.get("fecha_hasta"),
            ahora=ahora,
        )

        paquetes = paquetes.filter(
            fecha_creacion__lt=fin,
        )

        consumidos_sin_fecha = paquetes.filter(
            fecha_cierre__isnull=True,
        ).count()

        paquetes = paquetes.filter(
            fecha_cierre__gte=inicio,
            fecha_cierre__lt=fin,
        )

        return paquetes, consumidos_sin_fecha

    # ======================================
    # COMPATIBILIDAD CON REPORTE ANTERIOR
    # ======================================

    consumidos_sin_fecha = paquetes.filter(
        fecha_cierre__isnull=True,
    ).count()

    paquetes = paquetes.filter(
        fecha_cierre__isnull=False,
    )

    fecha_desde = filtros.get("fecha_desde")
    fecha_hasta = filtros.get("fecha_hasta")

    if fecha_desde:

        paquetes = paquetes.filter(
            fecha_cierre__date__gte=fecha_desde,
        )

    if fecha_hasta:

        paquetes = paquetes.filter(
            fecha_cierre__date__lte=fecha_hasta,
        )

    return paquetes, consumidos_sin_fecha

def _agrupar_consumo_diario(paquetes):
    """
    Agrupa créditos consumidos por:

    - Ciudad.
    - Sector.
    - Unidad de Venta.
    - Fecha efectiva de consumo.

    Cada PaqueteImagen consumido equivale
    a un crédito.
    """

    return (
        paquetes
        .annotate(
            fecha_consumo=TruncDate(
                "fecha_cierre",
                tzinfo=timezone.get_current_timezone(),
            )
        )
        .values(
            "unidad_venta__sector__ciudad_id",
            "unidad_venta__sector__ciudad__nombre",
            "unidad_venta__sector_id",
            "unidad_venta__sector__nombre",
            "unidad_venta_id",
            "unidad_venta__nombre",
            "fecha_consumo",
        )
        .annotate(
            creditos_consumidos=Count("pk")
        )
        .order_by(
            "unidad_venta__sector__ciudad__nombre",
            "unidad_venta__sector__ciudad_id",
            "unidad_venta__sector__nombre",
            "unidad_venta__sector_id",
            "fecha_consumo",
            "unidad_venta__nombre",
            "unidad_venta_id",
        )
    )

def _agrupar_consumo_financiero_diario(paquetes):
    """
    Agrupa los créditos consumidos por:

    - Ciudad del Sector financiero.
    - Sector propietario del Pago.
    - Unidad de Venta válida.
    - Fecha efectiva de consumo.

    Los movimientos inconsistentes conservan
    su atribución financiera, pero no revelan
    información de Unidades de Venta ajenas.
    """

    return (
        paquetes
        .order_by()
        .annotate(
            fecha_consumo=TruncDate(
                "fecha_cierre",
                tzinfo=timezone.get_current_timezone(),
            ),
            unidad_reporte_id=Case(
                When(
                    unidad_venta__sector_id=F(
                        "pago__sector_id"
                    ),
                    then=F("unidad_venta_id"),
                ),
                default=Value(0),
                output_field=IntegerField(),
            ),
            unidad_reporte_nombre=Case(
                When(
                    unidad_venta__sector_id=F(
                        "pago__sector_id"
                    ),
                    then=F("unidad_venta__nombre"),
                ),
                default=Value(
                    "Consumo sin atribución operativa válida"
                ),
                output_field=CharField(),
            ),
        )
        .values(
            "pago__sector__ciudad_id",
            "pago__sector__ciudad__nombre",
            "pago__sector_id",
            "pago__sector__nombre",
            "unidad_reporte_id",
            "unidad_reporte_nombre",
            "fecha_consumo",
        )
        .annotate(
            creditos_consumidos=Count("pk"),
        )
        .order_by(
            "pago__sector__ciudad__nombre",
            "pago__sector__ciudad_id",
            "pago__sector__nombre",
            "pago__sector_id",
            "fecha_consumo",
            "unidad_reporte_nombre",
            "unidad_reporte_id",
        )
    )

def consultar_reporte_consumo_sector(
    *,
    usuario,
    filtros=None,
    ahora=None,
):
    """
    Reporte financiero de créditos consumidos
    por Sector.

    Presenta consumo diario, subtotales,
    acumulados por Unidad de Venta y movimientos
    sin atribución operativa válida.
    """
    paquetes, consumidos_sin_fecha = (
        _obtener_paquetes_consumidos_reportes(
            usuario=usuario,
            reporte=REPORTE_CONSUMO_SECTOR,
            filtros=filtros,
            ahora=ahora,
        )
    )

    registros = _agrupar_consumo_financiero_diario(
        paquetes,
    )

    sectores = {}

    unidades_con_consumo = set()

    total_creditos = 0

    creditos_sin_atribucion_operativa = 0

    for registro in registros.iterator():

        sector_id = registro[
            "pago__sector_id"
        ]

        unidad_id = registro[
            "unidad_reporte_id"
        ]

        unidad_nombre = registro[
            "unidad_reporte_nombre"
        ]

        fecha = registro[
            "fecha_consumo"
        ]

        creditos = registro[
            "creditos_consumidos"
        ]

        atribucion_valida = unidad_id != 0

        if sector_id not in sectores:

            sectores[sector_id] = {
                "sector_id": sector_id,
                "sector_nombre": registro[
                    "pago__sector__nombre"
                ],
                "ciudad_id": registro[
                    "pago__sector__ciudad_id"
                ],
                "ciudad_nombre": registro[
                    "pago__sector__ciudad__nombre"
                ],
                "total_creditos": 0,
                "creditos_sin_atribucion_operativa": 0,
                "dias": {},
                "unidades": {},
            }

        grupo = sectores[sector_id]

        # ======================================
        # AGRUPACION POR FECHA
        # ======================================

        if fecha not in grupo["dias"]:

            grupo["dias"][fecha] = {
                "fecha": fecha,
                "total_creditos": 0,
                "unidades": [],
            }

        dia = grupo["dias"][fecha]

        dia["unidades"].append({
            "unidad_venta_id": unidad_id,
            "unidad_venta_nombre": unidad_nombre,
            "creditos_consumidos": creditos,
            "atribucion_valida": atribucion_valida,
        })

        dia["total_creditos"] += creditos

        # ======================================
        # ACUMULADO POR UNIDAD
        # ======================================

        if unidad_id not in grupo["unidades"]:

            grupo["unidades"][unidad_id] = {
                "unidad_venta_id": unidad_id,
                "unidad_venta_nombre": unidad_nombre,
                "creditos_consumidos": 0,
                "atribucion_valida": atribucion_valida,
            }

        grupo["unidades"][unidad_id][
            "creditos_consumidos"
        ] += creditos

        # ======================================
        # TOTALES FINANCIEROS
        # ======================================

        grupo["total_creditos"] += creditos

        total_creditos += creditos

        if atribucion_valida:

            unidades_con_consumo.add(unidad_id)

        else:

            grupo[
                "creditos_sin_atribucion_operativa"
            ] += creditos

            creditos_sin_atribucion_operativa += (
                creditos
            )

    # ======================================
    # PREPARAR RESULTADOS
    # ======================================

    resultado_sectores = []

    for grupo in sectores.values():

        grupo["total_dias"] = len(
            grupo["dias"]
        )

        grupo["total_unidades"] = sum(
            1
            for unidad in grupo["unidades"].values()
            if unidad["atribucion_valida"]
        )

        grupo["dias"] = list(
            grupo["dias"].values()
        )

        grupo["unidades"] = sorted(
            grupo["unidades"].values(),
            key=lambda unidad: (
                not unidad["atribucion_valida"],
                -unidad["creditos_consumidos"],
                unidad["unidad_venta_nombre"],
                unidad["unidad_venta_id"],
            ),
        )

        resultado_sectores.append(grupo)

    return {
        "sectores": resultado_sectores,
        "total_sectores": len(resultado_sectores),
        "total_unidades": len(unidades_con_consumo),
        "total_creditos": total_creditos,
        "consumidos_sin_fecha": consumidos_sin_fecha,
        "creditos_sin_atribucion_operativa": (
            creditos_sin_atribucion_operativa
        ),
    }

def consultar_reporte_consumo_unidad(
    *,
    usuario,
    filtros=None,
):
    """
    Reporte de consumo diario de una Unidad de Venta.

    Incluye fechas sin consumo y acumulado progresivo.
    """

    ambito = validar_permiso_reporte(
        usuario=usuario,
        reporte=REPORTE_CONSUMO_UNIDAD,
    )

    filtros = dict(filtros or {})

    unidad_venta = filtros.get("unidad_venta")

    unidades_autorizadas = (
        obtener_unidades_venta_reportes(
            ambito=ambito,
        )
    )

    if (
        unidad_venta is None
        and ambito.perfil == "UNIDAD_VENTA"
    ):
        unidad_venta = unidades_autorizadas.first()

    if unidad_venta is None:
        raise ValueError(
            "Debe seleccionar una Unidad de Venta."
        )

    unidad = unidades_autorizadas.filter(
        pk=unidad_venta.pk,
    ).first()

    if unidad is None:
        raise PermissionDenied(
            "No tiene permiso para consultar "
            "esta Unidad de Venta."
        )

    fecha_desde = filtros.get("fecha_desde")
    fecha_hasta = filtros.get("fecha_hasta")

    if fecha_desde is None or fecha_hasta is None:
        raise ValueError(
            "Debe indicar el periodo del reporte."
        )

    if fecha_desde > fecha_hasta:
        raise ValueError(
            "El periodo seleccionado no es válido."
        )

    ciudad = filtros.get("ciudad")
    sector = filtros.get("sector")

    if ciudad and unidad.sector.ciudad_id != ciudad.pk:
        raise ValueError(
            "La Unidad de Venta no pertenece "
            "a la Ciudad seleccionada."
        )

    if sector and unidad.sector_id != sector.pk:
        raise ValueError(
            "La Unidad de Venta no pertenece "
            "al Sector seleccionado."
        )

    filtros["unidad_venta"] = unidad

    # Reutilizar la consulta común de consumo.
    paquetes, consumidos_sin_fecha = (
        _obtener_paquetes_consumidos_reportes(
            usuario=usuario,
            reporte=REPORTE_CONSUMO_UNIDAD,
            filtros=filtros,
        )
    )

    registros = _agrupar_consumo_diario(
        paquetes
    )

    consumo_por_fecha = {
        registro["fecha_consumo"]:
            registro["creditos_consumidos"]
        for registro in registros.iterator()
    }

    dias = []

    total_creditos = 0
    dias_con_consumo = 0

    fecha = fecha_desde

    while fecha <= fecha_hasta:

        creditos = consumo_por_fecha.get(
            fecha,
            0,
        )

        total_creditos += creditos

        if creditos > 0:
            dias_con_consumo += 1

        dias.append({
            "fecha": fecha,
            "creditos_consumidos": creditos,
            "acumulado": total_creditos,
        })

        if fecha == fecha_hasta:
            break

        fecha += timedelta(days=1)

    total_dias = len(dias)

    return {
        "unidad_venta_id": unidad.pk,
        "unidad_venta_nombre": unidad.nombre,
        "sector_id": unidad.sector_id,
        "sector_nombre": unidad.sector.nombre,
        "ciudad_id": unidad.sector.ciudad_id,
        "ciudad_nombre": unidad.sector.ciudad.nombre,
        "fecha_desde": fecha_desde,
        "fecha_hasta": fecha_hasta,
        "total_creditos": total_creditos,
        "total_dias": total_dias,
        "dias_con_consumo": dias_con_consumo,
        "dias_sin_consumo": (
            total_dias - dias_con_consumo
        ),
        "consumidos_sin_fecha": consumidos_sin_fecha,
        "dias": dias,
    }
