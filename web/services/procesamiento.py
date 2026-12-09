import uuid
import random
import logging
from pathlib import Path
from types import SimpleNamespace
from datetime import timedelta

from django.conf import settings
from django.core.files.storage import default_storage
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from web.models import Fondo, PaqueteImagen, Imagen
from web.models import IntentoProcesamiento

from web.services.creditos import reservar_creditos
from web.services.image_processor import generar_variantes
from web.services.lease_procesamiento import HeartbeatProcesamiento
from web.services.incidencias import (
    puede_reintentar_procesamiento,
    registrar_inicio_intento,
    registrar_intento_exitoso,
    registrar_intento_fallido,
)

logger = logging.getLogger(__name__)

def recibir_imagen(
    unidad_venta_id: int,
    codigo_proceso: str,
    imagen_original,
):
    """
    Guarda una fotografía original una sola vez
    y reserva los créditos correspondientes.
    """

    if not imagen_original:
        raise ValueError("La imagen original es obligatoria.")

    extension = Path(imagen_original.name).suffix.lower()

    nombre_archivo = (
        f"imagenes/originales/"
        f"{uuid.uuid4().hex}{extension}"
    )

    ruta_guardada = None

    try:
        with transaction.atomic():
            ruta_guardada = default_storage.save(
                nombre_archivo,
                imagen_original,
            )

            paquetes = reservar_creditos(
                unidad_venta_id=unidad_venta_id,
                codigo_proceso=codigo_proceso,
                imagen_original=SimpleNamespace(
                    name=ruta_guardada
                ),
            )

            return paquetes

    except Exception:
        if ruta_guardada:
            default_storage.delete(ruta_guardada)
        raise

def seleccionar_fondos(cantidad: int) -> list[Fondo]:
    """
    Selecciona aleatoriamente 3 o 6 fondos activos.

    No repite fondos dentro de una misma operación.
    """

    if cantidad not in (3, 6):
        raise ValueError(
            "La cantidad de fondos debe ser 3 o 6."
        )

    fondos_disponibles = list(
        Fondo.objects.filter(
            activo=True
        ).order_by("pk")
    )

    if len(fondos_disponibles) < cantidad:
        raise ValueError(
            f"No hay suficientes fondos activos. "
            f"Se requieren {cantidad}."
        )

    return random.sample(
        fondos_disponibles,
        cantidad,
    )


