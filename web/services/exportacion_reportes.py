from django.utils import timezone

from web.models import Pago

from web.services.exportacion_excel import (
    FORMATO_ENTERO,
    FORMATO_MONEDA,
    FORMATO_FECHA,
    FORMATO_FECHA_HORA,
    crear_libro_excel,
    escribir_titulo,
    escribir_metadatos,
    escribir_encabezados,
    escribir_fila,
    escribir_totales,
    escribir_advertencia,
    configurar_hoja,
    generar_respuesta_excel,
)


# ==============================================
# METADATOS COMUNES DE REPORTES
# ==============================================

def _obtener_metadatos_reporte(
    *,
    filtros,
    fecha_generacion,
):

    fecha_desde = filtros.get("fecha_desde")
    fecha_hasta = filtros.get("fecha_hasta")

    ciudad = filtros.get("ciudad")
    sector = filtros.get("sector")
    unidad = filtros.get("unidad_venta")

    periodo = (
        f"{fecha_desde:%d/%m/%Y} al "
        f"{fecha_hasta:%d/%m/%Y}"
        if fecha_desde and fecha_hasta
        else "Sin periodo definido"
    )

    datos = [
        ("Periodo", periodo),
        (
            "Ciudad",
            ciudad.nombre if ciudad else "Todas",
        ),
        (
            "Sector",
            sector.nombre if sector else "Todos",
        ),
    ]

    if unidad:

        datos.append(
            ("Unidad de Venta", unidad.nombre)
        )

    datos.append(
        (
            "Fecha de generación",
            timezone.localtime(
                fecha_generacion
            ).strftime("%d/%m/%Y %H:%M:%S"),
        )
    )

    return datos


# ==============================================
# METADATOS REPORTE DE PAGOS
# ==============================================

def _obtener_metadatos_pagos(
    *,
    filtros,
    fecha_generacion,
):

    datos = _obtener_metadatos_reporte(
        filtros=filtros,
        fecha_generacion=fecha_generacion,
    )

    forma_pago = filtros.get("forma_pago")

    formas_pago = dict(
        Pago.FormaPago.choices
    )

    datos.append(
        (
            "Forma de pago",
            formas_pago.get(
                forma_pago,
                "Todas",
            ),
        )
    )

    datos.append(
        (
            "Tipo de registro",
            "Pagos reales no cancelados",
        )
    )

    return datos


# ==============================================
# HOJA RESUMEN DE PAGOS
# ==============================================

def _crear_hoja_resumen_pagos(
    *,
    hoja,
    resultado,
    metadatos,
):

    hoja.title = "Resumen"

    escribir_titulo(
        hoja=hoja,
        titulo=(
            "IMAGE ENGINE | Pagos por Sector"
        ),
        total_columnas=5,
    )

    fila = escribir_metadatos(
        hoja=hoja,
        datos=metadatos,
    )

    fila += 1

    fila_encabezados = fila

    escribir_encabezados(
        hoja=hoja,
        fila=fila,
        encabezados=[
            "Ciudad",
            "Sector",
            "Número de pagos",
            "Créditos adquiridos",
            "Importe recibido",
        ],
    )

    formatos = {
        3: FORMATO_ENTERO,
        4: FORMATO_ENTERO,
        5: FORMATO_MONEDA,
    }

    fila += 1

    for indice, sector in enumerate(
        resultado["sectores"]
    ):

        totales = sector["totales"]

        escribir_fila(
            hoja=hoja,
            fila=fila,
            valores=[
                sector["ciudad_nombre"],
                sector["sector_nombre"],
                totales["total_pagos"],
                totales["creditos_adquiridos"],
                totales["importe_recibido"],
            ],
            formatos=formatos,
            alterna=indice % 2 == 1,
        )

        fila += 1

    ultima_fila_datos = fila - 1

    totales = resultado["totales"]

    escribir_totales(
        hoja=hoja,
        fila=fila,
        valores=[
            "TOTAL GENERAL",
            (
                f'{resultado["total_sectores"]} '
                "sectores"
            ),
            totales["total_pagos"],
            totales["creditos_adquiridos"],
            totales["importe_recibido"],
        ],
        formatos=formatos,
    )

    configurar_hoja(
        hoja=hoja,
        anchos_columnas=[
            30,
            38,
            20,
            23,
            23,
        ],
        fila_encabezados=fila_encabezados,
        ultima_fila_datos=ultima_fila_datos,
    )


# ==============================================
# HOJA DETALLE DE PAGOS
# ==============================================

def _crear_hoja_detalle_pagos(
    *,
    hoja,
    resultado,
    metadatos,
):

    escribir_titulo(
        hoja=hoja,
        titulo=(
            "IMAGE ENGINE | Detalle de pagos"
        ),
        total_columnas=8,
    )

    fila = escribir_metadatos(
        hoja=hoja,
        datos=metadatos,
    )

    fila += 1

    fila_encabezados = fila

    escribir_encabezados(
        hoja=hoja,
        fila=fila,
        encabezados=[
            "Fecha de pago",
            "Ciudad",
            "Sector",
            "Código de pago",
            "Forma de pago",
            "Referencia",
            "Créditos adquiridos",
            "Importe recibido",
        ],
    )

    formatos = {
        1: FORMATO_FECHA_HORA,
        7: FORMATO_ENTERO,
        8: FORMATO_MONEDA,
    }

    fila += 1

    indice = 0

    for sector in resultado["sectores"]:

        for pago in sector["pagos"]:

            escribir_fila(
                hoja=hoja,
                fila=fila,
                valores=[
                    pago.fecha_pago,
                    sector["ciudad_nombre"],
                    sector["sector_nombre"],
                    pago.codigo_pago,
                    pago.get_forma_pago_display(),
                    pago.referencia_pago or "",
                    pago.paquetes_pagados,
                    pago.importe_pagado,
                ],
                formatos=formatos,
                alterna=indice % 2 == 1,
            )

            fila += 1
            indice += 1

    ultima_fila_datos = fila - 1

    totales = resultado["totales"]

    escribir_totales(
        hoja=hoja,
        fila=fila,
        valores=[
            "TOTAL GENERAL",
            None,
            None,
            None,
            None,
            f'{totales["total_pagos"]} pagos',
            totales["creditos_adquiridos"],
            totales["importe_recibido"],
        ],
        formatos=formatos,
    )

    configurar_hoja(
        hoja=hoja,
        anchos_columnas=[
            24,
            30,
            35,
            30,
            22,
            35,
            23,
            23,
        ],
        fila_encabezados=fila_encabezados,
        ultima_fila_datos=ultima_fila_datos,
    )

