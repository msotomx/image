from django.db.models import (
    Case,
    CharField,
    Q,
    Value,
    When,
)

from web.models import Pago


def obtener_pagos_consulta():

    return (
        Pago.objects
        .select_related(
            "sector",
            "sector__ciudad",
            "sector__ciudad__estado",
            "registrado_por",
        )
        .annotate(
            tipo_registro=Case(
                When(
                    codigo_pago__istartswith="TEST-",
                    then=Value("PRUEBA"),
                ),
                When(
                    forma_pago__isnull=True,
                    then=Value("ANTERIOR"),
                ),
                default=Value("REAL"),
                output_field=CharField(),
            )
        )
        .order_by("-fecha_pago", "-pk")
    )


def consultar_pagos(*, filtros):

    pagos = obtener_pagos_consulta()

    tipo = filtros.get("tipo_registro") or "REALES"

    if tipo == "REALES":
        pagos = pagos.filter(
            tipo_registro="REAL",
            cancelado=False,
        )

    elif tipo == "PRUEBA":
        pagos = pagos.filter(
            tipo_registro="PRUEBA"
        )

    elif tipo == "ANTERIORES":
        pagos = pagos.filter(
            tipo_registro="ANTERIOR"
        )

    elif tipo != "TODOS":
        return pagos.none()

    ciudad = filtros.get("ciudad")
    sector = filtros.get("sector")
    fecha_desde = filtros.get("fecha_desde")
    fecha_hasta = filtros.get("fecha_hasta")
    forma_pago = filtros.get("forma_pago")
    busqueda = filtros.get("q")

    if ciudad:
        pagos = pagos.filter(
            sector__ciudad_id=ciudad.pk
        )

    if sector:
        pagos = pagos.filter(
            sector_id=sector.pk
        )

    if fecha_desde:
        pagos = pagos.filter(
            fecha_pago__date__gte=fecha_desde
        )

    if fecha_hasta:
        pagos = pagos.filter(
            fecha_pago__date__lte=fecha_hasta
        )

    if forma_pago:
        pagos = pagos.filter(
            forma_pago=forma_pago
        )

    if busqueda:
        pagos = pagos.filter(
            Q(codigo_pago__icontains=busqueda)
            | Q(referencia_pago__icontains=busqueda)
        )

    return pagos
