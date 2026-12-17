from django.core.exceptions import PermissionDenied

from django.db.models import (
    Case,
    CharField,
    Count,
    F,
    Max,
    OuterRef,
    Q,
    Subquery,
    Value,
    When,
)

from web.models import (
    Imagen,
    PaqueteImagen,
    UnidadVenta,
    VentaFotografias,
)

from web.services.permisos import (
    es_usuario_activo,
    puede_consultar_globalmente,
    validar_permiso_consulta_global,
)


ESTADOS_OPERACION = (
    ("RECIBIDO", "Recibida"),
    ("PROCESANDO", "Procesando"),
    ("LISTO", "Lista para seleccionar"),
    ("CERRADO", "Cerrada"),
    ("CANCELADO", "Cancelada"),
    ("ERROR", "Error"),
    ("INCONSISTENTE", "Inconsistente"),
)


def obtener_unidad_venta_operativa(usuario):
    """
    Obtiene la Unidad de Venta asociada a una
    cuenta comercial autenticada y activa.

    No exige que la Unidad de Venta esté activa,
    porque una unidad inactiva puede consultar
    y concluir sus operaciones anteriores.
    """

    if (
        not es_usuario_activo(usuario)
        or usuario.is_staff
        or usuario.is_superuser
    ):
        return None

    return (
        UnidadVenta.objects
        .filter(usuario_id=usuario.pk)
        .select_related(
            "sector",
            "sector__ciudad",
            "sector__ciudad__estado",
        )
        .first()
    )


def obtener_paquetes_consultables(*, usuario):
    """
    Administrador y Staff:
        Todos los paquetes.

    Unidad de Venta:
        Exclusivamente sus propios paquetes.

    Otros usuarios:
        Sin autorización.
    """

    if puede_consultar_globalmente(usuario):
        return PaqueteImagen.objects.all()

    unidad_venta = obtener_unidad_venta_operativa(
        usuario
    )

    if unidad_venta is None:
        raise PermissionDenied(
            "No tiene autorización para consultar "
            "operaciones de fotografías."
        )

    return PaqueteImagen.objects.filter(
        unidad_venta_id=unidad_venta.pk
    )


def obtener_operaciones_consulta(*, usuario):
    """
    Agrupa los paquetes por operación y Unidad de Venta.

    Calcula el estado de cada operación mediante
    anotaciones del ORM.

    No modifica paquetes, imágenes ni créditos.
    """
    estados = PaqueteImagen.EstadoPaquete

    venta_asociada = (
        VentaFotografias.objects.filter(
            codigo_proceso=OuterRef("codigo_proceso"),
            unidad_venta_id=OuterRef("unidad_venta_id"),
        )
        .order_by()
        .values("estado")[:1]
    )

    return (
        obtener_paquetes_consultables(usuario=usuario)
        .order_by()
        .values(
            "codigo_proceso",
            "unidad_venta_id",
            "unidad_venta__nombre",
            "unidad_venta__sector_id",
            "unidad_venta__sector__nombre",
            "unidad_venta__sector__ciudad_id",
            "unidad_venta__sector__ciudad__nombre",
            "unidad_venta__sector__ciudad__estado_id",
            "unidad_venta__sector__ciudad__estado__nombre",
        )
        .annotate(
            fecha_creacion=Max("fecha_creacion"),
            fecha_cierre=Max("fecha_cierre"),

            total_paquetes=Count("pk"),

            paquetes_recibidos=Count(
                "pk",
                filter=Q(estado=estados.RECIBIDO),
            ),

            paquetes_procesando=Count(
                "pk",
                filter=Q(estado=estados.PROCESANDO),
            ),

            paquetes_listos=Count(
                "pk",
                filter=Q(estado=estados.LISTO),
            ),

            paquetes_cerrados=Count(
                "pk",
                filter=Q(estado=estados.CERRADO),
            ),

            paquetes_cancelados=Count(
                "pk",
                filter=Q(estado=estados.CANCELADO),
            ),

            paquetes_error=Count(
                "pk",
                filter=Q(estado=estados.ERROR),
            ),
        )
        .annotate(
            estado_operacion=Case(

                When(
                    ~Q(total_paquetes__in=[1, 2]),
                    then=Value("INCONSISTENTE"),
                ),

                When(
                    paquetes_error__gt=0,
                    then=Value("ERROR"),
                ),

                When(
                    paquetes_cerrados=F("total_paquetes"),
                    then=Value("CERRADO"),
                ),

                When(
                    paquetes_cancelados=F("total_paquetes"),
                    then=Value("CANCELADO"),
                ),

                When(
                    paquetes_listos=F("total_paquetes"),
                    then=Value("LISTO"),
                ),

                When(
                    paquetes_procesando=F("total_paquetes"),
                    then=Value("PROCESANDO"),
                ),

                When(
                    paquetes_recibidos=F("total_paquetes"),
                    then=Value("RECIBIDO"),
                ),

                default=Value("INCONSISTENTE"),

                output_field=CharField(max_length=20),
            )
        )
        .annotate(
            estado_venta=Subquery(
                venta_asociada,
                output_field=CharField(max_length=12),
            ),
        )
        .order_by(
            "-fecha_creacion",
            "codigo_proceso",
            "unidad_venta_id",
        )
    )


