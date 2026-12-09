from functools import wraps
from django.db.models import Exists, OuterRef
from django.db.models import Count, Q
from django.http import FileResponse, Http404
from django.db import DatabaseError
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.shortcuts import (
    get_object_or_404,
    redirect,
    render,
)
from django.views.decorators.cache import never_cache
from django.views.decorators.http import (
    require_GET,
    require_http_methods,
)

from web.forms_catalogos import EstadoForm, CiudadForm, SectorForm, SectorINEForm
from web.models import Estado, Ciudad
from web.models import Sector, Pago, UnidadVenta
from web.services.catalogos import (
    validar_permiso_catalogos,
    eliminar_estado,
    actualizar_ciudad,
    eliminar_ciudad,
    registrar_sector,
    actualizar_sector,
    eliminar_sector,
    obtener_motivo_bloqueo_sector,
    crear_usuario_sector
)
from web.services.creditos import (
    obtener_creditos_disponibles,
)
from web.services.documentos_sector import (
    guardar_ine_sector,
    eliminar_ine_sector,
)
from web.forms_catalogos import (
    UnidadVentaForm,
    CuentaAccesoForm,
    UnidadVentaEstadoForm,
)
from web.services.unidades_venta import (
    es_administrador_unidades_venta,
    validar_permiso_unidades_venta,
    obtener_unidades_autorizadas,
    registrar_unidad_venta,
    actualizar_unidad_venta,
    crear_usuario_unidad_venta,
    cambiar_estado_unidad_venta,
    obtener_motivo_bloqueo_unidad_venta,
    eliminar_unidad_venta,
    validar_permiso_consulta_unidades_venta,
    obtener_unidades_consultables,
)
from web.services.permisos import (
    es_administrador,
    validar_permiso_consulta_global,
    puede_consultar_globalmente,
)


def acceso_catalogos(view_func):
    """
    Protege las vistas administrativas de catálogos.
    """

    @login_required
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        validar_permiso_catalogos(request.user)
        return view_func(request, *args, **kwargs)

    return wrapper

def acceso_consulta_catalogos(view_func):
    """
    Permite consultar los catálogos a usuarios
    Administrador y Staff activos.
    """

    @login_required
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):

        validar_permiso_consulta_global(
            request.user
        )

        return view_func(
            request,
            *args,
            **kwargs,
        )

    return wrapper

@acceso_consulta_catalogos
@never_cache
@require_GET
def estados_lista(request):

    q = request.GET.get("q", "").strip()

    estados = Estado.objects.annotate(
        total_ciudades=Count("ciudades")
    ).order_by("nombre", "pk")

    if q:
        estados = estados.filter(
            Q(nombre__icontains=q)
            | Q(abreviacion__icontains=q)
        )

    paginator = Paginator(estados, 25)

    page_obj = paginator.get_page(
        request.GET.get("page")
    )

    parametros = request.GET.copy()
    parametros.pop("page", None)

    return render(
        request,
        "web/catalogos/estados_lista.html",
        {
            "page_obj": page_obj,
            "q": q,
            "query_string": parametros.urlencode(),
            "es_administrador": es_administrador(request.user),
        },
    )

@acceso_catalogos
@never_cache
@require_http_methods(["GET", "POST"])
def estado_nuevo(request):

    if request.method == "POST":

        form = EstadoForm(request.POST)

        if form.is_valid():

            try:
                with transaction.atomic():
                    estado = form.save()

            except IntegrityError:
                form.add_error(
                    None,
                    "No fue posible registrar el Estado. "
                    "Verifique que el nombre y la "
                    "abreviación no estén registrados.",
                )

            else:
                messages.success(
                    request,
                    f"Estado {estado.nombre} registrado correctamente.",
                )

                return redirect(
                    "web:estado_detalle",
                    pk=estado.pk,
                )

    else:
        form = EstadoForm()

    return render(
        request,
        "web/catalogos/formulario.html",
        {
            "form": form,
            "titulo": "Nuevo Estado",
            "url_cancelar": "web:estados_lista",
        },
    )

@acceso_consulta_catalogos
@never_cache
@require_GET
def estado_detalle(request, pk):

    estado = get_object_or_404(
        Estado.objects.annotate(
            total_ciudades=Count("ciudades")
        ),
        pk=pk,
    )

    return render(
        request,
        "web/catalogos/estado_detalle.html",
        {
            "estado": estado,
            "es_administrador": es_administrador(
                request.user
            ),
        },
    )