# ==============================================
# FUNCIONES COMUNES DE REPORTES FINANCIEROS
# ==============================================

def _texto_estado(valor):

    if valor is None:
        return "N/D"

    return "Sí" if valor else "No"


def _formatos_enteros(desde, hasta):

    return {
        columna: FORMATO_ENTERO
        for columna in range(desde, hasta + 1)
    }


def _iniciar_hoja_financiera(
    *,
    hoja,
    titulo,
    metadatos,
    encabezados,
    advertencias=None,
):

    total_columnas = len(encabezados)

    escribir_titulo(
        hoja=hoja,
        titulo=titulo,
        total_columnas=total_columnas,
    )

    fila = escribir_metadatos(
        hoja=hoja,
        datos=metadatos,
    )

    fila += 1

    for mensaje in advertencias or []:

        escribir_advertencia(
            hoja=hoja,
            fila=fila,
            mensaje=mensaje,
            total_columnas=total_columnas,
        )

        fila += 1

    fila += 1

    escribir_encabezados(
        hoja=hoja,
        fila=fila,
        encabezados=encabezados,
    )

    return fila


def _obtener_metadatos_creditos_sector(
    *,
    reporte,
    filtros,
):

    balance_periodo = reporte["balance_periodo"]

    datos = _obtener_metadatos_reporte(
        filtros=filtros,
        fecha_generacion=reporte["fecha_generacion"],
    )

    datos.extend([
        (
            "Fecha de corte",
            timezone.localtime(
                balance_periodo["corte_final"]
            ).strftime("%d/%m/%Y %H:%M:%S"),
        ),
        (
            "Periodo en curso",
            _texto_estado(
                balance_periodo["periodo_en_curso"]
            ),
        ),
        (
            "Origen de créditos",
            "Todos los orígenes",
        ),
    ])

    return datos

# ==============================================
# ADVERTENCIAS FINANCIERAS
# ==============================================

def _obtener_advertencias_balance(
    balance_periodo,
):

    advertencias = []

    balance = balance_periodo["balance"]

    if not balance["balance_exacto"]:

        advertencias.append(
            "Información histórica incompleta. "
            "Las celdas vacías representan valores "
            "desconocidos, no valores iguales a cero. "
            "Los rangos son estimados."
        )

    if balance_periodo["sectores_sin_atribucion_valida"]:

        advertencias.append(
            "Existen inconsistencias de atribución "
            "operativa. Los créditos afectados se "
            "incluyen en el Sector propietario del "
            "pago y se presentan por separado."
        )

    return advertencias


def _obtener_advertencias_consumo(
    resultado,
):

    advertencias = []

    if resultado["consumidos_sin_fecha"]:

        advertencias.append(
            f'{resultado["consumidos_sin_fecha"]} '
            "créditos consumidos sin fecha de cierre. "
            "No se incluyen en el consumo del periodo."
        )

    if resultado["creditos_sin_atribucion_operativa"]:

        advertencias.append(
            f'{resultado["creditos_sin_atribucion_operativa"]} '
            "créditos sin atribución operativa válida. "
            "Se incluyen en los totales financieros "
            "del Sector propietario del pago."
        )

    return advertencias


def _obtener_advertencias_conciliacion(
    conciliacion,
):

    if conciliacion["conciliado"]:
        return []

    return [
        "Se detectaron incidencias en los créditos. "
        "Los balances requieren revisión. "
        "No se realizaron modificaciones automáticas."
    ]

# ==============================================
# CREDITOS SECTOR - HOJA RESUMEN
# ==============================================

