from django.db import connections, DEFAULT_DB_ALIAS
from django.db import models

from django.db.models import (
    BinaryField,
    Case,
    Count,
    Exists,
    Func,
    OuterRef,
    Q,
    Subquery,
    Value,
    When,
)

from web.models import (
    EventoWhatsApp,
    IntentoEntrega,
    IntentoEntregaImagen,
    PaqueteImagen,
)

from web.services.permisos import (
    validar_permiso_consulta_global,
)

ESTADOS_ENTREGA = IntentoEntrega.Estado.choices

ESTADOS_IMAGEN_ENTREGA = (
    IntentoEntregaImagen.Estado.choices
)

TIPOS_EVENTO_WHATSAPP = EventoWhatsApp.Tipo.choices

ESTADOS_EVENTO_WHATSAPP = (
    EventoWhatsApp.EstadoProcesamiento.choices
)



def obtener_entregas_whatsapp(*, usuario):
    """
    Obtiene los intentos de entrega WhatsApp para
    consulta administrativa.

    Detecta operaciones con inconsistencias entre
    paquetes, unidades de venta y fotografías.

    No modifica estados, archivos ni créditos.
    """

    validar_permiso_consulta_global(usuario)

    paquetes = (
        PaqueteImagen.objects
        .filter(
            codigo_proceso=OuterRef("codigo_proceso"),
        )
        .alias(
            codigo_exacto=IdentificadorExacto(
                "codigo_proceso"
            ),
        )
        .filter(
            codigo_exacto=IdentificadorExacto(
                OuterRef("codigo_proceso")
            ),
        )
        .order_by("pk")
    )

    paquetes_asc = paquetes.order_by(
        "unidad_venta_id",
        "pk",
    )

    paquetes_desc = paquetes.order_by(
        "-unidad_venta_id",
        "-pk",
    )

    imagenes_inconsistentes = (
        IntentoEntregaImagen.objects
        .filter(
            intento_id=OuterRef("pk"),
        )
        .alias(
            codigo_exacto=IdentificadorExacto(
                "imagen__paquete__codigo_proceso"
            ),
        )
        .exclude(
            codigo_exacto=IdentificadorExacto(
                OuterRef("codigo_proceso")
            ),
        )
    )

    estados = IntentoEntregaImagen.Estado

    return (
        IntentoEntrega.objects
        .filter(
            canal=IntentoEntrega.Canal.WHATSAPP,
        )
        .select_related(
            "autorizado_por",
            "revisado_por",
        )
        .alias(
            primera_unidad_id=Subquery(
                paquetes_asc.values(
                    "unidad_venta_id"
                )[:1]
            ),
            ultima_unidad_id=Subquery(
                paquetes_desc.values(
                    "unidad_venta_id"
                )[:1]
            ),
        )
        .annotate(
            tiene_operacion=Exists(paquetes),
            operacion_inconsistente=Case(
                When(
                    ~Q(
                        primera_unidad_id=(
                            models.F("ultima_unidad_id")
                        )
                    )
                    & Q(primera_unidad_id__isnull=False),
                    then=Value(True),
                ),
                When(
                    Exists(imagenes_inconsistentes),
                    then=Value(True),
                ),
                default=Value(False),
            ),
        )
        .annotate(
            unidad_venta_id=Case(
                When(
                    operacion_inconsistente=False,
                    then=Subquery(
                        paquetes.values(
                            "unidad_venta_id"
                        )[:1]
                    ),
                ),
                default=Value(None),
            ),
            unidad_venta_nombre=Case(
                When(
                    operacion_inconsistente=False,
                    then=Subquery(
                        paquetes.values(
                            "unidad_venta__nombre"
                        )[:1]
                    ),
                ),
                default=Value(None),
            ),
            sector_nombre=Case(
                When(
                    operacion_inconsistente=False,
                    then=Subquery(
                        paquetes.values(
                            "unidad_venta__sector__nombre"
                        )[:1]
                    ),
                ),
                default=Value(None),
            ),
            ciudad_nombre=Case(
                When(
                    operacion_inconsistente=False,
                    then=Subquery(
                        paquetes.values(
                            "unidad_venta__sector__ciudad__nombre"
                        )[:1]
                    ),
                ),
                default=Value(None),
            ),
            estado_nombre=Case(
                When(
                    operacion_inconsistente=False,
                    then=Subquery(
                        paquetes.values(
                            "unidad_venta__sector__ciudad__estado__nombre"
                        )[:1]
                    ),
                ),
                default=Value(None),
            ),
            total_imagenes=Count(
                "imagenes_entrega"
            ),
            imagenes_pendientes=Count(
                "imagenes_entrega",
                filter=Q(
                    imagenes_entrega__estado=estados.PENDIENTE
                ),
            ),
            imagenes_enviando=Count(
                "imagenes_entrega",
                filter=Q(
                    imagenes_entrega__estado=estados.ENVIANDO
                ),
            ),
            imagenes_aceptadas=Count(
                "imagenes_entrega",
                filter=Q(
                    imagenes_entrega__estado=estados.ACEPTADA
                ),
            ),
            imagenes_enviadas=Count(
                "imagenes_entrega",
                filter=Q(
                    imagenes_entrega__estado=estados.ENVIADA
                ),
            ),
            imagenes_entregadas=Count(
                "imagenes_entrega",
                filter=Q(
                    imagenes_entrega__estado=estados.ENTREGADA
                ),
            ),
            imagenes_leidas=Count(
                "imagenes_entrega",
                filter=Q(
                    imagenes_entrega__estado=estados.LEIDA
                ),
            ),
            imagenes_error=Count(
                "imagenes_entrega",
                filter=Q(
                    imagenes_entrega__estado=estados.ERROR
                ),
            ),
            imagenes_inciertas=Count(
                "imagenes_entrega",
                filter=Q(
                    imagenes_entrega__estado=estados.INCIERTA
                ),
            ),
        )
        .order_by("-fecha_creacion", "-pk")
    )

