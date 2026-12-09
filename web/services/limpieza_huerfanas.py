
import re
import uuid

from datetime import timedelta
from pathlib import PurePosixPath

from django.conf import settings
from django.utils import timezone

from web.models import Imagen, PaqueteImagen


PATRON_ARCHIVO = re.compile(
    r"(?P<token>[0-9a-f]{32})_0[1-6]\.png"
)


def es_archivo_huerfano(nombre: str) -> bool:
    """
    Determina si un archivo procesado es candidato
    a limpieza por abandono de un intento.
    """

    ruta = PurePosixPath(nombre)

    if (
        ruta.is_absolute()
        or ".." in ruta.parts
        or ruta.parts[:2] != ("imagenes", "procesadas")
    ):
        return False

    coincidencia = PATRON_ARCHIVO.fullmatch(ruta.name)

    if coincidencia is None:
        return False

    token = uuid.UUID(
        hex=coincidencia.group("token")
    )

    storage = Imagen._meta.get_field(
        "imagen_procesada"
    ).storage

    if not storage.exists(nombre):
        return False

    limite = timezone.now() - timedelta(
        hours=settings.IMAGEN_HUERFANAS_MIN_HORAS
    )

    if storage.get_modified_time(nombre) > limite:
        return False

    if PaqueteImagen.objects.filter(
        token_procesamiento=token,
    ).exists():
        return False

    if Imagen.objects.filter(
        imagen_procesada=nombre,
    ).exists():
        return False

    return True