def _crear_hoja_resumen_creditos_sector(
    *,
    hoja,
    reporte,
    metadatos,
):

    hoja.title = "Resumen"

    balance_periodo = reporte["balance_periodo"]

    balance = balance_periodo["balance"]

    resultado = reporte["resultado"]

    conciliacion = reporte["conciliacion"]

    advertencias = (
        _obtener_advertencias_balance(balance_periodo)
        + _obtener_advertencias_consumo(resultado)
        + _obtener_advertencias_conciliacion(conciliacion)
    )

    fila_encabezados = _iniciar_hoja_financiera(
        hoja=hoja,
        titulo="IMAGE ENGINE | Control de créditos por Sector",
        metadatos=metadatos,
        encabezados=[
            "Indicador",
            "Valor",
            "Mínimo",
            "Máximo",
        ],
        advertencias=advertencias,
    )

    indicadores = [
        (
            "Créditos disponibles previos",
            balance["creditos_disponibles_previos"],
            balance["disponibles_previos_minimo"],
            balance["disponibles_previos_maximo"],
        ),
        (
            "Créditos pagados",
            balance["creditos_pagados"],
            None,
            None,
        ),
        (
            "Créditos consumidos",
            balance["creditos_consumidos"],
            None,
            None,
        ),
        (
            "Reservas iniciales",
            balance["creditos_reservados_iniciales"],
            None,
            None,
        ),
        (
            "Reservas finales",
            balance["creditos_reservados_finales"],
            None,
            None,
        ),
        (
            "Reservas netas",
            balance["creditos_reservados"],
            None,
            None,
        ),
        (
            "Créditos disponibles finales",
            balance["creditos_disponibles_finales"],
            balance["disponibles_finales_minimo"],
            balance["disponibles_finales_maximo"],
        ),
        (
            "Balance histórico exacto",
            _texto_estado(balance["balance_exacto"]),
            None,
            None,
        ),
        (
            "Sectores con incertidumbre",
            balance_periodo["sectores_con_incertidumbre"],
            None,
            None,
        ),
        (
            "Movimientos inciertos al inicio",
            balance["inciertos_inicio"],
            None,
            None,
        ),
        (
            "Movimientos inciertos al final",
            balance["inciertos_fin"],
            None,
            None,
        ),
        (
            "Consumidos sin fecha en balance",
            balance["consumidos_sin_fecha"],
            None,
            None,
        ),
        (
            "Consumo con fecha identificada",
            resultado["total_creditos"],
            None,
            None,
        ),
        (
            "Sectores con consumo",
            resultado["total_sectores"],
            None,
            None,
        ),
        (
            "Unidades de Venta con consumo",
            resultado["total_unidades"],
            None,
            None,
        ),
        (
            "Consumidos sin fecha en ámbito consultado",
            resultado["consumidos_sin_fecha"],
            None,
            None,
        ),
        (
            "Consumos sin atribución operativa",
            resultado["creditos_sin_atribucion_operativa"],
            None,
            None,
        ),
        (
            "Sectores sin atribución válida",
            balance_periodo["sectores_sin_atribucion_valida"],
            None,
            None,
        ),
        (
            "Conciliación actual correcta",
            _texto_estado(conciliacion["conciliado"]),
            None,
            None,
        ),
    ]

    fila = fila_encabezados + 1

    formatos = _formatos_enteros(2, 4)

    for indice, valores in enumerate(indicadores):

        if valores[0] == "Créditos disponibles finales":

            escribir_totales(
                hoja=hoja,
                fila=fila,
                valores=valores,
                formatos=formatos,
            )

        else:

            escribir_fila(
                hoja=hoja,
                fila=fila,
                valores=valores,
                formatos=formatos,
                alterna=indice % 2 == 1,
            )

        fila += 1

    fila += 1

    notas = [
        (
            "Saldo final = disponibles previos + pagados "
            "- consumidos - reservas netas."
        ),
        (
            "Reservas netas = reservas finales "
            "- reservas iniciales."
        ),
        (
            "Una reserva neta negativa representa "
            "una disminución de reservas."
        ),
        (
            "La conciliación corresponde al estado actual "
            "de los registros, no al periodo histórico."
        ),
    ]

    for nota in notas:

        escribir_advertencia(
            hoja=hoja,
            fila=fila,
            mensaje=nota,
            total_columnas=4,
        )

        fila += 1

    configurar_hoja(
        hoja=hoja,
        anchos_columnas=[55, 35, 20, 20],
        fila_encabezados=fila_encabezados,
    )

# ==============================================
# CREDITOS SECTOR - HOJA BALANCE
# ==============================================

def _valores_balance_sector(balance):

    return [
        balance["creditos_disponibles_previos"],
        balance["creditos_pagados"],
        balance["creditos_consumidos"],
        balance["creditos_reservados_iniciales"],
        balance["creditos_reservados_finales"],
        balance["creditos_reservados"],
        balance["creditos_disponibles_finales"],
        _texto_estado(balance["balance_exacto"]),
        balance["disponibles_previos_minimo"],
        balance["disponibles_previos_maximo"],
        balance["disponibles_finales_minimo"],
        balance["disponibles_finales_maximo"],
        balance["inciertos_inicio"],
        balance["inciertos_fin"],
        balance["consumidos_sin_fecha"],
    ]


def _crear_hoja_balance_creditos_sector(
    *,
    hoja,
    balance_periodo,
    metadatos,
):

    fila_encabezados = _iniciar_hoja_financiera(
        hoja=hoja,
        titulo="IMAGE ENGINE | Balance por Sector",
        metadatos=metadatos,
        encabezados=[
            "Ciudad",
            "Sector",
            "Disponibles previos",
            "Pagados",
            "Consumidos",
            "Reservas iniciales",
            "Reservas finales",
            "Reservas netas",
            "Disponibles finales",
            "Balance exacto",
            "Previos mínimo",
            "Previos máximo",
            "Finales mínimo",
            "Finales máximo",
            "Inciertos al inicio",
            "Inciertos al final",
            "Consumidos sin fecha",
        ],
        advertencias=_obtener_advertencias_balance(
            balance_periodo
        ),
    )

    formatos = {
        **_formatos_enteros(3, 9),
        **_formatos_enteros(11, 17),
    }

    fila = fila_encabezados + 1

    for indice, sector in enumerate(
        balance_periodo["sectores"]
    ):

        escribir_fila(
            hoja=hoja,
            fila=fila,
            valores=[
                sector["ciudad_nombre"],
                sector["sector_nombre"],
                *_valores_balance_sector(
                    sector["balance"]
                ),
            ],
            formatos=formatos,
            alterna=indice % 2 == 1,
        )

        fila += 1

    ultima_fila_datos = fila - 1

    escribir_totales(
        hoja=hoja,
        fila=fila,
        valores=[
            "TOTAL GENERAL",
            None,
            *_valores_balance_sector(
                balance_periodo["balance"]
            ),
        ],
        formatos=formatos,
    )

    configurar_hoja(
        hoja=hoja,
        anchos_columnas=[
            28, 38, 23, 16, 18,
            22, 22, 20, 23, 18,
            20, 20, 20, 20, 20,
            20, 23,
        ],
        fila_encabezados=fila_encabezados,
        ultima_fila_datos=ultima_fila_datos,
    )

# ==============================================
# CREDITOS SECTOR - HOJA CONSUMO DIARIO
# ==============================================

