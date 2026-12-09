from django.db.models import (
    Count,
    OuterRef,
    Q,
    Subquery,
)
from django.utils import timezone

from web.models import (
    IntentoProcesamiento,
    PaqueteImagen,
)

from web.services.incidencias import (
    ESTADOS_INTENTO_FALLIDO,
    calcular_fecha_vencimiento_incidencia,
)

from web.services.permisos import (
    validar_permiso_gestion_incidencias,
)


def obtener_incidencias_consulta(*, usuario):
    """
    Obtiene las incidencias de procesamiento agrupadas
    por operación y Unidad de Venta.

    Incluye información del último intento y del
    estado de los paquetes y créditos.

    No modifica registros.
    """

    validar_permiso_gestion_incidencias(usuario)

    ultimo_intento = (
        IntentoProcesamiento.objects
        .filter(
            codigo_proceso=OuterRef("codigo_proceso"),
        )
        .order_by("-numero_intento", "-pk")
    )

    return (
        PaqueteImagen.objects
        .order_by()
        .values(
            "codigo_proceso",
            "unidad_venta_id",
            "unidad_venta__nombre",
            "unidad_venta__sector__nombre",
            "unidad_venta__sector__ciudad__nombre",
        )
        .annotate(
            total_paquetes=Count("pk"),

            paquetes_error=Count(
                "pk",
                filter=Q(
                    estado=(
                        PaqueteImagen.EstadoPaquete.ERROR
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

            numero_intento=Subquery(
                ultimo_intento.values(
                    "numero_intento"
                )[:1],
            ),

            fecha_ultimo_intento=Subquery(
                ultimo_intento.values(
                    "fecha_fin"
                )[:1],
            ),

            tipo_error=Subquery(
                ultimo_intento.values(
                    "tipo_error"
                )[:1],
            ),

            estado_ultimo_intento=Subquery(
                ultimo_intento.values(
                    "estado"
                )[:1],
            ),

            fecha_cancelacion_ultimo_intento=Subquery(
                ultimo_intento.values(
                    "fecha_cancelacion"
                )[:1],
            ),

            paquetes_con_procesamiento=Count(
                "pk",
                filter=(
                    Q(
                        token_procesamiento__isnull=False
                    )
                    | Q(
                        lease_procesamiento_hasta__isnull=False
                    )
                ),
            ),
        )
        .filter(
            paquetes_error__gt=0,
        )
        .order_by(
            "-fecha_ultimo_intento",
            "codigo_proceso",
            "unidad_venta_id",
        )
    )


def consultar_incidencias(
    *,
    usuario,
    filtros=None,
):
    """
    Aplica filtros a la consulta de incidencias.

    Los filtros geográficos deben estar previamente
    validados por la capa de presentación.
    """

    filtros = filtros or {}

    incidencias = obtener_incidencias_consulta(
        usuario=usuario,
    )

    ciudad = filtros.get("ciudad")
    sector = filtros.get("sector")
    unidad_venta = filtros.get("unidad_venta")

    q = (
        filtros.get("q") or ""
    ).strip()[:40]

    if ciudad:
        incidencias = incidencias.filter(
            unidad_venta__sector__ciudad_id=ciudad,
        )

    if sector:
        incidencias = incidencias.filter(
            unidad_venta__sector_id=sector,
        )

    if unidad_venta:
        incidencias = incidencias.filter(
            unidad_venta_id=unidad_venta,
        )

    if q:
        incidencias = incidencias.filter(
            codigo_proceso__icontains=q,
        )

    return incidencias


def clasificar_incidencia(
    incidencia,
    *,
    ahora=None,
):
    """
    Determina si una incidencia corresponde a una
    suspensión válida y calcula su vencimiento.

    Devuelve un nuevo diccionario.
    No modifica registros de la base de datos.
    """

    ahora = ahora or timezone.now()

    resultado = dict(incidencia)

    resultado["fecha_vencimiento"] = None
    resultado["incidencia_vencida"] = False

    resultado["suspension_valida"] = (
        resultado["total_paquetes"] in (1, 2)
        and resultado["paquetes_error"]
        == resultado["total_paquetes"]
        and resultado["creditos_reservados"]
        == resultado["total_paquetes"]
        and resultado["paquetes_con_procesamiento"] == 0
        and resultado["estado_ultimo_intento"]
        in ESTADOS_INTENTO_FALLIDO
        and resultado["fecha_cancelacion_ultimo_intento"]
        is None
        and resultado["fecha_ultimo_intento"]
        is not None
    )

    if resultado["suspension_valida"]:

        resultado["fecha_vencimiento"] = (
            calcular_fecha_vencimiento_incidencia(
                resultado["fecha_ultimo_intento"],
            )
        )

        resultado["incidencia_vencida"] = (
            ahora >= resultado["fecha_vencimiento"]
        )

    return resultado


def clasificar_incidencias(
    incidencias,
    *,
    ahora=None,
):
    """
    Clasifica una colección de incidencias utilizando
    la misma fecha de referencia.

    No realiza consultas adicionales por incidencia.
    """

    ahora = ahora or timezone.now()

    return [
        clasificar_incidencia(
            incidencia,
            ahora=ahora,
        )
        for incidencia in incidencias
    ]
