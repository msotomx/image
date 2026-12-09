from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.contrib.auth import get_user_model

from web.models import Estado, Ciudad, Sector, UnidadVenta
from web.services.permisos import validar_permiso_administrativo
from web.services.cuentas import (
    crear_cuenta_acceso,
    validar_cuenta_comercial,
)

def validar_permiso_catalogos(usuario):
    """
    Restringe la administración de catálogos
    al administrador de IMAGE ENGINE.
    """
    validar_permiso_administrativo(usuario)

@transaction.atomic
def eliminar_estado(*, usuario, estado_id):
    validar_permiso_catalogos(usuario)

    estado = Estado.objects.select_for_update().get(
        pk=estado_id
    )

    if estado.ciudades.exists():
        raise ValidationError(
            "No se puede eliminar el Estado porque "
            "tiene Ciudades relacionadas."
        )

    nombre = estado.nombre

    try:
        estado.delete()

    except ProtectedError as error:
        raise ValidationError(
            "No se puede eliminar el Estado porque "
            "tiene registros relacionados."
        ) from error

    return nombre

@transaction.atomic
def actualizar_ciudad(
    *,
    usuario,
    ciudad_id,
    estado_id,
    nombre,
):

    validar_permiso_catalogos(usuario)

    ciudad = Ciudad.objects.select_for_update().get(
        pk=ciudad_id
    )

    if ciudad.estado_id != estado_id:

        if ciudad.sectores.exists():

            raise ValidationError(
                "No se puede cambiar el Estado porque "
                "la Ciudad tiene Sectores relacionados."
            )

    ciudad.estado_id = estado_id
    ciudad.nombre = nombre.strip()

    ciudad.full_clean()

    ciudad.save(
        update_fields=[
            "estado",
            "nombre",
        ]
    )

    return ciudad

@transaction.atomic
def eliminar_ciudad(*, usuario, ciudad_id):

    validar_permiso_catalogos(usuario)

    ciudad = Ciudad.objects.select_for_update().get(
        pk=ciudad_id
    )

    if ciudad.sectores.exists():

        raise ValidationError(
            "No se puede eliminar la Ciudad porque "
            "tiene Sectores relacionados."
        )

    nombre = ciudad.nombre

    try:

        ciudad.delete()

    except (ProtectedError, IntegrityError) as error:

        raise ValidationError(
            "No se puede eliminar la Ciudad porque "
            "tiene registros relacionados."
        ) from error

    return nombre

def _generar_codigo_sector(ciudad):
    """
    Debe ejecutarse dentro de una transacción,
    después de bloquear el registro de Ciudad.
    """

    prefijo = ciudad.codigo_ciudad

    codigos = Sector.objects.filter(
        ciudad_id=ciudad.pk
    ).values_list(
        "codigo_sector",
        flat=True,
    )

    mayor = 0

    for codigo in codigos:

        sufijo = codigo[len(prefijo):]

        if (
            not codigo.startswith(prefijo)
            or len(sufijo) != 3
            or not sufijo.isascii()
            or not sufijo.isdigit()
            or int(sufijo) == 0
        ):
            raise ValidationError(
                "Existen códigos de Sector que no cumplen "
                "con la estructura de la Ciudad."
            )

        mayor = max(mayor, int(sufijo))

    consecutivo = mayor + 1

    if consecutivo > 999:
        raise ValidationError(
            "La Ciudad alcanzó el límite de "
            "999 consecutivos de Sector."
        )

    codigo = f"{prefijo}{consecutivo:03d}"

    if Sector.objects.filter(
        codigo_sector=codigo
    ).exists():

        raise ValidationError(
            "El código generado ya está registrado."
        )

    return codigo

def validar_usuario_sector(
    *,
    usuario_id,
    sector_id=None,
):

    if usuario_id is None:
        return

    validar_cuenta_comercial(
        usuario_id=usuario_id,
    )

    sectores = Sector.objects.filter(
        usuario_id=usuario_id
    )

    if sector_id is not None:

        sectores = sectores.exclude(
            pk=sector_id
        )

    if sectores.exists():

        raise ValidationError(
            "El usuario ya está asignado a otro Sector."
        )

    if UnidadVenta.objects.filter(
        usuario_id=usuario_id
    ).exists():

        raise ValidationError(
            "El usuario ya está asignado "
            "a una Unidad de Venta."
        )

