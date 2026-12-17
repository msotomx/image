import logging

from django.db import transaction

from web.models import EventoWhatsApp

from web.services.whatsapp_procesamiento import (
    reclamar_evento_whatsapp,
    confirmar_evento_whatsapp,
    registrar_error_evento_whatsapp,
    liberar_evento_whatsapp,
)

from web.services.whatsapp_solicitudes import (
    validar_solicitud_whatsapp,
)

from web.services.ventas import (
    registrar_autorizacion_whatsapp,
    programar_entrega_venta_si_autorizada,
)


logger = logging.getLogger(__name__)


def procesar_mensaje_whatsapp(evento_id: int) -> bool:
    """
    Procesa una solicitud entrante de fotografías.

    Valida la referencia firmada y registra
    la autorización del cliente.

    Programa la entrega únicamente si la venta
    está pagada.

    No envía fotografías ni consume créditos.
    """

    evento = EventoWhatsApp.objects.filter(
        pk=evento_id,
        tipo=EventoWhatsApp.Tipo.MENSAJE,
    ).first()

    if evento is None:
        return False

    numero_intento = reclamar_evento_whatsapp(
        evento_id,
    )

    if numero_intento is None:
        return False

    try:

        contenido = evento.contenido

        if contenido.get("type") != "text":
            raise ValueError(
                "El mensaje recibido no es de texto."
            )

        texto = contenido.get(
            "text", {}
        ).get("body", "")

        codigo_proceso, version_autorizacion, _ = (
            validar_solicitud_whatsapp(
                texto=texto,
                telefono_remitente=evento.telefono,
                fecha_referencia=evento.fecha_recepcion,
            )
        )

        with transaction.atomic():

            registrar_autorizacion_whatsapp(
                codigo_proceso=codigo_proceso,
                version_autorizacion=version_autorizacion,
                evento_id=evento_id,
                numero_intento=numero_intento,
            )

            try:

                programar_entrega_venta_si_autorizada(
                    codigo_proceso=codigo_proceso,
                )

            except ValueError as error:

                raise RuntimeError(
                    "No fue posible preparar "
                    "la entrega WhatsApp."
                ) from error

            confirmado = confirmar_evento_whatsapp(
                evento_id,
                numero_intento,
            )

            if not confirmado:
                raise RuntimeError(
                    "No fue posible confirmar "
                    "el procesamiento del evento."
                )

        return True

    except ValueError as error:

        logger.warning(
            "Solicitud WhatsApp rechazada. Evento=%s: %s",
            evento_id,
            error,
        )

        registrar_error_evento_whatsapp(
            evento_id,
            str(error),
            numero_intento,
        )

        return False

    except Exception:

        logger.exception(
            "Error inesperado procesando mensaje WhatsApp %s",
            evento_id,
        )

        liberar_evento_whatsapp(
            evento_id,
            numero_intento,
        )

        return False
