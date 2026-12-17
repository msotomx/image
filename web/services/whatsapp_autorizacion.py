from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from web.models import (
    PaqueteImagen,
    Sector,
    VentaFotografias,
)

from web.services.whatsapp_solicitudes import (
    validar_remitente_whatsapp,
)


def validar_entrega_whatsapp_autorizada(
    *,
    codigo_proceso: str,
    destinatario: str,
) -> str:
    """
    Comprueba que una entrega WhatsApp esté
    comercialmente autorizada.

    Debe ejecutarse dentro de la transacción
    que autoriza o reclama el intento.

    Devuelve el destinatario normalizado.

    No modifica fotografías ni consume créditos.
    """

    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError(
            "La validación debe ejecutarse "
            "dentro de una transacción."
        )

    referencia = (
        VentaFotografias.objects
        .select_related("unidad_venta")
        .filter(codigo_proceso=codigo_proceso)
        .first()
    )

    if referencia is None:
        raise ValueError(
            "La operación no tiene una venta registrada."
        )

    Sector.objects.select_for_update().get(
        pk=referencia.unidad_venta.sector_id,
    )

    paquetes = list(
        PaqueteImagen.objects
        .select_for_update()
        .filter(codigo_proceso=codigo_proceso)
        .order_by("pk")
    )

    venta = (
        VentaFotografias.objects
        .select_for_update()
        .get(pk=referencia.pk)
    )

    if venta.estado != VentaFotografias.EstadoVenta.PAGADO:
        raise ValueError(
            "La venta no está pagada."
        )

    if venta.evento_solicitud_id is None:
        raise ValueError(
            "La venta no tiene autorización WhatsApp."
        )

    fecha_limite = timezone.now() - timedelta(
        hours=settings.HORAS_CONSERVACION_IMAGENES,
    )

    if not paquetes or any(
        paquete.fecha_cierre is None
        or paquete.fecha_cierre <= fecha_limite
        for paquete in paquetes
    ):
        raise ValueError(
            "El plazo de conservación de las "
            "fotografías ha vencido."
        )

    return validar_remitente_whatsapp(
        codigo_proceso=codigo_proceso,
        telefono_remitente=destinatario,
    )
