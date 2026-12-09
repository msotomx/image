from datetime import datetime, time, timedelta

from django.db.models import (
    Count,
    F,
    Q,
    Sum,
)
from django.utils import timezone
from collections import defaultdict
from django.core.exceptions import PermissionDenied
from django.db.models.functions import TruncDate

from web.models import (
    Pago,
    PaqueteImagen,
)

from web.services.permisos_reportes import (
    REPORTE_CONSUMO_SECTOR,
    REPORTE_CONSUMO_UNIDAD,
    validar_permiso_reporte,
    obtener_sectores_reportes,
    obtener_unidades_venta_reportes,
)


def _obtener_limites_periodo(
    *,
    fecha_desde,
    fecha_hasta,
    ahora,
):
    """
    Utiliza límites exclusivos superiores
    en la zona horaria del sistema.
    """

    if fecha_desde is None or fecha_hasta is None:
        raise ValueError(
            "Debe indicar el periodo del reporte."
        )

    if fecha_desde > fecha_hasta:
        raise ValueError(
            "El periodo seleccionado no es válido."
        )

    zona = timezone.get_current_timezone()

    inicio = timezone.make_aware(
        datetime.combine(
            fecha_desde,
            time.min,
        ),
        zona,
    )

    fin = timezone.make_aware(
        datetime.combine(
            fecha_hasta + timedelta(days=1),
            time.min,
        ),
        zona,
    )

    if inicio > ahora:
        raise ValueError(
            "El periodo no puede comenzar "
            "en una fecha futura."
        )

    corte_final = min(fin, ahora)

    return inicio, corte_final


def _condicion_reservados(corte):
    """
    Identifica paquetes que estaban reservados
    inmediatamente antes del corte.

    Excluye liberaciones y consumos cuya fecha
    no puede determinarse.
    """

    return (
        Q(fecha_creacion__lt=corte)
        & (
            Q(
                estado_credito=(
                    PaqueteImagen.EstadoCredito.RESERVADO
                ),
            )
            |
            Q(
                estado_credito=(
                    PaqueteImagen.EstadoCredito.CONSUMIDO
                ),
                fecha_cierre__gte=corte,
            )
            |
            Q(
                estado_credito=(
                    PaqueteImagen.EstadoCredito.LIBERADO
                ),
                fecha_liberacion_credito__gte=corte,
            )
        )
    )


def _condicion_incertidumbre(corte):

    return (
        Q(fecha_creacion__lt=corte)
        & (
            Q(
                estado_credito=(
                    PaqueteImagen.EstadoCredito.LIBERADO
                ),
                fecha_liberacion_credito__isnull=True,
            )
            |
            Q(
                estado_credito=(
                    PaqueteImagen.EstadoCredito.CONSUMIDO
                ),
                fecha_cierre__isnull=True,
            )
        )
    )


def _crear_movimientos():

    return {
        "consumidos_previos": 0,
        "consumidos_periodo": 0,
        "reservados_iniciales": 0,
        "reservados_finales": 0,
        "inciertos_inicio": 0,
        "inciertos_fin": 0,
        "consumidos_sin_fecha": 0,
    }


def _calcular_balance(
    *,
    pagos_previos,
    pagos_periodo,
    movimientos,
):

    consumidos_previos = movimientos[
        "consumidos_previos"
    ]

    consumidos_periodo = movimientos[
        "consumidos_periodo"
    ]

    reservados_iniciales = movimientos[
        "reservados_iniciales"
    ]

    reservados_finales = movimientos[
        "reservados_finales"
    ]

    reservados_netos = (
        reservados_finales
        - reservados_iniciales
    )

    disponibles_previos = (
        pagos_previos
        - consumidos_previos
        - reservados_iniciales
    )

    disponibles_finales = (
        disponibles_previos
        + pagos_periodo
        - consumidos_periodo
        - reservados_netos
    )

    inciertos_inicio = movimientos[
        "inciertos_inicio"
    ]

    inciertos_fin = movimientos[
        "inciertos_fin"
    ]

    consumidos_sin_fecha = movimientos[
        "consumidos_sin_fecha"
    ]

    return {
        "creditos_disponibles_previos": (
            disponibles_previos
            if inciertos_inicio == 0
            else None
        ),

        "creditos_pagados": pagos_periodo,

        "creditos_consumidos": (
            consumidos_periodo
            if consumidos_sin_fecha == 0
            else None
        ),

        "creditos_reservados_iniciales": (
            reservados_iniciales
            if inciertos_inicio == 0
            else None
        ),

        "creditos_reservados_finales": (
            reservados_finales
            if inciertos_fin == 0
            else None
        ),

        "creditos_reservados": (
            reservados_netos
            if inciertos_inicio == 0
            and inciertos_fin == 0
            else None
        ),

        "creditos_disponibles_finales": (
            disponibles_finales
            if inciertos_fin == 0
            else None
        ),

        "disponibles_previos_minimo": (
            disponibles_previos
            - inciertos_inicio
        ),

        "disponibles_previos_maximo": (
            disponibles_previos
        ),

        "disponibles_finales_minimo": (
            disponibles_finales
            - inciertos_fin
        ),

        "disponibles_finales_maximo": (
            disponibles_finales
        ),

        "inciertos_inicio": inciertos_inicio,

        "inciertos_fin": inciertos_fin,

        "consumidos_sin_fecha": (
            consumidos_sin_fecha
        ),

        "balance_exacto": (
            inciertos_inicio == 0
            and inciertos_fin == 0
            and consumidos_sin_fecha == 0
        ),
    }


