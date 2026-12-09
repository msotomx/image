import uuid
from uuid import uuid4
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404
from django.shortcuts import render, redirect
from django.contrib import messages
from django.db.models import Q, Count, Max
from django.core.paginator import Paginator
from django.http import Http404
from django.views.decorators.cache import never_cache
from django.views.decorators.http import (
    require_GET,
    require_http_methods,
)

from web.models import Sector, UnidadVenta, PaqueteImagen, Imagen
from web.models import IntentoEntrega, Estado, Ciudad
from web.forms import RecepcionImagenForm
from web.services.procesamiento import recibir_imagen, procesar_variantes
from web.services.creditos import cerrar_operacion
from web.services.creditos import obtener_creditos_disponibles
from web.services.intentos_entrega import (
    listar_entregas_pendientes_revision,
    registrar_revision_entrega,
    resumir_entregas_pendientes_revision,
)
from web.forms_entrega import RevisionEntregaForm
from web.services.entrega import enviar_imagenes_por_email
from web.services.whatsapp_qr import generar_qr_whatsapp
from web.services.whatsapp_clientes import (
    registrar_whatsapp_cliente,
)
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

    if request.method == "POST":

        accion = request.POST.get("accion", "cerrar")

        if accion == "enviar_email":

            # Solo se permite enviar operaciones cerradas.
            if paquetes.exclude(
                estado=PaqueteImagen.EstadoPaquete.CERRADO
            ).exists():
                messages.error(
                    request,
                    "La operación debe estar cerrada antes de enviar."
                )

            else:
                try:
                    clave_solicitud = request.POST.get(
                        "clave_solicitud", ""
                    ).strip()

                    if not clave_solicitud:
                        raise ValueError(
                            "La solicitud de envío no tiene una clave válida."
                        )

                    claves_email = request.session.get(
                        "claves_solicitud_email", {}
                    )

                    clave_esperada = claves_email.get(
                        codigo_proceso
                    )

                    claves_utilizadas = request.session.get(
                        "claves_email_utilizadas", {}
                    )

                    claves_anteriores = claves_utilizadas.get(
                        codigo_proceso, []
                    )

                    if (
                        clave_solicitud != clave_esperada
                        and clave_solicitud not in claves_anteriores
                    ):
                        raise ValueError(
                            "La solicitud de envío no es válida "
                            "para esta operación."
                        )

                    cantidad = enviar_imagenes_por_email(
                        codigo_proceso=codigo_proceso,
                        clave_solicitud=clave_solicitud,
                    )

                    if cantidad > 0:
                        claves_email = request.session.get(
                            "claves_solicitud_email", {}
                        )

                        # Conservar la clave utilizada para reconocer
                        # una repetición de la misma solicitud.
                        claves_utilizadas = request.session.get(
                            "claves_email_utilizadas", {}
                        )

                        claves_operacion = claves_utilizadas.get(
                            codigo_proceso, []
                        )

                        if clave_solicitud not in claves_operacion:
                            claves_operacion.append(clave_solicitud)

                        claves_utilizadas[codigo_proceso] = claves_operacion

                        # Preparar una nueva solicitud voluntaria.
                        claves_email[codigo_proceso] = uuid4().hex

                        request.session["claves_email_utilizadas"] = (
                            claves_utilizadas
                        )
                        request.session["claves_solicitud_email"] = (
                            claves_email
                        )
                        request.session.modified = True

                except (ValueError, OSError, RuntimeError) as exc:

                    # Si el servicio registró un intento fallido,
                    # preparar una clave nueva para el reintento.
                    if clave_solicitud:
                        intento_fallido = IntentoEntrega.objects.filter(
                            clave_idempotencia=f"EMAIL-{clave_solicitud}",
                            codigo_proceso=codigo_proceso,
                            estado=IntentoEntrega.Estado.ERROR,
                        ).exists()

                        if intento_fallido:
                            claves_email = request.session.get(
                                "claves_solicitud_email", {}
                            )

                            if claves_email.get(codigo_proceso) == clave_solicitud:
                                claves_email[codigo_proceso] = uuid4().hex

                                request.session["claves_solicitud_email"] = (
                                    claves_email
                                )
                                request.session.modified = True

                    messages.error(
                        request,
                        f"No fue posible enviar las fotografías: {exc}"
                    )

                else:
                    if cantidad:
                        messages.success(
                            request,
                            f"Se enviaron {cantidad} fotografías por email."
                        )
                    else:
                        messages.info(
                            request,
                            "La solicitud ya había sido procesada."
                        )


        elif accion == "registrar_whatsapp_cliente":

            if paquetes.exclude(
                estado=PaqueteImagen.EstadoPaquete.CERRADO
            ).exists():
                messages.error(
                    request,
                    "La operación debe estar cerrada antes "
                    "de registrar el WhatsApp del cliente."
                )

            else:
                try:
                    telefono = request.POST.get(
                        "whatsapp_cliente", ""
                    ).strip()

                    telefono_normalizado = registrar_whatsapp_cliente(
                        codigo_proceso=codigo_proceso,
                        telefono=telefono,
                    )

                except ValueError as exc:
                    messages.error(request, str(exc))

                else:
                    messages.success(
                        request,
                        "WhatsApp del cliente registrado correctamente: "
                        f"{telefono_normalizado}"
                    )

        elif accion == "cerrar":

            try:
                imagenes_ids = [
                    int(valor)
                    for valor in request.POST.getlist("imagenes_ids")
                ]

                cerrar_operacion(
                    codigo_proceso=codigo_proceso,
                    imagenes_ids=imagenes_ids,
                )

            except (ValueError, TypeError) as exc:
                messages.error(request, str(exc))

            else:
                messages.success(
                    request,
                    "Operación cerrada correctamente. "
                    "Las imágenes seleccionadas quedaron registradas "
                    "y los créditos correspondientes fueron consumidos."
                )

        else:
            messages.error(request, "Acción no válida.")

        return redirect(
            "web:ver_imagenes",
            codigo_proceso=codigo_proceso,
        )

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

    operacion_cerrada = not paquetes.exclude(
        estado=PaqueteImagen.EstadoPaquete.CERRADO
    ).exists()

    operacion_procesando = paquetes.filter(
        estado=PaqueteImagen.EstadoPaquete.PROCESANDO
    ).exists()

    operacion_lista = (
        not operacion_cerrada
        and not operacion_procesando
        and not paquetes.exclude(
            estado=PaqueteImagen.EstadoPaquete.LISTO
        ).exists()
    )

    operacion_esperando = (
        not operacion_cerrada
        and not operacion_procesando
        and not operacion_lista
    )

    # carrusel de imagenes
    codigos_operaciones = list(
        PaqueteImagen.objects.filter(
            unidad_venta=unidad_venta,
        )
        .exclude(
            estado=PaqueteImagen.EstadoPaquete.CERRADO
        )
        .order_by("fecha_creacion", "id")
        .values_list("codigo_proceso", flat=True)
        .distinct()
    )

    # Evitar duplicados cuando una operación tiene dos paquetes.
    codigos_operaciones = list(dict.fromkeys(codigos_operaciones))

    operacion_anterior = None
    operacion_siguiente = None

    total_operaciones = len(codigos_operaciones)
    numero_operacion = None

    if codigo_proceso in codigos_operaciones:
        posicion = codigos_operaciones.index(codigo_proceso)

        if posicion > 0:
            operacion_anterior = codigos_operaciones[posicion - 1]

        if posicion < len(codigos_operaciones) - 1:
            operacion_siguiente = codigos_operaciones[posicion + 1]

        numero_operacion = posicion + 1

    claves_email = request.session.get(
        "claves_solicitud_email", {}
    )

    clave_solicitud_email = claves_email.get(codigo_proceso)

    if not clave_solicitud_email:
        clave_solicitud_email = uuid4().hex

        claves_email[codigo_proceso] = clave_solicitud_email

        request.session["claves_solicitud_email"] = claves_email
        request.session.modified = True    

    # Comprobar que todos los paquetes tengan
    # el mismo WhatsApp del cliente registrado.
    telefonos_registrados = {
        (paquete.whatsapp_destino or "").strip()
        for paquete in paquetes
    }

    whatsapp_cliente_registrado = (
        len(telefonos_registrados) == 1
        and bool(next(iter(telefonos_registrados), ""))
    )

    # Generar el QR solamente cuando la operación
    # esté cerrada y el cliente tenga WhatsApp registrado.
    qr_whatsapp = None

    if operacion_cerrada and whatsapp_cliente_registrado:
        qr_whatsapp = generar_qr_whatsapp(codigo_proceso)

    return render(
        request,
        "web/ver_imagenes.html",
        {
            "codigo_proceso": codigo_proceso,
            "imagenes": imagenes,
            "operacion_cerrada": operacion_cerrada,
            "operacion_procesando": operacion_procesando,
            "operacion_lista": operacion_lista,
            "operacion_esperando": operacion_esperando,
            "operacion_anterior": operacion_anterior,
            "operacion_siguiente": operacion_siguiente,
            "total_operaciones": total_operaciones,
            "numero_operacion": numero_operacion,
            "clave_solicitud_email": clave_solicitud_email,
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
