from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import (
    validate_password,
)
from django.core.exceptions import ValidationError
from django.db import transaction
from web.services.permisos import (
    validar_permiso_administrativo,
)


def _crear_cuenta(
    *,
    username,
    password,
    email="",
    es_staff=False,
):
    """
    Función interna para crear cuentas de acceso.

    Debe invocarse desde un servicio transaccional.

    No permite crear superusuarios ni asignar
    grupos o permisos individuales.
    """

    User = get_user_model()

    username = User.normalize_username(
        username.strip()
    ).lower()

    email = User.objects.normalize_email(
        email.strip()
    )

    if not username:

        raise ValidationError(
            "El nombre de usuario es obligatorio."
        )

    if not password:

        raise ValidationError(
            "La contraseña es obligatoria."
        )

    if User.objects.filter(
        username__iexact=username
    ).exists():

        raise ValidationError(
            "El nombre de usuario ya está registrado."
        )

    cuenta = User(
        username=username,
        email=email,
        is_active=True,
        is_staff=es_staff,
        is_superuser=False,
    )

    validate_password(
        password,
        user=cuenta,
    )

    cuenta.set_password(password)

    cuenta.full_clean()

    cuenta.save(force_insert=True)

    return cuenta


@transaction.atomic
def crear_cuenta_acceso(
    *,
    username,
    password,
    email="",
):
    """
    Crea una cuenta de acceso comercial.

    La autorización y asociación son
    responsabilidad del servicio que lo invoca.
    """

    return _crear_cuenta(
        username=username,
        password=password,
        email=email,
        es_staff=False,
    )


@transaction.atomic
def crear_usuario_staff(
    *,
    usuario,
    username,
    password,
    email="",
):
    """
    Crea una cuenta Staff operativa.

    Operación exclusiva del Administrador
    de IMAGE ENGINE.

    La cuenta no se asocia a ninguna entidad
    comercial ni recibe privilegios de superusuario.
    """

    validar_permiso_administrativo(usuario)

    return _crear_cuenta(
        username=username,
        password=password,
        email=email,
        es_staff=True,
    )

def obtener_usuarios_comerciales():
    """
    Obtiene cuentas elegibles para asociaciones
    comerciales, independientemente de su asociación
    actual a un Sector o Unidad de Venta.
    """
    User = get_user_model()

    return User.objects.filter(
        is_staff=False,
        is_superuser=False,
        groups__isnull=True,
        user_permissions__isnull=True,
    ).distinct()


def validar_cuenta_comercial(*, usuario_id):
    """
    Impide asociar cuentas con privilegios
    administrativos a entidades comerciales.
    """

    if usuario_id is None:
        return

    User = get_user_model()

    try:

        cuenta = User.objects.get(pk=usuario_id)

    except User.DoesNotExist as error:

        raise ValidationError(
            "El usuario seleccionado ya no existe."
        ) from error

    if cuenta.is_staff or cuenta.is_superuser:

        raise ValidationError(
            "No se pueden asociar usuarios "
            "administrativos a entidades comerciales."
        )

    if (
        cuenta.groups.exists()
        or cuenta.user_permissions.exists()
    ):

        raise ValidationError(
            "No se pueden asociar usuarios con grupos "
            "o permisos especiales asignados."
        )