def procesar_variantes(codigo_proceso: str) -> list[Imagen]:
    """
    El método procesar_variantes() es el coordinador del procesamiento de imágenes.

    Su responsabilidad es tomar una fotografía original que ya fue recibida y 
    tiene créditos reservados, generar las versiones con diferentes fondos y 
    guardar los resultados.

    No realiza directamente la edición de la fotografía. 
    Para eso utiliza generar_variantes(), que es el servicio encargado del procesamiento con IA.
    
    Genera y almacena 3 o 6 variantes de una fotografía.
    No consume créditos.
    
    - Busca los paquetes: utiliza codigo_proceso para encontrar los paquetes con estado RECIBIDO
      y crédito RESERVADO.
    - Determina la cantidad: un paquete produce 3 imágenes; dos paquetes producen 6.
    - Selecciona los fondos: llama a seleccionar_fondos() para obtener fondos activos sin repetirlos.
    - Lee los archivos: obtiene los bytes de la fotografía original y de cada fondo seleccionado.
    - Procesa la fotografía: llama una sola vez a generar_variantes().
    - Guarda los resultados: crea cada registro Imagen, relacionándolo con su paquete y
      el fondo utilizado.
    - Actualiza el estado: cambia los paquetes de RECIBIDO a LISTO.

    Estados:
        El estado del paquete cambia a PROCESANDO antes de ejecutar la IA
        RECIBIDO -> PROCESANDO -> LISTO

    No consume créditos.
    """

    token_procesamiento = uuid.uuid4()

    # FASE 1: Reclamar la operación con una transacción corta.
    with transaction.atomic():
        paquetes = list(
            PaqueteImagen.objects.select_for_update()
            .filter(codigo_proceso=codigo_proceso)
            .order_by("pk")
        )

        if not paquetes:
            raise ValueError(
                "No existen paquetes para esta operación."
            )

        if len(paquetes) not in (1, 2):
            raise ValueError(
                "La operación debe tener uno o dos paquetes."
            )

        if any(
            paquete.codigo_proceso != codigo_proceso
            for paquete in paquetes
        ):
            raise ValueError(
                "Código de proceso inconsistente."
            )

        if len({
            paquete.unidad_venta_id
            for paquete in paquetes
        }) != 1:
            raise ValueError(
                "Los paquetes pertenecen a diferentes "
                "Unidades de Venta."
            )

        if len({
            paquete.imagen_original.name
            for paquete in paquetes
        }) != 1:
            raise ValueError(
                "Los paquetes tienen diferentes "
                "fotografías originales."
            )

        # Idempotencia: operación terminada anteriormente.
        if all(
            paquete.estado == PaqueteImagen.EstadoPaquete.LISTO
            for paquete in paquetes
        ):
            imagenes = list(
                Imagen.objects.filter(
                    paquete__in=paquetes,
                ).order_by("pk")
            )

            if (
                len(imagenes) == len(paquetes) * 3
                and all(
                    imagen.estado_proceso
                    == Imagen.EstadoProceso.PROCESADA
                    and imagen.imagen_procesada.name
                    for imagen in imagenes
                )
            ):
                return imagenes

            raise ValueError(
                "La operación está LISTA, pero sus imágenes "
                "procesadas están incompletas."
            )


        ahora = timezone.now()

        operacion_recibida = all(
            paquete.estado
            == PaqueteImagen.EstadoPaquete.RECIBIDO
            and paquete.estado_credito
            == PaqueteImagen.EstadoCredito.RESERVADO
            for paquete in paquetes
        )

        operacion_vencida = all(
            paquete.estado
            == PaqueteImagen.EstadoPaquete.PROCESANDO
            and paquete.estado_credito
            == PaqueteImagen.EstadoCredito.RESERVADO
            and paquete.token_procesamiento is not None
            and paquete.lease_procesamiento_hasta is not None
            and paquete.lease_procesamiento_hasta <= ahora
            for paquete in paquetes
        )

        if operacion_vencida:
            tokens = {
                paquete.token_procesamiento
                for paquete in paquetes
            }

            if len(tokens) != 1:
                raise ValueError(
                    "La operación tiene tokens inconsistentes."
                )

            token_anterior = paquetes[0].token_procesamiento

            intento_anterior = (
                IntentoProcesamiento.objects
                .select_for_update()
                .filter(
                    codigo_proceso=codigo_proceso,
                    token_procesamiento=token_anterior,
                    estado=(
                        IntentoProcesamiento.Estado.EN_PROCESO
                    ),
                )
                .first()
            )

            suspender = False

            if intento_anterior is not None:
                suspender = registrar_intento_fallido(
                    codigo_proceso,
                    token_anterior,
                    "LeaseVencido",
                    (
                        "El procesamiento no finalizó "
                        "antes del vencimiento del lease."
                    ),
                    estado=(
                        IntentoProcesamiento.Estado.INTERRUMPIDO
                    ),
                    ahora=ahora,
                )

            elif IntentoProcesamiento.objects.filter(
                codigo_proceso=codigo_proceso,
            ).exists():
                raise ValueError(
                    "El historial de procesamiento "
                    "no coincide con el token vigente."
                )

            # Si no existe historial, corresponde a una
            # operación anterior a esta implementación.
            # No generamos intentos históricos ficticios.

            estado_destino = (
                PaqueteImagen.EstadoPaquete.ERROR
                if suspender
                else PaqueteImagen.EstadoPaquete.RECIBIDO
            )

            PaqueteImagen.objects.filter(
                pk__in=[p.pk for p in paquetes],
            ).update(
                estado=estado_destino,
                fecha_fin_proceso=None,
                token_procesamiento=None,
                lease_procesamiento_hasta=None,
            )

            logger.warning(
                "Operación recuperada por lease vencido. "
                "Proceso=%s Token=%s Estado=%s",
                codigo_proceso,
                token_anterior,
                estado_destino,
            )

            return []

        elif not operacion_recibida:
            if any(
                paquete.estado
                == PaqueteImagen.EstadoPaquete.PROCESANDO
                for paquete in paquetes
            ):
                raise ValueError(
                    "La operación ya está en procesamiento."
                )

            raise ValueError(
                "La operación no está disponible "
                "para procesamiento."
            )

        if any(
            paquete.token_procesamiento is not None
            or paquete.lease_procesamiento_hasta is not None
            for paquete in paquetes
        ):
            raise ValueError(
                "La operación conserva un token "
                "o lease inconsistente."
            )

        if not puede_reintentar_procesamiento(
            codigo_proceso,
            ahora=ahora,
        ):
            return []

        lease_hasta = ahora + timedelta(
            seconds=min(
                settings.IMAGEN_LEASE_SEGUNDOS,
                settings.IMAGEN_PROCESAMIENTO_MAX_SEGUNDOS,
            )
        )

        PaqueteImagen.objects.filter(
            pk__in=[p.pk for p in paquetes]
        ).update(
            estado=PaqueteImagen.EstadoPaquete.PROCESANDO,
            fecha_inicio_proceso=ahora,
            fecha_fin_proceso=None,
            token_procesamiento=token_procesamiento,
            lease_procesamiento_hasta=lease_hasta,
        )

        registrar_inicio_intento(
            codigo_proceso,
            token_procesamiento,
            ahora=ahora,
        )

    # FASE 2: Procesamiento fuera de la transacción.
    archivos_guardados = []

    heartbeat = HeartbeatProcesamiento(
        codigo_proceso=codigo_proceso,
        token_procesamiento=token_procesamiento,
    )

    try:
        heartbeat.iniciar()

        cantidad = len(paquetes) * 3

        fondos = seleccionar_fondos(cantidad)

        with paquetes[0].imagen_original.open("rb") as archivo:
            original_bytes = archivo.read()

        fondos_bytes = []

        for fondo in fondos:
            with fondo.imagen.open("rb") as archivo:
                fondos_bytes.append(archivo.read())

        variantes = generar_variantes(
            original_bytes,
            fondos_bytes,
        )

        if heartbeat.propiedad_perdida:
            raise ValueError(
                "Se perdió la propiedad de la operación "
                "durante el procesamiento de imágenes."
            )

        if len(variantes) != cantidad:
            raise ValueError(
                "El procesador devolvió una cantidad "
                "incorrecta de variantes."
            )


        # FASE 3: Guardar resultados y finalizar.
        with transaction.atomic():

            paquetes_actuales = list(
                PaqueteImagen.objects.select_for_update()
                .filter(codigo_proceso=codigo_proceso)
                .order_by("pk")
            )

            ahora = timezone.now()

            if (
                [p.pk for p in paquetes_actuales]
                != [p.pk for p in paquetes]
                or not all(
                    paquete.estado
                    == PaqueteImagen.EstadoPaquete.PROCESANDO
                    and paquete.estado_credito
                    == PaqueteImagen.EstadoCredito.RESERVADO
                    and paquete.token_procesamiento
                    == token_procesamiento
                    and paquete.lease_procesamiento_hasta is not None
                    and paquete.lease_procesamiento_hasta > ahora
                    for paquete in paquetes_actuales
                )
            ):
                raise ValueError(
                    "Se perdió la propiedad de la operación "
                    "de procesamiento."
                )

            imagenes = []

            for indice, (fondo, variante) in enumerate(
                zip(fondos, variantes)
            ):
                paquete = paquetes[indice // 3]

                imagen = Imagen(
                    paquete=paquete,
                    fondo=fondo,
                    codigo_imagen=(
                        f"{codigo_proceso}-{indice + 1:02d}"
                    ),
                    estado_proceso=Imagen.EstadoProceso.PROCESANDO,
                )

                imagen.imagen_procesada.save(
                    f"{token_procesamiento.hex}_{indice + 1:02d}.png",
                    ContentFile(variante),
                    save=False,
                )

                archivos_guardados.append(
                    imagen.imagen_procesada.name
                )

                imagen.estado_proceso = (
                    Imagen.EstadoProceso.PROCESADA
                )
                imagen.save()
                imagenes.append(imagen)

            ahora = timezone.now()

            # Confirmar que el lease sigue vigente
            # después de almacenar todas las variantes.
            if any(
                paquete.lease_procesamiento_hasta is None
                or paquete.lease_procesamiento_hasta <= ahora
                for paquete in paquetes_actuales
            ):
                raise ValueError(
                    "El lease venció durante el "
                    "almacenamiento de las fotografías."
                )

            registrar_intento_exitoso(
                codigo_proceso,
                token_procesamiento,
                ahora=ahora,
            )

            PaqueteImagen.objects.filter(
                pk__in=[p.pk for p in paquetes],
                token_procesamiento=token_procesamiento,
            ).update(
                estado=PaqueteImagen.EstadoPaquete.LISTO,
                fecha_fin_proceso=ahora,
                token_procesamiento=None,
                lease_procesamiento_hasta=None,
            )

        return imagenes

    except Exception as exc:
        heartbeat.detener()

        # Los archivos físicos no participan
        # en el rollback SQL.
        storage = Imagen._meta.get_field(
            "imagen_procesada"
        ).storage

        for nombre in archivos_guardados:
            try:
                storage.delete(nombre)

            except Exception:
                logger.exception(
                    "No fue posible eliminar el archivo %s",
                    nombre,
                )

        with transaction.atomic():
            paquetes_actuales = list(
                PaqueteImagen.objects.select_for_update()
                .filter(codigo_proceso=codigo_proceso)
                .order_by("pk")
            )

            ahora = timezone.now()

            conserva_propiedad = (
                [p.pk for p in paquetes_actuales]
                == [p.pk for p in paquetes]
                and all(
                    paquete.estado
                    == PaqueteImagen.EstadoPaquete.PROCESANDO
                    and paquete.estado_credito
                    == PaqueteImagen.EstadoCredito.RESERVADO
                    and paquete.token_procesamiento
                    == token_procesamiento
                    and paquete.lease_procesamiento_hasta
                    is not None
                    and paquete.lease_procesamiento_hasta
                    > ahora
                    for paquete in paquetes_actuales
                )
            )

            if conserva_propiedad:
                suspender = registrar_intento_fallido(
                    codigo_proceso,
                    token_procesamiento,
                    tipo_error=type(exc).__name__,
                    mensaje_error=(
                        "No fue posible completar "
                        "el procesamiento de la fotografía."
                    ),
                    ahora=ahora,
                )

                estado_destino = (
                    PaqueteImagen.EstadoPaquete.ERROR
                    if suspender
                    else PaqueteImagen.EstadoPaquete.RECIBIDO
                )

                PaqueteImagen.objects.filter(
                    pk__in=[p.pk for p in paquetes_actuales],
                    token_procesamiento=token_procesamiento,
                ).update(
                    estado=estado_destino,
                    fecha_fin_proceso=None,
                    token_procesamiento=None,
                    lease_procesamiento_hasta=None,
                )

                logger.warning(
                    "Intento fallido. Proceso=%s Estado=%s",
                    codigo_proceso,
                    estado_destino,
                )

            else:
                logger.warning(
                    "No se modificó la operación porque "
                    "el intento perdió su propiedad. "
                    "Proceso=%s Token=%s",
                    codigo_proceso,
                    token_procesamiento,
                )

        raise

    finally:
        heartbeat.detener()
