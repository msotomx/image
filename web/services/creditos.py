from django.db.models import F, Sum, IntegerField
from django.db.models.functions import Coalesce
from django.db.models import BigIntegerField
from django.db.models.functions import Cast

from django.db import transaction
from django.utils import timezone
from datetime import timedelta
from django.conf import settings

from web.models import (
    Imagen,
    Pago,
    PaqueteImagen,
    Sector,
    UnidadVenta,
    IntentoProcesamiento,
    VentaFotografias,
)


class CreditosInsuficientesError(Exception):
    """El Sector no tiene créditos disponibles."""


class UnidadVentaInactivaError(ValueError):
    """La Unidad de Venta no puede iniciar nuevas operaciones."""


def expresion_creditos_disponibles():
    """
    Expresión ORM para calcular los créditos
    disponibles de un registro de Pago.

    Disponibles = comprados - reservados - usados.

    Convierte los operandos a enteros con signo
    para evitar errores de aritmética UNSIGNED
    en MySQL y permitir detectar saldos negativos.
    """

    return (
        Cast(
            F("paquetes_pagados"),
            output_field=BigIntegerField(),
        )
        - Cast(
            F("creditos_reservados"),
            output_field=BigIntegerField(),
        )
        - Cast(
            F("creditos_usados"),
            output_field=BigIntegerField(),
        )
    )

def obtener_creditos_disponibles(sector_id: int) -> int:
    """
    Calcula los créditos disponibles de un Sector.

    Disponibles = comprados - reservados - usados.
    """

    resultado = (
        Pago.objects
        .filter(sector_id=sector_id)
        .aggregate(
            disponibles=Coalesce(
                Sum(
                    expresion_creditos_disponibles(),
                    output_field=IntegerField(),
                ),
                0,
                output_field=IntegerField(),
            )
        )
    )

    return resultado["disponibles"]

def obtener_balance_creditos(
    *,
    ciudad_id=None,
    sector_id=None,
):
    """
    Obtiene el balance operativo acumulado de créditos.

    Permite limitar la consulta por Ciudad y Sector.

    No aplica filtros por fecha ni tipo de pago.
    No modifica registros.
    """

    pagos = Pago.objects.all()

    if ciudad_id is not None:
        pagos = pagos.filter(
            sector__ciudad_id=ciudad_id,
        )

    if sector_id is not None:
        pagos = pagos.filter(
            sector_id=sector_id,
        )

    resultado = pagos.aggregate(
        total_asignados=Sum(
            "paquetes_pagados",
            default=0,
        ),

        total_consumidos=Sum(
            "creditos_usados",
            default=0,
        ),

        total_reservados=Sum(
            "creditos_reservados",
            default=0,
        ),

        total_disponibles=Sum(
            expresion_creditos_disponibles(),
            output_field=IntegerField(),
            default=0,
        ),
    )

    return {
        "creditos_asignados": resultado[
            "total_asignados"
        ],

        "creditos_consumidos": resultado[
            "total_consumidos"
        ],

        "creditos_reservados": resultado[
            "total_reservados"
        ],

        "creditos_disponibles": resultado[
            "total_disponibles"
        ],
    }

def obtener_saldos_sectores(
    *,
    ciudad_id=None,
    sector_id=None,
):
    """
    Obtiene los créditos disponibles de cada Sector.

    Incluye sectores que nunca han recibido pagos.

    No realiza consultas individuales por Sector.
    No modifica registros.
    """

    sectores = Sector.objects.all()

    pagos = Pago.objects.all()

    if ciudad_id is not None:

        sectores = sectores.filter(
            ciudad_id=ciudad_id,
        )

        pagos = pagos.filter(
            sector__ciudad_id=ciudad_id,
        )

    if sector_id is not None:

        sectores = sectores.filter(
            pk=sector_id,
        )

        pagos = pagos.filter(
            sector_id=sector_id,
        )

    saldos = dict(
        pagos
        .order_by()
        .values("sector_id")
        .annotate(
            disponibles=Sum(
                expresion_creditos_disponibles(),
                output_field=IntegerField(),
                default=0,
            )
        )
        .values_list(
            "sector_id",
            "disponibles",
        )
    )

    return [
        {
            "sector_id": sector["id"],
            "sector_nombre": sector["nombre"],
            "ciudad_id": sector["ciudad_id"],
            "creditos_disponibles": saldos.get(
                sector["id"],
                0,
            ),
        }
        for sector in sectores.order_by(
            "pk",
        ).values(
            "id",
            "nombre",
            "ciudad_id",
        )
    ]