@acceso_catalogos
@never_cache
@require_http_methods(["GET", "POST"])
def estado_editar(request, pk):

    estado = get_object_or_404(Estado, pk=pk)

    if request.method == "POST":

        form = EstadoForm(
            request.POST,
            instance=estado,
        )

        if form.is_valid():

            try:
                with transaction.atomic():
                    estado = form.save()

            except IntegrityError:
                form.add_error(
                    None,
                    "No fue posible actualizar el Estado. "
                    "Verifique el nombre y la abreviación.",
                )

            else:
                messages.success(
                    request,
                    f"Estado {estado.nombre} actualizado correctamente.",
                )

                return redirect(
                    "web:estado_detalle",
                    pk=estado.pk,
                )

    else:
        form = EstadoForm(instance=estado)

    return render(
        request,
        "web/catalogos/formulario.html",
        {
            "form": form,
            "titulo": "Modificar Estado",
            "url_cancelar": "web:estados_lista",
        },
    )

@acceso_catalogos
@never_cache
@require_http_methods(["GET", "POST"])
def estado_eliminar(request, pk):

    estado = get_object_or_404(Estado, pk=pk)

    if request.method == "POST":

        try:
            nombre = eliminar_estado(
                usuario=request.user,
                estado_id=estado.pk,
            )

        except ValidationError as error:
            messages.error(
                request,
                " ".join(error.messages),
            )

            return redirect(
                "web:estado_detalle",
                pk=estado.pk,
            )

        except Estado.DoesNotExist:
            messages.warning(
                request,
                "El Estado ya no existe.",
            )

        else:
            messages.success(
                request,
                f"Estado {nombre} eliminado correctamente.",
            )

        return redirect("web:estados_lista")

    tiene_relaciones = estado.ciudades.exists()

    return render(
        request,
        "web/catalogos/confirmar_eliminacion.html",
        {
            "titulo": "Eliminar Estado",
            "objeto": estado,
            "puede_eliminar": not tiene_relaciones,
            "motivo_bloqueo": (
                "El Estado tiene Ciudades relacionadas."
            ),
            "url_cancelar": "web:estados_lista",
        },
    )

@acceso_consulta_catalogos
@never_cache
@require_GET
def ciudades_lista(request):

    q = request.GET.get("q", "").strip()

    estado_id = request.GET.get("estado", "").strip()

    estados = Estado.objects.order_by("nombre")

    ciudades = (
        Ciudad.objects
        .select_related("estado")
        .annotate(
            total_sectores=Count("sectores")
        )
        .order_by(
            "estado__nombre",
            "nombre",
            "pk",
        )
    )

    if q:

        ciudades = ciudades.filter(
            Q(nombre__icontains=q)
            | Q(codigo_ciudad__icontains=q)
        )

    if estado_id:

        try:
            estado_id = int(estado_id)

            if not estados.filter(pk=estado_id).exists():
                estado_id = ""

        except (ValueError, OverflowError):
            estado_id = ""

        if estado_id:
            ciudades = ciudades.filter(
                estado_id=estado_id
            )

    paginator = Paginator(ciudades, 25)

    page_obj = paginator.get_page(
        request.GET.get("page")
    )

    parametros = request.GET.copy()
    parametros.pop("page", None)

    return render(
        request,
        "web/catalogos/ciudades_lista.html",
        {
            "page_obj": page_obj,
            "q": q,
            "estados": estados,
            "estado_id": estado_id,
            "query_string": parametros.urlencode(),
            "es_administrador": es_administrador(
                request.user
            ),
        },
    )

@acceso_catalogos
@never_cache
@require_http_methods(["GET", "POST"])
def ciudad_nueva(request):

    if request.method == "POST":

        form = CiudadForm(request.POST)

        if form.is_valid():

            try:

                with transaction.atomic():

                    ciudad = form.save()

            except IntegrityError:

                form.add_error(
                    None,
                    "No fue posible registrar la Ciudad. "
                    "Verifique que el código no exista, "
                    "que el nombre no esté registrado "
                    "en el mismo Estado y que el Estado "
                    "continúe disponible.",
                )

            else:

                messages.success(
                    request,
                    f"Ciudad {ciudad.nombre} "
                    "registrada correctamente.",
                )

                return redirect(
                    "web:ciudad_detalle",
                    pk=ciudad.pk,
                )

    else:

        form = CiudadForm()

    return render(
        request,
        "web/catalogos/formulario.html",
        {
            "form": form,
            "titulo": "Nueva Ciudad",
            "url_cancelar": "web:ciudades_lista",
        },
    )

@acceso_consulta_catalogos
@never_cache
@require_GET
def ciudad_detalle(request, pk):

    ciudad = get_object_or_404(
        Ciudad.objects
        .select_related("estado")
        .annotate(
            total_sectores=Count("sectores")
        ),
        pk=pk,
    )

    return render(
        request,
        "web/catalogos/ciudad_detalle.html",
        {
            "ciudad": ciudad,
            "es_administrador": es_administrador(
                request.user
            ),
        },
    )

