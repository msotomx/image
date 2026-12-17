from django.core.exceptions import PermissionDenied
from django.db.models import (
    CharField,
    Count,
    IntegerField,
    OuterRef,
    Subquery,
    Value,
)
from django.db.models.functions import Coalesce

from web.models import (
    Imagen,
    PaqueteImagen,
    VentaFotografias,
)

from web.services.permisos_reportes import (
    obtener_ambito_reportes,
)

from web.services.whatsapp_solicitudes import (
    normalizar_whatsapp_mexico,
)


def obtener_ambito_ventas(usuario):
    """
    Autoriza la consulta comercial exclusivamente
    a usuarios de Sector y Unidad de Venta.
    """

    ambito = obtener_ambito_reportes(usuario)

    if ambito.perfil not in (
        "SECTOR",
        "UNIDAD_VENTA",
    ):

        raise PermissionDenied(
            "No tiene autorización para consultar "
            "el historial de ventas."
        )

    return ambito


def obtener_ventas_consultables(*, usuario):
    """
    Obtiene las ventas según el ámbito comercial
    autorizado del usuario.

    Sector:
        Ventas de sus Unidades de Venta.

    Unidad de Venta:
        Exclusivamente sus propias ventas.

    Incluye ventas cuyos archivos fueron eliminados.
    """

    ambito = obtener_ambito_ventas(usuario)

    ventas = VentaFotografias.objects.select_related(
        "unidad_venta",
    )

    if ambito.perfil == "SECTOR":

        ventas = ventas.filter(
            unidad_venta__sector_id=ambito.sector_id,
        )

    else:

        ventas = ventas.filter(
            unidad_venta_id=ambito.unidad_venta_id,
        )

    telefono = (
        PaqueteImagen.objects.filter(
            codigo_proceso=OuterRef("codigo_proceso"),
            unidad_venta_id=OuterRef("unidad_venta_id"),
        )
        .order_by("numero_paquete", "pk")
        .values("whatsapp_destino")[:1]
    )

    fotografias = (
        Imagen.objects.filter(
            paquete__codigo_proceso=OuterRef(
                "codigo_proceso"
            ),
            paquete__unidad_venta_id=OuterRef(
                "unidad_venta_id"
            ),
            seleccionada=True,
        )
        .order_by()
        .values("paquete__codigo_proceso")
        .annotate(total=Count("pk"))
        .values("total")[:1]
    )

    creditos = (
        PaqueteImagen.objects.filter(
            codigo_proceso=OuterRef("codigo_proceso"),
            unidad_venta_id=OuterRef("unidad_venta_id"),
            estado_credito=PaqueteImagen.EstadoCredito.CONSUMIDO,
        )
        .order_by()
        .values("codigo_proceso")
        .annotate(total=Count("pk"))
        .values("total")[:1]
    )

    return (
        ventas
        .annotate(
            telefono_whatsapp=Coalesce(
                Subquery(
                    telefono,
                    output_field=CharField(max_length=25),
                ),
                Value(""),
            ),
            total_fotografias=Coalesce(
                Subquery(
                    fotografias,
                    output_field=IntegerField(),
                ),
                Value(0),
            ),
            creditos_consumidos=Coalesce(
                Subquery(
                    creditos,
                    output_field=IntegerField(),
                ),
                Value(0),
            ),
        )
        .order_by("-fecha_creacion", "-pk")
    )

def consultar_ventas(*, usuario, filtros=None):
    """
    Aplica filtros al historial comercial.

    No modifica ventas, fotografías, pagos
    ni créditos.
    """

    filtros = filtros or {}

    ventas = obtener_ventas_consultables(
        usuario=usuario,
    )

    unidad_venta_id = filtros.get("unidad_venta")

    if unidad_venta_id:

        try:
            unidad_venta_id = int(unidad_venta_id)

        except (TypeError, ValueError):
            return ventas.none()

        if unidad_venta_id <= 0:
            return ventas.none()

        ventas = ventas.filter(
            unidad_venta_id=unidad_venta_id,
        )

    telefono = (
        filtros.get("telefono") or ""
    ).strip()

    if telefono:
        telefono = normalizar_whatsapp_mexico(
            telefono
        )

        ventas = ventas.filter(
            telefono_whatsapp=telefono,
        )

    estado = filtros.get("estado")

    if estado:
        if estado not in VentaFotografias.EstadoVenta.values:
            return ventas.none()

        ventas = ventas.filter(
            estado=estado,
        )

    fecha_desde = filtros.get("fecha_desde")
    fecha_hasta = filtros.get("fecha_hasta")

    if fecha_desde:
        ventas = ventas.filter(
            fecha_creacion__date__gte=fecha_desde,
        )

    if fecha_hasta:
        ventas = ventas.filter(
            fecha_creacion__date__lte=fecha_hasta,
        )

    return ventas
