import logging
import uuid

from functools import partial

from django.core.exceptions import ValidationError
from django.db import transaction

from web.models import Sector
from web.services.catalogos import validar_permiso_catalogos


logger = logging.getLogger(__name__)

TAMANIO_MAXIMO_INE = 5 * 1024 * 1024

FORMATOS_INE = {
    "JPEG": ".jpg",
    "PNG": ".png",
}


def _eliminar_archivo_privado(storage, nombre):

    if not nombre:
        return

    try:

        storage.delete(nombre)

    except Exception:

        logger.exception(
            "No fue posible eliminar un archivo privado."
        )


def guardar_ine_sector(
    *,
    usuario,
    sector_id,
    archivo,
):

    validar_permiso_catalogos(usuario)

    if archivo.size > TAMANIO_MAXIMO_INE:

        raise ValidationError(
            "El documento no debe superar los 5 MB."
        )

    from PIL import Image, UnidentifiedImageError

    try:

        archivo.seek(0)

        with Image.open(archivo) as imagen:

            formato = imagen.format
            imagen.verify()

    except (
        UnidentifiedImageError,
        OSError,
        ValueError,
        Image.DecompressionBombError,
    ) as error:

        raise ValidationError(
            "El archivo no es una imagen válida."
        ) from error

    finally:

        archivo.seek(0)

    if formato not in FORMATOS_INE:

        raise ValidationError(
            "Solo se permiten imágenes JPEG y PNG."
        )

    extension = FORMATOS_INE[formato]

    nombre_nuevo = (
        f"{uuid.uuid4().hex}{extension}"
    )

    campo = Sector._meta.get_field("ine")
    storage = campo.storage

    archivo_guardado = None

    try:

        with transaction.atomic(durable=True):

            sector = (
                Sector.objects
                .select_for_update()
                .get(pk=sector_id)
            )

            archivo_anterior = (
                sector.ine.name
                if sector.ine
                else None
            )

            ruta = campo.generate_filename(
                sector,
                nombre_nuevo,
            )

            archivo_guardado = storage.save(
                ruta,
                archivo,
                max_length=campo.max_length,
            )

            sector.ine = archivo_guardado

            sector.save(
                update_fields=["ine"]
            )

            if archivo_anterior:

                transaction.on_commit(
                    partial(
                        _eliminar_archivo_privado,
                        storage,
                        archivo_anterior,
                    )
                )

    except Exception:

        if archivo_guardado:

            _eliminar_archivo_privado(
                storage,
                archivo_guardado,
            )

        raise

    return sector


def eliminar_ine_sector(
    *,
    usuario,
    sector_id,
):

    validar_permiso_catalogos(usuario)

    with transaction.atomic(durable=True):

        sector = (
            Sector.objects
            .select_for_update()
            .get(pk=sector_id)
        )

        if not sector.ine:

            return False

        nombre = sector.ine.name
        storage = sector.ine.storage

        sector.ine = None

        sector.save(
            update_fields=["ine"]
        )

        transaction.on_commit(
            partial(
                _eliminar_archivo_privado,
                storage,
                nombre,
            )
        )

    return True
