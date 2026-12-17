import uuid
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404
from django.shortcuts import render, redirect
from django.contrib import messages
from django.db.models import Q, Count, Max
from django.db.models import Sum
from django.core.paginator import Paginator
from django.http import Http404
from django.views.decorators.cache import never_cache
from django.views.decorators.http import (
    require_GET,
    require_http_methods,
)
from datetime import timedelta
from django.conf import settings
from django.utils import timezone
from django.core.exceptions import PermissionDenied
from django.views.decorators.http import require_POST

from web.models import Sector, UnidadVenta, PaqueteImagen, Imagen
from web.models import IntentoEntrega, Estado, Ciudad, VentaFotografias
from web.forms import RecepcionImagenForm
from web.services.procesamiento import recibir_imagen, procesar_variantes

from web.services.creditos import obtener_creditos_disponibles
from web.services.intentos_entrega import (
    listar_entregas_pendientes_revision,
    registrar_revision_entrega,
    resumir_entregas_pendientes_revision,
)
from web.forms_entrega import RevisionEntregaForm
from web.services.whatsapp_qr import generar_qr_whatsapp
from web.services.permisos import (
    es_administrador,
    es_staff_operativo,
    validar_permiso_administrativo,
    validar_permiso_consulta_global,
    puede_consultar_globalmente,
)
from web.services.consulta_operaciones import (
    ESTADOS_OPERACION,
    consultar_operaciones,
    obtener_detalle_operacion,
    obtener_unidad_venta_operativa,
)
from web.forms_dashboard import (
    DashboardAdminFiltroForm,
)
from web.services.consulta_dashboard import (
    consultar_dashboard,
)
from web.services.ventas import (
    registrar_venta_pendiente,
    buscar_ventas_pendientes,
    confirmar_pago_venta,
)
from web.services.consulta_ventas import (
    consultar_ventas,
    obtener_ambito_ventas,
)

@login_required
@never_cache
def inicio(request):

    administrador = es_administrador(
        request.user
    )

    staff_operativo = es_staff_operativo(
        request.user
    )

    consulta_global = puede_consultar_globalmente(
        request.user
    )

    sector = None
    unidad_venta = None
    creditos_disponibles = None

    dashboard = None
    formulario_dashboard = None

    # Dashboard exclusivo del administrador.

    if administrador:

        datos_filtros = request.GET.copy()

        if not datos_filtros.get("periodo"):
            datos_filtros["periodo"] = "MES"

        formulario_dashboard = (
            DashboardAdminFiltroForm(
                datos_filtros
            )
        )

        if formulario_dashboard.is_valid():

            dashboard = consultar_dashboard(
                usuario=request.user,
                filtros=(
                    formulario_dashboard.cleaned_data
                ),
            )

    # Funcionalidad existente de Sectores
    # y Unidades de Venta.

    if (
        request.user.is_active
        and not request.user.is_staff
        and not request.user.is_superuser
    ):

        sector = (
            Sector.objects
            .filter(usuario=request.user)
            .select_related("ciudad")
            .first()
        )

        unidad_venta = (
            UnidadVenta.objects
            .filter(usuario=request.user)
            .select_related("sector")
            .first()
        )

        sector_saldo = (
            sector
            or (
                unidad_venta.sector
                if unidad_venta
                else None
            )
        )

        creditos_disponibles = (
            obtener_creditos_disponibles(
                sector_saldo.id
            )
            if sector_saldo
            else None
        )

    # Acceso al menú de reportes.

    puede_consultar_reportes = bool(
        consulta_global
        or (
            request.user.is_active
            and not request.user.is_staff
            and not request.user.is_superuser
            and (
                (sector is not None)
                != (unidad_venta is not None)
            )
        )
    )

    context = {
        "sector": sector,
        "unidad_venta": unidad_venta,
        "creditos_disponibles": creditos_disponibles,

        "es_administrador": administrador,
        "es_staff_operativo": staff_operativo,
        "consulta_global": consulta_global,

        "dashboard": dashboard,
        "formulario_dashboard": formulario_dashboard,
        "puede_consultar_reportes": (
            puede_consultar_reportes
        ),
    }

    return render(
        request,
        "web/inicio.html",
        context,
    )