def _crear_hoja_consumo_diario_sector(
    *,
    hoja,
    resultado,
    metadatos,
):

    fila_encabezados = _iniciar_hoja_financiera(
        hoja=hoja,
        titulo="IMAGE ENGINE | Consumo diario",
        metadatos=metadatos,
        encabezados=[
            "Fecha",
            "Ciudad",
            "Sector",
            "Unidad de Venta",
            "Atribución válida",
            "Créditos consumidos",
        ],
        advertencias=_obtener_advertencias_consumo(
            resultado
        ),
    )

    fila = fila_encabezados + 1

    indice = 0

    for sector in resultado["sectores"]:

        for dia in sector["dias"]:

            for unidad in dia["unidades"]:

                escribir_fila(
                    hoja=hoja,
                    fila=fila,
                    valores=[
                        dia["fecha"],
                        sector["ciudad_nombre"],
                        sector["sector_nombre"],
                        unidad["unidad_venta_nombre"],
                        _texto_estado(
                            unidad["atribucion_valida"]
                        ),
                        unidad["creditos_consumidos"],
                    ],
                    formatos={
                        1: FORMATO_FECHA,
                        6: FORMATO_ENTERO,
                    },
                    alterna=indice % 2 == 1,
                )

                fila += 1
                indice += 1

    ultima_fila_datos = fila - 1

    escribir_totales(
        hoja=hoja,
        fila=fila,
        valores=[
            "TOTAL GENERAL",
            None,
            None,
            None,
            None,
            resultado["total_creditos"],
        ],
        formatos={
            6: FORMATO_ENTERO,
        },
    )

    # ==========================================
    # SUBTOTALES DIARIOS POR SECTOR
    # ==========================================

    fila += 3

    escribir_titulo(
        hoja=hoja,
        fila=fila,
        titulo="Subtotales diarios por Sector",
        total_columnas=6,
    )

    fila += 1

    escribir_encabezados(
        hoja=hoja,
        fila=fila,
        encabezados=[
            "Fecha",
            "Ciudad",
            "Sector",
            "Créditos consumidos",
        ],
    )

    fila += 1

    indice = 0

    for sector in resultado["sectores"]:

        for dia in sector["dias"]:

            escribir_fila(
                hoja=hoja,
                fila=fila,
                valores=[
                    dia["fecha"],
                    sector["ciudad_nombre"],
                    sector["sector_nombre"],
                    dia["total_creditos"],
                ],
                formatos={
                    1: FORMATO_FECHA,
                    4: FORMATO_ENTERO,
                },
                alterna=indice % 2 == 1,
            )

            fila += 1
            indice += 1

    # ==========================================
    # TOTALES POR SECTOR
    # ==========================================

    fila += 2

    escribir_titulo(
        hoja=hoja,
        fila=fila,
        titulo="Totales por Sector",
        total_columnas=6,
    )

    fila += 1

    escribir_encabezados(
        hoja=hoja,
        fila=fila,
        encabezados=[
            "Ciudad",
            "Sector",
            "Unidades con consumo",
            "Días con consumo",
            "Créditos consumidos",
        ],
    )

    fila += 1

    for indice, sector in enumerate(
        resultado["sectores"]
    ):

        escribir_fila(
            hoja=hoja,
            fila=fila,
            valores=[
                sector["ciudad_nombre"],
                sector["sector_nombre"],
                sector["total_unidades"],
                sector["total_dias"],
                sector["total_creditos"],
            ],
            formatos=_formatos_enteros(3, 5),
            alterna=indice % 2 == 1,
        )

        fila += 1

    escribir_totales(
        hoja=hoja,
        fila=fila,
        valores=[
            "TOTAL GENERAL",
            None,
            resultado["total_unidades"],
            None,
            resultado["total_creditos"],
        ],
        formatos=_formatos_enteros(3, 5),
    )

    configurar_hoja(
        hoja=hoja,
        anchos_columnas=[
            30, 32, 38, 48, 24, 25,
        ],
        fila_encabezados=fila_encabezados,
        ultima_fila_datos=ultima_fila_datos,
    )

# ==============================================
# CREDITOS SECTOR - HOJA UNIDADES DE VENTA
# ==============================================

def _valores_distribucion_unidad(datos):

    return [
        datos["creditos_consumidos"],
        datos["creditos_reservados_iniciales"],
        datos["creditos_reservados_finales"],
        datos["creditos_reservados"],
    ]


