from collections import Counter
from datetime import timedelta

from django.db.models import Count, Sum
from django.utils import timezone

from web.models import (
    Ciudad,
    Sector,
    UnidadVenta,
    IntentoEntrega,
)

from web.services.permisos import (
    validar_permiso_administrativo,
)

from web.services.consulta_pagos import (
    consultar_pagos,
)

from web.services.creditos import (
    obtener_balance_creditos,
    obtener_saldos_sectores,
)

from web.services.consulta_operaciones import (
    ESTADOS_OPERACION,
    consultar_operaciones,
)

from web.services.consulta_incidencias import (
    consultar_incidencias,
    clasificar_incidencia,
)

from web.services.consulta_entregas import (
    consultar_entregas_whatsapp,
)

from web.services.intentos_entrega import (
    listar_entregas_pendientes_revision,
    resumir_entregas_pendientes_revision,
)

MINUTOS_ALERTA_VENCIMIENTO = 60


def _consultar_estructura_comercial(
    *,
    ciudad_id=None,
    sector_id=None,
):
    """
    Obtiene la estructura comercial actual.
    """

    ciudades = Ciudad.objects.all()
    sectores = Sector.objects.all()
    unidades = UnidadVenta.objects.all()

    if ciudad_id is not None:

        ciudades = ciudades.filter(
            pk=ciudad_id,
        )

        sectores = sectores.filter(
            ciudad_id=ciudad_id,
        )

        unidades = unidades.filter(
            sector__ciudad_id=ciudad_id,
        )

    if sector_id is not None:

        ciudades = ciudades.filter(
            sectores__pk=sector_id,
        )

        sectores = sectores.filter(
            pk=sector_id,
        )

        unidades = unidades.filter(
            sector_id=sector_id,
        )

    total_unidades = unidades.count()

    unidades_activas = unidades.filter(
        activo=True,
    ).count()

    return {
        "total_ciudades": ciudades.count(),
        "total_sectores": sectores.count(),
        "total_unidades": total_unidades,
        "unidades_activas": unidades_activas,
        "unidades_inactivas": (
            total_unidades - unidades_activas
        ),
    }


def _consultar_ingresos_periodo(
    *,
    ciudad=None,
    sector=None,
    fecha_desde=None,
    fecha_hasta=None,
):
    """
    Obtiene exclusivamente ingresos reales
    del periodo seleccionado.

    Reutiliza la clasificación vigente de pagos.
    """

    pagos = consultar_pagos(
        filtros={
            "tipo_registro": "REALES",
            "ciudad": ciudad,
            "sector": sector,
            "fecha_desde": fecha_desde,
            "fecha_hasta": fecha_hasta,
        },
    )

    return pagos.aggregate(
        total_pagos=Count("pk"),

        importe_real=Sum(
            "importe_pagado",
            default=0,
        ),

        creditos_adquiridos=Sum(
            "paquetes_pagados",
            default=0,
        ),
    )


def _consultar_operaciones_periodo(
    *,
    usuario,
    filtros,
):
    """
    Cuenta operaciones agrupadas conforme
    al servicio de consulta existente.

    No cuenta paquetes como operaciones.
    """

    operaciones = consultar_operaciones(
        usuario=usuario,
        filtros=filtros,
    )

    conteos = Counter()

    for operacion in operaciones.iterator(
        chunk_size=1000,
    ):
        conteos[
            operacion["estado_operacion"]
        ] += 1

    estados = {
        codigo.lower(): conteos.get(
            codigo,
            0,
        )
        for codigo, _ in ESTADOS_OPERACION
    }

    return {
        "total_operaciones": sum(
            estados.values(),
        ),
        **estados,
    }


def _consultar_alertas_creditos(
    *,
    ciudad_id=None,
    sector_id=None,
):
    """
    Identifica sectores sin créditos disponibles.

    Incluye sectores sin pagos y sectores
    con saldo negativo.
    """

    saldos = obtener_saldos_sectores(
        ciudad_id=ciudad_id,
        sector_id=sector_id,
    )

    sectores_sin_creditos = [
        sector
        for sector in saldos
        if sector["creditos_disponibles"] <= 0
    ]

    sectores_saldo_negativo = [
        sector
        for sector in saldos
        if sector["creditos_disponibles"] < 0
    ]

    return {
        "total_sectores_sin_creditos": len(
            sectores_sin_creditos,
        ),

        "sectores_sin_creditos": (
            sectores_sin_creditos
        ),

        "total_sectores_saldo_negativo": len(
            sectores_saldo_negativo,
        ),

        "sectores_saldo_negativo": (
            sectores_saldo_negativo
        ),
    }