def consultar_balance_creditos_sector(
    *,
    usuario,
    filtros=None,
    ahora=None,
):

    ambito = validar_permiso_reporte(
        usuario=usuario,
        reporte=REPORTE_CONSUMO_SECTOR,
    )

    filtros = filtros or {}

    if ahora is None:
        ahora = timezone.now()

    inicio, fin = _obtener_limites_periodo(
        fecha_desde=filtros.get("fecha_desde"),
        fecha_hasta=filtros.get("fecha_hasta"),
        ahora=ahora,
    )

    ciudad = filtros.get("ciudad")
    sector = filtros.get("sector")

    # ======================================
    # SECTORES AUTORIZADOS
    # ======================================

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

    # ======================================
    # PAGOS ANTERIORES Y DEL PERIODO
    # ======================================

    registros_pagos = (
        Pago.objects
        .filter(
            sector_id__in=sectores.values("pk"),
            fecha_pago__lt=fin,
        )
        .order_by()
        .values("sector_id")
        .annotate(
            pagos_previos=Sum(
                "paquetes_pagados",
                filter=Q(
                    fecha_pago__lt=inicio,
                ),
                default=0,
            ),
            pagos_periodo=Sum(
                "paquetes_pagados",
                filter=Q(
                    fecha_pago__gte=inicio,
                    fecha_pago__lt=fin,
                ),
                default=0,
            ),
        )
    )

    pagos_por_sector = {
        registro["sector_id"]: registro
        for registro in registros_pagos
    }

    # ======================================
    # UNIDADES AUTORIZADAS
    # ======================================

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

    # ======================================
    # MOVIMIENTOS HISTORICOS
    # ======================================

    paquetes = PaqueteImagen.objects.filter(
        pago__sector_id__in=sectores.values("pk"),
        fecha_creacion__lt=fin,
        estado_credito__in=[
            PaqueteImagen.EstadoCredito.RESERVADO,
            PaqueteImagen.EstadoCredito.CONSUMIDO,
            PaqueteImagen.EstadoCredito.LIBERADO,
        ],
    )

    consumido = Q(
        estado_credito=(
            PaqueteImagen.EstadoCredito.CONSUMIDO
        ),
    )

    registros = (
        paquetes
        .order_by()
        .values(
            "pago__sector_id",
            "unidad_venta_id",
        )
        .annotate(
            consumidos_previos=Count(
                "pk",
                filter=(
                    consumido
                    & Q(fecha_cierre__lt=inicio)
                ),
            ),
            consumidos_periodo=Count(
                "pk",
                filter=(
                    consumido
                    & Q(
                        fecha_cierre__gte=inicio,
                        fecha_cierre__lt=fin,
                    )
                ),
            ),
            reservados_iniciales=Count(
                "pk",
                filter=_condicion_reservados(
                    inicio,
                ),
            ),
            reservados_finales=Count(
                "pk",
                filter=_condicion_reservados(
                    fin,
                ),
            ),
            inciertos_inicio=Count(
                "pk",
                filter=_condicion_incertidumbre(
                    inicio,
                ),
            ),
            inciertos_fin=Count(
                "pk",
                filter=_condicion_incertidumbre(
                    fin,
                ),
            ),
            consumidos_sin_fecha=Count(
                "pk",
                filter=(
                    consumido
                    & Q(fecha_cierre__isnull=True)
                ),
            ),
        )
    )

    movimientos_por_unidad = {}

    for registro in registros:

        movimientos = _crear_movimientos()

        for campo in movimientos:

            movimientos[campo] = registro[campo]

        clave = (
            registro["pago__sector_id"],
            registro["unidad_venta_id"],
        )

        movimientos_por_unidad[clave] = movimientos

    # Para un corte actual conocemos el estado
    # definitivo de los créditos ya liberados.

    if fin == ahora:

        liberados_sin_fecha = (
            paquetes.filter(
                estado_credito=(
                    PaqueteImagen.EstadoCredito.LIBERADO
                ),
                fecha_liberacion_credito__isnull=True,
            )
            .order_by()
            .values(
                "pago__sector_id",
                "unidad_venta_id",
            )
            .annotate(total=Count("pk"))
        )

        for registro in liberados_sin_fecha:

            clave = (
                registro["pago__sector_id"],
                registro["unidad_venta_id"],
            )

            movimientos = movimientos_por_unidad[clave]

            movimientos["inciertos_fin"] -= (
                registro["total"]
            )

    # Acumulación por propietario financiero.

    movimientos_por_sector = defaultdict(
        _crear_movimientos
    )

    for clave, movimientos in (
        movimientos_por_unidad.items()
    ):

        sector_financiero_id, unidad_id = clave

        acumulado = movimientos_por_sector[
            sector_financiero_id
        ]

        for campo in movimientos:

            acumulado[campo] += movimientos[campo]

    # ======================================
    # PREPARAR SECTORES
    # ======================================

    resultado_sectores = {}

    for registro in sectores:

        pagos = pagos_por_sector.get(
            registro.pk,
            {},
        )

        resultado_sectores[registro.pk] = {
            "sector_id": registro.pk,
            "sector_nombre": registro.nombre,
            "ciudad_id": registro.ciudad_id,
            "ciudad_nombre": registro.ciudad.nombre,
            "pagos_previos": pagos.get(
                "pagos_previos",
                0,
            ),
            "pagos_periodo": pagos.get(
                "pagos_periodo",
                0,
            ),
            "movimientos": movimientos_por_sector.get(
                registro.pk,
                _crear_movimientos(),
            ),
            "unidades": [],            
        }

    # ======================================
    # DISTRIBUCION POR UNIDAD
    # ======================================

    sectores_por_unidad = {
        unidad.pk: unidad.sector_id
        for unidad in unidades
    }

    movimientos_sin_atribucion = defaultdict(
        _crear_movimientos
    )

    for clave, movimientos in movimientos_por_unidad.items():

        sector_id, unidad_id = clave

        if sectores_por_unidad.get(unidad_id) == sector_id:
            continue

        acumulado = movimientos_sin_atribucion[
            sector_id
        ]

        for campo in acumulado:

            acumulado[campo] += movimientos[campo]

    for unidad in unidades:

        clave = (
            unidad.sector_id,
            unidad.pk,
        )

        movimientos = movimientos_por_unidad.get(
            clave,
            _crear_movimientos(),
        )

        grupo = resultado_sectores[
            unidad.sector_id
        ]

        balance_unidad = _calcular_balance(
            pagos_previos=0,
            pagos_periodo=0,
            movimientos=movimientos,
        )

        grupo["unidades"].append({
            "unidad_venta_id": unidad.pk,
            "unidad_venta_nombre": unidad.nombre,
            "activa": unidad.activo,

            "creditos_consumidos": (
                balance_unidad[
                    "creditos_consumidos"
                ]
            ),

            "creditos_reservados_iniciales": (
                balance_unidad[
                    "creditos_reservados_iniciales"
                ]
            ),

            "creditos_reservados_finales": (
                balance_unidad[
                    "creditos_reservados_finales"
                ]
            ),

            "creditos_reservados": (
                balance_unidad[
                    "creditos_reservados"
                ]
            ),

            "balance_exacto": (
                balance_unidad["balance_exacto"]
            ),
        })

    # ======================================
    # BALANCES Y TOTALES
    # ======================================

    total_pagos_previos = 0
    total_pagos_periodo = 0

    total_movimientos = _crear_movimientos()

    sectores_con_incertidumbre = 0

    sectores_sin_atribucion_valida = 0

    for grupo in resultado_sectores.values():

        grupo["balance"] = _calcular_balance(
            pagos_previos=grupo["pagos_previos"],
            pagos_periodo=grupo["pagos_periodo"],
            movimientos=grupo["movimientos"],
        )

        movimientos_invalidos = (
            movimientos_sin_atribucion.get(
                grupo["sector_id"],
                _crear_movimientos(),
            )
        )

        balance_sin_atribucion = _calcular_balance(
            pagos_previos=0,
            pagos_periodo=0,
            movimientos=movimientos_invalidos,
        )

        tiene_movimientos_sin_atribucion = any(
            movimientos_invalidos[campo] != 0
            for campo in (
                "consumidos_periodo",
                "reservados_iniciales",
                "reservados_finales",
                "inciertos_inicio",
                "inciertos_fin",
                "consumidos_sin_fecha",
            )
        )

        grupo["sin_atribucion_operativa"] = {
            "creditos_consumidos": (
                balance_sin_atribucion[
                    "creditos_consumidos"
                ]
            ),
            "creditos_reservados_iniciales": (
                balance_sin_atribucion[
                    "creditos_reservados_iniciales"
                ]
            ),
            "creditos_reservados_finales": (
                balance_sin_atribucion[
                    "creditos_reservados_finales"
                ]
            ),
            "creditos_reservados": (
                balance_sin_atribucion[
                    "creditos_reservados"
                ]
            ),
        }

        grupo["tiene_movimientos_sin_atribucion"] = (
            tiene_movimientos_sin_atribucion
        )

        if tiene_movimientos_sin_atribucion:

            sectores_sin_atribucion_valida += 1

        if not grupo["balance"]["balance_exacto"]:

            sectores_con_incertidumbre += 1

        total_pagos_previos += (
            grupo["pagos_previos"]
        )

        total_pagos_periodo += (
            grupo["pagos_periodo"]
        )

        for campo in total_movimientos:

            total_movimientos[campo] += (
                grupo["movimientos"][campo]
            )

        grupo["total_unidades"] = len(
            grupo["unidades"]
        )

    balance_general = _calcular_balance(
        pagos_previos=total_pagos_previos,
        pagos_periodo=total_pagos_periodo,
        movimientos=total_movimientos,
    )

    return {
        "fecha_desde": filtros["fecha_desde"],
        "fecha_hasta": filtros["fecha_hasta"],
        "corte_final": fin,
        "periodo_en_curso": fin == ahora,
        "sectores": list(
            resultado_sectores.values()
        ),
        "total_sectores": len(
            resultado_sectores
        ),
        "balance": balance_general,
        "sectores_con_incertidumbre": (
            sectores_con_incertidumbre
        ),
        "sectores_sin_atribucion_valida": (
            sectores_sin_atribucion_valida
        ),        
    }