def _crear_hoja_distribucion_creditos_sector(
    *,
    hoja,
    balance_periodo,
    resultado,
    metadatos,
):

    fila_encabezados = _iniciar_hoja_financiera(
        hoja=hoja,
        titulo="IMAGE ENGINE | Distribución por Unidad de Venta",
        metadatos=metadatos,
        encabezados=[
            "Ciudad",
            "Sector",
            "Unidad de Venta",
            "Estado",
            "Consumidos",
            "Reserva inicial",
            "Reserva final",
            "Reserva neta",
        ],
        advertencias=_obtener_advertencias_balance(
            balance_periodo
        ),
    )

    formatos = _formatos_enteros(5, 8)

    fila = fila_encabezados + 1

    indice = 0

    for sector in balance_periodo["sectores"]:

        for unidad in sector["unidades"]:

            escribir_fila(
                hoja=hoja,
                fila=fila,
                valores=[
                    sector["ciudad_nombre"],
                    sector["sector_nombre"],
                    unidad["unidad_venta_nombre"],
                    (
                        "Activa"
                        if unidad["activa"]
                        else "Inactiva"
                    ),
                    *_valores_distribucion_unidad(
                        unidad
                    ),
                ],
                formatos=formatos,
                alterna=indice % 2 == 1,
            )

            fila += 1
            indice += 1

        if sector["tiene_movimientos_sin_atribucion"]:

            escribir_fila(
                hoja=hoja,
                fila=fila,
                valores=[
                    sector["ciudad_nombre"],
                    sector["sector_nombre"],
                    "Sin atribución operativa válida",
                    "Inconsistencia",
                    *_valores_distribucion_unidad(
                        sector["sin_atribucion_operativa"]
                    ),
                ],
                formatos=formatos,
            )

            fila += 1
            indice += 1

    ultima_fila_datos = fila - 1

    escribir_totales(
        hoja=hoja,
        fila=fila,
        valores=[
            "TOTAL GENERAL",
            None,
            None,
            None,
            *_valores_distribucion_unidad(
                balance_periodo["balance"]
            ),
        ],
        formatos=formatos,
    )

    # ==========================================
    # TOTALES DE DISTRIBUCION POR SECTOR
    # ==========================================

    fila += 3

    escribir_titulo(
        hoja=hoja,
        fila=fila,
        titulo="Totales de distribución por Sector",
        total_columnas=8,
    )

    fila += 1

    escribir_encabezados(
        hoja=hoja,
        fila=fila,
        encabezados=[
            "Ciudad",
            "Sector",
            "Consumidos",
            "Reserva inicial",
            "Reserva final",
            "Reserva neta",
        ],
    )

    fila += 1

    for indice, sector in enumerate(
        balance_periodo["sectores"]
    ):

        escribir_fila(
            hoja=hoja,
            fila=fila,
            valores=[
                sector["ciudad_nombre"],
                sector["sector_nombre"],
                *_valores_distribucion_unidad(
                    sector["balance"]
                ),
            ],
            formatos=_formatos_enteros(3, 6),
            alterna=indice % 2 == 1,
        )

        fila += 1

    # ==========================================
    # ACUMULADO DE CONSUMOS CON FECHA CONOCIDA
    # ==========================================

    fila += 2

    escribir_titulo(
        hoja=hoja,
        fila=fila,
        titulo="Acumulado de consumos con fecha identificada",
        total_columnas=8,
    )

    fila += 1

    escribir_encabezados(
        hoja=hoja,
        fila=fila,
        encabezados=[
            "Ciudad",
            "Sector",
            "Unidad de Venta",
            "Atribución válida",
            "Créditos consumidos",
        ],
    )

    fila += 1

    indice = 0

    for sector in resultado["sectores"]:

        for unidad in sector["unidades"]:

            escribir_fila(
                hoja=hoja,
                fila=fila,
                valores=[
                    sector["ciudad_nombre"],
                    sector["sector_nombre"],
                    unidad["unidad_venta_nombre"],
                    _texto_estado(
                        unidad["atribucion_valida"]
                    ),
                    unidad["creditos_consumidos"],
                ],
                formatos={
                    5: FORMATO_ENTERO,
                },
                alterna=indice % 2 == 1,
            )

            fila += 1
            indice += 1

    escribir_totales(
        hoja=hoja,
        fila=fila,
        valores=[
            "TOTAL GENERAL",
            None,
            None,
            None,
            resultado["total_creditos"],
        ],
        formatos={
            5: FORMATO_ENTERO,
        },
    )

    configurar_hoja(
        hoja=hoja,
        anchos_columnas=[
            28, 38, 48, 24,
            23, 22, 22, 22,
        ],
        fila_encabezados=fila_encabezados,
        ultima_fila_datos=ultima_fila_datos,
    )

# ==============================================
# CREDITOS SECTOR - HOJA CONCILIACION
# ==============================================

def _crear_hoja_conciliacion_creditos_sector(
    *,
    hoja,
    conciliacion,
    metadatos,
):

    metadatos_conciliacion = [
        *metadatos,
        (
            "Alcance temporal",
            "Estado actual de los registros",
        ),
    ]

    fila_encabezados = _iniciar_hoja_financiera(
        hoja=hoja,
        titulo="IMAGE ENGINE | Conciliación de créditos",
        metadatos=metadatos_conciliacion,
        encabezados=[
            "Indicador",
            "Valor",
            "Observaciones",
            None,
        ],
        advertencias=_obtener_advertencias_conciliacion(
            conciliacion
        ),
    )

    indicadores = [
        (
            "Conciliación general correcta",
            _texto_estado(conciliacion["conciliado"]),
            None,
        ),
        (
            "Conciliación contable correcta",
            _texto_estado(
                conciliacion["conciliacion_contable"]
            ),
            None,
        ),
        (
            "Integridad histórica correcta",
            _texto_estado(
                conciliacion["integridad_historica"]
            ),
            None,
        ),
        (
            "Sectores consultados",
            conciliacion["total_sectores"],
            None,
        ),
        (
            "Total de pagos",
            conciliacion["total_pagos"],
            None,
        ),
        (
            "Pagos conciliados",
            conciliacion["pagos_conciliados"],
            None,
        ),
        (
            "Pagos con diferencias",
            conciliacion["pagos_con_diferencias"],
            None,
        ),
        (
            "Paquetes con incidencias",
            conciliacion["paquetes_con_incidencias"],
            "Registros afectados distintos",
        ),
        (
            "Créditos pagados",
            conciliacion["creditos_pagados"],
            "Saldo actual",
        ),
        (
            "Créditos consumidos",
            conciliacion["creditos_consumidos"],
            "Saldo actual",
        ),
        (
            "Créditos reservados",
            conciliacion["creditos_reservados"],
            "Saldo actual",
        ),
        (
            "Créditos disponibles",
            conciliacion["creditos_disponibles"],
            "Saldo actual",
        ),
        (
            "Tipos de incidencia detectados",
            conciliacion["total_tipos_incidencia"],
            None,
        ),
    ]

    fila = fila_encabezados + 1

    for indice, valores in enumerate(indicadores):

        escribir_fila(
            hoja=hoja,
            fila=fila,
            valores=valores,
            formatos={
                2: FORMATO_ENTERO,
            },
            alterna=indice % 2 == 1,
        )

        fila += 1

    # ==========================================
    # DETALLE DE INCIDENCIAS
    # ==========================================

    fila += 2

    escribir_titulo(
        hoja=hoja,
        fila=fila,
        titulo="Incidencias detectadas",
        total_columnas=4,
    )

    fila += 1

    escribir_encabezados(
        hoja=hoja,
        fila=fila,
        encabezados=[
            "Categoría",
            "Código",
            "Descripción",
            "Cantidad",
        ],
    )

    fila += 1

    indice = 0

    grupos = [
        (
            "Contable",
            conciliacion["incidencias_contables"],
        ),
        (
            "Histórica",
            conciliacion["incidencias_historicas"],
        ),
    ]

    for categoria, incidencias in grupos:

        for incidencia in incidencias:

            escribir_fila(
                hoja=hoja,
                fila=fila,
                valores=[
                    categoria,
                    incidencia["codigo"],
                    incidencia["descripcion"],
                    incidencia["cantidad"],
                ],
                formatos={
                    4: FORMATO_ENTERO,
                },
                alterna=indice % 2 == 1,
            )

            fila += 1
            indice += 1

    if indice == 0:

        escribir_fila(
            hoja=hoja,
            fila=fila,
            valores=[
                "Sin incidencias detectadas",
                None,
                None,
                None,
            ],
        )

        fila += 1

    fila += 2

    escribir_advertencia(
        hoja=hoja,
        fila=fila,
        mensaje=(
            "Un mismo registro puede presentar varias "
            "incidencias. Las cantidades por código "
            "no deben sumarse para determinar el número "
            "de registros afectados."
        ),
        total_columnas=4,
    )

    configurar_hoja(
        hoja=hoja,
        anchos_columnas=[
            45, 35, 85, 20,
        ],
        fila_encabezados=fila_encabezados,
    )

