from datetime import date
from decimal import Decimal
from uuid import uuid4

from django.core import signing
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import (
    get_object_or_404,
    redirect,
    render,
)
from django.views.decorators.cache import never_cache
from django.views.decorators.http import (
    require_GET,
    require_http_methods,
)

from web.forms_pago_manual import (
    ConfirmacionPagoManualForm,
    PagoManualForm,
)
from web.models import Pago, Sector
from web.services.creditos import obtener_creditos_disponibles
from web.services.pagos import (
    CoincidenciaEfectivoError,
    ConfirmacionPagoError,
    PagoPreparado,
    preparar_pago_manual,
    registrar_pago_manual,
    validar_permiso_pago_manual,
)
from django.core.paginator import Paginator

from web.forms_pago_manual import ConsultaPagosForm

from web.services.consulta_pagos import (
    consultar_pagos,
    obtener_pagos_consulta,
)
from web.services.permisos import (
    es_administrador,
    validar_permiso_consulta_global,
)


SESION_PAGOS = "pagos_manuales_preparados"
MAX_PREPARACIONES = 20
VIGENCIA_CONFIRMACION = 30 * 60
SALT_CONFIRMACION_PAGO = (
    "image_engine.pago_manual.confirmacion.v1"
)

def _serializar_preparado(preparado, usuario):
    return {
        "usuario_id": str(usuario.pk),
        "sector_id": preparado.sector_id,
        "fecha_pago": preparado.fecha_pago.isoformat(),
        "forma_pago": preparado.forma_pago,
        "importe_pagado": str(preparado.importe_pagado),
        "referencia_pago": preparado.referencia_pago,
        "observaciones": preparado.observaciones,
        "precio_unitario": str(preparado.precio_unitario),
        "cantidad_creditos": preparado.cantidad_creditos,
        "saldo_actual": preparado.saldo_actual,
        "coincidencias_efectivo": list(
            preparado.coincidencias_efectivo
        ),
    }

def _datos_confirmacion(preparado, usuario, clave):

    datos = _serializar_preparado(
        preparado,
        usuario,
    )

    # El saldo puede cambiar por otras operaciones.
    # No forma parte de las condiciones financieras
    # que requieren una nueva autorización.
    datos.pop("saldo_actual", None)

    return {
        "clave": str(clave),
        "preparado": datos,
    }

def _generar_token_confirmacion(
    preparado,
    usuario,
    clave,
):

    return signing.dumps(
        _datos_confirmacion(
            preparado,
            usuario,
            clave,
        ),
        salt=SALT_CONFIRMACION_PAGO,
        compress=True,
    )


def _validar_token_confirmacion(
    token,
    preparado,
    usuario,
    clave,
):

    if not token:
        return False

    try:

        datos = signing.loads(
            token,
            salt=SALT_CONFIRMACION_PAGO,
            max_age=VIGENCIA_CONFIRMACION,
        )

    except signing.BadSignature:
        return False

    return datos == _datos_confirmacion(
        preparado,
        usuario,
        clave,
    )

def _guardar_preparado(
    request,
    clave,
    preparado,
):
    pendientes = request.session.get(
        SESION_PAGOS, {}
    )

    clave = str(clave)

    pendientes.pop(clave, None)

    pendientes[clave] = _serializar_preparado(
        preparado,
        request.user,
    )

    while len(pendientes) > MAX_PREPARACIONES:
        primera_clave = next(iter(pendientes))
        pendientes.pop(primera_clave)

    request.session[SESION_PAGOS] = pendientes

def _eliminar_preparado(request, clave):

    pendientes = request.session.get(
        SESION_PAGOS,
        {},
    ).copy()

    if pendientes.pop(str(clave), None) is not None:

        request.session[SESION_PAGOS] = pendientes