@acceso_catalogos
@never_cache
@require_http_methods(["GET", "POST"])
def ciudad_editar(request, pk):

    ciudad = get_object_or_404(
        Ciudad.objects.select_related("estado"),
        pk=pk,
    )

    if request.method == "POST":

        form = CiudadForm(
            request.POST,
            instance=ciudad,
        )

        if form.is_valid():

            try:

                ciudad = actualizar_ciudad(
                    usuario=request.user,
                    ciudad_id=pk,
                    estado_id=form.cleaned_data["estado"].pk,
                    nombre=form.cleaned_data["nombre"],
                )

            except ValidationError as error:

                form.add_error(
                    None,
                    " ".join(error.messages),
                )

            except IntegrityError:

                form.add_error(
                    None,
                    "No fue posible actualizar la Ciudad. "
                    "Verifique los datos proporcionados.",
                )

            except Ciudad.DoesNotExist:

                messages.warning(
                    request,
                    "La Ciudad ya no existe.",
                )

                return redirect(
                    "web:ciudades_lista"
                )

            else:

                messages.success(
                    request,
                    f"Ciudad {ciudad.nombre} "
                    "actualizada correctamente.",
                )

                return redirect(
                    "web:ciudad_detalle",
                    pk=ciudad.pk,
                )

    else:

        form = CiudadForm(instance=ciudad)

    return render(
        request,
        "web/catalogos/formulario.html",
        {
            "form": form,
            "titulo": "Modificar Ciudad",
            "url_cancelar": "web:ciudades_lista",
        },
    )

@acceso_catalogos
@never_cache
@require_http_methods(["GET", "POST"])
def ciudad_eliminar(request, pk):

    ciudad = get_object_or_404(
        Ciudad.objects.select_related("estado"),
        pk=pk,
    )

    if request.method == "POST":

        try:

            nombre = eliminar_ciudad(
                usuario=request.user,
                ciudad_id=ciudad.pk,
            )

        except ValidationError as error:

            messages.error(
                request,
                " ".join(error.messages),
            )

            return redirect(
                "web:ciudad_detalle",
                pk=ciudad.pk,
            )

        except Ciudad.DoesNotExist:

            messages.warning(
                request,
                "La Ciudad ya no existe.",
            )

        else:

            messages.success(
                request,
                f"Ciudad {nombre} eliminada correctamente.",
            )

        return redirect(
            "web:ciudades_lista"
        )

    tiene_relaciones = ciudad.sectores.exists()

    return render(
        request,
        "web/catalogos/confirmar_eliminacion.html",
        {
            "titulo": "Eliminar Ciudad",
            "objeto": ciudad,
            "puede_eliminar": not tiene_relaciones,
            "motivo_bloqueo": (
                "La Ciudad tiene Sectores relacionados."
            ),
            "url_cancelar": "web:ciudades_lista",
        },
    )

@acceso_consulta_catalogos
@never_cache
@require_GET
def sectores_lista(request):

    q = request.GET.get("q", "").strip()

    estado_id = request.GET.get("estado", "").strip()
    ciudad_id = request.GET.get("ciudad", "").strip()

    estados = Estado.objects.order_by("nombre")

    ciudades = (
        Ciudad.objects.select_related("estado")
        .order_by("nombre")
    )

    sectores = (
        Sector.objects
        .select_related(
            "ciudad",
            "ciudad__estado",
            "usuario",
        )
        .annotate(
            total_unidades=Count("unidades_venta"),
            tiene_pagos=Exists(
                Pago.objects.filter(
                    sector_id=OuterRef("pk")
                )
            ),
        )
        .order_by(
            "ciudad__estado__nombre",
            "ciudad__nombre",
            "codigo_sector",
        )
    )

    if estado_id:

        try:

            estado_id = int(estado_id)

            if not estados.filter(
                pk=estado_id
            ).exists():

                estado_id = ""

        except (ValueError, OverflowError):

            estado_id = ""

    if estado_id:

        ciudades = ciudades.filter(
            estado_id=estado_id
        )

        sectores = sectores.filter(
            ciudad__estado_id=estado_id
        )

    if ciudad_id:

        try:

            ciudad_id = int(ciudad_id)

            if not ciudades.filter(
                pk=ciudad_id
            ).exists():

                ciudad_id = ""

        except (ValueError, OverflowError):

            ciudad_id = ""

    if ciudad_id:

        sectores = sectores.filter(
            ciudad_id=ciudad_id
        )

    if q:

        sectores = sectores.filter(
            Q(codigo_sector__icontains=q)
            | Q(nombre__icontains=q)
            | Q(representante__icontains=q)
        )

    paginator = Paginator(sectores, 25)

    page_obj = paginator.get_page(
        request.GET.get("page")
    )

    parametros = request.GET.copy()
    parametros.pop("page", None)

    return render(
        request,
        "web/catalogos/sectores_lista.html",
        {
            "page_obj": page_obj,
            "q": q,
            "estados": estados,
            "ciudades": ciudades,
            "estado_id": estado_id,
            "ciudad_id": ciudad_id,
            "query_string": parametros.urlencode(),
            "es_administrador": es_administrador(
                request.user
            ),
        },
    )

