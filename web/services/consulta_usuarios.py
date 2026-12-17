from django.contrib.auth import get_user_model
from django.db.models import (
    Case,
    CharField,
    Exists,
    OuterRef,
    Q,
    Value,
    When,
)

from web.services.permisos import (
    validar_permiso_administrativo,
)


PERFILES_USUARIO = (
    ("ADMINISTRADOR", "Administrador"),
    ("STAFF", "Staff"),
    ("SECTOR", "Sector"),
    ("UNIDAD_VENTA", "Unidad de Venta"),
    ("SIN_ASIGNAR", "Sin asignar"),
    ("INCONSISTENTE", "Inconsistente"),
)


def obtener_usuarios(*, usuario):
    """
    Obtiene las cuentas del sistema con su
    clasificación administrativa.

    Consulta exclusiva del Administrador.
    """

    validar_permiso_administrativo(usuario)

    User = get_user_model()

    usuarios = (
        User.objects
        .select_related(
            "sector__ciudad__estado",
            "unidad_venta__sector__ciudad__estado",
        )
        .annotate(
            tiene_grupos=Exists(
                User.groups.through.objects.filter(
                    user_id=OuterRef("pk"),
                )
            ),
            tiene_permisos_directos=Exists(
                User.user_permissions.through.objects.filter(
                    user_id=OuterRef("pk"),
                )
            ),
        )
        .annotate(
            perfil=Case(

                # Asociación comercial doble.
                When(
                    sector__isnull=False,
                    unidad_venta__isnull=False,
                    then=Value("INCONSISTENTE"),
                ),

                # Cuenta privilegiada con asociación
                # comercial.
                When(
                    (
                        Q(is_staff=True)
                        | Q(is_superuser=True)
                    )
                    & (
                        Q(sector__isnull=False)
                        | Q(unidad_venta__isnull=False)
                    ),
                    then=Value("INCONSISTENTE"),
                ),

                # Superusuario sin acceso administrativo.
                When(
                    is_superuser=True,
                    is_staff=False,
                    then=Value("INCONSISTENTE"),
                ),

                # Permisos especiales no autorizados.
                When(
                    Q(is_superuser=False)
                    & (
                        Q(tiene_grupos=True)
                        | Q(tiene_permisos_directos=True)
                    ),
                    then=Value("INCONSISTENTE"),
                ),

                When(
                    is_staff=True,
                    is_superuser=True,
                    then=Value("ADMINISTRADOR"),
                ),

                When(
                    is_staff=True,
                    is_superuser=False,
                    then=Value("STAFF"),
                ),

                When(
                    sector__isnull=False,
                    then=Value("SECTOR"),
                ),

                When(
                    unidad_venta__isnull=False,
                    then=Value("UNIDAD_VENTA"),
                ),

                default=Value("SIN_ASIGNAR"),

                output_field=CharField(
                    max_length=20,
                ),
            )
        )
        .order_by(
            User.USERNAME_FIELD,
            "pk",
        )
    )

    return usuarios


def consultar_usuarios(
    *,
    usuario,
    q="",
    perfil="",
    activo="",
    ciudad="",
):
    """
    Consulta usuarios aplicando filtros de
    búsqueda, ciudad, perfil y estado de la cuenta.
    """

    usuarios = obtener_usuarios(
        usuario=usuario,
    )

    q = (q or "").strip()

    if q:

        usuarios = usuarios.filter(
            Q(username__icontains=q)
            | Q(email__icontains=q)
            | Q(sector__nombre__icontains=q)
            | Q(sector__codigo_sector__icontains=q)
            | Q(unidad_venta__nombre__icontains=q)
            | Q(
                unidad_venta__sector__nombre__icontains=q
            )
            | Q(
                unidad_venta__sector__codigo_sector__icontains=q
            )
        )

    # Filtro por ciudad.
    if ciudad:

        try:
            ciudad_id = int(ciudad)

        except (ValueError, TypeError):
            return usuarios.none()

        if ciudad_id <= 0:
            return usuarios.none()

        usuarios = usuarios.filter(
            Q(sector__ciudad_id=ciudad_id)
            | Q(
                unidad_venta__sector__ciudad_id=ciudad_id
            )
        )

    if perfil in dict(PERFILES_USUARIO):

        usuarios = usuarios.filter(
            perfil=perfil,
        )

    if activo == "1":

        usuarios = usuarios.filter(
            is_active=True,
        )

    elif activo == "0":

        usuarios = usuarios.filter(
            is_active=False,
        )

    return usuarios
