from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.core.exceptions import PermissionDenied
from django.db.models import Exists, OuterRef, Q

from web.models import (
    EventoWhatsApp,
    Imagen,
    PaqueteImagen,
    Sector,
    VentaFotografias,
)

from web.services.creditos import (
    validar_imagenes_seleccionadas,
    cerrar_operacion,
)

from web.services.consulta_operaciones import (
    obtener_unidad_venta_operativa,
)

from web.services.whatsapp_solicitudes import (
    normalizar_whatsapp_mexico,
    validar_remitente_whatsapp,
)

from web.services.whatsapp_imagenes import (
    preparar_solicitud_envio_whatsapp,
)

@transaction.atomic
def registrar_venta_pendiente(
    *,
    usuario,
    codigo_proceso,
    imagenes_ids,
    telefono,
):
    codigo_proceso = (codigo_proceso or "").strip()

    if not codigo_proceso:
        raise ValueError(
            "El código de operación es obligatorio."
        )

    unidad_venta = obtener_unidad_venta_operativa(
        usuario,
    )

    if unidad_venta is None:
        raise ValueError(
            "El usuario no tiene una Unidad de Venta asignada."
        )

    telefono = normalizar_whatsapp_mexico(telefono)

    # Mantener el orden de bloqueos utilizado
    # por los servicios financieros existentes.
    Sector.objects.select_for_update().get(
        pk=unidad_venta.sector_id,
    )

    paquetes = list(
        PaqueteImagen.objects
        .select_for_update()
        .filter(codigo_proceso=codigo_proceso)
        .order_by("pk")
    )

    if not paquetes:
        raise ValueError(
            "No se encontró la operación."
        )

    if any(
        paquete.unidad_venta_id != unidad_venta.pk
        for paquete in paquetes
    ):
        raise ValueError(
            "La operación no pertenece a la Unidad de Venta."
        )

    if not all(
        paquete.estado == PaqueteImagen.EstadoPaquete.LISTO
        for paquete in paquetes
    ):
        raise ValueError(
            "La operación no está disponible para selección."
        )

    fecha_limite = timezone.now() - timedelta(
        hours=settings.HORAS_CONSERVACION_IMAGENES,
    )

    if any(
        paquete.fecha_fin_proceso is None
        or paquete.fecha_fin_proceso <= fecha_limite
        for paquete in paquetes
    ):
        raise ValueError(
            "La operación ha vencido."
        )

    venta = (
        VentaFotografias.objects
        .select_for_update()
        .filter(codigo_proceso=codigo_proceso)
        .first()
    )

    if venta is not None:

        if venta.unidad_venta_id != unidad_venta.pk:
            raise ValueError(
                "La venta no pertenece a la Unidad de Venta."
            )

        if venta.estado != VentaFotografias.EstadoVenta.PENDIENTE:
            raise ValueError(
                "La venta ya no puede modificarse."
            )

    validar_imagenes_seleccionadas(
        codigo_proceso,
        imagenes_ids,
    )

    imagenes_operacion = Imagen.objects.filter(
        paquete__in=paquetes,
    )

    seleccion_anterior = set(
        imagenes_operacion
        .filter(seleccionada=True)
        .values_list("pk", flat=True)
    )

    seleccion_nueva = set(imagenes_ids)

    cambio_seleccion = (
        seleccion_anterior != seleccion_nueva
    )

    cambio_telefono = any(
        paquete.whatsapp_destino != telefono
        for paquete in paquetes
    )

    if venta is None:

        venta = VentaFotografias.objects.create(
            codigo_proceso=codigo_proceso,
            unidad_venta=unidad_venta,
        )

    elif cambio_seleccion or cambio_telefono:

        venta.version_autorizacion += 1
        venta.evento_solicitud = None

        venta.save(
            update_fields=[
                "version_autorizacion",
                "evento_solicitud",
            ],
        )

    if cambio_seleccion:

        imagenes_operacion.filter(
            seleccionada=True,
        ).exclude(
            pk__in=seleccion_nueva,
        ).update(
            seleccionada=False,
        )

        imagenes_operacion.filter(
            pk__in=seleccion_nueva,
            seleccionada=False,
        ).update(
            seleccionada=True,
        )

    if cambio_telefono:

        PaqueteImagen.objects.filter(
            pk__in=[
                paquete.pk
                for paquete in paquetes
            ],
        ).update(
            whatsapp_destino=telefono,
        )

    return venta