@acceso_catalogos
@never_cache
@require_http_methods(["GET", "POST"])
def sector_nuevo(request):

    if request.method == "POST":

        form = SectorForm(request.POST)

        if form.is_valid():

            try:

                sector = registrar_sector(
                    usuario=request.user,
                    ciudad_id=(
                        form.cleaned_data["ciudad"].pk
                    ),
                    datos=form.obtener_datos_sector(),
                )

            except ValidationError as error:

                form.add_error(
                    None,
                    " ".join(error.messages),
                )

            except Ciudad.DoesNotExist:

                form.add_error(
                    "ciudad",
                    "La Ciudad ya no existe.",
                )

            except IntegrityError:

                form.add_error(
                    None,
                    "No fue posible registrar el Sector. "
                    "Verifique los datos proporcionados.",
                )

            else:

                messages.success(
                    request,
                    f"Sector {sector.codigo_sector} "
                    "registrado correctamente.",
                )

                return redirect(
                    "web:sector_detalle",
                    pk=sector.pk,
                )

    else:

        form = SectorForm()

    return render(
        request,
        "web/catalogos/sector_formulario.html",
        {
            "form": form,
            "titulo": "Nuevo Sector",
            "url_cancelar": "web:sectores_lista",
        },
    )

@acceso_consulta_catalogos
@never_cache
@require_GET
def sector_detalle(request, pk):

    administrador = es_administrador(request.user)

    sector = get_object_or_404(
        Sector.objects.select_related(
            "ciudad",
            "ciudad__estado",
            "usuario",
        ),
        pk=pk,
    )

    return render(
        request,
        "web/catalogos/sector_detalle.html",
        {
            "sector": sector,
            "total_pagos": sector.pagos.count(),
            "total_unidades": (
                sector.unidades_venta.count()
            ),
            "creditos_disponibles": (
                obtener_creditos_disponibles(
                    sector.pk
                )
            ),
            "motivo_bloqueo": (
                obtener_motivo_bloqueo_sector(sector)
                if administrador
                else None
            ),
            "es_administrador": administrador,
        },
    )

@acceso_catalogos
@never_cache
@require_http_methods(["GET", "POST"])
def sector_editar(request, pk):

    sector = get_object_or_404(
        Sector.objects.select_related(
            "ciudad",
            "ciudad__estado",
        ),
        pk=pk,
    )

    if request.method == "POST":

        form = SectorForm(
            request.POST,
            instance=sector,
        )

        if form.is_valid():

            try:

                sector = actualizar_sector(
                    usuario=request.user,
                    sector_id=pk,
                    datos=form.obtener_datos_sector(),
                )

            except ValidationError as error:

                form.add_error(
                    None,
                    " ".join(error.messages),
                )

            except IntegrityError:

                form.add_error(
                    None,
                    "No fue posible actualizar el Sector.",
                )

            except Sector.DoesNotExist:

                messages.warning(
                    request,
                    "El Sector ya no existe.",
                )

                return redirect("web:sectores_lista")

            else:

                messages.success(
                    request,
                    "Sector actualizado correctamente.",
                )

                return redirect(
                    "web:sector_detalle",
                    pk=sector.pk,
                )

    else:

        form = SectorForm(instance=sector)

    return render(
        request,
        "web/catalogos/formulario.html",
        {
            "form": form,
            "titulo": (
                f"Modificar Sector {sector.codigo_sector}"
            ),
            "url_cancelar": "web:sectores_lista",
        },
    )

@acceso_catalogos
@never_cache
@require_http_methods(["GET", "POST"])
def sector_eliminar(request, pk):

    sector = get_object_or_404(
        Sector,
        pk=pk,
    )

    if request.method == "POST":

        try:

            nombre = eliminar_sector(
                usuario=request.user,
                sector_id=pk,
            )

        except ValidationError as error:

            messages.error(
                request,
                " ".join(error.messages),
            )

            return redirect(
                "web:sector_detalle",
                pk=pk,
            )

        except Sector.DoesNotExist:

            messages.warning(
                request,
                "El Sector ya no existe.",
            )

        except IntegrityError:

            messages.error(
                request,
                "No fue posible eliminar el Sector "
                "porque tiene registros relacionados.",
            )

            return redirect(
                "web:sector_detalle",
                pk=pk,
            )

        else:

            messages.success(
                request,
                f"Sector {nombre} eliminado correctamente.",
            )

        return redirect("web:sectores_lista")

    motivo = obtener_motivo_bloqueo_sector(sector)

    return render(
        request,
        "web/catalogos/confirmar_eliminacion.html",
        {
            "titulo": "Eliminar Sector",
            "objeto": sector,
            "puede_eliminar": motivo is None,
            "motivo_bloqueo": motivo,
            "url_cancelar": "web:sectores_lista",
        },
    )