def _recuperar_preparado(request, clave):
    pendientes = request.session.get(
        SESION_PAGOS, {}
    )

    datos = pendientes.get(str(clave))

    if not datos:
        return None

    if datos["usuario_id"] != str(request.user.pk):
        return None

    return PagoPreparado(
        sector_id=datos["sector_id"],
        fecha_pago=date.fromisoformat(
            datos["fecha_pago"]
        ),
        forma_pago=datos["forma_pago"],
        importe_pagado=Decimal(
            datos["importe_pagado"]
        ),
        referencia_pago=datos["referencia_pago"],
        observaciones=datos["observaciones"],
        precio_unitario=Decimal(
            datos["precio_unitario"]
        ),
        cantidad_creditos=datos["cantidad_creditos"],
        saldo_actual=datos["saldo_actual"],
        coincidencias_efectivo=tuple(
            datos["coincidencias_efectivo"]
        ),
    )


def _agregar_errores(formulario, error):
    for mensaje in error.messages:
        formulario.add_error(None, mensaje)


def _contexto_captura(formulario):
    sectores = list(
        Sector.objects
        .order_by("nombre")
        .values("id", "ciudad_id", "nombre", "codigo_sector")
    )

    return {
        "form": formulario,
        "sectores": sectores,
    }


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def pago_manual_captura(request):

    validar_permiso_pago_manual(request.user)

    if request.method == "POST":
        formulario = PagoManualForm(request.POST)

        if formulario.is_valid():
            datos = formulario.cleaned_data

            try:
                preparado = preparar_pago_manual(
                    usuario=request.user,
                    sector_id=datos["sector"].pk,
                    fecha_pago=datos["fecha_pago"],
                    forma_pago=datos["forma_pago"],
                    importe_pagado=datos["importe_pagado"],
                    referencia_pago=datos["referencia_pago"],
                    observaciones=datos["observaciones"],
                )

            except ValidationError as error:
                _agregar_errores(formulario, error)

            else:
                clave = uuid4()

                _guardar_preparado(
                    request,
                    clave,
                    preparado,
                )

                return redirect(
                    "web:pago_manual_confirmacion",
                    clave=clave,
                )

    else:
        formulario = PagoManualForm()

    return render(
        request,
        "web/pago_manual_captura.html",
        _contexto_captura(formulario),
    )


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def pago_manual_confirmacion(request, clave):

    validar_permiso_pago_manual(request.user)

    existente = Pago.objects.filter(
        clave_idempotencia=clave,
        registrado_por=request.user,
        forma_pago__isnull=False,
    ).first()

    if existente:

        _eliminar_preparado(request, clave)

        return redirect(
            "web:pago_manual_resultado",
            clave=clave,
        )

    preparado = _recuperar_preparado(
        request,
        clave,
    )

    if preparado is None:

        messages.warning(
            request,
            "La preparación del pago ya no está "
            "disponible. Capture nuevamente los datos.",
        )

        return redirect(
            "web:pago_manual_captura"
        )

    sector = get_object_or_404(
        Sector.objects.select_related("ciudad"),
        pk=preparado.sector_id,
    )

    requiere_efectivo = bool(
        preparado.coincidencias_efectivo
    )

    if request.method == "POST":

        token = request.POST.get(
            "token_confirmacion",
            "",
        )

        if not _validar_token_confirmacion(
            token,
            preparado,
            request.user,
            clave,
        ):

            messages.warning(
                request,
                "La confirmación ha expirado o ya no "
                "corresponde a las condiciones actuales. "
                "Revise nuevamente los datos del pago.",
            )

            return redirect(
                "web:pago_manual_confirmacion",
                clave=clave,
            )

        formulario = ConfirmacionPagoManualForm(
            request.POST,
            requiere_confirmacion_efectivo=(
                requiere_efectivo
            ),
        )

        if formulario.is_valid():

            try:

                registrar_pago_manual(
                    usuario=request.user,
                    preparado=preparado,
                    clave_idempotencia=clave,
                    pago_confirmado=(
                        formulario.cleaned_data[
                            "pago_confirmado"
                        ]
                    ),
                    confirmar_coincidencia_efectivo=(
                        formulario.cleaned_data.get(
                            "confirmar_coincidencia_efectivo",
                            False,
                        )
                    ),
                )

            except (
                CoincidenciaEfectivoError,
                ConfirmacionPagoError,
            ) as error:

                try:

                    actualizado = preparar_pago_manual(
                        usuario=request.user,
                        sector_id=preparado.sector_id,
                        fecha_pago=preparado.fecha_pago,
                        forma_pago=preparado.forma_pago,
                        importe_pagado=preparado.importe_pagado,
                        referencia_pago=preparado.referencia_pago,
                        observaciones=preparado.observaciones,
                    )

                except ValidationError as error_actual:

                    _eliminar_preparado(
                        request,
                        clave,
                    )

                    messages.error(
                        request,
                        " ".join(error_actual.messages),
                    )

                    return redirect(
                        "web:pago_manual_captura"
                    )

                _guardar_preparado(
                    request,
                    clave,
                    actualizado,
                )

                messages.warning(
                    request,
                    " ".join(error.messages),
                )

                return redirect(
                    "web:pago_manual_confirmacion",
                    clave=clave,
                )

            except ValidationError as error:

                _agregar_errores(
                    formulario,
                    error,
                )

            else:

                _eliminar_preparado(
                    request,
                    clave,
                )

                return redirect(
                    "web:pago_manual_resultado",
                    clave=clave,
                )

    else:

        formulario = ConfirmacionPagoManualForm(
            requiere_confirmacion_efectivo=(
                requiere_efectivo
            ),
        )

    token_confirmacion = _generar_token_confirmacion(
        preparado,
        request.user,
        clave,
    )

    return render(
        request,
        "web/pago_manual_confirmacion.html",
        {
            "form": formulario,
            "preparado": preparado,
            "sector": sector,
            "forma_pago_label": Pago.FormaPago(
                preparado.forma_pago
            ).label,
            "requiere_efectivo": requiere_efectivo,
            "token_confirmacion": token_confirmacion,
        },
    )


