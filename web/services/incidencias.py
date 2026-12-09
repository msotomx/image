from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.core.exceptions import PermissionDenied

from web.services.creditos import cancelar_operacion

from web.models import (
    IntentoProcesamiento,
    PaqueteImagen,
    Sector,
)

from web.services.permisos import (
    es_administrador,
    validar_permiso_gestion_incidencias,
)

ESTADOS_INTENTO_FALLIDO = (
    IntentoProcesamiento.Estado.ERROR,
    IntentoProcesamiento.Estado.TIMEOUT,
    IntentoProcesamiento.Estado.INTERRUMPIDO,
)


class IncidenciaNoElegible(ValueError):
    """
    La incidencia dejó de cumplir las condiciones
    para su cancelación automática.
    """
    pass

def _validar_transaccion():
    """
    Las funciones internas deben ejecutarse dentro
    de la transacción que bloquea los paquetes.
    """

    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError(
            "La gestión del intento requiere "
            "una transacción activa."
        )


def _obtener_paquetes_bloqueados(codigo_proceso):
    """
    Obtiene y valida los paquetes de una operación.
    """

    _validar_transaccion()

    paquetes = list(
        PaqueteImagen.objects.select_for_update()
        .filter(codigo_proceso=codigo_proceso)
        .order_by("pk")
    )

    if not 1 <= len(paquetes) <= 2:
        raise ValueError(
            "Cantidad de paquetes inválida."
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
            "La operación pertenece a diferentes "
            "Unidades de Venta."
        )

    if len({
        paquete.imagen_original.name
        for paquete in paquetes
    }) != 1:
        raise ValueError(
            "La operación contiene diferentes "
            "fotografías originales."
        )

    return paquetes


def _obtener_intentos(codigo_proceso):
    """
    Obtiene el historial de una operación.
    """

    return IntentoProcesamiento.objects.filter(
        codigo_proceso=codigo_proceso,
    )


def obtener_ultimo_intento(codigo_proceso):
    return (
        _obtener_intentos(codigo_proceso)
        .order_by("-numero_intento", "-pk")
        .first()
    )

def calcular_fecha_vencimiento_incidencia(fecha_fin):
    """
    Calcula la fecha de vencimiento de una incidencia
    conforme al periodo de conservación configurado.

    No modifica registros.
    """

    if fecha_fin is None:
        return None

    return fecha_fin + timedelta(
        hours=settings.HORAS_CONSERVACION_IMAGENES,
    )


def incidencia_esta_vencida(
    intento,
    ahora=None,
):
    """
    Determina si un intento fallido ha cumplido
    el periodo de conservación configurado.

    No modifica registros.
    """

    if intento is None:
        return False

    if intento.estado not in ESTADOS_INTENTO_FALLIDO:
        return False

    if intento.fecha_fin is None:
        return False

    ahora = ahora or timezone.now()

    fecha_vencimiento = (
        calcular_fecha_vencimiento_incidencia(
            intento.fecha_fin,
        )
    )

    return ahora >= fecha_vencimiento

def obtener_total_intentos_automaticos(
    codigo_proceso,
):
    """
    Cuenta exclusivamente ejecuciones automáticas
    que realmente comenzaron.
    """

    return _obtener_intentos(
        codigo_proceso,
    ).filter(
        autorizado_por__isnull=True,
        fecha_inicio__isnull=False,
    ).count()