@acceso_catalogos
@never_cache
@require_http_methods(["GET", "POST"])
def sector_ine_cargar(request, pk):

    sector = get_object_or_404(
        Sector,
        pk=pk,
    )

    if request.method == "POST":

        form = SectorINEForm(
            request.POST,
            request.FILES,
        )

        if form.is_valid():

            try:

                guardar_ine_sector(
                    usuario=request.user,
                    sector_id=pk,
                    archivo=form.cleaned_data["ine"],
                )

            except ValidationError as error:

                form.add_error(
                    "ine",
                    error,
                )

            except Sector.DoesNotExist:

                raise Http404(
                    "El Sector ya no existe."
                )

            except (OSError, DatabaseError):

                form.add_error(
                    None,
                    "No fue posible guardar el documento. "
                    "Intente nuevamente.",
                )

            else:

                messages.success(
                    request,
                    "Documento INE guardado correctamente.",
                )

                return redirect(
                    "web:sector_detalle",
                    pk=pk,
                )

    else:

        form = SectorINEForm()

    return render(
        request,
        "web/catalogos/sector_ine_formulario.html",
        {
            "sector": sector,
            "form": form,
        },
    )

@acceso_catalogos
@never_cache
@require_GET
def sector_ine_ver(request, pk):

    sector = get_object_or_404(
        Sector,
        pk=pk,
    )

    if not sector.ine:

        raise Http404(
            "El Sector no tiene un documento INE."
        )

    nombre = sector.ine.name

    if nombre.lower().endswith(".jpg"):

        content_type = "image/jpeg"
        extension = ".jpg"

    elif nombre.lower().endswith(".png"):

        content_type = "image/png"
        extension = ".png"

    else:

        raise Http404(
            "Formato de documento no disponible."
        )

    try:

        archivo = sector.ine.storage.open(
            nombre,
            "rb",
        )

    except FileNotFoundError:

        raise Http404(
            "El documento no está disponible."
        )

    response = FileResponse(
        archivo,
        as_attachment=True,
        filename=f"INE_{sector.codigo_sector}{extension}",
        content_type=content_type,
    )

    response["X-Content-Type-Options"] = "nosniff"

    response["Cache-Control"] = (
        "private, no-store, no-cache, "
        "must-revalidate, max-age=0"
    )

    response["Referrer-Policy"] = "no-referrer"

    return response

@acceso_catalogos
@never_cache
@require_http_methods(["GET", "POST"])
def sector_ine_eliminar(request, pk):

    sector = get_object_or_404(
        Sector,
        pk=pk,
    )

    if request.method == "POST":

        try:

            eliminado = eliminar_ine_sector(
                usuario=request.user,
                sector_id=pk,
            )

        except Sector.DoesNotExist:

            raise Http404(
                "El Sector ya no existe."
            )

        except DatabaseError:

            messages.error(
                request,
                "No fue posible eliminar el documento.",
            )

        else:

            if eliminado:

                messages.success(
                    request,
                    "Documento INE eliminado correctamente.",
                )

            else:

                messages.info(
                    request,
                    "El Sector no tiene documento INE.",
                )

        return redirect(
            "web:sector_detalle",
            pk=pk,
        )

    if not sector.ine:

        messages.info(
            request,
            "El Sector no tiene documento INE.",
        )

        return redirect(
            "web:sector_detalle",
            pk=pk,
        )

    return render(
        request,
        "web/catalogos/sector_ine_eliminar.html",
        {
            "sector": sector,
        },
    )

@acceso_consulta_catalogos
@never_cache
@require_GET
def ciudades_por_estado(request, estado_id):

    estado = get_object_or_404(
        Estado,
        pk=estado_id,
    )

    ciudades = list(
        Ciudad.objects
        .filter(estado_id=estado.pk)
        .order_by("nombre", "pk")
        .values("id", "nombre")
    )

    return JsonResponse({
        "ciudades": ciudades,
    })

def acceso_unidades_venta(view_func):
    """
    Permite el acceso al administrador
    y a los usuarios de Sector autorizados.
    """

    @login_required
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):

        validar_permiso_unidades_venta(
            request.user
        )

        return view_func(
            request, *args, **kwargs
        )

    return wrapper

def acceso_consulta_unidades_venta(view_func):
    """
    Permite consultar Unidades de Venta al
    Administrador, Staff y usuarios de Sector,
    respetando el alcance de cada perfil.
    """

    @login_required
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):

        validar_permiso_consulta_unidades_venta(
            request.user
        )

        return view_func(
            request,
            *args,
            **kwargs,
        )

    return wrapper

def _obtener_unidad_autorizada(request, pk):

    unidades = (
        obtener_unidades_autorizadas(request.user)
        .select_related(
            "sector",
            "sector__ciudad",
            "sector__ciudad__estado",
            "usuario",
        )
    )

    return get_object_or_404(
        unidades,
        pk=pk,
    )

def _obtener_unidad_consultable(request, pk):

    unidades = (
        obtener_unidades_consultables(request.user)
        .select_related(
            "sector",
            "sector__ciudad",
            "sector__ciudad__estado",
            "usuario",
        )
    )

    return get_object_or_404(
        unidades,
        pk=pk,
    )