@login_required
def recibir_fotografia(request):

    unidad_venta = obtener_unidad_venta_operativa(
        request.user
    )

    if unidad_venta is None:

        messages.error(
            request,
            "Solo las Unidades de Venta pueden "
            "enviar fotografías.",
        )

        return redirect("web:inicio")

    if not unidad_venta.activo:

        messages.error(
            request,
            "Tu Unidad de Venta está inactiva. "
            "No puedes iniciar nuevas operaciones "
            "de procesamiento de fotografías.",
        )

        return redirect("web:inicio")

    if request.method == "POST":

        form = RecepcionImagenForm(
            request.POST,
            request.FILES,
        )

        if form.is_valid():

            codigo_proceso = uuid.uuid4().hex.upper()

            try:

                paquetes = recibir_imagen(
                    unidad_venta_id=unidad_venta.pk,
                    codigo_proceso=codigo_proceso,
                    imagen_original=(
                        form.cleaned_data["imagen_original"]
                    ),
                )

            except ValueError as exc:

                messages.error(request, str(exc))

            else:

                messages.success(
                    request,
                    f"Fotografía recibida correctamente. "
                    f"Se reservaron {len(paquetes)} crédito(s) "
                    f"para generar {len(paquetes) * 3} imágenes. "
                    f"Operación: {codigo_proceso}",
                )

                return redirect(
                    "web:ver_imagenes",
                    codigo_proceso=codigo_proceso,
                )

    else:

        form = RecepcionImagenForm()

    return render(
        request,
        "web/recibir_fotografia.html",
        {"form": form},
    )