@login_required
@never_cache
@require_GET
def pago_manual_resultado(request, clave):

    validar_permiso_pago_manual(request.user)

    pago = get_object_or_404(
        Pago.objects.select_related(
            "sector",
            "sector__ciudad",
            "registrado_por",
        ),
        clave_idempotencia=clave,
        registrado_por=request.user,
        forma_pago__isnull=False,
    )

    saldo_disponible = obtener_creditos_disponibles(
        pago.sector_id
    )

    return render(
        request,
        "web/pago_manual_resultado.html",
        {
            "pago": pago,
            "saldo_disponible": saldo_disponible,
        },
    )

@login_required
@never_cache
@require_GET
def pagos_lista(request):

    validar_permiso_consulta_global(request.user)

    datos = request.GET.copy()

    if not datos.get("tipo_registro"):
        datos["tipo_registro"] = "REALES"

    formulario = ConsultaPagosForm(datos)

    if formulario.is_valid():

        pagos = consultar_pagos(
            filtros=formulario.cleaned_data,
        )

    else:
        pagos = Pago.objects.none()

    paginador = Paginator(pagos, 25)

    pagina = paginador.get_page(
        request.GET.get("page")
    )

    parametros = datos.copy()
    parametros.pop("page", None)

    sectores = list(
        Sector.objects
        .order_by("nombre")
        .values(
            "id",
            "ciudad_id",
            "nombre",
            "codigo_sector",
        )
    )

    return render(
        request,
        "web/pagos_lista.html",
        {
            "form": formulario,
            "pagina": pagina,
            "total_registros": paginador.count,
            "parametros": parametros.urlencode(),
            "sectores": sectores,
            "es_administrador": es_administrador(
                request.user
            ),
        },
    )

@login_required
@never_cache
@require_GET
def pago_detalle(request, pago_id):

    validar_permiso_consulta_global(request.user)

    pago = get_object_or_404(
        obtener_pagos_consulta(),
        pk=pago_id,
    )

    creditos_disponibles = (
        0
        if pago.cancelado
        else pago.creditos_disponibles
    )

    return render(
        request,
        "web/pago_detalle.html",
        {
            "pago": pago,
            "creditos_disponibles": creditos_disponibles,
            "es_administrador": es_administrador(
                request.user
            ),
        },
    )