# ==============================================
# EXPORTAR CONTROL DE CREDITOS POR SECTOR
# ==============================================

def exportar_reporte_creditos_sector(
    *,
    reporte,
    filtros,
):

    libro = crear_libro_excel(
        titulo="Control de créditos por Sector",
    )

    metadatos = _obtener_metadatos_creditos_sector(
        reporte=reporte,
        filtros=filtros,
    )

    balance_periodo = reporte["balance_periodo"]

    resultado = reporte["resultado"]

    conciliacion = reporte["conciliacion"]

    # HOJA 1 - RESUMEN

    _crear_hoja_resumen_creditos_sector(
        hoja=libro.active,
        reporte=reporte,
        metadatos=metadatos,
    )

    # HOJA 2 - BALANCE POR SECTOR

    _crear_hoja_balance_creditos_sector(
        hoja=libro.create_sheet(
            title="Balance por Sector"
        ),
        balance_periodo=balance_periodo,
        metadatos=metadatos,
    )

    # HOJA 3 - CONSUMO DIARIO

    _crear_hoja_consumo_diario_sector(
        hoja=libro.create_sheet(
            title="Consumo diario"
        ),
        resultado=resultado,
        metadatos=metadatos,
    )

    # HOJA 4 - POR UNIDAD DE VENTA

    _crear_hoja_distribucion_creditos_sector(
        hoja=libro.create_sheet(
            title="Por Unidad de Venta"
        ),
        balance_periodo=balance_periodo,
        resultado=resultado,
        metadatos=metadatos,
    )

    # HOJA 5 - CONCILIACION

    _crear_hoja_conciliacion_creditos_sector(
        hoja=libro.create_sheet(
            title="Conciliación"
        ),
        conciliacion=conciliacion,
        metadatos=metadatos,
    )

    return generar_respuesta_excel(
        libro=libro,
        nombre_archivo="creditos_sector.xlsx",
    )

# ==============================================
# EXPORTAR REPORTE DE PAGOS POR SECTOR
# ==============================================

def exportar_reporte_pagos_sector(
    *,
    resultado,
    filtros,
    fecha_generacion=None,
):

    fecha_generacion = (
        fecha_generacion or timezone.now()
    )

    libro = crear_libro_excel(
        titulo="Pagos recibidos por Sector",
    )

    metadatos = _obtener_metadatos_pagos(
        filtros=filtros,
        fecha_generacion=fecha_generacion,
    )

    _crear_hoja_resumen_pagos(
        hoja=libro.active,
        resultado=resultado,
        metadatos=metadatos,
    )

    hoja_detalle = libro.create_sheet(
        title="Detalle de pagos",
    )

    _crear_hoja_detalle_pagos(
        hoja=hoja_detalle,
        resultado=resultado,
        metadatos=metadatos,
    )

    return generar_respuesta_excel(
        libro=libro,
        nombre_archivo="pagos_sector.xlsx",
    )

# ==============================================
# EXPORTACION - CREDITOS POR UNIDAD DE VENTA
# ==============================================

def _obtener_metadatos_creditos_unidad(
    *,
    reporte,
    filtros,
):

    resultado = reporte["resultado"]

    metadatos = _obtener_metadatos_reporte(
        filtros=filtros,
        fecha_generacion=reporte["fecha_generacion"],
    )

    metadatos.extend([
        (
            "Estado de la Unidad de Venta",
            "Activa" if resultado["activa"] else "Inactiva",
        ),
        (
            "Fecha de corte",
            timezone.localtime(
                resultado["corte_final"]
            ).strftime("%d/%m/%Y %H:%M:%S"),
        ),
        (
            "Periodo en curso",
            _texto_estado(
                resultado["periodo_en_curso"]
            ),
        ),
        (
            "Origen de créditos",
            "Todos los orígenes",
        ),
    ])

    return metadatos


def _obtener_advertencias_creditos_unidad(
    resultado,
):

    advertencias = []

    if resultado["paquetes_sin_atribucion"]:

        advertencias.append(
            "Movimientos sin atribución financiera válida. "
            f"Paquetes afectados: "
            f'{resultado["paquetes_sin_atribucion"]}. '
            "Estos paquetes se excluyen de los indicadores "
            "y del detalle operativo."
        )

    if not resultado["historial_completo"]:

        advertencias.append(
            "Información histórica incompleta. "
            f'Consumidos sin fecha: '
            f'{resultado["consumidos_sin_fecha"]}. '
            f'Liberados sin fecha: '
            f'{resultado["liberados_sin_fecha"]}. '
            "Las celdas vacías representan valores "
            "que no pueden determinarse con exactitud."
        )

    if (
        resultado["diferencia_reservas"]
        or resultado["saldo_negativo_detectado"]
    ):

        advertencias.append(
            "Se detectaron diferencias en los "
            "movimientos de créditos. "
            f'Diferencia de reservas: '
            f'{resultado["diferencia_reservas"]}. '
            "Los saldos diarios requieren revisión."
        )

    if resultado["saldo_negativo_detectado"]:

        advertencias.append(
            "Se detectó un saldo negativo de reservas."
        )

    return advertencias

