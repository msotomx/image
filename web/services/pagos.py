# Este archivo concentra las reglas financieras del registro de pagos

from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from uuid import UUID, uuid4

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from web.models import Pago, Precio, Sector
from web.services.creditos import obtener_creditos_disponibles
from web.services.permisos import validar_permiso_administrativo

class PagoDuplicadoError(ValidationError):
    pass


class ConfirmacionPagoError(ValidationError):
    pass


class CoincidenciaEfectivoError(ConfirmacionPagoError):
    pass


@dataclass(frozen=True)
class PagoPreparado:
    sector_id: int
    fecha_pago: date
    forma_pago: str
    importe_pagado: Decimal
    referencia_pago: str | None
    observaciones: str
    precio_unitario: Decimal
    cantidad_creditos: int
    saldo_actual: int
    coincidencias_efectivo: tuple[int, ...]

    @property
    def saldo_estimado(self):
        return self.saldo_actual + self.cantidad_creditos


@dataclass(frozen=True)
class PagoRegistrado:
    pago: Pago
    saldo_disponible: int
    creado: bool


def validar_permiso_pago_manual(usuario):
    """
    Restringe el registro de pagos manuales
    al administrador de IMAGE ENGINE.
    """
    validar_permiso_administrativo(usuario)

    if usuario.pk is None:
        raise PermissionDenied(
            "El usuario no tiene autorización "
            "para registrar pagos manuales."
        )

def validar_fecha_pago(fecha_pago):
    if (
        not isinstance(fecha_pago, date)
        or isinstance(fecha_pago, datetime)
    ):
        raise ValidationError(
            "La fecha del pago es inválida."
        )

    if fecha_pago > timezone.localdate():
        raise ValidationError(
            "La fecha del pago no puede ser futura."
        )

    return fecha_pago


def obtener_precio_aplicable(fecha_pago):
    validar_fecha_pago(fecha_pago)

    precio = (
        Precio.objects
        .filter(fecha_inicio__lte=fecha_pago)
        .order_by("-fecha_inicio")
        .first()
    )

    if precio is None:
        raise ValidationError(
            "No existe un precio aplicable a la fecha del pago."
        )

    if precio.precio_vigente <= 0:
        raise ValidationError(
            "El precio aplicable debe ser mayor que cero."
        )

    return precio.precio_vigente


def validar_importe_pago(importe):
    if isinstance(importe, (float, bool)):
        raise ValidationError(
            "El importe debe proporcionarse como Decimal."
        )

    try:
        importe = Decimal(importe)
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError(
            "El importe del pago es inválido."
        )

    if not importe.is_finite() or importe <= 0:
        raise ValidationError(
            "El importe debe ser mayor que cero."
        )

    campo = Pago._meta.get_field("importe_pagado")
    return campo.clean(importe, None)


def calcular_creditos_pago(importe, precio_unitario):
    importe = validar_importe_pago(importe)

    if (
        not isinstance(precio_unitario, Decimal)
        or not precio_unitario.is_finite()
        or precio_unitario <= 0
    ):
        raise ValidationError(
            "El precio unitario es inválido."
        )

    if importe % precio_unitario != 0:
        raise ValidationError(
            "El importe debe ser un múltiplo exacto "
            "del precio unitario."
        )

    cantidad = int(importe / precio_unitario)

    if cantidad < 1:
        raise ValidationError(
            "El pago debe adquirir al menos un crédito."
        )

    campo = Pago._meta.get_field("paquetes_pagados")
    return campo.clean(cantidad, None)


def normalizar_referencia_pago(referencia):
    if referencia is None:
        return None

    if not isinstance(referencia, str):
        raise ValidationError(
            "La referencia del pago es inválida."
        )

    referencia = referencia.strip().upper()

    if not referencia:
        return None

    if len(referencia) > 150:
        raise ValidationError(
            "La referencia no puede exceder 150 caracteres."
        )

    return referencia