def consultar_operaciones(*, usuario, filtros=None):
    """
    Aplica filtros al historial de operaciones.

    Los filtros deben estar previamente validados
    por la capa de presentación.
    """

    filtros = filtros or {}

    operaciones = obtener_operaciones_consulta(
        usuario=usuario
    )

    if puede_consultar_globalmente(usuario):

        estado = filtros.get("estado")
        ciudad = filtros.get("ciudad")
        sector = filtros.get("sector")
        unidad_venta = filtros.get("unidad_venta")

        if estado:
            operaciones = operaciones.filter(
                unidad_venta__sector__ciudad__estado_id=estado
            )

        if ciudad:
            operaciones = operaciones.filter(
                unidad_venta__sector__ciudad_id=ciudad
            )

        if sector:
            operaciones = operaciones.filter(
                unidad_venta__sector_id=sector
            )

        if unidad_venta:
            operaciones = operaciones.filter(
                unidad_venta_id=unidad_venta
            )

    codigo_proceso = (
        filtros.get("codigo_proceso") or ""
    ).strip()

    if codigo_proceso:
        operaciones = operaciones.filter(
            codigo_proceso__icontains=codigo_proceso
        )

    fecha_desde = filtros.get("fecha_desde")
    fecha_hasta = filtros.get("fecha_hasta")

    if fecha_desde:
        operaciones = operaciones.filter(
            fecha_creacion__date__gte=fecha_desde
        )

    if fecha_hasta:
        operaciones = operaciones.filter(
            fecha_creacion__date__lte=fecha_hasta
        )

    estado_operacion = filtros.get("estado_operacion")

    if estado_operacion:

        if estado_operacion not in dict(ESTADOS_OPERACION):
            return operaciones.none()

        operaciones = operaciones.filter(
            estado_operacion=estado_operacion
        )

    return operaciones


def obtener_detalle_operacion(
    *,
    usuario,
    codigo_proceso,
):
    """
    Obtiene el detalle administrativo de una operación.

    Exclusivo para Administrador y Staff.

    Retorna None cuando la operación no existe.
    No ejecuta acciones comerciales.
    """

    validar_permiso_consulta_global(usuario)

    paquetes = list(
        PaqueteImagen.objects
        .filter(codigo_proceso=codigo_proceso)
        .select_related(
            "unidad_venta",
            "unidad_venta__sector",
            "unidad_venta__sector__ciudad",
            "unidad_venta__sector__ciudad__estado",
            "pago",
        )
        .order_by("numero_paquete", "pk")
    )

    if not paquetes:
        return None

    operaciones = list(
        obtener_operaciones_consulta(usuario=usuario)
        .filter(codigo_proceso=codigo_proceso)
    )

    unidades_venta = {
        paquete.unidad_venta_id
        for paquete in paquetes
    }

    operacion = operaciones[0].copy()

    if (
        len(unidades_venta) != 1
        or len(operaciones) != 1
        or len(paquetes) not in (1, 2)
    ):
        operacion["estado_operacion"] = "INCONSISTENTE"

    operacion["total_paquetes"] = len(paquetes)

    imagenes = list(
        Imagen.objects
        .filter(
            paquete_id__in=[
                paquete.pk for paquete in paquetes
            ]
        )
        .select_related("fondo", "paquete")
        .order_by("codigo_imagen")
    )

    estados_credito = PaqueteImagen.EstadoCredito

    resumen_creditos = {
        "asignados": sum(
            paquete.pago_id is not None
            for paquete in paquetes
        ),

        "nuevos": sum(
            paquete.estado_credito == estados_credito.NUEVO
            for paquete in paquetes
        ),

        "reservados": sum(
            paquete.estado_credito == estados_credito.RESERVADO
            for paquete in paquetes
        ),

        "consumidos": sum(
            paquete.estado_credito == estados_credito.CONSUMIDO
            for paquete in paquetes
        ),

        "liberados": sum(
            paquete.estado_credito == estados_credito.LIBERADO
            for paquete in paquetes
        ),
    }

    estados_imagen = Imagen.EstadoProceso

    resumen_imagenes = {
        "generables": len(paquetes) * 3,

        "registradas": len(imagenes),

        "generadas": sum(
            imagen.estado_proceso in (
                estados_imagen.PROCESADA,
                estados_imagen.ENVIADA,
            )
            for imagen in imagenes
        ),

        "seleccionadas": sum(
            imagen.seleccionada
            for imagen in imagenes
        ),

        "archivos_disponibles": sum(
            bool(imagen.imagen_procesada)
            for imagen in imagenes
        ),

        "enviadas": sum(
            imagen.estado_proceso == estados_imagen.ENVIADA
            for imagen in imagenes
        ),

        "errores": sum(
            imagen.estado_proceso == estados_imagen.ERROR
            for imagen in imagenes
        ),
    }

    return {
        "operacion": operacion,
        "paquetes": paquetes,
        "imagenes": imagenes,
        "unidad_venta": (
            paquetes[0].unidad_venta
            if len(unidades_venta) == 1
            else None
        ),
        "resumen_creditos": resumen_creditos,
        "resumen_imagenes": resumen_imagenes,
    }