@login_required
def ver_imagenes(request, codigo_proceso):

    unidad_venta = obtener_unidad_venta_operativa(
        request.user
    )

    if unidad_venta is None:
        messages.error(
            request,
            "Solo las Unidades de Venta pueden consultar sus imágenes."
        )
        return redirect("web:inicio")

    paquetes = PaqueteImagen.objects.filter(
        codigo_proceso=codigo_proceso,
        unidad_venta=unidad_venta,
    )

    if not paquetes.exists():
        messages.error(
            request,
            "La operación no existe o no pertenece a tu Unidad de Venta."
        )
        return redirect("web:inicio")

    # Registro y modificación de venta pendiente.

    if request.method == "POST":

        accion = request.POST.get("accion", "")

        if accion == "registrar_venta_pendiente":

            try:

                imagenes_ids = [
                    int(valor)
                    for valor in request.POST.getlist(
                        "imagenes_ids"
                    )
                ]

                telefono = request.POST.get(
                    "whatsapp_cliente", ""
                ).strip()

                registrar_venta_pendiente(
                    usuario=request.user,
                    codigo_proceso=codigo_proceso,
                    imagenes_ids=imagenes_ids,
                    telefono=telefono,
                )

            except (ValueError, TypeError) as exc:

                messages.error(
                    request,
                    str(exc),
                )

            else:

                messages.success(
                    request,
                    "Selección y WhatsApp registrados correctamente. "
                    "La venta está pendiente de pago."
                )

        elif accion == "enviar_email":

            messages.error(
                request,
                "El envío por correo electrónico está deshabilitado."
            )

        else:

            messages.error(
                request,
                "Acción no válida."
            )

        return redirect(
            "web:ver_imagenes",
            codigo_proceso=codigo_proceso,
        )

    # Consultar fotografías.

    imagenes = (
        Imagen.objects.filter(
            paquete__in=paquetes,
            estado_proceso__in=[
                Imagen.EstadoProceso.PROCESADA,
                Imagen.EstadoProceso.ENVIADA,
            ],
        )
        .select_related("fondo", "paquete")
        .order_by("codigo_imagen")
    )

    # Estado operativo.

    operacion_cerrada = not paquetes.exclude(
        estado=PaqueteImagen.EstadoPaquete.CERRADO
    ).exists()

    operacion_cancelada = not paquetes.exclude(
        estado=PaqueteImagen.EstadoPaquete.CANCELADO
    ).exists()

    operacion_error = paquetes.filter(
        estado=PaqueteImagen.EstadoPaquete.ERROR
    ).exists()

    operacion_procesando = paquetes.filter(
        estado=PaqueteImagen.EstadoPaquete.PROCESANDO
    ).exists()

    operacion_lista = not paquetes.exclude(
        estado=PaqueteImagen.EstadoPaquete.LISTO
    ).exists()

    operacion_esperando = (
        not operacion_cerrada
        and not operacion_cancelada
        and not operacion_error
        and not operacion_procesando
        and not operacion_lista
    )

    # Consultar venta.

    venta = VentaFotografias.objects.filter(
        codigo_proceso=codigo_proceso,
        unidad_venta=unidad_venta,
    ).first()

    venta_pendiente = (
        venta is not None
        and venta.estado == VentaFotografias.EstadoVenta.PENDIENTE
    )

    venta_pagada = (
        venta is not None
        and venta.estado == VentaFotografias.EstadoVenta.PAGADO
    )

    venta_cancelada = (
        venta is not None
        and venta.estado == VentaFotografias.EstadoVenta.CANCELADO
    )

    # Vigencia de la operación.

    fecha_limite = timezone.now() - timedelta(
        hours=settings.HORAS_CONSERVACION_IMAGENES,
    )

    operacion_vencida = False

    if operacion_lista:

        operacion_vencida = any(
            paquete.fecha_fin_proceso is None
            or paquete.fecha_fin_proceso <= fecha_limite
            for paquete in paquetes
        )

    elif operacion_cerrada and venta_pagada:

        operacion_vencida = any(
            paquete.fecha_cierre is None
            or paquete.fecha_cierre <= fecha_limite
            for paquete in paquetes
        )

    puede_modificar_venta = (
        operacion_lista
        and not operacion_vencida
        and (
            venta is None
            or venta_pendiente
        )
    )

    # Carrusel de operaciones.

    codigos_operaciones = list(
        PaqueteImagen.objects.filter(
            unidad_venta=unidad_venta,
        )
        .exclude(
            estado__in=[
                PaqueteImagen.EstadoPaquete.CERRADO,
                PaqueteImagen.EstadoPaquete.CANCELADO,
            ],
        )
        .order_by("fecha_creacion", "id")
        .values_list("codigo_proceso", flat=True)
        .distinct()
    )

    # Evitar duplicados cuando existen dos paquetes.

    codigos_operaciones = list(
        dict.fromkeys(codigos_operaciones)
    )

    operacion_anterior = None
    operacion_siguiente = None

    total_operaciones = len(codigos_operaciones)
    numero_operacion = None

    if codigo_proceso in codigos_operaciones:

        posicion = codigos_operaciones.index(
            codigo_proceso
        )

        if posicion > 0:
            operacion_anterior = (
                codigos_operaciones[posicion - 1]
            )

        if posicion < len(codigos_operaciones) - 1:
            operacion_siguiente = (
                codigos_operaciones[posicion + 1]
            )

        numero_operacion = posicion + 1

    # WhatsApp registrado.

    telefonos_registrados = {
        (paquete.whatsapp_destino or "").strip()
        for paquete in paquetes
    }

    whatsapp_cliente = ""

    if len(telefonos_registrados) == 1:

        whatsapp_cliente = next(
            iter(telefonos_registrados),
            "",
        )

    # Solicitud de WhatsApp recibida.

    solicitud_whatsapp_recibida = (
        venta is not None
        and venta.evento_solicitud_id is not None
    )

    # Disponibilidad del QR WhatsApp.

    puede_generar_qr = (
        bool(whatsapp_cliente)
        and not operacion_vencida
        and (
            (
                venta_pendiente
                and puede_modificar_venta
            )
            or (
                venta_pagada
                and operacion_cerrada
                and not solicitud_whatsapp_recibida
            )
        )
    )

    qr_whatsapp = None

    if puede_generar_qr:

        qr_whatsapp = generar_qr_whatsapp(
            codigo_proceso,
            venta.version_autorizacion,
        )

    return render(
        request,
        "web/ver_imagenes.html",
        {
            "codigo_proceso": codigo_proceso,
            "imagenes": imagenes,

            # Estado operativo.
            "operacion_cerrada": operacion_cerrada,
            "operacion_cancelada": operacion_cancelada,
            "operacion_error": operacion_error,
            "operacion_procesando": operacion_procesando,
            "operacion_lista": operacion_lista,
            "operacion_esperando": operacion_esperando,
            "operacion_vencida": operacion_vencida,

            # Navegación.
            "operacion_anterior": operacion_anterior,
            "operacion_siguiente": operacion_siguiente,
            "total_operaciones": total_operaciones,
            "numero_operacion": numero_operacion,

            # Venta.
            "venta": venta,
            "venta_pendiente": venta_pendiente,
            "venta_pagada": venta_pagada,
            "venta_cancelada": venta_cancelada,
            "puede_modificar_venta": puede_modificar_venta,

            # WhatsApp.
            "whatsapp_cliente": whatsapp_cliente,
            "solicitud_whatsapp_recibida": (
                solicitud_whatsapp_recibida
            ),
            "puede_generar_qr": puede_generar_qr,
            "qr_whatsapp": qr_whatsapp,
        },
    )