def puede_reintentar_procesamiento(
    codigo_proceso,
    ahora=None,
):
    """
    Determina si corresponde iniciar un intento.

    No reclama la operación ni modifica registros.
    """

    ahora = ahora or timezone.now()

    ultimo = obtener_ultimo_intento(
        codigo_proceso,
    )

    # Primera ejecución.
    if ultimo is None:
        return True

    # Una cancelación definitiva impide
    # cualquier procesamiento posterior.
    if ultimo.fecha_cancelacion is not None:
        return False

    # Autorización administrativa pendiente.
    if ultimo.estado == (
        IntentoProcesamiento.Estado.PENDIENTE
    ):
        return ultimo.autorizado_por_id is not None

    # No iniciar otro intento si existe uno activo
    # o si el procesamiento ya fue exitoso.
    if ultimo.estado not in ESTADOS_INTENTO_FALLIDO:
        return False

    # Un intento autorizado que falla requiere
    # una nueva autorización administrativa.
    if ultimo.autorizado_por_id is not None:
        return False

    total = obtener_total_intentos_automaticos(
        codigo_proceso,
    )

    if total >= settings.IMAGEN_INTENTOS_AUTOMATICOS_MAX:
        return False

    if ultimo.fecha_fin is None:
        return False

    fecha_proximo_intento = (
        ultimo.fecha_fin
        + timedelta(
            seconds=(
                settings.IMAGEN_REINTENTO_INTERVALO_SEGUNDOS
            ),
        )
    )

    return ahora >= fecha_proximo_intento


def registrar_inicio_intento(
    codigo_proceso,
    token,
    ahora=None,
):
    """
    Registra el inicio real de un procesamiento.

    Debe invocarse dentro de la transacción
    que reclama y bloquea los paquetes.
    """

    _validar_transaccion()

    ahora = ahora or timezone.now()

    paquetes = _obtener_paquetes_bloqueados(
        codigo_proceso,
    )

    if any(
        paquete.estado
        != PaqueteImagen.EstadoPaquete.PROCESANDO
        or paquete.estado_credito
        != PaqueteImagen.EstadoCredito.RESERVADO
        or paquete.token_procesamiento != token
        or paquete.lease_procesamiento_hasta is None
        or paquete.lease_procesamiento_hasta <= ahora
        for paquete in paquetes
    ):
        raise ValueError(
            "El intento no tiene la propiedad "
            "vigente de la operación."
        )

    if not puede_reintentar_procesamiento(
        codigo_proceso,
        ahora=ahora,
    ):
        raise ValueError(
            "La operación no permite "
            "un nuevo intento."
        )

    ultimo = obtener_ultimo_intento(
        codigo_proceso,
    )

    # Utilizar la autorización existente.
    if (
        ultimo is not None
        and ultimo.estado
        == IntentoProcesamiento.Estado.PENDIENTE
    ):
        ultimo.estado = (
            IntentoProcesamiento.Estado.EN_PROCESO
        )

        ultimo.token_procesamiento = token
        ultimo.fecha_inicio = ahora

        ultimo.save(
            update_fields=[
                "estado",
                "token_procesamiento",
                "fecha_inicio",
            ]
        )

        return ultimo

    numero_intento = (
        ultimo.numero_intento + 1
        if ultimo is not None
        else 1
    )

    return IntentoProcesamiento.objects.create(
        codigo_proceso=codigo_proceso,
        numero_intento=numero_intento,
        token_procesamiento=token,
        estado=IntentoProcesamiento.Estado.EN_PROCESO,
        fecha_inicio=ahora,
    )


def registrar_intento_exitoso(
    codigo_proceso,
    token,
    ahora=None,
):
    """
    Confirma el intento exitoso.

    Debe ejecutarse dentro de la transacción
    que registra las fotografías y cambia
    los paquetes a LISTO.
    """

    _validar_transaccion()

    ahora = ahora or timezone.now()

    actualizados = (
        IntentoProcesamiento.objects.filter(
            codigo_proceso=codigo_proceso,
            token_procesamiento=token,
            estado=(
                IntentoProcesamiento.Estado.EN_PROCESO
            ),
        ).update(
            estado=IntentoProcesamiento.Estado.EXITOSO,
            fecha_fin=ahora,
        )
    )

    if actualizados != 1:
        raise ValueError(
            "No existe un intento activo "
            "para confirmar el procesamiento."
        )