def _obtener_filtro_id(valor, queryset):

    try:

        valor = int(valor)

        if not 0 < valor <= 9223372036854775807:
            return ""

    except (TypeError, ValueError, OverflowError):

        return ""

    if not queryset.filter(pk=valor).exists():
        return ""

    return valor

@acceso_consulta_unidades_venta
@never_cache
@require_GET
def unidades_venta_lista(request):

    es_administrador = (
        es_administrador_unidades_venta(
            request.user
        )
    )

    consulta_global = puede_consultar_globalmente(
        request.user
    )

    puede_administrar = (
        es_administrador or not consulta_global
    )

    q = request.GET.get("q", "").strip()
    activo = request.GET.get("activo", "").strip()

    estado_id = ""
    ciudad_id = ""
    sector_id = ""

    estados = Estado.objects.none()
    ciudades = Ciudad.objects.none()
    sectores = Sector.objects.none()

    sector_actual = None

    unidades = (
        obtener_unidades_consultables(request.user)
        .select_related(
            "sector",
            "sector__ciudad",
            "sector__ciudad__estado",
            "usuario",
        )
        .annotate(
            total_paquetes=Count("paquetes")
        )
        .order_by(
            "sector__ciudad__estado__nombre",
            "sector__ciudad__nombre",
            "sector__nombre",
            "nombre",
            "pk",
        )
    )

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

        estado_id = _obtener_filtro_id(
            request.GET.get("estado"),
            estados,
        )

        if estado_id:

            ciudades = ciudades.filter(
                estado_id=estado_id
            )

            sectores = sectores.filter(
                ciudad__estado_id=estado_id
            )

            unidades = unidades.filter(
                sector__ciudad__estado_id=estado_id
            )

        ciudad_id = _obtener_filtro_id(
            request.GET.get("ciudad"),
            ciudades,
        )

        if ciudad_id:

            sectores = sectores.filter(
                ciudad_id=ciudad_id
            )

            unidades = unidades.filter(
                sector__ciudad_id=ciudad_id
            )

        sector_id = _obtener_filtro_id(
            request.GET.get("sector"),
            sectores,
        )

        if sector_id:

            unidades = unidades.filter(
                sector_id=sector_id
            )

    else:

        sector_actual = get_object_or_404(
            Sector.objects.select_related(
                "ciudad__estado"
            ),
            usuario_id=request.user.pk,
        )

    if q:

        unidades = unidades.filter(
            Q(nombre__icontains=q)
            | Q(whatsapp__icontains=q)
        )

    if activo == "1":

        unidades = unidades.filter(activo=True)

    elif activo == "0":

        unidades = unidades.filter(activo=False)

    else:

        activo = ""

    paginator = Paginator(unidades, 25)

    page_obj = paginator.get_page(
        request.GET.get("page")
    )

    parametros = request.GET.copy()
    parametros.pop("page", None)

    if not consulta_global:

        for campo in ("estado", "ciudad", "sector"):
            parametros.pop(campo, None)

    return render(
        request,
        "web/catalogos/unidades_venta_lista.html",
        {
            "page_obj": page_obj,
            "q": q,
            "activo": activo,
            "estados": estados,
            "ciudades": ciudades,
            "sectores": sectores,
            "estado_id": estado_id,
            "ciudad_id": ciudad_id,
            "sector_id": sector_id,
            "sector_actual": sector_actual,
            "es_administrador": es_administrador,
            "consulta_global": consulta_global,
            "puede_administrar": puede_administrar,
            "query_string": parametros.urlencode(),
        },
    )

@acceso_unidades_venta
@never_cache
@require_http_methods(["GET", "POST"])
def unidad_venta_nueva(request):

    if request.method == "POST":

        form = UnidadVentaForm(
            request.POST,
            usuario=request.user,
        )

        if form.is_valid():

            try:

                unidad = registrar_unidad_venta(
                    usuario=request.user,
                    sector_id=(
                        form.cleaned_data["sector"].pk
                    ),
                    datos=(
                        form.obtener_datos_unidad_venta()
                    ),
                )

            except ValidationError as error:

                form.add_error(
                    None,
                    " ".join(error.messages),
                )

            except Sector.DoesNotExist:

                form.add_error(
                    "sector",
                    "El Sector ya no existe.",
                )

            except IntegrityError:

                form.add_error(
                    None,
                    "No fue posible registrar la "
                    "Unidad de Venta. Verifique que "
                    "el nombre no esté registrado "
                    "en el mismo Sector y que el "
                    "usuario esté disponible.",
                )

            else:

                messages.success(
                    request,
                    f"Unidad de Venta {unidad.nombre} "
                    "registrada correctamente.",
                )

                return redirect(
                    "web:unidad_venta_detalle",
                    pk=unidad.pk,
                )

    else:

        form = UnidadVentaForm(
            usuario=request.user,
        )

    return render(
        request,
        "web/catalogos/unidad_venta_formulario.html",
        {
            "form": form,
            "titulo": "Nueva Unidad de Venta",
            "url_cancelar": "web:unidades_venta_lista",
            "es_administrador": (
                form.es_administrador
            ),
        },
    )

