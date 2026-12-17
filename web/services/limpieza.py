from django.db import transaction
from datetime import timedelta
from django.utils import timezone
from django.conf import settings
from datetime import datetime
from django.db.models.functions import Coalesce
from django.db.models import (
    Case,
    Count,
    DateTimeField,
    Exists,
    OuterRef,
    Q,
    Subquery,
    When,
)
from dataclasses import dataclass
from web.models import (
    Imagen,
    PaqueteImagen,
    IntentoEntrega,
    IntentoEntregaImagen,
    IntentoProcesamiento,
)
from web.services.incidencias import (
    ESTADOS_INTENTO_FALLIDO,
)

@dataclass(frozen=True)
class ResultadoLimpieza:
    """
    Resultado de la limpieza de una operación.

    operacion_limpiada indica si se eliminaron
    referencias a archivos de la base de datos.

    archivos_eliminados indica la cantidad de
    archivos físicos eliminados del almacenamiento.
    """

    operacion_limpiada: bool
    archivos_eliminados: int


def identificar_operaciones_vencidas(
    fecha_limite: datetime,
) -> list[str]:
    """
    Identifica operaciones cuyos paquetes están completamente
    vencidos, en estado LISTO y con créditos RESERVADOS.
    """

    paquetes_no_elegibles = (
        PaqueteImagen.objects.filter(
            codigo_proceso=OuterRef("codigo_proceso"),
        )
        .filter(
            ~Q(estado=PaqueteImagen.EstadoPaquete.LISTO)
            | ~Q(
                estado_credito=PaqueteImagen.EstadoCredito.RESERVADO
            )
            | Q(fecha_fin_proceso__isnull=True)
            | Q(fecha_fin_proceso__gt=fecha_limite)
        )
    )

    return list(
        PaqueteImagen.objects.filter(
            estado=PaqueteImagen.EstadoPaquete.LISTO,
            estado_credito=PaqueteImagen.EstadoCredito.RESERVADO,
            fecha_fin_proceso__lte=fecha_limite,
        )
        .filter(~Exists(paquetes_no_elegibles))
        .order_by("codigo_proceso")
        .values_list("codigo_proceso", flat=True)
        .distinct()
    )

def identificar_incidencias_vencidas(
    fecha_limite: datetime,
) -> list[str]:
    """
    Identifica operaciones suspendidas cuyo último
    intento fallido ha cumplido el periodo de
    conservación.

    No cancela operaciones.
    No libera créditos.
    No elimina archivos.
    """

    paquetes_no_elegibles = (
        PaqueteImagen.objects.filter(
            codigo_proceso=OuterRef("codigo_proceso"),
        )
        .filter(
            ~Q(
                estado=PaqueteImagen.EstadoPaquete.ERROR,
            )
            | ~Q(
                estado_credito=(
                    PaqueteImagen.EstadoCredito.RESERVADO
                ),
            )
            | Q(token_procesamiento__isnull=False)
            | Q(lease_procesamiento_hasta__isnull=False)
        )
    )

    ultimo_intento = (
        IntentoProcesamiento.objects.filter(
            codigo_proceso=OuterRef("codigo_proceso"),
        )
        .order_by("-numero_intento", "-pk")
    )

    cancelaciones_existentes = (
        IntentoProcesamiento.objects.filter(
            codigo_proceso=OuterRef("codigo_proceso"),
            fecha_cancelacion__isnull=False,
        )
    )

    return list(
        PaqueteImagen.objects.filter(
            estado=PaqueteImagen.EstadoPaquete.ERROR,
            estado_credito=(
                PaqueteImagen.EstadoCredito.RESERVADO
            ),
            token_procesamiento__isnull=True,
            lease_procesamiento_hasta__isnull=True,
        )
        .annotate(
            ultimo_estado=Subquery(
                ultimo_intento.values("estado")[:1],
            ),
            ultima_fecha_fin=Subquery(
                ultimo_intento.values("fecha_fin")[:1],
            ),
        )
        .filter(
            ultimo_estado__in=ESTADOS_INTENTO_FALLIDO,
            ultima_fecha_fin__lte=fecha_limite,
        )
        .filter(
            ~Exists(paquetes_no_elegibles),
            ~Exists(cancelaciones_existentes),
        )
        .order_by()
        .values("codigo_proceso")
        .annotate(
            total_paquetes=Count("pk"),
            total_unidades=Count(
                "unidad_venta_id",
                distinct=True,
            ),
        )
        .filter(
            total_paquetes__in=(1, 2),
            total_unidades=1,
        )
        .order_by("codigo_proceso")
        .values_list("codigo_proceso", flat=True)
    )