def _agrupar_movimientos_por_fecha(
    *,
    paquetes,
    campo_fecha,
    inicio,
    fin,
):

    return (
        paquetes.filter(
            **{
                f"{campo_fecha}__gte": inicio,
                f"{campo_fecha}__lt": fin,
            }
        )
        .order_by()
        .annotate(
            fecha_movimiento=TruncDate(
                campo_fecha,
                tzinfo=timezone.get_current_timezone(),
            ),
        )
        .values("fecha_movimiento")
        .annotate(total=Count("pk"))
        .order_by("fecha_movimiento")
    )


def _crear_movimiento_diario():

    return {
        "nuevas_reservas": 0,
        "creditos_consumidos": 0,
        "creditos_liberados": 0,
    }

def consultar_movimientos_creditos_unidad(
    *,
    usuario,
    filtros=None,
    ahora=None,
):

    # ======================================
    # PERMISOS
    # ======================================

    ambito = validar_permiso_reporte(
        usuario=usuario,
        reporte=REPORTE_CONSUMO_UNIDAD,
    )

    filtros = filtros or {}

    unidades = obtener_unidades_venta_reportes(
        ambito=ambito,
    )

    unidad_seleccionada = filtros.get(
        "unidad_venta"
    )

    if ambito.unidad_venta_id:

        unidad_id = ambito.unidad_venta_id

        if (
            unidad_seleccionada
            and unidad_seleccionada.pk != unidad_id
        ):
            raise PermissionDenied(
                "No tiene permiso para consultar "
                "esta Unidad de Venta."
            )

    elif unidad_seleccionada:

        unidad_id = unidad_seleccionada.pk

    else:

        raise ValueError(
            "Debe seleccionar una Unidad de Venta."
        )

    unidad = unidades.filter(
        pk=unidad_id,
    ).first()

    if unidad is None:

        raise PermissionDenied(
            "No tiene permiso para consultar "
            "esta Unidad de Venta."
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

    # ======================================
    # PERIODO
    # ======================================

    if ahora is None:
        ahora = timezone.now()

    inicio, fin = _obtener_limites_periodo(
        fecha_desde=filtros.get("fecha_desde"),
        fecha_hasta=filtros.get("fecha_hasta"),
        ahora=ahora,
    )

    # ======================================
    # PAQUETES CON RESERVA EFECTIVA
    # ======================================

    paquetes_operativos = PaqueteImagen.objects.filter(
        unidad_venta_id=unidad.pk,
        fecha_creacion__lt=fin,
        estado_credito__in=[
            PaqueteImagen.EstadoCredito.RESERVADO,
            PaqueteImagen.EstadoCredito.CONSUMIDO,
            PaqueteImagen.EstadoCredito.LIBERADO,
        ],
    )

    paquetes = paquetes_operativos.filter(
        pago__sector_id=F(
            "unidad_venta__sector_id"
        ),
    )

    paquetes_sin_atribucion = (
        paquetes_operativos.exclude(
            pago__sector_id=F(
                "unidad_venta__sector_id"
            ),
        ).count()
    )

    paquetes_consumidos = paquetes.filter(
        estado_credito=(
            PaqueteImagen.EstadoCredito.CONSUMIDO
        ),
    )

    paquetes_liberados = paquetes.filter(
        estado_credito=(
            PaqueteImagen.EstadoCredito.LIBERADO
        ),
    )

    # ======================================
    # RESERVAS INICIALES Y FINALES
    # ======================================

    resumen = paquetes.aggregate(
        reservados_iniciales=Count(
            "pk",
            filter=_condicion_reservados(inicio),
        ),
        reservados_finales=Count(
            "pk",
            filter=_condicion_reservados(fin),
        ),
        inciertos_inicio=Count(
            "pk",
            filter=_condicion_incertidumbre(inicio),
        ),
        inciertos_fin=Count(
            "pk",
            filter=_condicion_incertidumbre(fin),
        ),
    )

    reservados_iniciales = resumen[
        "reservados_iniciales"
    ]

    reservados_finales = resumen[
        "reservados_finales"
    ]

    # ======================================
    # INTEGRIDAD HISTORICA
    # ======================================

    consumidos_sin_fecha = (
        paquetes_consumidos.filter(
            fecha_cierre__isnull=True,
        ).count()
    )

    liberados_sin_fecha = (
        paquetes_liberados.filter(
            fecha_liberacion_credito__isnull=True,
        ).count()
    )

    movimientos_sin_fecha = (
        consumidos_sin_fecha
        + liberados_sin_fecha
    )

    if fin == ahora:

        # Al momento actual conocemos el estado
        # definitivo de los paquetes terminados.
        reservados_finales = paquetes.filter(
            estado_credito=(
                PaqueteImagen.EstadoCredito.RESERVADO
            ),
        ).count()

        resumen["inciertos_fin"] = 0

    historial_completo = (
        movimientos_sin_fecha == 0
        and resumen["inciertos_inicio"] == 0
        and resumen["inciertos_fin"] == 0
    )

    # ======================================
    # AGRUPAR MOVIMIENTOS DIARIOS
    # ======================================

    movimientos = defaultdict(
        _crear_movimiento_diario
    )

    # Nuevas reservas.

    for registro in _agrupar_movimientos_por_fecha(
        paquetes=paquetes,
        campo_fecha="fecha_creacion",
        inicio=inicio,
        fin=fin,
    ):

        fecha = registro["fecha_movimiento"]

        movimientos[fecha]["nuevas_reservas"] += (
            registro["total"]
        )

    # Consumos.

    for registro in _agrupar_movimientos_por_fecha(
        paquetes=paquetes_consumidos,
        campo_fecha="fecha_cierre",
        inicio=inicio,
        fin=fin,
    ):

        fecha = registro["fecha_movimiento"]

        movimientos[fecha]["creditos_consumidos"] += (
            registro["total"]
        )

    # Liberaciones.

    for registro in _agrupar_movimientos_por_fecha(
        paquetes=paquetes_liberados,
        campo_fecha="fecha_liberacion_credito",
        inicio=inicio,
        fin=fin,
    ):

        fecha = registro["fecha_movimiento"]

        movimientos[fecha]["creditos_liberados"] += (
            registro["total"]
        )

    # ======================================
    # DETALLE DIARIO
    # ======================================

    dias = []

    total_nuevas_reservas = 0
    total_consumidos = 0
    total_liberados = 0

    saldo_reservas = reservados_iniciales

    saldo_negativo_detectado = (
        saldo_reservas < 0
    )

    for fecha in sorted(movimientos):

        movimiento = movimientos[fecha]

        nuevas_reservas = movimiento[
            "nuevas_reservas"
        ]

        consumidos = movimiento[
            "creditos_consumidos"
        ]

        liberados = movimiento[
            "creditos_liberados"
        ]

        if not (
            nuevas_reservas
            or consumidos
            or liberados
        ):
            continue

        reserva_inicial_dia = saldo_reservas

        saldo_reservas += (
            nuevas_reservas
            - consumidos
            - liberados
        )

        if saldo_reservas < 0:

            saldo_negativo_detectado = True

        total_nuevas_reservas += nuevas_reservas
        total_consumidos += consumidos
        total_liberados += liberados

        dias.append({
            "fecha": fecha,

            "nuevas_reservas": nuevas_reservas,

            "creditos_consumidos": consumidos,

            "creditos_liberados": liberados,

            "reservados_iniciales": (
                reserva_inicial_dia
                if historial_completo
                else None
            ),

            "reservados_finales": (
                saldo_reservas
                if historial_completo
                else None
            ),
        })

    # ======================================
    # CONCILIACION
    # ======================================

    diferencia_reservas = (
        reservados_finales
        - saldo_reservas
    )

    conciliado = (
        historial_completo
        and diferencia_reservas == 0
        and not saldo_negativo_detectado
        and paquetes_sin_atribucion == 0
    )

    if not conciliado:

        # No presentar como exactos los saldos
        # diarios cuando existe una diferencia.

        for dia in dias:

            dia["reservados_iniciales"] = None
            dia["reservados_finales"] = None

    # ======================================
    # RESULTADO
    # ======================================

    return {
        "unidad_venta_id": unidad.pk,

        "unidad_venta_nombre": unidad.nombre,

        "activa": unidad.activo,

        "sector_id": unidad.sector_id,

        "sector_nombre": unidad.sector.nombre,

        "ciudad_id": unidad.sector.ciudad_id,

        "ciudad_nombre": unidad.sector.ciudad.nombre,

        "fecha_desde": filtros["fecha_desde"],

        "fecha_hasta": filtros["fecha_hasta"],

        "corte_final": fin,

        "periodo_en_curso": fin == ahora,

        "total_creditos": (
            total_consumidos
            if consumidos_sin_fecha == 0
            else None
        ),

        "total_nuevas_reservas": (
            total_nuevas_reservas
        ),

        "total_liberados": (
            total_liberados
            if liberados_sin_fecha == 0
            else None
        ),

        "creditos_reservados_iniciales": (
            reservados_iniciales
            if resumen["inciertos_inicio"] == 0
            else None
        ),

        "creditos_reservados_finales": (
            reservados_finales
            if resumen["inciertos_fin"] == 0
            else None
        ),

        "creditos_reservados": (
            reservados_finales
            - reservados_iniciales
            if resumen["inciertos_inicio"] == 0
            and resumen["inciertos_fin"] == 0
            else None
        ),

        "dias_con_movimientos": len(dias),

        "dias_con_consumo": sum(
            1
            for dia in dias
            if dia["creditos_consumidos"] > 0
        ),

        "consumidos_sin_fecha": (
            consumidos_sin_fecha
        ),

        "liberados_sin_fecha": (
            liberados_sin_fecha
        ),

        "historial_completo": historial_completo,

        "conciliado": conciliado,

        "paquetes_sin_atribucion": (
            paquetes_sin_atribucion
        ),

        "atribucion_valida": (
            paquetes_sin_atribucion == 0
        ),

        "diferencia_reservas": (
            diferencia_reservas
            if historial_completo
            else None
        ),

        "saldo_negativo_detectado": (
            saldo_negativo_detectado
            if historial_completo
            else None
        ),

        "dias": dias,
    }