@acceso_consulta_unidades_venta
@never_cache
@require_GET
def unidad_venta_detalle(request, pk):

    unidad = _obtener_unidad_consultable(
        request,
        pk,
    )

    es_administrador = (
        es_administrador_unidades_venta(
            request.user
        )
    )

    consulta_global = puede_consultar_globalmente(
        request.user
    )

    puede_administrar = (
        es_administrador or not consulta_global
    )

    motivo_bloqueo = (
        obtener_motivo_bloqueo_unidad_venta(unidad)
        if es_administrador
        else None
    )

    estado_form = None

    if puede_administrar:

        estado_form = UnidadVentaEstadoForm(
            initial={
                "activo": (
                    "1" if unidad.activo else "0"
                ),
            },
        )

    return render(
        request,
        "web/catalogos/unidad_venta_detalle.html",
        {
            "unidad": unidad,
            "total_paquetes": unidad.paquetes.count(),
            "creditos_disponibles": (
                obtener_creditos_disponibles(
                    unidad.sector_id
                )
            ),
            "es_administrador": es_administrador,
            "consulta_global": consulta_global,
            "puede_administrar": puede_administrar,
            "motivo_bloqueo": motivo_bloqueo,
            "puede_eliminar": (
                es_administrador
                and motivo_bloqueo is None
            ),
            "puede_crear_usuario": (
                puede_administrar
                and unidad.usuario_id is None
            ),
            "estado_form": estado_form,
        },
    )

@acceso_unidades_venta
@never_cache
@require_http_methods(["GET", "POST"])
def unidad_venta_editar(request, pk):

    unidad = _obtener_unidad_autorizada(
        request,
        pk,
    )

    if request.method == "POST":

        form = UnidadVentaForm(
            request.POST,
            instance=unidad,
            usuario=request.user,
        )

        if form.is_valid():

            try:

                unidad = actualizar_unidad_venta(
                    usuario=request.user,
                    unidad_id=pk,
                    datos=(
                        form.obtener_datos_unidad_venta()
                    ),
                )

            except ValidationError as error:

                form.add_error(
                    None,
                    " ".join(error.messages),
                )

            except IntegrityError:

                form.add_error(
                    None,
                    "No fue posible actualizar "
                    "la Unidad de Venta. "
                    "Verifique los datos proporcionados.",
                )

            except UnidadVenta.DoesNotExist:

                raise Http404(
                    "La Unidad de Venta no está disponible."
                )

            else:

                messages.success(
                    request,
                    "Unidad de Venta actualizada "
                    "correctamente.",
                )

                return redirect(
                    "web:unidad_venta_detalle",
                    pk=pk,
                )

    else:

        form = UnidadVentaForm(
            instance=unidad,
            usuario=request.user,
        )

    return render(
        request,
        "web/catalogos/unidad_venta_formulario.html",
        {
            "form": form,
            "titulo": "Modificar Unidad de Venta",
            "url_cancelar": "web:unidades_venta_lista",
            "es_administrador": (
                form.es_administrador
            ),
        },
    )

@acceso_unidades_venta
@never_cache
@require_http_methods(["GET", "POST"])
def unidad_venta_crear_usuario(request, pk):

    unidad = _obtener_unidad_autorizada(
        request,
        pk,
    )

    if unidad.usuario_id is not None:

        messages.warning(
            request,
            "La Unidad de Venta ya tiene "
            "una cuenta de acceso.",
        )

        return redirect(
            "web:unidad_venta_detalle",
            pk=pk,
        )

    if request.method == "POST":

        form = CuentaAccesoForm(
            request.POST
        )

        if form.is_valid():

            try:

                crear_usuario_unidad_venta(
                    usuario=request.user,
                    unidad_id=pk,
                    **form.obtener_datos_usuario(),
                )

            except ValidationError as error:

                form.add_error(
                    None,
                    " ".join(error.messages),
                )

            except IntegrityError:

                form.add_error(
                    None,
                    "No fue posible crear la cuenta. "
                    "Verifique que el nombre de usuario "
                    "continúe disponible.",
                )

            except UnidadVenta.DoesNotExist:

                raise Http404(
                    "La Unidad de Venta no está disponible."
                )

            else:

                messages.success(
                    request,
                    "Cuenta de acceso creada y "
                    "asociada correctamente.",
                )

                return redirect(
                    "web:unidad_venta_detalle",
                    pk=pk,
                )

    else:

        form = CuentaAccesoForm()

    return render(
        request,
        "web/catalogos/unidad_venta_usuario_formulario.html",
        {
            "form": form,
            "unidad": unidad,
            "titulo": "Crear cuenta de acceso",
        },
    )

