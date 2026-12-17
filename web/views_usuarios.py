from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import (
    require_GET,
    require_http_methods,
)
from web.models import Ciudad, Sector
from web.forms_usuarios import UsuarioNuevoForm
from web.services.catalogos import crear_usuario_sector
from web.services.cuentas import crear_usuario_staff
from web.services.consulta_usuarios import (
    PERFILES_USUARIO,
    consultar_usuarios,
)
from web.services.permisos import (
    validar_permiso_administrativo,
)


@login_required
@never_cache
@require_GET
def usuarios_lista(request):

    validar_permiso_administrativo(request.user)

    q = request.GET.get("q", "").strip()

    ciudad = request.GET.get("ciudad", "").strip()

    perfil = request.GET.get("perfil", "")

    activo = request.GET.get("activo", "")

    if perfil not in dict(PERFILES_USUARIO):

        perfil = ""

    if activo not in ("1", "0"):

        activo = ""

    usuarios = consultar_usuarios(
        usuario=request.user,
        q=q,
        ciudad=ciudad,
        perfil=perfil,
        activo=activo,
    )

    ciudades = Ciudad.objects.order_by(
        "nombre",
        "pk",
    )

    paginator = Paginator(usuarios, 25)

    page_obj = paginator.get_page(
        request.GET.get("page")
    )

    parametros = request.GET.copy()

    parametros.pop("page", None)

    context = {
        "titulo": "Usuarios del sistema",
        "page_obj": page_obj,
        "q": q,
        "ciudad": ciudad,
        "ciudades": ciudades,
        "perfil": perfil,
        "activo": activo,
        "perfiles": PERFILES_USUARIO,
        "query_string": parametros.urlencode(),
    }

    return render(
        request,
        "web/usuarios/usuarios_lista.html",
        context,
    )


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def usuario_nuevo(request):

    validar_permiso_administrativo(request.user)

    if request.method == "POST":

        form = UsuarioNuevoForm(
            request.POST,
            usuario=request.user,
        )

        if form.is_valid():

            perfil = form.cleaned_data["perfil"]

            datos_usuario = (
                form.obtener_datos_usuario()
            )

            try:

                if perfil == UsuarioNuevoForm.PERFIL_SECTOR:

                    sector = form.cleaned_data["sector"]

                    cuenta = crear_usuario_sector(
                        usuario=request.user,
                        sector_id=sector.pk,
                        **datos_usuario,
                    )

                    descripcion = (
                        f"para el Sector {sector.nombre}"
                    )

                elif perfil == UsuarioNuevoForm.PERFIL_STAFF:

                    cuenta = crear_usuario_staff(
                        usuario=request.user,
                        **datos_usuario,
                    )

                    descripcion = "con perfil Staff"

                else:

                    raise ValidationError(
                        "El perfil seleccionado no es válido."
                    )

            except ValidationError as error:

                if hasattr(error, "error_dict"):

                    for campo, errores in error.error_dict.items():

                        if campo in form.fields:

                            form.add_error(campo, errores)

                        else:

                            for detalle in errores:

                                form.add_error(None, detalle)

                else:

                    form.add_error(None, error)

            except Sector.DoesNotExist:

                raise Http404(
                    "El Sector seleccionado ya no existe."
                )

            except IntegrityError:

                form.add_error(
                    None,
                    "No fue posible crear la cuenta. "
                    "Verifica que el nombre de usuario "
                    "no esté registrado y que el Sector "
                    "no tenga una cuenta asociada.",
                )

            else:

                messages.success(
                    request,
                    f"La cuenta de acceso "
                    f"{cuenta.get_username()} "
                    f"se creó correctamente "
                    f"{descripcion}.",
                )

                return redirect(
                    "web:usuarios_lista"
                )

    else:

        form = UsuarioNuevoForm(
            usuario=request.user,
        )

    context = {
        "titulo": "Crear usuario",
        "form": form,
    }

    return render(
        request,
        "web/usuarios/usuario_formulario.html",
        context,
    )

@login_required
@never_cache
@require_GET
def sectores_disponibles_por_ciudad(request, ciudad_id):

    validar_permiso_administrativo(request.user)

    ciudad = get_object_or_404(
        Ciudad,
        pk=ciudad_id,
    )

    sectores = (
        Sector.objects
        .filter(
            ciudad_id=ciudad.pk,
            usuario__isnull=True,
        )
        .order_by("nombre", "pk")
        .values(
            "id",
            "nombre",
            "codigo_sector",
        )
    )

    return JsonResponse(
        {"sectores": list(sectores)}
    )