def _obtener_id_filtro_operaciones(valor):

    try:
        identificador = int(valor)

    except (TypeError, ValueError):
        return None

    if not 1 <= identificador <= 9223372036854775807:
        return None

    return identificador


def _obtener_fecha_filtro_operaciones(valor):

    from datetime import date

    if not valor:
        return None

    try:
        return date.fromisoformat(valor)

    except (TypeError, ValueError):
        return None

@login_required
@never_cache
@require_GET
def historial_operaciones(request):

    consulta_global = puede_consultar_globalmente(
        request.user
    )

    unidad_venta = None

    if not consulta_global:

        unidad_venta = obtener_unidad_venta_operativa(
            request.user
        )

        if unidad_venta is None:

            messages.error(
                request,
                "No tiene autorización para consultar "
                "el historial de operaciones."
            )

            return redirect("web:inicio")

    filtros = {
        "estado": None,
        "ciudad": None,
        "sector": None,
        "unidad_venta": None,
        "codigo_proceso": "",
        "fecha_desde": None,
        "fecha_hasta": None,
        "estado_operacion": "",
    }

    estados = Estado.objects.none()
    ciudades = Ciudad.objects.none()
    sectores = Sector.objects.none()
    unidades_venta = UnidadVenta.objects.none()

    if consulta_global:

        estados = Estado.objects.order_by(
            "nombre", "pk"
        )

        ciudades = Ciudad.objects.order_by(
            "nombre", "pk"
        )

        sectores = Sector.objects.order_by(
            "nombre", "pk"
        )

        unidades_venta = UnidadVenta.objects.order_by(
            "nombre", "pk"
        )

        estado_id = _obtener_id_filtro_operaciones(
            request.GET.get("estado")
        )

        if estado_id:

            if estados.filter(pk=estado_id).exists():

                filtros["estado"] = estado_id

                ciudades = ciudades.filter(
                    estado_id=estado_id
                )

                sectores = sectores.filter(
                    ciudad__estado_id=estado_id
                )

                unidades_venta = unidades_venta.filter(
                    sector__ciudad__estado_id=estado_id
                )

        ciudad_id = _obtener_id_filtro_operaciones(
            request.GET.get("ciudad")
        )

        if ciudad_id:

            if ciudades.filter(pk=ciudad_id).exists():

                filtros["ciudad"] = ciudad_id

                sectores = sectores.filter(
                    ciudad_id=ciudad_id
                )

                unidades_venta = unidades_venta.filter(
                    sector__ciudad_id=ciudad_id
                )

        sector_id = _obtener_id_filtro_operaciones(
            request.GET.get("sector")
        )

        if sector_id:

            if sectores.filter(pk=sector_id).exists():

                filtros["sector"] = sector_id

                unidades_venta = unidades_venta.filter(
                    sector_id=sector_id
                )

        unidad_id = _obtener_id_filtro_operaciones(
            request.GET.get("unidad_venta")
        )

        if unidad_id:

            if unidades_venta.filter(pk=unidad_id).exists():

                filtros["unidad_venta"] = unidad_id

    filtros["codigo_proceso"] = (
        request.GET.get("codigo_proceso", "")
        .strip()[:40]
    )

    filtros["fecha_desde"] = (
        _obtener_fecha_filtro_operaciones(
            request.GET.get("fecha_desde")
        )
    )

    filtros["fecha_hasta"] = (
        _obtener_fecha_filtro_operaciones(
            request.GET.get("fecha_hasta")
        )
    )

    estado_operacion = request.GET.get(
        "estado_operacion", ""
    )

    if estado_operacion in dict(ESTADOS_OPERACION):

        filtros["estado_operacion"] = estado_operacion

    operaciones = consultar_operaciones(
        usuario=request.user,
        filtros=filtros,
    )

    if (
        filtros["fecha_desde"]
        and filtros["fecha_hasta"]
        and filtros["fecha_desde"] > filtros["fecha_hasta"]
    ):

        messages.error(
            request,
            "La fecha inicial no puede ser posterior "
            "a la fecha final."
        )

        operaciones = operaciones.none()

    paginador = Paginator(operaciones, 25)

    pagina = paginador.get_page(
        request.GET.get("page")
    )

    parametros = request.GET.copy()

    parametros.pop("page", None)

    if not consulta_global:

        for campo in (
            "estado",
            "ciudad",
            "sector",
            "unidad_venta",
        ):
            parametros.pop(campo, None)

    return render(
        request,
        "web/historial_operaciones.html",
        {
            "consulta_global": consulta_global,
            "unidad_venta": unidad_venta,
            "operaciones": pagina.object_list,
            "pagina": pagina,
            "total_registros": paginador.count,
            "parametros": parametros.urlencode(),
            "filtros": filtros,
            "estados": estados,
            "ciudades": ciudades,
            "sectores": sectores,
            "unidades_venta": unidades_venta,
            "estados_operacion": ESTADOS_OPERACION,
        },
    )