def identificar_operaciones_para_limpieza(
    fecha_limite: datetime,
    *,
    simular_cancelacion: bool = False,
) -> list[str]:
    """
    Identifica operaciones completamente vencidas,
    canceladas o cerradas, con referencias a archivos
    y sin entregas activas.

    En modo simulación identifica operaciones LISTO
    y ERROR que serían elegibles para limpieza
    después de su cancelación.
    """

    estados_permitidos = (
        PaqueteImagen.EstadoPaquete.CANCELADO,
        PaqueteImagen.EstadoPaquete.CERRADO,
    )

    if simular_cancelacion:
        estados_permitidos = (
            PaqueteImagen.EstadoPaquete.LISTO,
            PaqueteImagen.EstadoPaquete.ERROR,
        )

    # Las incidencias canceladas conservan como
    # referencia la fecha del último intento fallido.
    intento_cancelado = (
        IntentoProcesamiento.objects.filter(
            codigo_proceso=OuterRef("codigo_proceso"),
            fecha_cancelacion__isnull=False,
        )
        .order_by("-numero_intento", "-pk")
        .values("fecha_fin")[:1]
    )

    paquetes_con_fecha = (
        PaqueteImagen.objects.annotate(
            fecha_conservacion=Case(
                When(
                    estado=PaqueteImagen.EstadoPaquete.CERRADO,
                    then=Coalesce(
                        "fecha_cierre",
                        "fecha_fin_proceso",
                    ),
                ),
                default=Coalesce(
                    Subquery(intento_cancelado),
                    "fecha_fin_proceso",
                ),
                output_field=DateTimeField(),
            ),
        )
    )

    # En simulación, las incidencias todavía no
    # tienen registrada una cancelación.
    if simular_cancelacion:
        ultimo_intento = (
            IntentoProcesamiento.objects.filter(
                codigo_proceso=OuterRef("codigo_proceso"),
            )
            .order_by("-numero_intento", "-pk")
            .values("fecha_fin")[:1]
        )

        paquetes_con_fecha = (
            paquetes_con_fecha.annotate(
                fecha_conservacion=Case(
                    When(
                        estado=PaqueteImagen.EstadoPaquete.ERROR,
                        then=Subquery(ultimo_intento),
                    ),
                    default="fecha_conservacion",
                    output_field=DateTimeField(),
                ),
            )
        )

    # Excluir operaciones con algún paquete no elegible.
    paquetes_no_elegibles = (
        paquetes_con_fecha.filter(
            codigo_proceso=OuterRef("codigo_proceso"),
        )
        .filter(
            ~Q(estado__in=estados_permitidos)
            | Q(fecha_conservacion__isnull=True)
            | Q(fecha_conservacion__gt=fecha_limite)
        )
    )

    # Identificar operaciones con referencias a originales.
    originales_pendientes = (
        PaqueteImagen.objects.filter(
            codigo_proceso=OuterRef("codigo_proceso"),
            imagen_original__isnull=False,
        )
        .exclude(imagen_original="")
    )

    # Identificar operaciones con referencias a variantes.
    procesadas_pendientes = (
        Imagen.objects.filter(
            paquete__codigo_proceso=OuterRef("codigo_proceso"),
            imagen_procesada__isnull=False,
        )
        .exclude(imagen_procesada="")
    )

    # Excluir operaciones con envío email activo.
    entregas_email_activas = IntentoEntrega.objects.filter(
        codigo_proceso=OuterRef("codigo_proceso"),
        canal=IntentoEntrega.Canal.EMAIL,
        estado=IntentoEntrega.Estado.ENVIANDO,
    )

    # Excluir operaciones con envío WhatsApp activo.
    entregas_whatsapp_activas = (
        IntentoEntregaImagen.objects.filter(
            imagen__paquete__codigo_proceso=OuterRef(
                "codigo_proceso"
            ),
            intento__canal=IntentoEntrega.Canal.WHATSAPP,
            estado=IntentoEntregaImagen.Estado.ENVIANDO,
        )
    )

    operaciones = paquetes_con_fecha.filter(
        estado__in=estados_permitidos,
        fecha_conservacion__lte=fecha_limite,
    )

    # En simulación, considerar únicamente operaciones
    # que realmente cumplen las reglas de cancelación.
    if simular_cancelacion:
        operaciones_vencidas = (
            identificar_operaciones_vencidas(
                fecha_limite,
            )
        )

        incidencias_vencidas = (
            identificar_incidencias_vencidas(
                fecha_limite,
            )
        )

        operaciones = operaciones.filter(
            codigo_proceso__in=(
                operaciones_vencidas
                + incidencias_vencidas
            ),
        )

    return list(
        operaciones
        .filter(
            ~Exists(paquetes_no_elegibles),
            ~Exists(entregas_email_activas),
            ~Exists(entregas_whatsapp_activas),
        )
        .filter(
            Exists(originales_pendientes)
            | Exists(procesadas_pendientes)
        )
        .order_by("codigo_proceso")
        .values_list("codigo_proceso", flat=True)
        .distinct()
    )

