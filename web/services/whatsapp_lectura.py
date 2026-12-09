from django.db import transaction

from web.models import (
    IntentoEntrega,
    IntentoEntregaImagen,
    PaqueteImagen,
)

from web.services.whatsapp_preparacion import (
    MAX_BYTES_IMAGEN_ENTRADA,
)


@transaction.atomic
def leer_fotografia_whatsapp(
    entrega_imagen_id: int,
) -> tuple[bytes, str]:
    """
    Lee una fotografía procesada para su envío por WhatsApp.

    Protege la lectura mediante el bloqueo de los paquetes
    de la operación, utilizando el mismo orden de bloqueo
    que el servicio de limpieza.

    Devuelve el contenido en bytes y el nombre del archivo.

    No modifica estados, archivos ni créditos.
    """

    codigo_proceso = (
        IntentoEntregaImagen.objects
        .filter(pk=entrega_imagen_id)
        .values_list(
            "imagen__paquete__codigo_proceso",
            flat=True,
        )
        .first()
    )

    if codigo_proceso is None:
        raise ValueError(
            "No existe la entrega de la fotografía."
        )

    paquetes = list(
        PaqueteImagen.objects
        .select_for_update()
        .filter(codigo_proceso=codigo_proceso)
        .order_by("pk")
    )

    if not paquetes:
        raise ValueError(
            "No existen paquetes para la operación."
        )

    entrega = (
        IntentoEntregaImagen.objects
        .select_related("imagen")
        .filter(
            pk=entrega_imagen_id,
            imagen__paquete__in=paquetes,
            intento__canal=IntentoEntrega.Canal.WHATSAPP,
            intento__estado=IntentoEntrega.Estado.ENVIANDO,
            estado=IntentoEntregaImagen.Estado.ENVIANDO,
        )
        .first()
    )

    if entrega is None:
        raise ValueError(
            "La fotografía no se encuentra "
            "en estado de envío."
        )

    archivo = entrega.imagen.imagen_procesada

    if not archivo:
        raise ValueError(
            "Archivo procesado no disponible."
        )

    nombre = archivo.name

    if not archivo.storage.exists(nombre):
        raise ValueError(
            "Archivo procesado no disponible."
        )

    with archivo.open("rb") as contenido_archivo:
        contenido = contenido_archivo.read(
            MAX_BYTES_IMAGEN_ENTRADA + 1
        )

    if not contenido:
        raise ValueError(
            "El contenido de la fotografía está vacío."
        )

    if len(contenido) > MAX_BYTES_IMAGEN_ENTRADA:
        raise ValueError(
            "La fotografía supera el tamaño "
            "máximo permitido de entrada."
        )

    return contenido, nombre