def _validar_forma_pago(forma_pago, referencia):
    if forma_pago not in Pago.FormaPago.values:
        raise ValidationError(
            "La forma de pago es inválida."
        )

    if (
        forma_pago != Pago.FormaPago.EFECTIVO
        and referencia is None
    ):
        raise ValidationError(
            "La referencia es obligatoria para "
            "transferencias y depósitos."
        )


def _validar_referencia_disponible(referencia):
    if referencia and Pago.objects.filter(
        referencia_pago__iexact=referencia
    ).exists():
        raise PagoDuplicadoError(
            "Ya existe un pago con esta referencia."
        )


def _obtener_coincidencias_efectivo(
    sector_id,
    fecha_pago,
    forma_pago,
    importe_pagado,
):
    if forma_pago != Pago.FormaPago.EFECTIVO:
        return ()

    return tuple(
        Pago.objects.filter(
            sector_id=sector_id,
            fecha_pago__date=fecha_pago,
            forma_pago=Pago.FormaPago.EFECTIVO,
            importe_pagado=importe_pagado,
            cancelado=False,
        )
        .order_by("pk")
        .values_list("pk", flat=True)
    )


def preparar_pago_manual(
    *,
    usuario,
    sector_id,
    fecha_pago,
    forma_pago,
    importe_pagado,
    referencia_pago=None,
    observaciones="",
):
    """
    Valida y calcula los datos del pago.

    No registra pagos ni asigna créditos.
    """

    validar_permiso_pago_manual(usuario)
    validar_fecha_pago(fecha_pago)

    try:
        sector = Sector.objects.get(pk=sector_id)
    except Sector.DoesNotExist:
        raise ValidationError(
            "El Sector seleccionado no existe."
        )

    importe = validar_importe_pago(importe_pagado)
    referencia = normalizar_referencia_pago(
        referencia_pago
    )

    _validar_forma_pago(forma_pago, referencia)
    _validar_referencia_disponible(referencia)

    precio = obtener_precio_aplicable(fecha_pago)
    cantidad = calcular_creditos_pago(importe, precio)

    coincidencias = _obtener_coincidencias_efectivo(
        sector.pk,
        fecha_pago,
        forma_pago,
        importe,
    )

    return PagoPreparado(
        sector_id=sector.pk,
        fecha_pago=fecha_pago,
        forma_pago=forma_pago,
        importe_pagado=importe,
        referencia_pago=referencia,
        observaciones=(observaciones or "").strip(),
        precio_unitario=precio,
        cantidad_creditos=cantidad,
        saldo_actual=obtener_creditos_disponibles(
            sector.pk
        ),
        coincidencias_efectivo=coincidencias,
    )


def _normalizar_clave_idempotencia(clave):
    try:
        return UUID(str(clave))
    except (ValueError, TypeError, AttributeError):
        raise ValidationError(
            "La clave de idempotencia es inválida."
        )


def _fecha_pago_local(pago):
    if timezone.is_aware(pago.fecha_pago):
        return timezone.localtime(
            pago.fecha_pago
        ).date()

    return pago.fecha_pago.date()


def _validar_repeticion_pago(
    pago,
    preparado,
    usuario,
):
    coincide = (
        pago.sector_id == preparado.sector_id
        and _fecha_pago_local(pago)
        == preparado.fecha_pago
        and pago.forma_pago == preparado.forma_pago
        and pago.importe_pagado
        == preparado.importe_pagado
        and pago.referencia_pago
        == preparado.referencia_pago
        and pago.observaciones
        == preparado.observaciones
        and pago.precio_unitario
        == preparado.precio_unitario
        and pago.paquetes_pagados
        == preparado.cantidad_creditos
        and pago.registrado_por_id == usuario.pk
        and not pago.cancelado
    )

    if not coincide:
        raise PagoDuplicadoError(
            "La clave de idempotencia ya fue utilizada "
            "con otros datos."
        )


def _resultado_pago(pago, creado):
    return PagoRegistrado(
        pago=pago,
        saldo_disponible=obtener_creditos_disponibles(
            pago.sector_id
        ),
        creado=creado,
    )