def consultar_entregas_whatsapp(
    *,
    usuario,
    filtros=None,
):
    """
    Consulta intentos de entrega aplicando filtros
    administrativos.
    """

    filtros = filtros or {}

    entregas = obtener_entregas_whatsapp(
        usuario=usuario,
    )

    codigo_proceso = (
        filtros.get("codigo_proceso") or ""
    ).strip()

    destinatario = (
        filtros.get("destinatario") or ""
    ).strip()

    estado_entrega = filtros.get("estado_entrega")
    estado_imagen = filtros.get("estado_imagen")

    fecha_desde = filtros.get("fecha_desde")
    fecha_hasta = filtros.get("fecha_hasta")

    if codigo_proceso:
        entregas = entregas.filter(
            codigo_proceso__icontains=codigo_proceso,
        )

    if destinatario:
        entregas = entregas.filter(
            destinatario__icontains=destinatario,
        )

    if estado_entrega:

        if estado_entrega not in dict(ESTADOS_ENTREGA):
            return entregas.none()

        entregas = entregas.filter(
            estado=estado_entrega,
        )

    if estado_imagen:

        if estado_imagen not in dict(
            ESTADOS_IMAGEN_ENTREGA
        ):
            return entregas.none()

        imagenes = IntentoEntregaImagen.objects.filter(
            intento_id=OuterRef("pk"),
            estado=estado_imagen,
        )

        entregas = entregas.filter(
            Exists(imagenes)
        )

    if fecha_desde:
        entregas = entregas.filter(
            fecha_creacion__date__gte=fecha_desde,
        )

    if fecha_hasta:
        entregas = entregas.filter(
            fecha_creacion__date__lte=fecha_hasta,
        )

    paquetes = PaqueteImagen.objects.filter(
        codigo_proceso=OuterRef("codigo_proceso"),
    )

    estado = filtros.get("estado")
    ciudad = filtros.get("ciudad")
    sector = filtros.get("sector")
    unidad_venta = filtros.get("unidad_venta")

    if estado:
        paquetes = paquetes.filter(
            unidad_venta__sector__ciudad__estado_id=estado,
        )

    if ciudad:
        paquetes = paquetes.filter(
            unidad_venta__sector__ciudad_id=ciudad,
        )

    if sector:
        paquetes = paquetes.filter(
            unidad_venta__sector_id=sector,
        )

    if unidad_venta:
        paquetes = paquetes.filter(
            unidad_venta_id=unidad_venta,
        )

    if any((estado, ciudad, sector, unidad_venta)):

        paquetes = (
            paquetes
            .alias(
                codigo_exacto=IdentificadorExacto(
                    "codigo_proceso"
                ),
            )
            .filter(
                codigo_exacto=IdentificadorExacto(
                    OuterRef("codigo_proceso")
                ),
            )
        )

        entregas = entregas.filter(
            Exists(paquetes),
            tiene_operacion=True,
            operacion_inconsistente=False,
        )

    return entregas


