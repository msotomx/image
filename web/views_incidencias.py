from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from datetime import timedelta
from django.conf import settings
from django.utils import timezone
from django.db.models import (
    Count,
    OuterRef,
    Q,
    Subquery,
)
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import (
    require_GET,
    require_POST,
)

from web.models import (
    IntentoProcesamiento,
    PaqueteImagen,
)

from web.services.permisos import (
    es_administrador,
    validar_permiso_administrativo,
    validar_permiso_gestion_incidencias,
)
from web.services.incidencias import (
    ESTADOS_INTENTO_FALLIDO,
    autorizar_reintento_procesamiento,
    cancelar_incidencia,
    incidencia_esta_vencida,
)
from web.services.consulta_incidencias import (
    consultar_incidencias,
    clasificar_incidencias,
)

REGISTROS_POR_PAGINA = 25


@login_required
@never_cache
@require_GET
def incidencias_lista(request):

    validar_permiso_gestion_incidencias(
        request.user,
    )

    q = request.GET.get("q", "").strip()[:40]

    incidencias = consultar_incidencias(
        usuario=request.user,
        filtros={
            "q": q,
        },
    )

    paginador = Paginator(
        incidencias,
        REGISTROS_POR_PAGINA,
    )

    pagina = paginador.get_page(
        request.GET.get("page"),
    )

    ahora = timezone.now()

    incidencias_pagina = clasificar_incidencias(
        pagina.object_list,
        ahora=ahora,
    )

    pagina.object_list = incidencias_pagina

    parametros = request.GET.copy()
    parametros.pop("page", None)

    contexto = {
        "incidencias": pagina.object_list,
        "pagina": pagina,
        "total_registros": paginador.count,
        "parametros": parametros.urlencode(),
        "q": q,
        "es_administrador": es_administrador(
            request.user,
        ),
        "horas_conservacion": (
            settings.HORAS_CONSERVACION_IMAGENES
        ),
    }

    return render(
        request,
        "web/incidencias/incidencias_lista.html",
        contexto,
    )