def buscar_ventas_pendientes(*, usuario, telefono):

    unidad_venta = obtener_unidad_venta_operativa(
        usuario
    )

    if unidad_venta is None:
        raise PermissionDenied(
            "El usuario no tiene acceso a Caja."
        )

    telefono = normalizar_whatsapp_mexico(
        telefono
    )

    fecha_limite = timezone.now() - timedelta(
        hours=settings.HORAS_CONSERVACION_IMAGENES,
    )

    paquetes = PaqueteImagen.objects.filter(
        codigo_proceso=OuterRef("codigo_proceso"),
    )

    paquetes_invalidos = paquetes.filter(
        ~Q(unidad_venta_id=unidad_venta.pk)
        | ~Q(estado=PaqueteImagen.EstadoPaquete.LISTO)
        | ~Q(whatsapp_destino=telefono)
        | Q(fecha_fin_proceso__isnull=True)
        | Q(fecha_fin_proceso__lte=fecha_limite)
    )

    return list(
        VentaFotografias.objects.filter(
            unidad_venta=unidad_venta,
            estado=VentaFotografias.EstadoVenta.PENDIENTE,
        )
        .filter(
            Exists(paquetes),
            ~Exists(paquetes_invalidos),
        )
        .order_by(
            "-fecha_creacion",
            "-pk",
        )
    )

@transaction.atomic
def confirmar_pago_venta(*, usuario, codigo_proceso):

    codigo_proceso = (codigo_proceso or "").strip()

    if not codigo_proceso:
        raise ValueError(
            "El código de operación es obligatorio."
        )

    unidad_venta = obtener_unidad_venta_operativa(
        usuario
    )

    if unidad_venta is None:
        raise PermissionDenied(
            "El usuario no tiene acceso a Caja."
        )

    # Bloquear el Sector.
    Sector.objects.select_for_update().get(
        pk=unidad_venta.sector_id,
    )

    # Bloquear los paquetes de la operación.
    paquetes = list(
        PaqueteImagen.objects.select_for_update()
        .filter(codigo_proceso=codigo_proceso)
        .order_by("pk")
    )

    if not paquetes:
        raise ValueError(
            "No se encontró la operación."
        )

    if any(
        paquete.unidad_venta_id != unidad_venta.pk
        for paquete in paquetes
    ):
        raise PermissionDenied(
            "La operación no pertenece a la Unidad de Venta."
        )

    # Bloquear la venta.
    venta = (
        VentaFotografias.objects.select_for_update()
        .filter(
            codigo_proceso=codigo_proceso,
            unidad_venta=unidad_venta,
        )
        .first()
    )

    if venta is None:
        raise ValueError(
            "No se encontró la venta."
        )

    # Evitar confirmar dos veces el mismo pago.
    if venta.estado == VentaFotografias.EstadoVenta.PAGADO:

        return venta

    if venta.estado != VentaFotografias.EstadoVenta.PENDIENTE:
        raise ValueError(
            "La venta no está pendiente de pago."
        )

    # Verificar que la operación no haya vencido.
    fecha_limite = timezone.now() - timedelta(
        hours=settings.HORAS_CONSERVACION_IMAGENES,
    )

    if any(
        paquete.fecha_fin_proceso is None
        or paquete.fecha_fin_proceso <= fecha_limite
        for paquete in paquetes
    ):
        raise ValueError(
            "La operación ha vencido."
        )

    # Recuperar la selección previamente registrada.
    imagenes_ids = list(
        Imagen.objects.filter(
            paquete__in=paquetes,
            seleccionada=True,
        )
        .order_by("pk")
        .values_list("pk", flat=True)
    )

    # Reutilizar el cierre y consumo de créditos.
    cerrar_operacion(
        codigo_proceso=codigo_proceso,
        imagenes_ids=imagenes_ids,
    )

    # Registrar la confirmación comercial del pago.
    venta.estado = VentaFotografias.EstadoVenta.PAGADO
    venta.fecha_pago = timezone.now()
    venta.confirmado_por = usuario

    venta.save(
        update_fields=[
            "estado",
            "fecha_pago",
            "confirmado_por",
        ],
    )

    programar_entrega_venta_si_autorizada(
        codigo_proceso=venta.codigo_proceso,
    )

    return venta