@acceso_unidades_venta
@never_cache
@require_http_methods(["POST"])
def unidad_venta_cambiar_estado(request, pk):

    unidad = _obtener_unidad_autorizada(
        request,
        pk,
    )

    form = UnidadVentaEstadoForm(
        request.POST
    )

    if not form.is_valid():

        messages.error(
            request,
            "El estado solicitado no es válido.",
        )

        return redirect(
            "web:unidad_venta_detalle",
            pk=pk,
        )

    try:

        unidad = cambiar_estado_unidad_venta(
            usuario=request.user,
            unidad_id=pk,
            activo=form.cleaned_data["activo"],
        )

    except ValidationError as error:

        messages.error(
            request,
            " ".join(error.messages),
        )

    except UnidadVenta.DoesNotExist:

        raise Http404(
            "La Unidad de Venta no está disponible."
        )

    else:

        if unidad.activo:

            messages.success(
                request,
                "Unidad de Venta activada correctamente.",
            )

        else:

            messages.success(
                request,
                "Unidad de Venta desactivada. "
                "No podrá iniciar nuevas operaciones.",
            )

    return redirect(
        "web:unidad_venta_detalle",
        pk=pk,
    )

@acceso_catalogos
@never_cache
@require_http_methods(["GET", "POST"])
def unidad_venta_eliminar(request, pk):

    unidad = _obtener_unidad_autorizada(
        request,
        pk,
    )

    if request.method == "POST":

        try:

            nombre = eliminar_unidad_venta(
                usuario=request.user,
                unidad_id=pk,
            )

        except ValidationError as error:

            messages.error(
                request,
                " ".join(error.messages),
            )

            return redirect(
                "web:unidad_venta_detalle",
                pk=pk,
            )

        except UnidadVenta.DoesNotExist:

            messages.warning(
                request,
                "La Unidad de Venta ya no existe.",
            )

        except IntegrityError:

            messages.error(
                request,
                "No fue posible eliminar la "
                "Unidad de Venta porque tiene "
                "registros relacionados.",
            )

            return redirect(
                "web:unidad_venta_detalle",
                pk=pk,
            )

        else:

            messages.success(
                request,
                f"Unidad de Venta {nombre} "
                "eliminada correctamente.",
            )

        return redirect(
            "web:unidades_venta_lista"
        )

    motivo = (
        obtener_motivo_bloqueo_unidad_venta(
            unidad
        )
    )

    return render(
        request,
        "web/catalogos/confirmar_eliminacion.html",
        {
            "titulo": "Eliminar Unidad de Venta",
            "objeto": unidad,
            "puede_eliminar": motivo is None,
            "motivo_bloqueo": motivo,
            "url_cancelar": "web:unidades_venta_lista",
        },
    )

@acceso_consulta_catalogos
@never_cache
@require_GET
def sectores_por_ciudad(request, ciudad_id):

    ciudad = get_object_or_404(
        Ciudad,
        pk=ciudad_id,
    )

    sectores = list(
        Sector.objects
        .filter(ciudad_id=ciudad.pk)
        .order_by("nombre", "pk")
        .values(
            "id",
            "nombre",
            "codigo_sector",
        )
    )

    return JsonResponse({
        "sectores": sectores,
    })

@acceso_catalogos
@never_cache
@require_http_methods(["GET", "POST"])
def sector_crear_usuario(request, pk):

    sector = get_object_or_404(
        Sector.objects.select_related(
            "ciudad__estado",
            "usuario",
        ),
        pk=pk,
    )

    if sector.usuario_id is not None:

        messages.warning(
            request,
            "El Sector ya tiene una cuenta de acceso.",
        )

        return redirect(
            "web:sector_detalle",
            pk=sector.pk,
        )

    if request.method == "POST":

        form = CuentaAccesoForm(request.POST)

        if form.is_valid():

            try:

                cuenta = crear_usuario_sector(
                    usuario=request.user,
                    sector_id=sector.pk,
                    **form.obtener_datos_usuario(),
                )

            except ValidationError as error:

                form.add_error(None, error)

            except Sector.DoesNotExist:

                raise Http404(
                    "El Sector ya no existe."
                )

            except IntegrityError:

                form.add_error(
                    None,
                    "No fue posible crear la cuenta. "
                    "Verifica que el nombre de usuario "
                    "no esté registrado.",
                )

            else:

                messages.success(
                    request,
                    f"La cuenta de acceso "
                    f"{cuenta.get_username()} "
                    f"se creó correctamente para el Sector "
                    f"{sector.nombre}.",
                )

                return redirect(
                    "web:sector_detalle",
                    pk=sector.pk,
                )

    else:

        form = CuentaAccesoForm()

    return render(
        request,
        "web/catalogos/sector_usuario_formulario.html",
        {
            "form": form,
            "sector": sector,
            "titulo": "Crear cuenta de acceso",
        },
    )
