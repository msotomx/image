from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models.deletion import ProtectedError

from web.models import Sector, UnidadVenta
from web.services.permisos import (
    es_administrador,
    es_usuario_activo,
    puede_consultar_globalmente,
)
from web.services.cuentas import (
    crear_cuenta_acceso,
    validar_cuenta_comercial,
)


def es_administrador_unidades_venta(usuario):
    """
    Determina si el usuario tiene privilegios
    administrativos sobre Unidades de Venta.
    """
    return es_administrador(usuario)

def validar_permiso_unidades_venta(usuario):

    if es_usuario_activo(usuario):

        if es_administrador_unidades_venta(usuario):
            return

        if (
            not usuario.is_staff
            and not usuario.is_superuser
            and Sector.objects.filter(
                usuario_id=usuario.pk
            ).exists()
        ):
            return

    raise PermissionDenied(
        "No tiene autorización para administrar "
        "Unidades de Venta."
    )

def obtener_unidades_autorizadas(usuario):

    validar_permiso_unidades_venta(usuario)

    unidades = UnidadVenta.objects.all()

    if es_administrador_unidades_venta(usuario):
        return unidades

    return unidades.filter(
        sector__usuario_id=usuario.pk
    )

def validar_permiso_consulta_unidades_venta(usuario):
    """
    Permite la consulta global al Administrador
    y al Staff.

    Los usuarios de Sector únicamente pueden
    consultar las Unidades de Venta de su Sector.
    """

    if puede_consultar_globalmente(usuario):
        return

    validar_permiso_unidades_venta(usuario)

def obtener_unidades_consultables(usuario):
    """
    Devuelve las Unidades de Venta que el usuario
    tiene autorización para consultar.
    """

    if puede_consultar_globalmente(usuario):

        return UnidadVenta.objects.all()

    return obtener_unidades_autorizadas(usuario)

def _bloquear_sector_autorizado(
    *,
    usuario,
    sector_id,
):

    validar_permiso_unidades_venta(usuario)

    sectores = Sector.objects.select_for_update()

    if not es_administrador_unidades_venta(usuario):
        sectores = sectores.filter(
            usuario_id=usuario.pk
        )

    try:
        return sectores.get(pk=sector_id)

    except Sector.DoesNotExist as error:
        raise PermissionDenied(
            "No tiene autorización sobre el Sector."
        ) from error


def _bloquear_unidad_autorizada(
    *,
    usuario,
    unidad_id,
):

    unidad = obtener_unidades_autorizadas(
        usuario
    ).get(pk=unidad_id)

    sector = _bloquear_sector_autorizado(
        usuario=usuario,
        sector_id=unidad.sector_id,
    )

    return UnidadVenta.objects.select_for_update().get(
        pk=unidad_id,
        sector_id=sector.pk,
    )


def validar_usuario_unidad_venta(
    *,
    usuario_id,
    unidad_id=None,
):

    if usuario_id is None:
        return

    validar_cuenta_comercial(
        usuario_id=usuario_id,
    )

    if Sector.objects.filter(
        usuario_id=usuario_id
    ).exists():

        raise ValidationError(
            "El usuario ya está asignado "
            "a un Sector."
        )

    unidades = UnidadVenta.objects.filter(
        usuario_id=usuario_id
    )

    if unidad_id is not None:

        unidades = unidades.exclude(
            pk=unidad_id
        )

    if unidades.exists():

        raise ValidationError(
            "El usuario ya está asignado "
            "a otra Unidad de Venta."
        )

def _bloquear_usuario_unidad_venta(usuario_id):

    if usuario_id is None:
        return

    User = get_user_model()

    try:
        User.objects.select_for_update().get(
            pk=usuario_id
        )

    except User.DoesNotExist as error:
        raise ValidationError(
            "El usuario seleccionado ya no existe."
        ) from error