@login_required
@never_cache
@require_GET
def historial_ventas(request):

    try:

        ambito = obtener_ambito_ventas(
            request.user,
        )

    except PermissionDenied:

        messages.error(
            request,
            "No tiene autorización para consultar "
            "el historial de ventas.",
        )

        return redirect("web:inicio")

    es_sector = ambito.perfil == "SECTOR"

    sector = None
    unidad_venta = None
    unidades_venta = UnidadVenta.objects.none()

    if es_sector:

        sector = Sector.objects.get(
            pk=ambito.sector_id,
        )

        unidades_venta = (
            UnidadVenta.objects
            .filter(
                sector_id=ambito.sector_id,
            )
            .order_by("nombre", "pk")
        )

    else:

        unidad_venta = UnidadVenta.objects.get(
            pk=ambito.unidad_venta_id,
        )

    # ======================================
    # FILTROS DE CONSULTA
    # ======================================

    hoy = timezone.localdate()

    filtros = {
        "unidad_venta": (
            request.GET.get(
                "unidad_venta", "",
            ).strip()
            if es_sector
            else ""
        ),
        "telefono": request.GET.get(
            "telefono", "",
        ).strip()[:25],
        "estado": request.GET.get(
            "estado", "",
        ),
        "fecha_desde": (
            _obtener_fecha_filtro_operaciones(
                request.GET.get(
                    "fecha_desde",
                    hoy.isoformat(),
                )
            )
        ),
        "fecha_hasta": (
            _obtener_fecha_filtro_operaciones(
                request.GET.get(
                    "fecha_hasta",
                    hoy.isoformat(),
                )
            )
        ),
    }

    # ======================================
    # CONSULTA DE VENTAS
    # ======================================

    try:

        ventas = consultar_ventas(
            usuario=request.user,
            filtros=filtros,
        )

    except ValueError as exc:

        messages.error(
            request,
            str(exc),
        )

        ventas = consultar_ventas(
            usuario=request.user,
        ).none()

    if (
        filtros["fecha_desde"]
        and filtros["fecha_hasta"]
        and filtros["fecha_desde"]
        > filtros["fecha_hasta"]
    ):

        messages.error(
            request,
            "La fecha inicial no puede ser "
            "posterior a la fecha final.",
        )

        ventas = ventas.none()

    # ======================================
    # TOTAL DE CREDITOS CONSUMIDOS
    # ======================================

    total_creditos = ventas.aggregate(
        total=Sum(
            "creditos_consumidos",
            default=0,
        ),
    )["total"]

    # ======================================
    # PAGINACION
    # ======================================

    paginador = Paginator(
        ventas,
        25,
    )

    pagina = paginador.get_page(
        request.GET.get("page"),
    )

    parametros = request.GET.copy()

    parametros.pop("page", None)

    if not es_sector:

        parametros.pop(
            "unidad_venta",
            None,
        )

    # ======================================
    # CONTEXTO
    # ======================================

    context = {
        "ambito": ambito,
        "es_sector": es_sector,
        "sector": sector,
        "unidad_venta": unidad_venta,
        "unidades_venta": unidades_venta,
        "ventas": pagina.object_list,
        "pagina": pagina,
        "total_registros": paginador.count,
        "parametros": parametros.urlencode(),
        "filtros": filtros,
        "estados_venta": (
            VentaFotografias.EstadoVenta.choices
        ),
        "total_creditos": total_creditos,
    }

    return render(
        request,
        "web/historial_ventas.html",
        context,
    )