# la función validar_creditos_disponibles() devuelve el número de créditos que podrán reservarse, 
# no el número de imágenes.
def validar_creditos_disponibles(sector_id: int) -> int:
    """
    Determina cuántos créditos se pueden reservar
    para procesar una fotografía.

    0 créditos: rechaza.
    1 crédito: autoriza 3 imágenes.
    2 o más: autoriza 6 imágenes.

    Esta función no realiza ninguna reserva.
    """

    disponibles = obtener_creditos_disponibles(sector_id)

    if disponibles <= 0:
        raise CreditosInsuficientesError(
            "El Sector no tiene créditos disponibles."
        )

    return min(disponibles, 2)

@transaction.atomic
def reservar_creditos(
    unidad_venta_id: int,
    codigo_proceso: str,
    imagen_original,
) -> list[PaqueteImagen]:
    """
    Reserva uno o dos créditos del Sector.

    Asigna los créditos por antigüedad de Pago
    y crea un PaqueteImagen por cada crédito.

    Toda la operación es atómica.
    """

    if not codigo_proceso or not codigo_proceso.strip():
        raise ValueError("El código de proceso es obligatorio.")

    if not imagen_original:
        raise ValueError("La imagen original es obligatoria.")

    unidad = UnidadVenta.objects.get(
        pk=unidad_venta_id
    )

    # Serializar las operaciones del Sector.
    Sector.objects.select_for_update().get(
        pk=unidad.sector_id
    )

    # Obtener nuevamente la Unidad después de bloquear
    # el Sector para consultar su estado actualizado.
    unidad = UnidadVenta.objects.select_for_update().get(
        pk=unidad_venta_id,
        sector_id=unidad.sector_id,
    )

    if not unidad.activo:
        raise UnidadVentaInactivaError(
            "La Unidad de Venta está inactiva "
            "y no puede iniciar nuevas operaciones."
        )

    # Evitar que un mismo proceso reserve créditos dos veces.
    if PaqueteImagen.objects.filter(
        codigo_proceso=codigo_proceso
    ).exists():
        raise ValueError("El código de proceso ya existe.")

    pagos = list(
        Pago.objects.select_for_update()
        .filter(sector_id=unidad.sector_id)
        .order_by("fecha_pago", "pk")
    )

    disponibles = sum(
        pago.creditos_disponibles
        for pago in pagos
    )

    if disponibles <= 0:
        raise CreditosInsuficientesError(
            "El Sector no tiene créditos disponibles."
        )

    cantidad_reservar = min(disponibles, 2)
    paquetes = []

    for pago in pagos:
        while (
            pago.creditos_disponibles > 0
            and len(paquetes) < cantidad_reservar
        ):
            numero_paquete = len(paquetes) + 1

            paquete = PaqueteImagen.objects.create(
                numero_paquete=numero_paquete,
                unidad_venta=unidad,
                pago=pago,
                codigo_proceso=codigo_proceso,
                imagen_original=imagen_original.name,
                estado=PaqueteImagen.EstadoPaquete.RECIBIDO,
                estado_credito=(
                    PaqueteImagen.EstadoCredito.RESERVADO
                ),
            )

            actualizados = (
                Pago.objects
                .filter(
                    pk=pago.pk,
                    creditos_reservados__lt=(
                        F("paquetes_pagados")
                        - F("creditos_usados")
                    ),
                )
                .update(
                    creditos_reservados=(
                        F("creditos_reservados") + 1
                    )
                )
            )

            if actualizados != 1:
                raise CreditosInsuficientesError(
                    "No fue posible reservar el crédito."
                )

            pago.creditos_reservados += 1
            paquetes.append(paquete)

        if len(paquetes) == cantidad_reservar:
            break

    if len(paquetes) != cantidad_reservar:
        raise CreditosInsuficientesError(
            "No fue posible completar la reserva."
        )

    return paquetes

