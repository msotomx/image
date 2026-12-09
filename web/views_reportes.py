from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.views.decorators.cache import never_cache

from web.forms_reportes import (
    ReporteFiltroForm,
)

from web.services.consulta_reportes import (
    consultar_reporte_pagos_sector,
)

from web.services.permisos_reportes import (
    REPORTE_PAGOS_SECTOR,
    REPORTE_CONSUMO_SECTOR,
    REPORTE_CONSUMO_UNIDAD,
    obtener_ambito_reportes,
)

from web.services.coordinador_reportes import (
    generar_reporte_creditos_sector,
    generar_reporte_creditos_unidad,
)
from web.services.exportacion_reportes import (
    exportar_reporte_pagos_sector,
    exportar_reporte_creditos_sector,
    exportar_reporte_creditos_unidad,
)

CATALOGO_REPORTES = (
    {
        "codigo": REPORTE_PAGOS_SECTOR,
        "titulo": "Pagos recibidos por Sector",
        "descripcion": (
            "Consulta de pagos recibidos y créditos "
            "adquiridos por periodo."
        ),
        "url_name": "web:reporte_pagos_sector",
    },
    {
        "codigo": REPORTE_CONSUMO_SECTOR,
        "titulo": "Control de créditos por Sector",
        "descripcion": (
            "Consulta el balance de créditos por periodo, "
            "su distribución por Unidad de Venta "
            "y el detalle diario de consumo."
        ),
        "url_name": "web:reporte_consumo_sector",
    },
    {
        "codigo": REPORTE_CONSUMO_UNIDAD,
        "titulo": "Control de créditos por Unidad de Venta",
        "descripcion": (
            "Consulta los movimientos diarios de créditos, "
            "consumos, reservas y liberaciones "
            "por Unidad de Venta."
        ),
        "url_name": "web:reporte_consumo_unidad",
    },
)


@login_required
@never_cache
def reportes_inicio(request):

    ambito = obtener_ambito_reportes(
        request.user
    )

    reportes = [
        reporte
        for reporte in CATALOGO_REPORTES
        if ambito.permite_reporte(
            reporte["codigo"]
        )
    ]

    return render(
        request,
        "web/reportes/inicio.html",
        {
            "ambito": ambito,
            "reportes": reportes,
        },
    )

@login_required
@never_cache
def reporte_pagos_sector(request):

    datos_filtros = request.GET.copy()

    if not datos_filtros.get("periodo"):

        datos_filtros["periodo"] = "MES"

    formulario = ReporteFiltroForm(
        datos_filtros,
        usuario=request.user,
        reporte=REPORTE_PAGOS_SECTOR,
    )

    resultado = None

    filtros = {}

    if formulario.is_valid():

        filtros = formulario.cleaned_data

        resultado = consultar_reporte_pagos_sector(
            usuario=request.user,
            filtros=filtros,
        )

        # ======================================
        # EXPORTACION EXCEL
        # ======================================

        if request.GET.get("formato") == "excel":

            return exportar_reporte_pagos_sector(
                resultado=resultado,
                filtros=filtros,
            )

    context = {
        "titulo_reporte": (
            "Pagos recibidos por Sector"
        ),
        "formulario": formulario,
        "resultado": resultado,
        "filtros": filtros,
        "ambito": formulario.ambito,
    }

    return render(
        request,
        "web/reportes/pagos_sector.html",
        context,
    )

@login_required
@never_cache
def reporte_consumo_sector(request):

    datos = request.GET.copy()

    if not datos.get("periodo"):
        datos["periodo"] = "MES"

    formulario = ReporteFiltroForm(
        datos,
        usuario=request.user,
        reporte=REPORTE_CONSUMO_SECTOR,
    )

    resultado = None
    balance_periodo = None
    conciliacion = None
    fecha_generacion = None
    filtros = {}

    if formulario.is_valid():

        filtros = formulario.cleaned_data

        reporte = generar_reporte_creditos_sector(
            usuario=request.user,
            filtros=filtros,
        )

        # ======================================
        # EXPORTACION EXCEL
        # ======================================

        if request.GET.get("formato") == "excel":

            return exportar_reporte_creditos_sector(
                reporte=reporte,
                filtros=filtros,
            )

        resultado = reporte["resultado"]

        balance_periodo = reporte["balance_periodo"]

        conciliacion = reporte["conciliacion"]

        fecha_generacion = reporte["fecha_generacion"]

    return render(
        request,
        "web/reportes/consumo_sector.html",
        {
            "titulo_reporte": (
                "Control de créditos por Sector"
            ),
            "formulario": formulario,
            "resultado": resultado,
            "balance_periodo": balance_periodo,
            "conciliacion": conciliacion,
            "fecha_generacion": fecha_generacion,
            "filtros": filtros,
            "ambito": formulario.ambito,
        },
    )

@login_required
@never_cache
def reporte_consumo_unidad(request):

    datos = request.GET.copy()

    if not datos.get("periodo"):
        datos["periodo"] = "MES"

    formulario = ReporteFiltroForm(
        datos if request.GET else None,
        usuario=request.user,
        reporte=REPORTE_CONSUMO_UNIDAD,
    )

    if (
        not request.GET
        and formulario.ambito.unidad_venta_id
    ):

        formulario = ReporteFiltroForm(
            datos,
            usuario=request.user,
            reporte=REPORTE_CONSUMO_UNIDAD,
        )

    resultado = None
    fecha_generacion = None
    filtros = {}

    if formulario.is_bound and formulario.is_valid():

        filtros = formulario.cleaned_data

        reporte = generar_reporte_creditos_unidad(
            usuario=request.user,
            filtros=filtros,
        )

        # ======================================
        # EXPORTACION EXCEL
        # ======================================

        if request.GET.get("formato") == "excel":

            return exportar_reporte_creditos_unidad(
                reporte=reporte,
                filtros=filtros,
            )

        # ======================================
        # REPORTE EN PANTALLA
        # ======================================

        resultado = reporte["resultado"]

        fecha_generacion = reporte["fecha_generacion"]

    return render(
        request,
        "web/reportes/consumo_unidad.html",
        {
            "titulo_reporte": (
                "Control de créditos por Unidad de Venta"
            ),
            "formulario": formulario,
            "resultado": resultado,
            "fecha_generacion": fecha_generacion,
            "filtros": filtros,
            "ambito": formulario.ambito,
        },
    )