def _crear_hoja_resumen_creditos_unidad(
    *,
    hoja,
    resultado,
    metadatos,
):

    hoja.title = "Resumen"

    fila_encabezados = _iniciar_hoja_financiera(
        hoja=hoja,
        titulo=(
            "IMAGE ENGINE | Control de créditos "
            "por Unidad de Venta"
        ),
        metadatos=metadatos,
        encabezados=[
            "Indicador",
            "Valor",
            "Descripción",
        ],
        advertencias=(
            _obtener_advertencias_creditos_unidad(
                resultado
            )
        ),
    )

    indicadores = [
        (
            "Créditos consumidos",
            resultado["total_creditos"],
            "Créditos consumidos durante el periodo.",
        ),
        (
            "Reservados iniciales",
            resultado["creditos_reservados_iniciales"],
            "Reservas pendientes al inicio del periodo.",
        ),
        (
            "Reservados finales",
            resultado["creditos_reservados_finales"],
            "Reservas pendientes al corte final.",
        ),
        (
            "Reservados netos",
            resultado["creditos_reservados"],
            "Reservas finales menos reservas iniciales.",
        ),
        (
            "Nuevas reservas",
            resultado["total_nuevas_reservas"],
            "Reservas generadas durante el periodo.",
        ),
        (
            "Créditos liberados",
            resultado["total_liberados"],
            "Reservas liberadas durante el periodo.",
        ),
        (
            "Días con movimientos",
            resultado["dias_con_movimientos"],
            "Fechas con movimientos identificados.",
        ),
        (
            "Días con consumo",
            resultado["dias_con_consumo"],
            "Fechas con consumo identificado.",
        ),
    ]

    fila = fila_encabezados + 1

    for indice, indicador in enumerate(indicadores):

        escribir_fila(
            hoja=hoja,
            fila=fila,
            valores=list(indicador),
            formatos={
                2: FORMATO_ENTERO,
            },
            alterna=bool(indice % 2),
        )

        fila += 1

    ultima_fila_datos = fila - 1

    fila += 1

    notas = [
        (
            "Reserva final = reserva inicial "
            "+ nuevas reservas - consumidos - liberados."
        ),
        (
            "Reservados netos = reservas finales "
            "- reservas iniciales."
        ),
        (
            "Los créditos pagados y disponibles "
            "se administran a nivel Sector."
        ),
        (
            "Las celdas vacías en indicadores numéricos "
            "representan valores desconocidos, no ceros."
        ),
    ]

    for nota in notas:

        escribir_advertencia(
            hoja=hoja,
            fila=fila,
            mensaje=nota,
            total_columnas=3,
        )

        fila += 1

    configurar_hoja(
        hoja=hoja,
        anchos_columnas=[
            45,
            38,
            75,
        ],
        fila_encabezados=fila_encabezados,
        ultima_fila_datos=ultima_fila_datos,
    )

def _crear_hoja_movimientos_creditos_unidad(
    *,
    hoja,
    resultado,
    metadatos,
):

    hoja.title = "Movimientos diarios"

    fila_encabezados = _iniciar_hoja_financiera(
        hoja=hoja,
        titulo="IMAGE ENGINE | Movimientos diarios",
        metadatos=metadatos,
        encabezados=[
            "Fecha",
            "Reserva inicial",
            "Nuevas reservas",
            "Consumidos",
            "Liberados",
            "Reserva final",
        ],
        advertencias=(
            _obtener_advertencias_creditos_unidad(
                resultado
            )
        ),
    )

    formatos = {
        1: FORMATO_FECHA,
        **_formatos_enteros(2, 6),
    }

    fila = fila_encabezados + 1

    for indice, dia in enumerate(resultado["dias"]):

        escribir_fila(
            hoja=hoja,
            fila=fila,
            valores=[
                dia["fecha"],
                dia["reservados_iniciales"],
                dia["nuevas_reservas"],
                dia["creditos_consumidos"],
                dia["creditos_liberados"],
                dia["reservados_finales"],
            ],
            formatos=formatos,
            alterna=bool(indice % 2),
        )

        fila += 1

    ultima_fila_datos = fila - 1

    # ======================================
    # TOTALES DEL PERIODO
    # ======================================

    escribir_totales(
        hoja=hoja,
        fila=fila,
        valores=[
            "TOTAL DEL PERIODO",
            resultado["creditos_reservados_iniciales"],
            resultado["total_nuevas_reservas"],
            resultado["total_creditos"],
            resultado["total_liberados"],
            resultado["creditos_reservados_finales"],
        ],
        formatos=_formatos_enteros(2, 6),
    )

    fila += 2

    # ======================================
    # PERIODO SIN MOVIMIENTOS
    # ======================================

    if not resultado["dias"]:

        if resultado["paquetes_sin_atribucion"]:

            mensaje = (
                "No se encontraron movimientos con "
                "atribución financiera válida y fecha "
                "conocida dentro del periodo seleccionado."
            )

        elif resultado["historial_completo"]:

            mensaje = (
                "No se registraron movimientos de "
                "créditos durante el periodo seleccionado."
            )

        else:

            mensaje = (
                "No se encontraron movimientos con "
                "fecha conocida dentro del periodo."
            )

        escribir_advertencia(
            hoja=hoja,
            fila=fila,
            mensaje=mensaje,
            total_columnas=6,
        )

        fila += 1

    notas = [
        (
            "Se muestran únicamente las fechas "
            "con movimientos de créditos."
        ),
        (
            "Las reservas iniciales y finales del periodo "
            "son saldos al corte, no sumas de saldos diarios."
        ),
        (
            "El detalle diario incluye únicamente "
            "movimientos con fecha conocida."
        ),
    ]

    for nota in notas:

        escribir_advertencia(
            hoja=hoja,
            fila=fila,
            mensaje=nota,
            total_columnas=6,
        )

        fila += 1

    configurar_hoja(
        hoja=hoja,
        anchos_columnas=[
            26,
            24,
            24,
            20,
            20,
            24,
        ],
        fila_encabezados=fila_encabezados,
        ultima_fila_datos=ultima_fila_datos,
    )