@login_required
@never_cache
@require_GET
def operacion_detalle(request, codigo_proceso):
    """
    Consulta administrativa de una operación.

    Exclusiva para Administrador y Staff.
    No ejecuta acciones comerciales.
    """

    validar_permiso_consulta_global(
        request.user
    )

    detalle = obtener_detalle_operacion(
        usuario=request.user,
        codigo_proceso=codigo_proceso,
    )

    if detalle is None:

        raise Http404(
            "La operación no existe."
        )

    return render(
        request,
        "web/operacion_detalle.html",
        detalle,
    )

@login_required
@never_cache
def entregas_pendientes_revision(request):
    """
    Consulta administrativa de entregas pendientes.

    Solo lectura. No modifica intentos ni créditos.
    """

    validar_permiso_consulta_global(request.user)

    entregas = listar_entregas_pendientes_revision(
        minutos=15,
    )

    resumen = resumir_entregas_pendientes_revision(
        entregas,
    )

    return render(
        request,
        "web/entregas_pendientes_revision.html",
        {
            "entregas": entregas,
            "resumen": resumen,
        },
    )

@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def detalle_intento_entrega(request, intento_id):
    """
    Consulta y registro de revisión administrativa.

    No realiza envíos ni modifica créditos.
    """
    validar_permiso_consulta_global(request.user)

    if request.method == "POST":

        validar_permiso_administrativo(request.user)

    intento = get_object_or_404(
        IntentoEntrega,
        pk=intento_id,
    )

    puede_revisar = (
        es_administrador(request.user)
        and intento.estado == IntentoEntrega.Estado.ENVIANDO
        and intento.fecha_revision is None
    )

    if request.method == "POST":
        if not puede_revisar:
            messages.error(
                request,
                "Este intento no admite una nueva revisión.",
            )
            return redirect(
                "web:detalle_intento_entrega",
                intento_id=intento.pk,
            )

        formulario = RevisionEntregaForm(request.POST)

        if formulario.is_valid():
            try:
                registrar_revision_entrega(
                    intento_id=intento.pk,
                    usuario=request.user,
                    resultado=formulario.cleaned_data["resultado"],
                    observaciones=formulario.cleaned_data["observaciones"],
                )
            except ValueError as error:
                formulario.add_error(None, str(error))
            else:
                messages.success(
                    request,
                    "Revisión administrativa registrada correctamente.",
                )
                return redirect(
                    "web:detalle_intento_entrega",
                    intento_id=intento.pk,
                )
    else:
        formulario = RevisionEntregaForm() if puede_revisar else None

    return render(
        request,
        "web/detalle_intento_entrega.html",
        {
            "intento": intento,
            "formulario": formulario,
            "puede_revisar": puede_revisar,
        },
    )

@login_required
@never_cache
def caja(request):

    unidad_venta = obtener_unidad_venta_operativa(
        request.user
    )

    if unidad_venta is None:
        raise PermissionDenied(
            "El usuario no tiene acceso a Caja."
        )

    telefono = request.GET.get(
        "telefono", ""
    ).strip()

    busqueda_realizada = "telefono" in request.GET

    ventas = []
    error_busqueda = None

    if busqueda_realizada:

        try:

            ventas = buscar_ventas_pendientes(
                usuario=request.user,
                telefono=telefono,
            )

        except ValueError as exc:

            error_busqueda = str(exc)

    return render(
        request,
        "web/caja.html",
        {
            "unidad_venta": unidad_venta,
            "telefono": telefono,
            "ventas": ventas,
            "busqueda_realizada": busqueda_realizada,
            "error_busqueda": error_busqueda,
        },
    )

@login_required
@never_cache
@require_POST
def confirmar_pago(request, codigo_proceso):

    try:

        confirmar_pago_venta(
            usuario=request.user,
            codigo_proceso=codigo_proceso,
        )

    except ValueError as exc:

        messages.error(
            request,
            str(exc),
        )

    else:

        messages.success(
            request,
            "Pago confirmado correctamente.",
        )

    return redirect("web:caja")