def registrar_intento_fallido(
    codigo_proceso,
    token,
    tipo_error,
    mensaje_error,
    *,
    estado=None,
    ahora=None,
):
    """
    Registra el fallo de un intento y determina
    si corresponde suspender la operación.

    Retorna True cuando deben suspenderse
    los paquetes en estado ERROR.

    Retorna False cuando corresponde permitir
    otro intento automático.
    """

    _validar_transaccion()

    ahora = ahora or timezone.now()

    estado = (
        estado
        or IntentoProcesamiento.Estado.ERROR
    )

    if estado not in ESTADOS_INTENTO_FALLIDO:
        raise ValueError(
            "Estado de intento fallido inválido."
        )

    intento = (
        IntentoProcesamiento.objects.select_for_update()
        .filter(
            codigo_proceso=codigo_proceso,
            token_procesamiento=token,
            estado=(
                IntentoProcesamiento.Estado.EN_PROCESO
            ),
        )
        .first()
    )

    if intento is None:
        raise ValueError(
            "No existe un intento activo "
            "para registrar el fallo."
        )

    intento.estado = estado
    intento.fecha_fin = ahora

    intento.tipo_error = (
        str(tipo_error or "ErrorProcesamiento")[:120]
    )

    intento.mensaje_error = (
        str(mensaje_error or "Error de procesamiento")
        [:2000]
    )

    intento.save(
        update_fields=[
            "estado",
            "fecha_fin",
            "tipo_error",
            "mensaje_error",
        ]
    )

    # Un intento autorizado permite solamente
    # una ejecución adicional.
    if intento.autorizado_por_id is not None:
        return True

    total = obtener_total_intentos_automaticos(
        codigo_proceso,
    )

    return (
        total
        >= settings.IMAGEN_INTENTOS_AUTOMATICOS_MAX
    )

@transaction.atomic
def autorizar_reintento_procesamiento(
    codigo_proceso,
    usuario,
    motivo,
):
    """
    Autoriza una ejecución adicional.

    No procesa fotografías.
    No reserva ni consume créditos.
    """

    validar_permiso_gestion_incidencias(
        usuario,
    )

    motivo = (motivo or "").strip()

    if not motivo:
        raise ValueError(
            "El motivo de autorización "
            "es obligatorio."
        )

    if len(motivo) > 2000:
        raise ValueError(
            "El motivo no puede exceder "
            "2000 caracteres."
        )

    paquetes = _obtener_paquetes_bloqueados(
        codigo_proceso,
    )

    if any(
        paquete.estado
        != PaqueteImagen.EstadoPaquete.ERROR
        or paquete.estado_credito
        != PaqueteImagen.EstadoCredito.RESERVADO
        for paquete in paquetes
    ):
        raise ValueError(
            "La operación no está suspendida "
            "con créditos reservados."
        )

    if any(
        paquete.token_procesamiento is not None
        or paquete.lease_procesamiento_hasta is not None
        for paquete in paquetes
    ):
        raise ValueError(
            "La operación tiene propiedad "
            "de procesamiento pendiente."
        )

    if any(
        not paquete.imagen_original
        for paquete in paquetes
    ):
        raise ValueError(
            "La operación no conserva "
            "la fotografía original."
        )

    original = paquetes[0].imagen_original

    if not original.storage.exists(original.name):
        raise ValueError(
            "La fotografía original "
            "no existe físicamente."
        )

    ultimo = obtener_ultimo_intento(
        codigo_proceso,
    )

    if (
        ultimo is None
        or ultimo.estado not in ESTADOS_INTENTO_FALLIDO
    ):
        raise ValueError(
            "La operación no tiene un intento "
            "fallido registrado."
        )

    if ultimo.fecha_cancelacion is not None:
        raise ValueError(
            "La operación fue cancelada "
            "definitivamente."
        )

    ahora = timezone.now()

    if ultimo.fecha_fin is None:
        raise ValueError(
            "El último intento no tiene "
            "fecha de finalización."
        )

    if incidencia_esta_vencida(
        ultimo,
        ahora=ahora,
    ):
        raise ValueError(
            "La operación suspendida ha vencido "
            "y está pendiente de cancelación automática."
        )

    intento = IntentoProcesamiento.objects.create(
        codigo_proceso=codigo_proceso,
        numero_intento=ultimo.numero_intento + 1,
        estado=IntentoProcesamiento.Estado.PENDIENTE,
        autorizado_por=usuario,
        fecha_autorizacion=ahora,
        motivo_autorizacion=motivo,
    )

    PaqueteImagen.objects.filter(
        pk__in=[
            paquete.pk
            for paquete in paquetes
        ],
    ).update(
        estado=PaqueteImagen.EstadoPaquete.RECIBIDO,
        fecha_inicio_proceso=None,
        fecha_fin_proceso=None,
        token_procesamiento=None,
        lease_procesamiento_hasta=None,
    )

    return intento