def obtener_detalle_entrega_whatsapp(
    *,
    usuario,
    intento_id,
):
    """
    Obtiene un intento WhatsApp, sus fotografías,
    los eventos asociados y el historial de intentos.

    La correlación con eventos se realiza únicamente
    mediante el identificador de mensaje de Meta.
    """

    intento = (
        obtener_entregas_whatsapp(usuario=usuario)
        .filter(pk=intento_id)
        .first()
    )

    if intento is None:
        return None

    imagenes = list(
        IntentoEntregaImagen.objects
        .filter(intento_id=intento.pk)
        .select_related(
            "imagen",
            "imagen__paquete",
            "imagen__fondo",
        )
        .order_by("pk")
    )

    paquetes = list(
        PaqueteImagen.objects
        .filter(
            codigo_proceso=intento.codigo_proceso,
        )
        .alias(
            codigo_exacto=IdentificadorExacto(
                "codigo_proceso"
            ),
        )
        .filter(
            codigo_exacto=IdentificadorExacto(
                Value(intento.codigo_proceso)
            ),
        )  
        .select_related(
            "unidad_venta",
            "unidad_venta__sector",
            "unidad_venta__sector__ciudad",
            "unidad_venta__sector__ciudad__estado",
        )
        .order_by("pk")
    )

    unidades_venta = {
        paquete.unidad_venta_id
        for paquete in paquetes
    }

    operacion_inconsistente = (
        intento.operacion_inconsistente
        or len(unidades_venta) > 1
        or any(
            entrega.imagen.paquete.codigo_proceso
            != intento.codigo_proceso
            for entrega in imagenes
        )
    )

    unidad_venta = (
        paquetes[0].unidad_venta
        if (
            len(unidades_venta) == 1
            and not operacion_inconsistente
        )
        else None
    )

    mensajes_ids = {
        entrega.meta_message_id
        for entrega in imagenes
        if entrega.meta_message_id
    }

    eventos = list(
        EventoWhatsApp.objects
        .filter(
            tipo=EventoWhatsApp.Tipo.ESTADO,
            mensaje_id__in=mensajes_ids,
        )
        .defer("contenido")
        .order_by("fecha_recepcion", "pk")
    )

    # Garantizar coincidencia exacta independientemente
    # del cotejamiento utilizado por la base de datos.

    eventos = [
        evento
        for evento in eventos
        if evento.mensaje_id in mensajes_ids
    ]

    eventos_por_mensaje = {}

    for evento in eventos:
        eventos_por_mensaje.setdefault(
            evento.mensaje_id,
            [],
        ).append(evento)

    for entrega in imagenes:
        entrega.eventos_whatsapp = (
            eventos_por_mensaje.get(
                entrega.meta_message_id,
                [],
            )
        )

    historial_intentos = (
        obtener_entregas_whatsapp(usuario=usuario)
        .filter(
            codigo_proceso=intento.codigo_proceso,
        )
        .alias(
            codigo_exacto=IdentificadorExacto(
                "codigo_proceso"
            ),
        )
        .filter(
            codigo_exacto=IdentificadorExacto(
                Value(intento.codigo_proceso)
            ),
        )
    )

    return {
        "intento": intento,
        "imagenes": imagenes,
        "paquetes": paquetes,
        "unidad_venta": unidad_venta,
        "eventos": eventos,
        "historial_intentos": historial_intentos,
        "operacion_inconsistente": operacion_inconsistente,
    }