@login_required
@never_cache
@require_GET
def incidencia_detalle(
    request,
    codigo_proceso,
):

    validar_permiso_gestion_incidencias(
        request.user,
    )

    paquetes = list(
        PaqueteImagen.objects.filter(
            codigo_proceso=codigo_proceso,
        )
        .select_related(
            "unidad_venta",
            "unidad_venta__sector",
            "unidad_venta__sector__ciudad",
            "unidad_venta__sector__ciudad__estado",
            "pago",
        )
        .order_by(
            "numero_paquete",
            "pk",
        )
    )

    if not paquetes:
        raise Http404(
            "La operación no existe."
        )

    if any(
        paquete.codigo_proceso != codigo_proceso
        for paquete in paquetes
    ):
        raise Http404(
            "La operación no existe."
        )

    intentos = list(
        IntentoProcesamiento.objects.filter(
            codigo_proceso=codigo_proceso,
        )
        .select_related(
            "autorizado_por",
            "cancelado_por",
        )
        .order_by(
            "numero_intento",
            "pk",
        )
    )

    if any(
        intento.codigo_proceso != codigo_proceso
        for intento in intentos
    ):
        raise Http404(
            "Historial de operación inconsistente."
        )

    ultimo_intento = (
        intentos[-1]
        if intentos
        else None
    )

    operacion_inconsistente = (
        len(paquetes) not in (1, 2)
        or len({
            paquete.unidad_venta_id
            for paquete in paquetes
        }) != 1
        or len({
            paquete.imagen_original.name
            for paquete in paquetes
        }) != 1
        or len({
            paquete.estado
            for paquete in paquetes
        }) != 1
    )

    unidad_venta = (
        None
        if operacion_inconsistente
        else paquetes[0].unidad_venta
    )

    creditos_reservados = sum(
        paquete.estado_credito
        == PaqueteImagen.EstadoCredito.RESERVADO
        for paquete in paquetes
    )

    creditos_liberados = sum(
        paquete.estado_credito
        == PaqueteImagen.EstadoCredito.LIBERADO
        for paquete in paquetes
    )

    creditos_consumidos = sum(
        paquete.estado_credito
        == PaqueteImagen.EstadoCredito.CONSUMIDO
        for paquete in paquetes
    )

    total_automaticos = sum(
        intento.autorizado_por_id is None
        and intento.fecha_inicio is not None
        for intento in intentos
    )

    total_manuales = sum(
        intento.autorizado_por_id is not None
        and intento.fecha_inicio is not None
        for intento in intentos
    )

    operacion_suspendida = (
        not operacion_inconsistente
        and all(
            paquete.estado
            == PaqueteImagen.EstadoPaquete.ERROR
            and paquete.estado_credito
            == PaqueteImagen.EstadoCredito.RESERVADO
            and paquete.token_procesamiento is None
            and paquete.lease_procesamiento_hasta is None
            for paquete in paquetes
        )
    )

    incidencia_gestionable = (
        operacion_suspendida
        and ultimo_intento is not None
        and ultimo_intento.estado
        in ESTADOS_INTENTO_FALLIDO
        and ultimo_intento.fecha_fin is not None
        and not any(
            intento.fecha_cancelacion is not None
            for intento in intentos
        )
    )
    ahora = timezone.now()

    horas_conservacion = (
        settings.HORAS_CONSERVACION_IMAGENES
    )

    fecha_vencimiento = None
    incidencia_vencida = False

    if incidencia_gestionable:
        fecha_vencimiento = (
            ultimo_intento.fecha_fin
            + timedelta(
                hours=horas_conservacion,
            )
        )

        incidencia_vencida = (
            incidencia_esta_vencida(
                ultimo_intento,
                ahora=ahora,
            )
        )

    elif (
        ultimo_intento is not None
        and ultimo_intento.fecha_cancelacion is not None
        and ultimo_intento.fecha_fin is not None
        and ultimo_intento.estado
        in ESTADOS_INTENTO_FALLIDO
    ):
        fecha_vencimiento = (
            ultimo_intento.fecha_fin
            + timedelta(
                hours=horas_conservacion,
            )
        )
    
    conserva_original = all(
        bool(paquete.imagen_original)
        for paquete in paquetes
    )

    administrador = es_administrador(
        request.user,
    )

    contexto = {
        "codigo_proceso": codigo_proceso,
        "paquetes": paquetes,
        "unidad_venta": unidad_venta,

        "estado_operacion": (
            "INCONSISTENTE"
            if operacion_inconsistente
            else paquetes[0].estado
        ),

        "operacion_inconsistente": (
            operacion_inconsistente
        ),

        "intentos": intentos,
        "ultimo_intento": ultimo_intento,

        "total_intentos": len(intentos),
        "total_automaticos": total_automaticos,
        "total_manuales": total_manuales,

        "creditos_reservados": creditos_reservados,
        "creditos_liberados": creditos_liberados,
        "creditos_consumidos": creditos_consumidos,

        "conserva_original": conserva_original,

        "operacion_suspendida": operacion_suspendida,

        "incidencia_gestionable": incidencia_gestionable,

        "incidencia_vencida": incidencia_vencida,

        "fecha_vencimiento": fecha_vencimiento,

        "horas_conservacion": horas_conservacion,

        "puede_reintentar": (
            incidencia_gestionable
            and conserva_original
            and not incidencia_vencida
        ),

        "puede_cancelar": (
            incidencia_gestionable
            and administrador
        ),

        "es_administrador": administrador,
    }

    return render(
        request,
        "web/incidencias/incidencia_detalle.html",
        contexto,
    )


@login_required
@never_cache
@require_POST
def incidencia_reintentar(
    request,
    codigo_proceso,
):

    validar_permiso_gestion_incidencias(
        request.user,
    )

    motivo = request.POST.get(
        "motivo",
        "",
    ).strip()

    try:
        intento = autorizar_reintento_procesamiento(
            codigo_proceso=codigo_proceso,
            usuario=request.user,
            motivo=motivo,
        )

    except ValueError as exc:
        messages.error(
            request,
            str(exc),
        )

    else:
        messages.success(
            request,
            (
                f"Intento {intento.numero_intento} "
                "autorizado correctamente. "
                "La operación queda pendiente "
                "de procesamiento."
            ),
        )

    return redirect(
        "web:incidencia_detalle",
        codigo_proceso=codigo_proceso,
    )


@login_required
@never_cache
@require_POST
def incidencia_cancelar(
    request,
    codigo_proceso,
):

    validar_permiso_administrativo(
        request.user,
    )

    motivo = request.POST.get(
        "motivo",
        "",
    ).strip()

    try:
        cancelar_incidencia(
            codigo_proceso=codigo_proceso,
            usuario=request.user,
            motivo=motivo,
        )

    except ValueError as exc:
        messages.error(
            request,
            str(exc),
        )

    else:
        messages.success(
            request,
            (
                "La incidencia está cancelada "
                "definitivamente y sus créditos "
                "reservados fueron liberados."
            ),
        )

    return redirect(
        "web:incidencia_detalle",
        codigo_proceso=codigo_proceso,
    )