# poner variable el numero de creditos 
def calcular_creditos_a_consumir(numero_imagenes: int) -> int:
    """
    Calcula los créditos necesarios para entregar
    entre 1 y 6 imágenes seleccionadas.
    """

    if not isinstance(numero_imagenes, int) or isinstance(numero_imagenes, bool):
        raise ValueError("La cantidad de imágenes debe ser un entero.")

    if not 1 <= numero_imagenes <= 6:
        raise ValueError("Se deben seleccionar entre 1 y 6 imágenes.")

    return (numero_imagenes + 2) // 3

@transaction.atomic
def consumir_creditos_reservados(
    codigo_proceso: str,
    numero_imagenes: int,
    respetar_seleccion: bool = False,
) -> None:
    """
    Convierte reservas en consumo definitivo.

    Función interna de contabilidad.
    No sustituye el cierre completo de la operación.
    """

    creditos_necesarios = calcular_creditos_a_consumir(
        numero_imagenes
    )

    referencia = (
        PaqueteImagen.objects
        .filter(codigo_proceso=codigo_proceso)
        .select_related("unidad_venta")
        .first()
    )

    if referencia is None:
        raise ValueError("El proceso no existe.")

    sector_id = referencia.unidad_venta.sector_id

    Sector.objects.select_for_update().get(pk=sector_id)

    paquetes = list(
        PaqueteImagen.objects.select_for_update()
        .filter(codigo_proceso=codigo_proceso)
        .order_by("pk")
    )

    if not 1 <= len(paquetes) <= 2:
        raise ValueError("Cantidad de paquetes inválida.")

    # Las operaciones suspendidas deben conservar
    # sus créditos reservados hasta su resolución.
    if any(
        paquete.estado == PaqueteImagen.EstadoPaquete.ERROR
        for paquete in paquetes
    ):
        raise ValueError(
            "No se pueden consumir créditos "
            "de una operación suspendida."
        )

    if any(
        paquete.unidad_venta.sector_id != sector_id
        or paquete.estado_credito
        != PaqueteImagen.EstadoCredito.RESERVADO
        for paquete in paquetes
    ):
        raise ValueError("La operación no tiene reservas válidas.")

    if creditos_necesarios > len(paquetes):
        raise ValueError(
            "Las imágenes seleccionadas exceden los créditos reservados."
        )

    # Identificar los paquetes que contienen imágenes seleccionadas.
    paquetes_seleccionados = set(
        Imagen.objects.filter(
            paquete_id__in=[paquete.pk for paquete in paquetes],
            seleccionada=True,
        ).values_list("paquete_id", flat=True).distinct()
    )

    if respetar_seleccion:
        if not paquetes_seleccionados:
            raise ValueError(
                "La operación no tiene imágenes seleccionadas."
            )
    
    pagos = {
        pago.pk: pago
        for pago in (
            Pago.objects.select_for_update()
            .filter(pk__in=[p.pago_id for p in paquetes])
            .order_by("fecha_pago", "pk")
        )
    }

    if len(pagos) != len({p.pago_id for p in paquetes}):
        raise ValueError("No se encontraron todos los Pagos.")

    if any(pago.sector_id != sector_id for pago in pagos.values()):
        raise ValueError("El Pago no pertenece al Sector.")

    # Los pagos conservan el orden FIFO original.
    paquetes.sort(
        key=lambda p: (
            pagos[p.pago_id].fecha_pago,
            pagos[p.pago_id].pk,
            p.numero_paquete,
        )
    )

    # Créditos financieros que se consumirán siguiendo FIFO.
    pagos_consumo = [
        paquete.pago_id
        for paquete in paquetes[:creditos_necesarios]
    ]

    # Paquetes que efectivamente utilizaron los créditos.
    if respetar_seleccion:
        # Priorizar paquetes con imágenes seleccionadas.
        # Si hay más paquetes seleccionados que créditos
        # necesarios, conservar solamente los necesarios,
        # siguiendo el orden FIFO previamente establecido.
        paquetes_con_seleccion = [
            paquete
            for paquete in paquetes
            if paquete.pk in paquetes_seleccionados
        ]

        paquetes_consumo = paquetes_con_seleccion[
            :creditos_necesarios
        ]

        # Completar con paquetes restantes si fuera necesario.
        if len(paquetes_consumo) < creditos_necesarios:
            paquetes_consumidos_ids = {
                paquete.pk for paquete in paquetes_consumo
            }

            paquetes_consumo.extend(
                paquete
                for paquete in paquetes
                if paquete.pk not in paquetes_consumidos_ids
            )

            paquetes_consumo = paquetes_consumo[
                :creditos_necesarios
            ]
    else:
        paquetes_consumo = paquetes[:creditos_necesarios]

    # Primero liberar todas las reservas originales.
    for paquete in paquetes:
        pago = pagos[paquete.pago_id]

        if pago.creditos_reservados < 1:
            raise ValueError("Reserva inconsistente.")

        pago.creditos_reservados -= 1

    # Aplicar el consumo financiero FIFO y asociar
    # cada paquete utilizado con el pago correspondiente.
    for paquete, pago_id in zip(
        paquetes_consumo,
        pagos_consumo,
    ):
        pago = pagos[pago_id]
        pago.creditos_usados += 1

        # Conservar el Pago original del paquete.
        paquete.estado_credito = (
            PaqueteImagen.EstadoCredito.CONSUMIDO
        )

    # Los paquetes sin imágenes seleccionadas se liberan.
    paquetes_consumidos_ids = {
        paquete.pk for paquete in paquetes_consumo
    }

    for paquete in paquetes:
        if paquete.pk not in paquetes_consumidos_ids:
            paquete.estado_credito = (
                PaqueteImagen.EstadoCredito.LIBERADO
            )
    
    # Persistir los saldos de todos los pagos afectados.
    for pago in pagos.values():
        pago.pago_consumido = (
            pago.creditos_usados == pago.paquetes_pagados
        )

        pago.save(
            update_fields=[
                "creditos_reservados",
                "creditos_usados",
                "pago_consumido",
            ]
        )

    # Persistir el estado y la asignación financiera.
    for paquete in paquetes:
        paquete.save(
            update_fields=["estado_credito"]
        )