@transaction.atomic
def cancelar_incidencia(
    codigo_proceso,
    usuario,
    motivo,
) -> IntentoProcesamiento:
    """
    Cancela definitivamente una operación suspendida
    mediante autorización administrativa.

    Retorna el intento que contiene la auditoría
    de cancelación, incluso si la operación ya
    estaba cancelada.
    """

    if not es_administrador(usuario):
        raise PermissionDenied(
            "Solo el Administrador puede cancelar "
            "incidencias de procesamiento."
        )

    intento, _ = _cancelar_incidencia(
        codigo_proceso=codigo_proceso,
        origen=(
            IntentoProcesamiento
            .OrigenCancelacion.ADMINISTRATIVA
        ),
        usuario=usuario,
        motivo=motivo,
    )

    return intento


def cancelar_incidencia_vencida(
    codigo_proceso,
) -> bool:
    """
    Cancela automáticamente una operación suspendida
    que ha cumplido el periodo de conservación.

    No requiere un usuario administrador.
    No elimina fotografías directamente.

    Retorna:
        True: se realizó una nueva cancelación.
        False: la operación ya estaba cancelada.
    """

    _, cancelacion_realizada = _cancelar_incidencia(
        codigo_proceso=codigo_proceso,
        origen=(
            IntentoProcesamiento
            .OrigenCancelacion.AUTOMATICA
        ),
        usuario=None,
        motivo=(
            "Vencimiento del periodo de conservación "
            "de la operación suspendida."
        ),
    )

    return cancelacion_realizada