def _crear_hoja_integridad_creditos_unidad(
    *,
    hoja,
    resultado,
    metadatos,
):

    hoja.title = "Integridad"

    fila_encabezados = _iniciar_hoja_financiera(
        hoja=hoja,
        titulo="IMAGE ENGINE | Integridad de movimientos",
        metadatos=metadatos,
        encabezados=[
            "Indicador",
            "Valor",
            "Descripción",
        ],
        advertencias=(
            _obtener_advertencias_creditos_unidad(
                resultado
            )
        ),
    )

    indicadores = [
        (
            "Historial completo",
            _texto_estado(
                resultado["historial_completo"]
            ),
            "Integridad de las fechas de movimientos.",
        ),
        (
            "Movimientos conciliados",
            _texto_estado(
                resultado["conciliado"]
            ),
            "Correspondencia entre movimientos y reservas.",
        ),
        (
            "Atribución financiera válida",
            _texto_estado(
                resultado["atribucion_valida"]
            ),
            "Correspondencia entre paquetes y Sector del pago.",
        ),
        (
            "Consumidos sin fecha",
            resultado["consumidos_sin_fecha"],
            "Créditos consumidos sin fecha de cierre.",
        ),
        (
            "Liberados sin fecha",
            resultado["liberados_sin_fecha"],
            "Créditos liberados sin fecha de liberación.",
        ),
        (
            "Diferencia de reservas",
            resultado["diferencia_reservas"],
            "Diferencia detectada en la conciliación.",
        ),
        (
            "Saldo negativo detectado",
            _texto_estado(
                resultado["saldo_negativo_detectado"]
            ),
            "Existencia de saldos diarios negativos.",
        ),
        (
            "Paquetes sin atribución válida",
            resultado["paquetes_sin_atribucion"],
            "Paquetes excluidos por atribución incorrecta.",
        ),
    ]

    fila = fila_encabezados + 1

    for indice, indicador in enumerate(indicadores):

        escribir_fila(
            hoja=hoja,
            fila=fila,
            valores=list(indicador),
            formatos={
                2: FORMATO_ENTERO,
            },
            alterna=bool(indice % 2),
        )

        fila += 1

    ultima_fila_datos = fila - 1

    fila += 1

    if (
        resultado["historial_completo"]
        and resultado["conciliado"]
        and resultado["atribucion_valida"]
        and not resultado["saldo_negativo_detectado"]
        and resultado["diferencia_reservas"] == 0
    ):

        escribir_fila(
            hoja=hoja,
            fila=fila,
            valores=[
                "Resultado de la revisión",
                "Correcto",
                "No se detectaron inconsistencias.",
            ],
        )

    else:

        escribir_advertencia(
            hoja=hoja,
            fila=fila,
            mensaje=(
                "Los resultados requieren revisión "
                "antes de considerarse definitivos."
            ),
            total_columnas=3,
        )

    fila += 2

    notas = [
        (
            "La revisión de atribución considera los "
            "paquetes registrados antes del corte final, "
            "incluyendo movimientos anteriores al periodo."
        ),
        (
            "Los paquetes sin atribución financiera válida "
            "se excluyen de los indicadores y del detalle."
        ),
        (
            "Esta revisión corresponde exclusivamente "
            "a la Unidad de Venta consultada."
        ),
        (
            "No sustituye la conciliación financiera "
            "general de pagos y créditos por Sector."
        ),
    ]

    for nota in notas:

        escribir_advertencia(
            hoja=hoja,
            fila=fila,
            mensaje=nota,
            total_columnas=3,
        )

        fila += 1

    configurar_hoja(
        hoja=hoja,
        anchos_columnas=[
            45,
            38,
            80,
        ],
        fila_encabezados=fila_encabezados,
        ultima_fila_datos=ultima_fila_datos,
    )

def exportar_reporte_creditos_unidad(
    *,
    reporte,
    filtros,
):

    resultado = reporte["resultado"]

    metadatos = _obtener_metadatos_creditos_unidad(
        reporte=reporte,
        filtros=filtros,
    )

    libro = crear_libro_excel(
        titulo=(
            "Control de créditos por Unidad de Venta"
        ),
    )

    # ======================================
    # HOJA 1 - RESUMEN
    # ======================================

    _crear_hoja_resumen_creditos_unidad(
        hoja=libro.active,
        resultado=resultado,
        metadatos=metadatos,
    )

    # ======================================
    # HOJA 2 - MOVIMIENTOS DIARIOS
    # ======================================

    hoja_movimientos = libro.create_sheet(
        "Movimientos diarios"
    )

    _crear_hoja_movimientos_creditos_unidad(
        hoja=hoja_movimientos,
        resultado=resultado,
        metadatos=metadatos,
    )

    # ======================================
    # HOJA 3 - INTEGRIDAD
    # ======================================

    hoja_integridad = libro.create_sheet(
        "Integridad"
    )

    _crear_hoja_integridad_creditos_unidad(
        hoja=hoja_integridad,
        resultado=resultado,
        metadatos=metadatos,
    )

    return generar_respuesta_excel(
        libro=libro,
        nombre_archivo="creditos_unidad_venta.xlsx",
    )
