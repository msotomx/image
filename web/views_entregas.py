from datetime import date

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from web.models import (
    Estado,
    Ciudad,
    Sector,
    UnidadVenta,
    IntentoEntrega,
)

from web.services.permisos import (
    es_administrador,
    validar_permiso_consulta_global,
)

from web.services.consulta_entregas import (
    ESTADOS_ENTREGA,
    ESTADOS_IMAGEN_ENTREGA,
    TIPOS_EVENTO_WHATSAPP,
    ESTADOS_EVENTO_WHATSAPP,
    consultar_entregas_whatsapp,
    obtener_detalle_entrega_whatsapp,
    consultar_eventos_whatsapp,
    obtener_detalle_evento_whatsapp,
)


REGISTROS_POR_PAGINA = 25


def _obtener_id_filtro(valor, queryset):
    """
    Valida un identificador recibido como filtro.
    """

    try:
        identificador = int(valor)
    except (TypeError, ValueError):
        return None

    if not 1 <= identificador <= 9223372036854775807:
        return None

    if not queryset.filter(pk=identificador).exists():
        return None

    return identificador


def _obtener_fecha_filtro(valor):
    """
    Convierte una fecha ISO recibida por GET.
    """

    if not valor:
        return None

    try:
        return date.fromisoformat(valor)
    except (TypeError, ValueError):
        return None


def _obtener_texto_filtro(request, campo, longitud):
    return request.GET.get(campo, "").strip()[:longitud]


def _obtener_filtros_geograficos(request):
    """
    Construye los filtros geográficos dependientes.

    Estado -> Ciudad -> Sector -> Unidad de Venta.
    """

    estados = Estado.objects.order_by(
        "nombre", "pk"
    )

    estado_id = _obtener_id_filtro(
        request.GET.get("estado"),
        estados,
    )

    ciudades = Ciudad.objects.order_by(
        "nombre", "pk"
    )

    if estado_id:
        ciudades = ciudades.filter(
            estado_id=estado_id,
        )

    ciudad_id = _obtener_id_filtro(
        request.GET.get("ciudad"),
        ciudades,
    )

    sectores = Sector.objects.order_by(
        "nombre", "pk"
    )

    if estado_id:
        sectores = sectores.filter(
            ciudad__estado_id=estado_id,
        )

    if ciudad_id:
        sectores = sectores.filter(
            ciudad_id=ciudad_id,
        )

    sector_id = _obtener_id_filtro(
        request.GET.get("sector"),
        sectores,
    )

    unidades_venta = UnidadVenta.objects.order_by(
        "nombre", "pk"
    )

    if estado_id:
        unidades_venta = unidades_venta.filter(
            sector__ciudad__estado_id=estado_id,
        )

    if ciudad_id:
        unidades_venta = unidades_venta.filter(
            sector__ciudad_id=ciudad_id,
        )

    if sector_id:
        unidades_venta = unidades_venta.filter(
            sector_id=sector_id,
        )

    unidad_venta_id = _obtener_id_filtro(
        request.GET.get("unidad_venta"),
        unidades_venta,
    )

    return {
        "filtros": {
            "estado": estado_id,
            "ciudad": ciudad_id,
            "sector": sector_id,
            "unidad_venta": unidad_venta_id,
        },
        "estados": estados,
        "ciudades": ciudades,
        "sectores": sectores,
        "unidades_venta": unidades_venta,
    }


def _validar_periodo(request, filtros):
    fecha_desde = filtros.get("fecha_desde")
    fecha_hasta = filtros.get("fecha_hasta")

    if (
        fecha_desde
        and fecha_hasta
        and fecha_desde > fecha_hasta
    ):
        messages.error(
            request,
            "La fecha inicial no puede ser "
            "posterior a la fecha final.",
        )
        return False

    return True


def _paginar_consulta(request, queryset):
    """
    Pagina una consulta y conserva los filtros GET.
    """

    paginador = Paginator(
        queryset,
        REGISTROS_POR_PAGINA,
    )

    pagina = paginador.get_page(
        request.GET.get("page")
    )

    parametros = request.GET.copy()
    parametros.pop("page", None)

    return {
        "pagina": pagina,
        "total_registros": paginador.count,
        "parametros": parametros.urlencode(),
    }