def registrar_pago_manual(
    *,
    usuario,
    preparado,
    clave_idempotencia,
    pago_confirmado=False,
    confirmar_coincidencia_efectivo=False,
):
    """
    Registra un pago real previamente confirmado.

    Una solicitud repetida con la misma clave y los
    mismos datos devuelve el pago existente.
    """

    validar_permiso_pago_manual(usuario)

    if not isinstance(preparado, PagoPreparado):
        raise ValidationError(
            "Los datos preparados del pago son inválidos."
        )

    if pago_confirmado is not True:
        raise ConfirmacionPagoError(
            "Debe confirmar la recepción del dinero."
        )

    clave = _normalizar_clave_idempotencia(
        clave_idempotencia
    )

    try:
        with transaction.atomic():
            # Mismo orden de bloqueo que creditos.py.
            try:
                sector = (
                    Sector.objects.select_for_update()
                    .get(pk=preparado.sector_id)
                )
            except Sector.DoesNotExist:
                raise ValidationError(
                    "El Sector seleccionado no existe."
                )

            existente = Pago.objects.filter(
                clave_idempotencia=clave
            ).first()

            if existente:
                _validar_repeticion_pago(
                    existente, preparado, usuario
                )
                return _resultado_pago(
                    existente, creado=False
                )

            # Revalidar los datos después de adquirir
            # el bloqueo del Sector.
            actual = preparar_pago_manual(
                usuario=usuario,
                sector_id=sector.pk,
                fecha_pago=preparado.fecha_pago,
                forma_pago=preparado.forma_pago,
                importe_pagado=preparado.importe_pagado,
                referencia_pago=preparado.referencia_pago,
                observaciones=preparado.observaciones,
            )

            if (
                actual.precio_unitario
                != preparado.precio_unitario
                or actual.cantidad_creditos
                != preparado.cantidad_creditos
            ):
                raise ConfirmacionPagoError(
                    "El precio o los créditos cambiaron. "
                    "Debe confirmar nuevamente el pago."
                )

            if actual.coincidencias_efectivo:
                if (
                    confirmar_coincidencia_efectivo
                    is not True
                    or actual.coincidencias_efectivo
                    != preparado.coincidencias_efectivo
                ):
                    raise CoincidenciaEfectivoError(
                        "Existen pagos en efectivo con "
                        "el mismo Sector, fecha e importe. "
                        "Debe confirmar que es otro pago."
                    )

            anio, semana, _ = (
                actual.fecha_pago.isocalendar()
            )

            fecha_hora_pago = timezone.make_aware(
                datetime.combine(
                    actual.fecha_pago,
                    time.min,
                ),
                timezone.get_current_timezone(),
            )

            pago = Pago(
                codigo_pago=(
                    f"MAN-{uuid4().hex.upper()}"
                ),
                sector=sector,
                anio=anio,
                semana=semana,
                fecha_pago=fecha_hora_pago,
                importe_pagado=actual.importe_pagado,
                precio_unitario=actual.precio_unitario,
                paquetes_pagados=actual.cantidad_creditos,
                creditos_usados=0,
                creditos_reservados=0,
                pago_consumido=False,
                forma_pago=actual.forma_pago,
                referencia_pago=actual.referencia_pago,
                observaciones=actual.observaciones,
                registrado_por=usuario,
                fecha_registro=timezone.now(),
                clave_idempotencia=clave,
                cancelado=False,
            )

            # La unicidad definitiva se protege en BD.
            pago.full_clean(validate_unique=False)
            pago.save(force_insert=True)

            return _resultado_pago(
                pago, creado=True
            )

    except IntegrityError:
        # La transacción anterior ya fue revertida.
        # Resolver conflictos de solicitudes simultáneas.
        existente = Pago.objects.filter(
            clave_idempotencia=clave
        ).first()

        if existente:
            _validar_repeticion_pago(
                existente, preparado, usuario
            )
            return _resultado_pago(
                existente, creado=False
            )

        _validar_referencia_disponible(
            preparado.referencia_pago
        )

        # No ocultar errores de integridad desconocidos.
        raise