@transaction.atomic
def registrar_unidad_venta(
    *,
    usuario,
    sector_id,
    datos,
):

    sector = _bloquear_sector_autorizado(
        usuario=usuario,
        sector_id=sector_id,
    )

    usuario_id = datos.get("usuario_id")

    if (
        usuario_id is not None
        and not es_administrador_unidades_venta(usuario)
    ):
        raise PermissionDenied(
            "No puede asociar cuentas de usuario existentes."
        )

    _bloquear_usuario_unidad_venta(usuario_id)

    validar_usuario_unidad_venta(
        usuario_id=usuario_id,
    )

    unidad = UnidadVenta(
        sector=sector,
        usuario_id=usuario_id,
        nombre=datos["nombre"].strip(),
        whatsapp=datos["whatsapp"].strip(),
        comentarios=datos.get("comentarios", "").strip(),
        activo=datos.get("activo", True),
    )

    unidad.full_clean()
    unidad.save(force_insert=True)

    return unidad


@transaction.atomic
def actualizar_unidad_venta(
    *,
    usuario,
    unidad_id,
    datos,
):

    unidad = _bloquear_unidad_autorizada(
        usuario=usuario,
        unidad_id=unidad_id,
    )

    sector_id = datos.get(
        "sector_id",
        unidad.sector_id,
    )

    if sector_id != unidad.sector_id:
        raise ValidationError(
            "No se permite cambiar el Sector "
            "de una Unidad de Venta."
        )

    usuario_id = datos.get(
        "usuario_id",
        unidad.usuario_id,
    )

    if usuario_id != unidad.usuario_id:

        if not es_administrador_unidades_venta(usuario):
            raise PermissionDenied(
                "No puede cambiar la cuenta asociada "
                "a la Unidad de Venta."
            )

        _bloquear_usuario_unidad_venta(usuario_id)

        validar_usuario_unidad_venta(
            usuario_id=usuario_id,
            unidad_id=unidad.pk,
        )

    unidad.usuario_id = usuario_id
    unidad.nombre = datos["nombre"].strip()
    unidad.whatsapp = datos["whatsapp"].strip()
    unidad.comentarios = datos.get(
        "comentarios", ""
    ).strip()

    unidad.activo = datos.get(
        "activo",
        unidad.activo,
    )

    unidad.full_clean()

    unidad.save(
        update_fields=[
            "usuario",
            "nombre",
            "whatsapp",
            "comentarios",
            "activo",
        ]
    )

    return unidad

@transaction.atomic
def crear_usuario_unidad_venta(
    *,
    usuario,
    unidad_id,
    username,
    password,
    email="",
):
    """
    Crea y asocia una cuenta de acceso
    a una Unidad de Venta autorizada.
    """

    unidad = _bloquear_unidad_autorizada(
        usuario=usuario,
        unidad_id=unidad_id,
    )

    if unidad.usuario_id is not None:

        raise ValidationError(
            "La Unidad de Venta ya tiene "
            "una cuenta de acceso."
        )

    cuenta = crear_cuenta_acceso(
        username=username,
        password=password,
        email=email,
    )

    unidad.usuario = cuenta

    unidad.full_clean()

    unidad.save(
        update_fields=["usuario"]
    )

    return cuenta

@transaction.atomic
def cambiar_estado_unidad_venta(
    *,
    usuario,
    unidad_id,
    activo,
):

    if not isinstance(activo, bool):
        raise ValidationError(
            "El estado de la Unidad de Venta es inválido."
        )

    unidad = _bloquear_unidad_autorizada(
        usuario=usuario,
        unidad_id=unidad_id,
    )

    if unidad.activo != activo:

        unidad.activo = activo
        unidad.save(update_fields=["activo"])

    return unidad


def obtener_motivo_bloqueo_unidad_venta(unidad):

    if unidad.paquetes.exists():
        return (
            "La Unidad de Venta tiene paquetes "
            "registrados y no puede eliminarse. "
            "Puede desactivarla."
        )

    return None


@transaction.atomic
def eliminar_unidad_venta(
    *,
    usuario,
    unidad_id,
):

    if not es_administrador_unidades_venta(usuario):
        raise PermissionDenied(
            "Solo el administrador puede eliminar "
            "Unidades de Venta."
        )

    unidad = _bloquear_unidad_autorizada(
        usuario=usuario,
        unidad_id=unidad_id,
    )

    motivo = obtener_motivo_bloqueo_unidad_venta(
        unidad
    )

    if motivo:
        raise ValidationError(motivo)

    nombre = unidad.nombre

    try:
        unidad.delete()

    except ProtectedError as error:
        raise ValidationError(
            "La Unidad de Venta tiene "
            "registros relacionados."
        ) from error

    return nombre