@transaction.atomic
def cerrar_operacion(
    codigo_proceso: str,
    imagenes_ids: list[int],
) -> None:
    """
    La función realiza las operaciones necesarias:
    1. Valida que las imágenes estén procesadas.
    2. Registra las imágenes seleccionadas.
    3. Convierte los créditos reservados en utilizados.
    4. Libera las reservas sobrantes.
    5. Cambia los paquetes al estado CERRADO.
    """

    if not codigo_proceso or not codigo_proceso.strip():
        raise ValueError("El código de proceso es obligatorio.")

    referencia = (
        PaqueteImagen.objects
        .filter(codigo_proceso=codigo_proceso)
        .select_related("unidad_venta")
        .first()
    )

    if referencia is None:
        raise ValueError("El proceso no existe.")

    Sector.objects.select_for_update().get(
        pk=referencia.unidad_venta.sector_id
    )

    paquetes = list(
        PaqueteImagen.objects.select_for_update()
        .filter(codigo_proceso=codigo_proceso)
        .order_by("pk")
    )

    if any(
        paquete.estado == PaqueteImagen.EstadoPaquete.CERRADO
        for paquete in paquetes
    ):
        raise ValueError("La operación ya está cerrada.")

    if not 1 <= len(paquetes) <= 2:
        raise ValueError(
            "Cantidad de paquetes inválida."
        )

    if any(
        paquete.codigo_proceso != codigo_proceso
        or paquete.unidad_venta_id
        != referencia.unidad_venta_id
        for paquete in paquetes
    ):
        raise ValueError(
            "La operación contiene paquetes inconsistentes."
        )

    if any(
        paquete.estado != PaqueteImagen.EstadoPaquete.LISTO
        for paquete in paquetes
    ):
        raise ValueError(
            "Solo se pueden cerrar operaciones "
            "que hayan concluido su procesamiento."
        )
        
    existen_imagenes_procesadas = Imagen.objects.filter(
        paquete_id__in=[paquete.pk for paquete in paquetes],
        estado_proceso=Imagen.EstadoProceso.PROCESADA,
    ).exists()

    if not existen_imagenes_procesadas:
        raise ValueError(
            "La operación no tiene imágenes procesadas para seleccionar."
        )

    validar_imagenes_seleccionadas(
        codigo_proceso=codigo_proceso,
        imagenes_ids=imagenes_ids,
    )

    # Verificar que los paquetes todavía tengan
    # sus créditos reservados.
    if any(
        paquete.estado_credito
        != PaqueteImagen.EstadoCredito.RESERVADO
        for paquete in paquetes
    ):
        raise ValueError(
            "La operación no tiene reservas válidas."
        )

    creditos_necesarios = calcular_creditos_a_consumir(
        len(imagenes_ids)
    )

    if creditos_necesarios > len(paquetes):
        raise ValueError(
            "Las imágenes seleccionadas exceden "
            "los créditos reservados."
        )

    # Registrar únicamente la selección confirmada.
    Imagen.objects.filter(
        paquete__codigo_proceso=codigo_proceso,
    ).update(seleccionada=False)

    Imagen.objects.filter(
        pk__in=imagenes_ids,
        paquete__codigo_proceso=codigo_proceso,
    ).update(seleccionada=True)

    # Consumir créditos y liberar reservas sobrantes.
    consumir_creditos_reservados(
        codigo_proceso=codigo_proceso,
        numero_imagenes=len(imagenes_ids),
        respetar_seleccion=True,
    )

    # Cerrar todos los paquetes del proceso.
    fecha_cierre = timezone.now()

    paquetes_operacion = PaqueteImagen.objects.filter(
        pk__in=[paquete.pk for paquete in paquetes],
    )

    paquetes_operacion.update(
        estado=PaqueteImagen.EstadoPaquete.CERRADO,
        fecha_cierre=fecha_cierre,
    )

    # Registrar la fecha efectiva de liberación
    # de los créditos sobrantes.
    paquetes_operacion.filter(
        estado_credito=(
            PaqueteImagen.EstadoCredito.LIBERADO
        ),
    ).update(
        fecha_liberacion_credito=fecha_cierre,
    )

    # Las siguientes etapas implementarán la selección,
    # el consumo de créditos y el cierre definitivo.

