from io import BytesIO
from pathlib import Path

from PIL import Image, UnidentifiedImageError


CALIDAD_JPEG_WHATSAPP = 95

CALIDADES_JPEG_WHATSAPP = (
    CALIDAD_JPEG_WHATSAPP,
    92,
    89,
    85,
)

MAX_BYTES_IMAGEN_WHATSAPP = 4_500_000
MAX_BYTES_IMAGEN_ENTRADA = 30 * 1024 * 1024
MAX_PIXELES_IMAGEN_ENTRADA = 24_000_000


class ResolucionExcesivaError(ValueError):
    """La fotografía supera la resolución máxima permitida."""


def convertir_imagen_a_rgb(imagen: Image.Image) -> Image.Image:
    """
    Convierte una imagen a RGB.

    Combina las transparencias con un fondo blanco
    para permitir su conversión posterior a JPEG.

    Conserva las dimensiones originales.
    """

    tiene_transparencia = (
        "A" in imagen.getbands()
        or "transparency" in imagen.info
    )

    if not tiene_transparencia:
        return imagen.convert("RGB")

    with imagen.convert("RGBA") as imagen_rgba:
        fondo = Image.new(
            "RGB",
            imagen_rgba.size,
            (255, 255, 255),
        )

        try:
            with imagen_rgba.getchannel("A") as mascara:
                fondo.paste(
                    imagen_rgba,
                    (0, 0),
                    mascara,
                )

            return fondo

        except Exception:
            fondo.close()
            raise

def preparar_imagen_whatsapp(
    contenido: bytes,
    nombre_archivo: str,
) -> BytesIO:
    """
    Convierte una fotografía procesada a JPEG
    para su entrega mediante WhatsApp.

    Conserva las dimensiones de la fotografía.

    Reduce progresivamente la calidad JPEG
    cuando se supera el tamaño máximo permitido.

    Devuelve un archivo en memoria, posicionado
    al inicio y con extensión .jpg.

    No modifica archivos físicos, registros
    de la base de datos ni créditos.
    """

    if not contenido:
        raise ValueError(
            "El contenido de la fotografía está vacío."
        )

    if len(contenido) > MAX_BYTES_IMAGEN_ENTRADA:
        raise ValueError(
            "La fotografía supera el tamaño "
            "máximo permitido de entrada."
        )

    try:
        with Image.open(BytesIO(contenido)) as imagen:

            ancho, alto = imagen.size

            if ancho * alto > MAX_PIXELES_IMAGEN_ENTRADA:
                raise ResolucionExcesivaError(
                    "La fotografía supera la resolución "
                    "máxima permitida."
                )

            with convertir_imagen_a_rgb(imagen) as imagen_rgb:
                for calidad in CALIDADES_JPEG_WHATSAPP:

                    archivo = BytesIO()

                    try:
                        imagen_rgb.save(
                            archivo,
                            format="JPEG",
                            quality=calidad,
                            optimize=True,
                        )

                        if archivo.tell() <= MAX_BYTES_IMAGEN_WHATSAPP:

                            archivo.name = (
                                f"{Path(nombre_archivo).stem}.jpg"
                            )

                            archivo.seek(0)

                            return archivo

                    except Exception:
                        archivo.close()
                        raise

                    archivo.close()

    except ResolucionExcesivaError:
        raise

    except (
        UnidentifiedImageError,
        Image.DecompressionBombError,
        OSError,
        ValueError,
    ) as exc:
        raise ValueError(
            "No fue posible preparar la fotografía para WhatsApp."
        ) from exc

    raise ValueError(
        "La fotografía supera el tamaño "
        "máximo permitido para WhatsApp."
    )