def obtener_eventos_whatsapp(*, usuario):
    """
    Obtiene los eventos recibidos mediante el webhook.

    Solo correlaciona eventos ESTADO con entregas WhatsApp,
    utilizando una comparación exacta del identificador Meta.

    Excluye el contenido JSON de la consulta inicial.
    """

    validar_permiso_consulta_global(usuario)

    imagenes = (
        IntentoEntregaImagen.objects
        .filter(
            meta_message_id=OuterRef("mensaje_id"),
            intento__canal=IntentoEntrega.Canal.WHATSAPP,
        )
        .exclude(meta_message_id="")
        .alias(
            identificador_exacto=IdentificadorExacto(
                "meta_message_id"
            ),
        )
        .filter(
            identificador_exacto=IdentificadorExacto(
                OuterRef("mensaje_id")
            ),
        )
        .order_by("pk")
    )

    return (
        EventoWhatsApp.objects
        .defer("contenido")
        .annotate(
            entrega_imagen_id=Case(
                When(
                    tipo=EventoWhatsApp.Tipo.ESTADO,
                    then=Subquery(
                        imagenes.values("pk")[:1]
                    ),
                ),
                default=Value(None),
            ),
            intento_entrega_id=Case(
                When(
                    tipo=EventoWhatsApp.Tipo.ESTADO,
                    then=Subquery(
                        imagenes.values("intento_id")[:1]
                    ),
                ),
                default=Value(None),
            ),
            codigo_proceso=Case(
                When(
                    tipo=EventoWhatsApp.Tipo.ESTADO,
                    then=Subquery(
                        imagenes.values(
                            "intento__codigo_proceso"
                        )[:1]
                    ),
                ),
                default=Value(None),
            ),
        )
        .order_by("-fecha_recepcion", "-pk")
    )

def consultar_eventos_whatsapp(
    *,
    usuario,
    filtros=None,
):
    """
    Consulta administrativa de eventos WhatsApp.
    """

    filtros = filtros or {}

    eventos = obtener_eventos_whatsapp(
        usuario=usuario,
    )

    tipo = filtros.get("tipo")
    estado = filtros.get("estado_procesamiento")

    telefono = (
        filtros.get("telefono") or ""
    ).strip()

    mensaje_id = (
        filtros.get("mensaje_id") or ""
    ).strip()

    estado_mensaje = (
        filtros.get("estado_mensaje") or ""
    ).strip()

    fecha_desde = filtros.get("fecha_desde")
    fecha_hasta = filtros.get("fecha_hasta")

    if tipo:

        if tipo not in dict(TIPOS_EVENTO_WHATSAPP):
            return eventos.none()

        eventos = eventos.filter(tipo=tipo)

    if estado:

        if estado not in dict(ESTADOS_EVENTO_WHATSAPP):
            return eventos.none()

        eventos = eventos.filter(
            estado_procesamiento=estado,
        )

    if telefono:
        eventos = eventos.filter(
            telefono__icontains=telefono,
        )

    if mensaje_id:
        eventos = eventos.filter(
            mensaje_id__icontains=mensaje_id,
        )

    if estado_mensaje:
        eventos = eventos.filter(
            estado_mensaje__iexact=estado_mensaje,
        )

    if fecha_desde:
        eventos = eventos.filter(
            fecha_recepcion__date__gte=fecha_desde,
        )

    if fecha_hasta:
        eventos = eventos.filter(
            fecha_recepcion__date__lte=fecha_hasta,
        )

    return eventos


def obtener_detalle_evento_whatsapp(
    *,
    usuario,
    evento_id,
):
    """
    Obtiene un evento individual para consulta.
    """

    return (
        obtener_eventos_whatsapp(usuario=usuario)
        .filter(pk=evento_id)
        .first()
    )

class IdentificadorExacto(Func):
    """
    Convierte identificadores a una representación binaria
    para compararlos respetando mayúsculas, minúsculas
    y espacios.

    Compatible con MySQL y PostgreSQL.
    """

    arity = 1
    output_field = BinaryField()

    def as_mysql(self, compiler, connection, **extra_context):
        return super().as_sql(
            compiler,
            connection,
            template="CAST(%(expressions)s AS BINARY)",
            **extra_context,
        )

    def as_postgresql(
        self,
        compiler,
        connection,
        **extra_context,
    ):
        return super().as_sql(
            compiler,
            connection,
            template="convert_to(%(expressions)s, 'UTF8')",
            **extra_context,
        )

    def as_sqlite(self, compiler, connection, **extra_context):
        return super().as_sql(
            compiler,
            connection,
            template="CAST(%(expressions)s AS BLOB)",
            **extra_context,
        )