@transaction.atomic
def _cancelar_incidencia(
    codigo_proceso,
    *,
    origen,
    usuario,
    motivo,
) -> tuple[IntentoProcesamiento, bool]:
    """
    Implementación interna de la cancelación
    administrativa y automática.

    Registra la auditoría y libera los créditos
    dentro de una misma transacción.

    No elimina fotografías.

    Retorna:
        (intento, True): nueva cancelación.
        (intento, False): cancelación existente.
    """

    origen_administrativo = (
        IntentoProcesamiento
        .OrigenCancelacion.ADMINISTRATIVA
    )

    origen_automatico = (
        IntentoProcesamiento
        .OrigenCancelacion.AUTOMATICA
    )

    if origen == origen_administrativo:

        if not es_administrador(usuario):
            raise PermissionDenied(
                "La cancelación requiere "
                "un administrador."
            )

    elif origen == origen_automatico:

        if usuario is not None:
            raise ValueError(
                "La cancelación automática "
                "no debe tener un usuario responsable."
            )

    else:
        raise ValueError(
            "Origen de cancelación inválido."
        )

    motivo = (motivo or "").strip()

    if not motivo:
        raise ValueError(
            "El motivo de cancelación es obligatorio."
        )

    if len(motivo) > 2000:
        raise ValueError(
            "El motivo no puede exceder "
            "2000 caracteres."
        )

    referencia = (
        PaqueteImagen.objects
        .filter(codigo_proceso=codigo_proceso)
        .select_related("unidad_venta")
        .first()
    )

    if referencia is None:
        raise ValueError(
            "La operación no existe."
        )

    # Respetar el orden de bloqueo financiero.
    Sector.objects.select_for_update().get(
        pk=referencia.unidad_venta.sector_id,
    )

    paquetes = _obtener_paquetes_bloqueados(
        codigo_proceso,
    )

    intentos = list(
        _obtener_intentos(codigo_proceso)
        .select_for_update()
        .order_by("-numero_intento", "-pk")
    )

    if not intentos:
        raise ValueError(
            "La operación no tiene historial "
            "de procesamiento."
        )

    if any(
        intento.codigo_proceso != codigo_proceso
        for intento in intentos
    ):
        raise ValueError(
            "El historial contiene códigos "
            "de proceso inconsistentes."
        )

    ultimo = intentos[0]

    cancelaciones = [
        intento
        for intento in intentos
        if intento.fecha_cancelacion is not None
    ]

    # Cancelación idempotente.
    if all(
        paquete.estado
        == PaqueteImagen.EstadoPaquete.CANCELADO
        and paquete.estado_credito
        == PaqueteImagen.EstadoCredito.LIBERADO
        for paquete in paquetes
    ):

        if (
            len(cancelaciones) == 1
            and cancelaciones[0].pk == ultimo.pk
        ):
            return ultimo, False

        raise ValueError(
            "La operación ya está cancelada, "
            "pero su auditoría es inconsistente."
        )

    # Validar que la operación continúa suspendida.
    if any(
        paquete.estado
        != PaqueteImagen.EstadoPaquete.ERROR
        or paquete.estado_credito
        != PaqueteImagen.EstadoCredito.RESERVADO
        for paquete in paquetes
    ):

        if origen == origen_automatico:

            estados = {
                paquete.estado
                for paquete in paquetes
            }

            estados_no_suspendidos = {
                PaqueteImagen.EstadoPaquete.RECIBIDO,
                PaqueteImagen.EstadoPaquete.PROCESANDO,
                PaqueteImagen.EstadoPaquete.LISTO,
            }

            if (
                len(estados) == 1
                and estados.issubset(
                    estados_no_suspendidos,
                )
                and all(
                    paquete.estado_credito
                    == PaqueteImagen.EstadoCredito.RESERVADO
                    for paquete in paquetes
                )
            ):
                raise IncidenciaNoElegible(
                    "La operación ya no está suspendida."
                )

        raise ValueError(
            "La operación no está suspendida "
            "con créditos reservados."
        )

    if any(
        paquete.token_procesamiento is not None
        or paquete.lease_procesamiento_hasta is not None
        for paquete in paquetes
    ):
        raise ValueError(
            "La operación tiene un procesamiento "
            "pendiente de resolución."
        )

    if (
        ultimo.estado not in ESTADOS_INTENTO_FALLIDO
        or ultimo.fecha_fin is None
    ):
        raise ValueError(
            "El último intento no corresponde "
            "a un procesamiento fallido finalizado."
        )

    if cancelaciones:
        raise ValueError(
            "La operación contiene una "
            "cancelación inconsistente."
        )

    ahora = timezone.now()

    # La cancelación automática debe comprobar
    # nuevamente el vencimiento bajo bloqueo.
    if origen == origen_automatico:

        if not incidencia_esta_vencida(
            ultimo,
            ahora=ahora,
        ):
            raise IncidenciaNoElegible(
                "La incidencia todavía no ha cumplido "
                "el periodo de conservación."
            )

    # Registrar primero la auditoría.
    ultimo.origen_cancelacion = origen
    ultimo.cancelado_por = usuario
    ultimo.fecha_cancelacion = ahora
    ultimo.motivo_cancelacion = motivo

    ultimo.save(
        update_fields=[
            "origen_cancelacion",
            "cancelado_por",
            "fecha_cancelacion",
            "motivo_cancelacion",
        ]
    )

    # Liberar los créditos mediante el servicio
    # financiero existente.
    cancelacion_realizada = cancelar_operacion(
        codigo_proceso=codigo_proceso,
        cancelar_por_error=True,
    )

    if not cancelacion_realizada:
        raise ValueError(
            "No se realizó la cancelación de la "
            "operación después de registrar su auditoría."
        )

    return ultimo, True