@login_required
@never_cache
@require_GET
def entregas_whatsapp_lista(request):
    """
    Consulta administrativa de intentos de entrega
    por WhatsApp.
    """

    validar_permiso_consulta_global(request.user)

    geografia = _obtener_filtros_geograficos(
        request
    )

    filtros = {
        **geografia["filtros"],
        "codigo_proceso": _obtener_texto_filtro(
            request, "codigo_proceso", 40
        ),
        "destinatario": _obtener_texto_filtro(
            request, "destinatario", 254
        ),
        "estado_entrega": request.GET.get(
            "estado_entrega", ""
        ),
        "estado_imagen": request.GET.get(
            "estado_imagen", ""
        ),
        "fecha_desde": _obtener_fecha_filtro(
            request.GET.get("fecha_desde")
        ),
        "fecha_hasta": _obtener_fecha_filtro(
            request.GET.get("fecha_hasta")
        ),
    }

    entregas = consultar_entregas_whatsapp(
        usuario=request.user,
        filtros=filtros,
    )

    if not _validar_periodo(request, filtros):
        entregas = entregas.none()

    paginacion = _paginar_consulta(
        request,
        entregas,
    )

    contexto = {
        "titulo": "Entregas WhatsApp",
        "filtros": filtros,
        "estados": geografia["estados"],
        "ciudades": geografia["ciudades"],
        "sectores": geografia["sectores"],
        "unidades_venta": geografia["unidades_venta"],
        "estados_entrega": ESTADOS_ENTREGA,
        "estados_imagen": ESTADOS_IMAGEN_ENTREGA,
        "entregas": paginacion["pagina"].object_list,
        "es_administrador": es_administrador(
            request.user
        ),
        **paginacion,
    }

    return render(
        request,
        "web/entregas/entregas_whatsapp_lista.html",
        contexto,
    )


@login_required
@never_cache
@require_GET
def entrega_whatsapp_detalle(request, intento_id):
    """
    Consulta de un intento WhatsApp y sus fotografías.

    No realiza envíos ni registra revisiones.
    """

    validar_permiso_consulta_global(request.user)

    detalle = obtener_detalle_entrega_whatsapp(
        usuario=request.user,
        intento_id=intento_id,
    )

    if detalle is None:
        raise Http404(
            "No existe el intento de entrega WhatsApp."
        )

    intento = detalle["intento"]

    administrador = es_administrador(
        request.user
    )

    puede_revisar = (
        administrador
        and intento.estado == IntentoEntrega.Estado.ENVIANDO
        and intento.fecha_revision is None
    )

    contexto = {
        **detalle,
        "titulo": "Detalle de entrega WhatsApp",
        "es_administrador": administrador,
        "puede_revisar": puede_revisar,
    }

    return render(
        request,
        "web/entregas/entrega_whatsapp_detalle.html",
        contexto,
    )


@login_required
@never_cache
@require_GET
def eventos_whatsapp_lista(request):
    """
    Consulta administrativa de eventos recibidos
    mediante el webhook de WhatsApp.
    """

    validar_permiso_consulta_global(request.user)

    filtros = {
        "tipo": request.GET.get(
            "tipo", ""
        ),
        "estado_procesamiento": request.GET.get(
            "estado_procesamiento", ""
        ),
        "telefono": _obtener_texto_filtro(
            request, "telefono", 30
        ),
        "mensaje_id": _obtener_texto_filtro(
            request, "mensaje_id", 255
        ),
        "estado_mensaje": _obtener_texto_filtro(
            request, "estado_mensaje", 30
        ),
        "fecha_desde": _obtener_fecha_filtro(
            request.GET.get("fecha_desde")
        ),
        "fecha_hasta": _obtener_fecha_filtro(
            request.GET.get("fecha_hasta")
        ),
    }

    eventos = consultar_eventos_whatsapp(
        usuario=request.user,
        filtros=filtros,
    )

    if not _validar_periodo(request, filtros):
        eventos = eventos.none()

    paginacion = _paginar_consulta(
        request,
        eventos,
    )

    contexto = {
        "titulo": "Eventos WhatsApp",
        "filtros": filtros,
        "tipos_evento": TIPOS_EVENTO_WHATSAPP,
        "estados_evento": ESTADOS_EVENTO_WHATSAPP,
        "eventos": paginacion["pagina"].object_list,
        "es_administrador": es_administrador(
            request.user
        ),
        **paginacion,
    }

    return render(
        request,
        "web/entregas/eventos_whatsapp_lista.html",
        contexto,
    )


@login_required
@never_cache
@require_GET
def evento_whatsapp_detalle(request, evento_id):
    """
    Consulta individual de un evento WhatsApp.

    No procesa nuevamente el evento ni modifica
    su estado.
    """

    validar_permiso_consulta_global(request.user)

    evento = obtener_detalle_evento_whatsapp(
        usuario=request.user,
        evento_id=evento_id,
    )

    if evento is None:
        raise Http404(
            "No existe el evento WhatsApp."
        )

    contexto = {
        "titulo": "Detalle de evento WhatsApp",
        "evento": evento,
        "es_administrador": es_administrador(
            request.user
        ),
    }

    return render(
        request,
        "web/entregas/evento_whatsapp_detalle.html",
        contexto,
    )
