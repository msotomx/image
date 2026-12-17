import base64
from io import BytesIO

import qrcode
from urllib.parse import urlencode

from django.conf import settings
from django.core import signing


TOKEN_SALT = "image-engine-whatsapp-entrega"
TOKEN_MAX_AGE = 120 * 60  # 120 minutos


class WhatsAppTimestampSigner(signing.TimestampSigner):
    """
    Valida la firma y la antigüedad del token respecto
    a la fecha de recepción del mensaje.
    """

    def __init__(self, *, fecha_referencia, **kwargs):
        super().__init__(**kwargs)
        self.fecha_referencia = fecha_referencia

    def unsign(self, value, max_age=None):

        resultado = signing.Signer.unsign(
            self,
            value,
        )

        valor, timestamp = resultado.rsplit(
            self.sep,
            1,
        )

        timestamp = signing.b62_decode(timestamp)

        antiguedad = (
            self.fecha_referencia.timestamp()
            - timestamp
        )

        if antiguedad < 0:
            raise signing.BadSignature(
                "El token es posterior a la fecha de recepción."
            )

        if max_age is not None and antiguedad > max_age:
            raise signing.SignatureExpired(
                "El código QR ha vencido."
            )

        return valor

def generar_token_whatsapp(
    codigo_proceso,
    version_autorizacion,
):
    codigo_proceso = (codigo_proceso or "").strip()

    if not codigo_proceso:
        raise ValueError(
            "El código de operación es obligatorio."
        )

    if (
        type(version_autorizacion) is not int
        or version_autorizacion < 1
    ):
        raise ValueError(
            "La versión de autorización no es válida."
        )

    return signing.dumps(
        {
            "codigo_proceso": codigo_proceso,
            "version_autorizacion": version_autorizacion,
        },
        salt=TOKEN_SALT,
    )

def validar_token_whatsapp(
    token,
    *,
    fecha_referencia=None,
):

    try:

        if fecha_referencia is None:

            datos = signing.loads(
                token,
                salt=TOKEN_SALT,
                max_age=TOKEN_MAX_AGE,
            )

        else:

            signer = WhatsAppTimestampSigner(
                salt=TOKEN_SALT,
                fecha_referencia=fecha_referencia,
            )

            datos = signer.unsign_object(
                token,
                serializer=signing.JSONSerializer,
                max_age=TOKEN_MAX_AGE,
            )

    except signing.SignatureExpired as exc:
        raise ValueError(
            "El código QR ha vencido."
        ) from exc

    except signing.BadSignature as exc:
        raise ValueError(
            "El código QR no es válido."
        ) from exc

    if not isinstance(datos, dict):
        raise ValueError(
            "El contenido del token no es válido."
        )

    codigo_proceso = datos.get("codigo_proceso")

    version_autorizacion = datos.get(
        "version_autorizacion"
    )

    if (
        not isinstance(codigo_proceso, str)
        or not codigo_proceso.strip()
    ):
        raise ValueError(
            "El código de operación no es válido."
        )

    if (
        type(version_autorizacion) is not int
        or version_autorizacion < 1
    ):
        raise ValueError(
            "La versión de autorización no es válida."
        )

    return (
        codigo_proceso.strip(),
        version_autorizacion,
    )

def generar_enlace_whatsapp(
    codigo_proceso,
    version_autorizacion,
):
    """
    Genera un enlace para abrir WhatsApp con un mensaje
    que identifica la operación.
    """
    numero = settings.IMAGE_ENGINE_WHATSAPP_NUMBER

    if not numero or not numero.isdigit():
        raise ValueError(
            "El número empresarial de WhatsApp no está configurado."
        )

    token = generar_token_whatsapp(
        codigo_proceso,
        version_autorizacion,
    )

    mensaje = (
        "Hola, quiero recibir mis fotografías de IMAGE ENGINE. "
        f"Referencia: {token}"
    )

    parametros = urlencode({"text": mensaje})

    return f"https://wa.me/{numero}?{parametros}"

def generar_qr_whatsapp(
    codigo_proceso,
    version_autorizacion,
):
    """
    Genera un código QR de WhatsApp en formato
    PNG codificado en Base64.

    No guarda archivos en disco.
    No modifica la base de datos.
    No consume créditos.
    """
    enlace = generar_enlace_whatsapp(
        codigo_proceso,
        version_autorizacion,
    )

    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=8,
        border=4,
    )

    qr.add_data(enlace)
    qr.make(fit=True)

    imagen = qr.make_image(
        fill_color="black",
        back_color="white",
    )

    buffer = BytesIO()
    imagen.save(buffer, format="PNG")

    return base64.b64encode(
        buffer.getvalue()
    ).decode("ascii")