def validar_imagenes_seleccionadas(
    codigo_proceso: str,
    imagenes_ids: list[int],
) -> int:
    """
    Verifica que todas las imágenes seleccionadas
    pertenezcan al proceso y estén procesadas.

    Retorna la cantidad de imágenes válidas.
    No modifica la base de datos.
    """

    if not codigo_proceso or not codigo_proceso.strip():
        raise ValueError("El código de proceso es obligatorio.")

    if not isinstance(imagenes_ids, (list, tuple)):
        raise ValueError("La selección debe ser una lista de imágenes.")

    if not 1 <= len(imagenes_ids) <= 6:
        raise ValueError("Se deben seleccionar entre 1 y 6 imágenes.")

    if any(
        not isinstance(imagen_id, int)
        or isinstance(imagen_id, bool)
        for imagen_id in imagenes_ids
    ):
        raise ValueError("Los identificadores deben ser enteros.")

    if len(imagenes_ids) != len(set(imagenes_ids)):
        raise ValueError("La selección contiene imágenes duplicadas.")

    cantidad_validas = Imagen.objects.filter(
        pk__in=imagenes_ids,
        paquete__codigo_proceso=codigo_proceso,
        estado_proceso=Imagen.EstadoProceso.PROCESADA,
    ).count()

    if cantidad_validas != len(imagenes_ids):
        raise ValueError(
            "Una o más imágenes no pertenecen al proceso "
            "o todavía no están procesadas."
        )

    # Cada paquete permite seleccionar máximo 3 imágenes.
    from django.db.models import Count

    seleccion_por_paquete = (
        Imagen.objects
        .filter(
            pk__in=imagenes_ids,
            paquete__codigo_proceso=codigo_proceso,
        )
        .values("paquete_id")
        .annotate(total=Count("pk"))
    )

    if any(
        registro["total"] > 3
        for registro in seleccion_por_paquete
    ):
        raise ValueError(
            "Un paquete no puede tener más de 3 imágenes seleccionadas."
        )

    return cantidad_validas