@transaction.atomic
def programar_entrega_venta_si_autorizada(
    *,
    codigo_proceso,
):
    """
    Programa la entrega cuando la venta está pagada
    y cuenta con autorización WhatsApp.

    No envía mensajes ni consume créditos.

    Devuelve (intento_id, cantidad_imagenes)
    o None cuando no corresponde programar la entrega.
    """

    referencia = (
        VentaFotografias.objects
        .filter(codigo_proceso=codigo_proceso)
        .select_related("unidad_venta")
        .first()
    )

    if referencia is None:
        return None

    # Mantener el orden de bloqueos.
    Sector.objects.select_for_update().get(
        pk=referencia.unidad_venta.sector_id,
    )

    paquetes = list(
        PaqueteImagen.objects.select_for_update()
        .filter(codigo_proceso=codigo_proceso)
        .order_by("pk")
    )

    venta = VentaFotografias.objects.select_for_update().get(
        pk=referencia.pk,
    )

    # Sin pago no se programa ninguna entrega.
    if venta.estado != VentaFotografias.EstadoVenta.PAGADO:
        return None

    # Sin autorización WhatsApp se espera al cliente.
    if venta.evento_solicitud_id is None:
        return None

    # Respetar el plazo de conservación.
    fecha_limite = timezone.now() - timedelta(
        hours=settings.HORAS_CONSERVACION_IMAGENES,
    )

    if not paquetes or any(
        paquete.fecha_cierre is None
        or paquete.fecha_cierre <= fecha_limite
        for paquete in paquetes
    ):
        return None

    # Utilizar el destinatario previamente autorizado.
    destinatario = paquetes[0].whatsapp_destino

    # Una sola entrega inicial por versión.
    clave_solicitud = (
        f"VENTA-{venta.codigo_proceso}"
        f"-V{venta.version_autorizacion}"
    )

    return preparar_solicitud_envio_whatsapp(
        codigo_proceso=venta.codigo_proceso,
        destinatario=destinatario,
        clave_solicitud=clave_solicitud,
    )

@transaction.atomic
def registrar_autorizacion_whatsapp(
    *,
    codigo_proceso: str,
    version_autorizacion: int,
    evento_id: int,
    numero_intento: int,
):
    """
    Registra la autorización WhatsApp del cliente.

    Conserva la primera autorización válida para
    la versión vigente de la venta.

    No modifica fotografías, no consume créditos
    ni programa entregas.
    """

    referencia = (
        VentaFotografias.objects
        .select_related("unidad_venta")
        .filter(codigo_proceso=codigo_proceso)
        .first()
    )

    if referencia is None:
        raise ValueError(
            "No se encontró la venta."
        )

    # Mantener el mismo orden de bloqueo
    # utilizado por los servicios comerciales.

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

    evento = (
        EventoWhatsApp.objects
        .select_for_update()
        .filter(
            pk=evento_id,
            tipo=EventoWhatsApp.Tipo.MENSAJE,
            estado_procesamiento=(
                EventoWhatsApp.EstadoProcesamiento.PROCESANDO
            ),
            intentos_procesamiento=numero_intento,
        )
        .first()
    )

    if evento is None:
        raise ValueError(
            "El intento de procesamiento ya no está vigente."
        )

    if venta.estado == VentaFotografias.EstadoVenta.CANCELADO:
        raise ValueError(
            "La venta está cancelada."
        )

    if venta.version_autorizacion != version_autorizacion:
        raise ValueError(
            "El código QR ya no corresponde "
            "a la selección vigente."
        )

    if not paquetes:
        raise ValueError(
            "No se encontró la operación."
        )

    if any(
        paquete.unidad_venta_id != venta.unidad_venta_id
        for paquete in paquetes
    ):
        raise ValueError(
            "La operación no corresponde a la venta."
        )

    validar_remitente_whatsapp(
        codigo_proceso=codigo_proceso,
        telefono_remitente=evento.telefono,
    )

    fecha_limite = timezone.now() - timedelta(
        hours=settings.HORAS_CONSERVACION_IMAGENES,
    )

    if venta.estado == VentaFotografias.EstadoVenta.PENDIENTE:

        if any(
            paquete.estado != PaqueteImagen.EstadoPaquete.LISTO
            or paquete.fecha_fin_proceso is None
            or paquete.fecha_fin_proceso <= fecha_limite
            for paquete in paquetes
        ):
            raise ValueError(
                "La operación no está disponible "
                "o ha vencido."
            )

    elif venta.estado == VentaFotografias.EstadoVenta.PAGADO:

        if any(
            paquete.estado != PaqueteImagen.EstadoPaquete.CERRADO
            or paquete.fecha_cierre is None
            or paquete.fecha_cierre <= fecha_limite
            for paquete in paquetes
        ):
            raise ValueError(
                "El plazo de conservación de las "
                "fotografías ha vencido."
            )

    else:
        raise ValueError(
            "La venta no admite autorizaciones."
        )

    # Conservar la primera autorización válida.

    if venta.evento_solicitud_id is None:

        venta.evento_solicitud = evento

        venta.save(
            update_fields=["evento_solicitud"],
        )

    return venta