def _consultar_alertas_incidencias(
    *,
    usuario,
    filtros,
    ahora,
):
    """
    Clasifica las incidencias actuales.

    Las alertas no están limitadas por
    el periodo seleccionado.
    """

    incidencias = consultar_incidencias(
        usuario=usuario,
        filtros=filtros,
    )

    limite_alerta = ahora + timedelta(
        minutes=MINUTOS_ALERTA_VENCIMIENTO,
    )

    resultado = {
        "total_incidencias": 0,
        "suspensiones_validas": 0,
        "suspensiones_vigentes": 0,
        "proximas_a_vencer": 0,
        "vencidas": 0,
        "incidencias_irregulares": 0,
    }

    for registro in incidencias.iterator(
        chunk_size=1000,
    ):

        incidencia = clasificar_incidencia(
            registro,
            ahora=ahora,
        )

        resultado["total_incidencias"] += 1

        if not incidencia["suspension_valida"]:

            resultado[
                "incidencias_irregulares"
            ] += 1

            continue

        resultado["suspensiones_validas"] += 1

        if incidencia["incidencia_vencida"]:

            resultado["vencidas"] += 1

            continue

        resultado["suspensiones_vigentes"] += 1

        if (
            incidencia["fecha_vencimiento"]
            <= limite_alerta
        ):

            resultado["proximas_a_vencer"] += 1

    return resultado


def _consultar_alertas_entregas(
    *,
    usuario,
    filtros,
):
    """
    Obtiene indicadores de intentos WhatsApp.

    Las alertas de integridad son globales,
    independientemente de los filtros geográficos.
    """

    entregas = consultar_entregas_whatsapp(
        usuario=usuario,
        filtros=filtros,
    )

    resultado = {
        "intentos_error": 0,
        "intentos_imagenes_error": 0,
        "intentos_imagenes_inciertas": 0,
        "intentos_inconsistentes": 0,
        "intentos_sin_operacion": 0,
    }

    for entrega in entregas.iterator(
        chunk_size=1000,
    ):

        if (
            entrega.estado
            == IntentoEntrega.Estado.ERROR
        ):

            resultado["intentos_error"] += 1

        if entrega.imagenes_error > 0:

            resultado[
                "intentos_imagenes_error"
            ] += 1

        if entrega.imagenes_inciertas > 0:

            resultado[
                "intentos_imagenes_inciertas"
            ] += 1

    # Las inconsistencias no deben quedar ocultas
    # al aplicar filtros geográficos.

    entregas_globales = (
        consultar_entregas_whatsapp(
            usuario=usuario,
        )
    )

    resultado["intentos_inconsistentes"] = (
        entregas_globales.filter(
            operacion_inconsistente=True,
        ).count()
    )

    resultado["intentos_sin_operacion"] = (
        entregas_globales.filter(
            tiene_operacion=False,
        ).count()
    )

    return resultado


def _consultar_alertas_entregas_pendientes_revision():
    """
    Obtiene las alertas administrativas globales
    de entregas pendientes de revisión.

    No aplica filtros geográficos ni de periodo.
    No modifica intentos, fotografías ni créditos.
    """

    entregas = listar_entregas_pendientes_revision(
        minutos=15,
    )

    return resumir_entregas_pendientes_revision(
        entregas,
    )

def consultar_dashboard(
    *,
    usuario,
    filtros=None,
):
    """
    Obtiene los indicadores del dashboard
    exclusivo del administrador.

    Los filtros deben estar previamente
    validados por la capa de presentación.

    Ciudad y Sector se reciben como instancias
    de sus respectivos modelos.

    No modifica registros, archivos,
    estados ni créditos.
    """

    validar_permiso_administrativo(usuario)

    filtros = filtros or {}

    ahora = timezone.now()

    ciudad = filtros.get("ciudad")
    sector = filtros.get("sector")

    fecha_desde = filtros.get("fecha_desde")
    fecha_hasta = filtros.get("fecha_hasta")

    ciudad_id = ciudad.pk if ciudad else None
    sector_id = sector.pk if sector else None

    filtros_geograficos = {
        "ciudad": ciudad_id,
        "sector": sector_id,
    }

    filtros_operaciones = {
        **filtros_geograficos,
        "fecha_desde": fecha_desde,
        "fecha_hasta": fecha_hasta,
    }

    return {
        "estructura_comercial": (
            _consultar_estructura_comercial(
                ciudad_id=ciudad_id,
                sector_id=sector_id,
            )
        ),

        "ingresos_periodo": (
            _consultar_ingresos_periodo(
                ciudad=ciudad,
                sector=sector,
                fecha_desde=fecha_desde,
                fecha_hasta=fecha_hasta,
            )
        ),

        "balance_creditos": (
            obtener_balance_creditos(
                ciudad_id=ciudad_id,
                sector_id=sector_id,
            )
        ),

        "operaciones_periodo": (
            _consultar_operaciones_periodo(
                usuario=usuario,
                filtros=filtros_operaciones,
            )
        ),

        "alertas_operativas": {
            "creditos": _consultar_alertas_creditos(
                ciudad_id=ciudad_id,
                sector_id=sector_id,
            ),

            "incidencias": _consultar_alertas_incidencias(
                usuario=usuario,
                filtros=filtros_geograficos,
                ahora=ahora,
            ),

            "entregas": _consultar_alertas_entregas(
                usuario=usuario,
                filtros=filtros_geograficos,
            ),

            "entregas_pendientes_revision": (
                _consultar_alertas_entregas_pendientes_revision()
            ),
        },

        "fecha_consulta": ahora,

        "minutos_alerta_vencimiento": (
            MINUTOS_ALERTA_VENCIMIENTO
        ),
    }