@transaction.atomic
def cancelar_operacion(
    codigo_proceso: str,
    *,
    validar_vencimiento: bool = False,
    cancelar_por_error: bool = False,
) -> bool:
    """
    Cancela una operación LISTO y libera sus créditos reservados.

    No elimina fotografías.
    No modifica créditos consumidos.
    Puede ejecutarse nuevamente sin duplicar liberaciones.
    """

    referencia = (
        PaqueteImagen.objects
        .filter(codigo_proceso=codigo_proceso)
        .select_related("unidad_venta")
        .first()
    )

    if referencia is None:
        raise ValueError("La operación no existe.")

    # Mantener el mismo orden de bloqueos que la reserva
    # y el cierre de operaciones.
    Sector.objects.select_for_update().get(
        pk=referencia.unidad_venta.sector_id
    )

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
        or paquete.unidad_venta_id
        != referencia.unidad_venta_id
        for paquete in paquetes
    ):
        raise ValueError(
            "La operación contiene paquetes inconsistentes."
        )

    if cancelar_por_error and validar_vencimiento:
        raise ValueError(
            "La cancelación por error no puede combinarse "
            "con la cancelación por vencimiento."
        )

    venta = (
        VentaFotografias.objects.select_for_update()
        .filter(codigo_proceso=codigo_proceso)
        .first()
    )

    if venta is not None:
        if venta.unidad_venta_id != referencia.unidad_venta_id:
            raise ValueError(
                "La venta pertenece a otra Unidad de Venta."
            )

        if venta.estado == VentaFotografias.EstadoVenta.PAGADO:
            raise ValueError(
                "No se puede cancelar una operación pagada."
            )

    # Una operación cancelada no debe liberar créditos otra vez.
    if all(
        paquete.estado == PaqueteImagen.EstadoPaquete.CANCELADO
        for paquete in paquetes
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

        return False

    if validar_vencimiento:
        fecha_limite = timezone.now() - timedelta(
            hours=settings.HORAS_CONSERVACION_IMAGENES,
        )

        if any(
            paquete.fecha_fin_proceso is None
            or paquete.fecha_fin_proceso > fecha_limite
            for paquete in paquetes
        ):
            raise ValueError(
                "La operación no ha cumplido el periodo de conservación."
            )

    estado_requerido = (
        PaqueteImagen.EstadoPaquete.ERROR
        if cancelar_por_error
        else PaqueteImagen.EstadoPaquete.LISTO
    )

    if any(
        paquete.estado != estado_requerido
        or paquete.estado_credito
        != PaqueteImagen.EstadoCredito.RESERVADO
        for paquete in paquetes
    ):
        raise ValueError(
            f"Solo se pueden cancelar operaciones "
            f"{estado_requerido} con créditos reservados."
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

    if cancelar_por_error:
        intentos = list(
            IntentoProcesamiento.objects.select_for_update()
            .filter(codigo_proceso=codigo_proceso)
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
                "El historial de procesamiento "
                "es inconsistente."
            )

        ultimo_intento = intentos[0]

        cancelaciones = [
            intento
            for intento in intentos
            if intento.fecha_cancelacion is not None
        ]

        if (
            len(cancelaciones) != 1
            or cancelaciones[0].pk != ultimo_intento.pk
            or ultimo_intento.estado not in (
                IntentoProcesamiento.Estado.ERROR,
                IntentoProcesamiento.Estado.TIMEOUT,
                IntentoProcesamiento.Estado.INTERRUMPIDO,
            )
            or not ultimo_intento.motivo_cancelacion.strip()
        ):
            raise ValueError(
                "La operación no tiene una cancelación "
                "debidamente registrada."
            )

        if (
            ultimo_intento.origen_cancelacion
            == IntentoProcesamiento.OrigenCancelacion.ADMINISTRATIVA
        ):
            from web.services.permisos import es_administrador

            if not es_administrador(
                ultimo_intento.cancelado_por
            ):
                raise ValueError(
                    "La cancelación requiere un administrador."
                )

        elif (
            ultimo_intento.origen_cancelacion
            == IntentoProcesamiento.OrigenCancelacion.AUTOMATICA
        ):
            limite = timezone.now() - timedelta(
                hours=settings.HORAS_CONSERVACION_IMAGENES
            )

            if (
                ultimo_intento.cancelado_por_id is not None
                or ultimo_intento.fecha_fin is None
                or ultimo_intento.fecha_fin > limite
            ):
                raise ValueError(
                    "La operación suspendida "
                    "todavía no ha vencido."
                )

        else:
            raise ValueError(
                "Origen de cancelación inválido."
            )

    pagos = {
        pago.pk: pago
        for pago in (
            Pago.objects.select_for_update()
            .filter(pk__in=[paquete.pago_id for paquete in paquetes])
            .order_by("fecha_pago", "pk")
        )
    }

    if len(pagos) != len({paquete.pago_id for paquete in paquetes}):
        raise ValueError("No se encontraron todos los pagos.")

    for paquete in paquetes:
        pago = pagos[paquete.pago_id]

        if pago.sector_id != referencia.unidad_venta.sector_id:
            raise ValueError("El pago pertenece a otro Sector.")

        if pago.creditos_reservados < 1:
            raise ValueError("Reserva inconsistente.")

        pago.creditos_reservados -= 1

    for pago in pagos.values():
        pago.save(update_fields=["creditos_reservados"])

    # Registrar el momento efectivo de liberación.
    fecha_liberacion = timezone.now()

    for paquete in paquetes:

        paquete.estado = (
            PaqueteImagen.EstadoPaquete.CANCELADO
        )

        paquete.estado_credito = (
            PaqueteImagen.EstadoCredito.LIBERADO
        )

        paquete.fecha_liberacion_credito = (
            fecha_liberacion
        )

        paquete.save(
            update_fields=[
                "estado",
                "estado_credito",
                "fecha_liberacion_credito",
            ]
        )

    # Cancelar la venta pendiente asociada.
    if (
        venta is not None
        and venta.estado == VentaFotografias.EstadoVenta.PENDIENTE
    ):
        venta.estado = VentaFotografias.EstadoVenta.CANCELADO
        venta.save(update_fields=["estado"])

    return True