@transaction.atomic
def eliminar_archivos_operacion(
    codigo_proceso: str,
    *,
    resultado_detallado: bool = False,
) -> int | ResultadoLimpieza:
    """
    Elimina los archivos físicos de una operación.

    Conserva los registros de PaqueteImagen e Imagen.
    No modifica créditos ni estados de operación.

    Por defecto retorna la cantidad de archivos
    físicos eliminados.

    Si resultado_detallado=True, retorna un objeto
    ResultadoLimpieza que permite distinguir una
    limpieza realizada de una limpieza omitida.
    """

    paquetes = list(
        PaqueteImagen.objects.select_for_update()
        .filter(codigo_proceso=codigo_proceso)
        .order_by("pk")
    )

    if not paquetes:
        raise ValueError(
            "La operación no existe."
        )

    if len(paquetes) not in (1, 2):
        raise ValueError(
            "La operación debe contener "
            "uno o dos paquetes."
        )

    estados = {
        paquete.estado
        for paquete in paquetes
    }

    if len(estados) != 1:
        raise ValueError(
            "La operación contiene paquetes "
            "con estados inconsistentes."
        )

    estado_operacion = paquetes[0].estado

    if (
        estado_operacion
        == PaqueteImagen.EstadoPaquete.CANCELADO
    ):
        if any(
            paquete.estado_credito
            != PaqueteImagen.EstadoCredito.LIBERADO
            for paquete in paquetes
        ):
            raise ValueError(
                "La operación cancelada contiene "
                "créditos inconsistentes."
            )

    elif (
        estado_operacion
        == PaqueteImagen.EstadoPaquete.CERRADO
    ):
        if any(
            paquete.estado_credito not in (
                PaqueteImagen.EstadoCredito.CONSUMIDO,
                PaqueteImagen.EstadoCredito.LIBERADO,
            )
            for paquete in paquetes
        ):
            raise ValueError(
                "La operación cerrada contiene "
                "créditos inconsistentes."
            )

    else:
        raise ValueError(
            "La operación debe estar "
            "cancelada o cerrada."
        )

    if any(
        paquete.token_procesamiento is not None
        or paquete.lease_procesamiento_hasta is not None
        for paquete in paquetes
    ):
        raise ValueError(
            "La operación contiene un procesamiento "
            "pendiente de resolución."
        )

    limite = timezone.now() - timedelta(
        hours=settings.HORAS_CONSERVACION_IMAGENES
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
            "La operación contiene paquetes inconsistentes."
        )

    intentos = list(
        IntentoProcesamiento.objects.filter(
            codigo_proceso=codigo_proceso,
        )
        .order_by("-numero_intento", "-pk")
    )

    if any(
        intento.codigo_proceso != codigo_proceso
        for intento in intentos
    ):
        raise ValueError(
            "Historial de procesamiento inconsistente."
        )

    cancelaciones = [
        intento
        for intento in intentos
        if intento.fecha_cancelacion is not None
    ]

    if len(cancelaciones) > 1:
        raise ValueError(
            "La operación contiene múltiples "
            "cancelaciones."
        )

    fecha_fin_intento_cancelado = None

    if cancelaciones:
        intento_cancelado = cancelaciones[0]

        if intento_cancelado.pk != intentos[0].pk:
            raise ValueError(
                "La cancelación no corresponde "
                "al último intento."
            )

        if (
            intento_cancelado.estado
            not in ESTADOS_INTENTO_FALLIDO
        ):
            raise ValueError(
                "El intento cancelado no corresponde "
                "a un procesamiento fallido."
            )

        if intento_cancelado.fecha_fin is None:
            raise ValueError(
                "El intento cancelado no tiene "
                "fecha de finalización."
            )

        if any(
            paquete.estado
            != PaqueteImagen.EstadoPaquete.CANCELADO
            or paquete.estado_credito
            != PaqueteImagen.EstadoCredito.LIBERADO
            for paquete in paquetes
        ):
            raise ValueError(
                "La cancelación registrada "
                "es inconsistente."
            )

        fecha_fin_intento_cancelado = (
            intento_cancelado.fecha_fin
        )

    for paquete in paquetes:
        if paquete.estado == PaqueteImagen.EstadoPaquete.CERRADO:
            fecha_referencia = (
                paquete.fecha_cierre
                or paquete.fecha_fin_proceso
            )
        else:
            fecha_referencia = (
                fecha_fin_intento_cancelado
                or paquete.fecha_fin_proceso
            )

        if (
            fecha_referencia is None
            or fecha_referencia > limite
        ):
            raise ValueError(
                "La operación todavía no cumple "
                "el periodo de conservación."
            )

    # Posponer la limpieza mientras exista un envío
    # por correo electrónico en ejecución.
    entrega_email_activa = IntentoEntrega.objects.filter(
        codigo_proceso=codigo_proceso,
        canal=IntentoEntrega.Canal.EMAIL,
        estado=IntentoEntrega.Estado.ENVIANDO,
    ).exists()

    if entrega_email_activa:
        if resultado_detallado:
            return ResultadoLimpieza(
                operacion_limpiada=False,
                archivos_eliminados=0,
            )

        return 0

    # Posponer la limpieza mientras exista una fotografía
    # en proceso de envío por WhatsApp.
    entrega_whatsapp_activa = IntentoEntregaImagen.objects.filter(
        imagen__paquete__in=paquetes,
        intento__canal=IntentoEntrega.Canal.WHATSAPP,
        estado=IntentoEntregaImagen.Estado.ENVIANDO,
    ).exists()

    if entrega_whatsapp_activa:
        if resultado_detallado:
            return ResultadoLimpieza(
                operacion_limpiada=False,
                archivos_eliminados=0,
            )

        return 0

    imagenes = list(
        Imagen.objects.filter(paquete__in=paquetes)
    )

    archivos = {}

    # Recopilar originales y variantes sin duplicar rutas.
    for paquete in paquetes:
        if paquete.imagen_original:
            campo = paquete.imagen_original
            archivos[(campo.storage, campo.name)] = campo

    for imagen in imagenes:
        if imagen.imagen_procesada:
            campo = imagen.imagen_procesada
            archivos[(campo.storage, campo.name)] = campo

    # Si no existen referencias, la operación
    # no requiere una nueva limpieza.
    if not archivos:
        if resultado_detallado:
            return ResultadoLimpieza(
                operacion_limpiada=False,
                archivos_eliminados=0,
            )

        return 0

    # Identificadores de los registros pertenecientes
    # exclusivamente a la operación actual.
    paquetes_ids = [
        paquete.pk
        for paquete in paquetes
    ]

    imagenes_ids = [
        imagen.pk
        for imagen in imagenes
    ]

    # Identificar los almacenamientos utilizados por
    # originales y fotografías procesadas.
    storage_original = (
        PaqueteImagen._meta
        .get_field("imagen_original")
        .storage
    )

    storage_procesada = (
        Imagen._meta
        .get_field("imagen_procesada")
        .storage
    )

    # Validar todos los archivos antes de comenzar
    # cualquier eliminación física.
    for storage, nombre in archivos:

        if storage == storage_original:

            original_compartido = (
                PaqueteImagen.objects.filter(
                    imagen_original=nombre,
                )
                .exclude(
                    pk__in=paquetes_ids,
                )
                .exists()
            )

            if original_compartido:
                raise ValueError(
                    "No se puede limpiar la operación "
                    f"{codigo_proceso}: el archivo "
                    f"{nombre} está referenciado como "
                    "fotografía original por otra operación."
                )

        if storage == storage_procesada:

            procesada_compartida = (
                Imagen.objects.filter(
                    imagen_procesada=nombre,
                )
                .exclude(
                    pk__in=imagenes_ids,
                )
                .exists()
            )

            if procesada_compartida:
                raise ValueError(
                    "No se puede limpiar la operación "
                    f"{codigo_proceso}: el archivo "
                    f"{nombre} está referenciado como "
                    "fotografía procesada por otra operación."
                )

    # Eliminar archivos físicos únicamente después
    # de validar todas las referencias externas.
    eliminados = 0

    for campo in archivos.values():
        if campo.storage.exists(campo.name):
            campo.delete(save=False)
            eliminados += 1

    # Limpiar referencias en la base de datos.
    PaqueteImagen.objects.filter(
        pk__in=paquetes_ids,
    ).update(imagen_original="")

    Imagen.objects.filter(
        pk__in=imagenes_ids,
    ).update(imagen_procesada=None)

    # La operación fue limpiada incluso si los
    # archivos físicos ya no existían.
    if resultado_detallado:
        return ResultadoLimpieza(
            operacion_limpiada=True,
            archivos_eliminados=eliminados,
        )

    return eliminados