def _bloquear_usuario_sector(usuario_id):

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
def registrar_sector(
    *,
    usuario,
    ciudad_id,
    datos,
):

    validar_permiso_catalogos(usuario)

    ciudad = Ciudad.objects.select_for_update().get(
        pk=ciudad_id
    )

    usuario_id = datos.get("usuario_id")

    _bloquear_usuario_sector(usuario_id)

    validar_usuario_sector(
        usuario_id=usuario_id,
    )

    codigo_sector = _generar_codigo_sector(ciudad)

    sector = Sector(
        ciudad=ciudad,
        codigo_sector=codigo_sector,
        nombre=datos["nombre"],
        usuario_id=usuario_id,
        representante=datos["representante"],
        telefono1=datos["telefono1"],
        telefono2=datos.get("telefono2", ""),
        email=datos.get("email", ""),
        instagram=datos.get("instagram", ""),
        direccion=datos.get("direccion", ""),
    )

    sector.full_clean()
    sector.save(force_insert=True)

    return sector

@transaction.atomic
def actualizar_sector(
    *,
    usuario,
    sector_id,
    datos,
):

    validar_permiso_catalogos(usuario)

    sector = Sector.objects.select_for_update().get(
        pk=sector_id
    )

    usuario_id = datos.get("usuario_id")

    _bloquear_usuario_sector(usuario_id)

    validar_usuario_sector(
        usuario_id=usuario_id,
        sector_id=sector.pk,
    )

    sector.usuario_id = usuario_id
    sector.nombre = datos["nombre"]
    sector.representante = datos["representante"]
    sector.telefono1 = datos["telefono1"]
    sector.telefono2 = datos.get("telefono2", "")
    sector.email = datos.get("email", "")
    sector.instagram = datos.get("instagram", "")
    sector.direccion = datos.get("direccion", "")

    sector.full_clean()

    sector.save(
        update_fields=[
            "usuario",
            "nombre",
            "representante",
            "telefono1",
            "telefono2",
            "email",
            "instagram",
            "direccion",
        ]
    )

    return sector

def obtener_motivo_bloqueo_sector(sector):

    if sector.pagos.exists():

        return (
            "El Sector tiene pagos registrados "
            "y no puede eliminarse."
        )

    if sector.unidades_venta.exists():

        return (
            "El Sector tiene Unidades de Venta "
            "relacionadas y no puede eliminarse."
        )

    if sector.ine:

        return (
            "El Sector tiene un documento INE. "
            "Debe retirarse antes de eliminarlo."
        )

    return None


@transaction.atomic
def eliminar_sector(*, usuario, sector_id):

    validar_permiso_catalogos(usuario)

    sector = Sector.objects.get(pk=sector_id)

    Ciudad.objects.select_for_update().get(
        pk=sector.ciudad_id
    )

    sector = Sector.objects.select_for_update().get(
        pk=sector_id
    )

    motivo = obtener_motivo_bloqueo_sector(sector)

    if motivo:
        raise ValidationError(motivo)

    nombre = sector.nombre

    try:

        sector.delete()

    except ProtectedError as error:

        raise ValidationError(
            "El Sector tiene registros relacionados."
        ) from error

    return nombre

@transaction.atomic
def crear_usuario_sector(
    *,
    usuario,
    sector_id,
    username,
    password,
    email="",
):
    """
    Crea y asocia una cuenta de acceso
    a un Sector.

    Operación exclusiva del administrador
    de IMAGE ENGINE.
    """

    validar_permiso_catalogos(usuario)

    sector = (
        Sector.objects
        .select_for_update()
        .get(pk=sector_id)
    )

    if sector.usuario_id is not None:

        raise ValidationError(
            "El Sector ya tiene una cuenta de acceso."
        )

    cuenta = crear_cuenta_acceso(
        username=username,
        password=password,
        email=email,
    )

    sector.usuario = cuenta

    sector.save(
        update_fields=["usuario"]
    )

    return cuenta
