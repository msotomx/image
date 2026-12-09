from datetime import datetime
from io import BytesIO

from django.http import HttpResponse
from django.utils import timezone

from openpyxl import Workbook
from openpyxl.styles import (
    Alignment,
    Border,
    Font,
    PatternFill,
    Side,
)
from openpyxl.utils import get_column_letter


# ==============================================
# CONFIGURACION GENERAL
# ==============================================

COLOR_PRINCIPAL = "17365D"
COLOR_SECUNDARIO = "DCE6F1"
COLOR_BLANCO = "FFFFFF"
COLOR_TEXTO = "243447"
COLOR_BORDE = "D9E2F3"
COLOR_ALTERNO = "F5F8FC"
COLOR_ADVERTENCIA = "FFF2CC"

FORMATO_ENTERO = "#,##0"
FORMATO_MONEDA = '"$"#,##0.00'
FORMATO_FECHA = "dd/mm/yyyy"
FORMATO_FECHA_HORA = "dd/mm/yyyy hh:mm"

CONTENT_TYPE_EXCEL = (
    "application/vnd.openxmlformats-officedocument."
    "spreadsheetml.sheet"
)


# ==============================================
# LIBRO DE TRABAJO
# ==============================================

def crear_libro_excel(*, titulo):

    libro = Workbook()

    libro.properties.creator = "IMAGE ENGINE"
    libro.properties.title = titulo
    libro.properties.subject = "Reportes IMAGE ENGINE"

    return libro


# ==============================================
# ESCRITURA SEGURA DE CELDAS
# ==============================================

def escribir_celda(
    *,
    hoja,
    fila,
    columna,
    valor,
    formato=None,
):

    celda = hoja.cell(
        row=fila,
        column=columna,
    )

    if isinstance(valor, datetime):

        if timezone.is_aware(valor):

            valor = timezone.localtime(valor)

            valor = valor.replace(tzinfo=None)

    celda.value = valor

    # Los textos siempre se almacenan como texto.
    # Evita interpretar datos de usuarios como formulas.

    if isinstance(valor, str):

        celda.data_type = "s"

    if formato:

        celda.number_format = formato

    celda.font = Font(
        name="Calibri",
        size=11,
        color=COLOR_TEXTO,
    )

    celda.alignment = Alignment(
        vertical="center",
    )

    return celda


# ==============================================
# ENCABEZADO INSTITUCIONAL
# ==============================================

def escribir_titulo(
    *,
    hoja,
    titulo,
    total_columnas,
    fila=1,
):

    hoja.merge_cells(
        start_row=fila,
        start_column=1,
        end_row=fila,
        end_column=total_columnas,
    )

    celda = escribir_celda(
        hoja=hoja,
        fila=fila,
        columna=1,
        valor=titulo,
    )

    celda.font = Font(
        name="Calibri",
        size=16,
        bold=True,
        color=COLOR_BLANCO,
    )

    celda.fill = PatternFill(
        fill_type="solid",
        fgColor=COLOR_PRINCIPAL,
    )

    celda.alignment = Alignment(
        horizontal="left",
        vertical="center",
        indent=1,
    )

    hoja.row_dimensions[fila].height = 32


# ==============================================
# METADATOS DEL REPORTE
# ==============================================

def escribir_metadatos(
    *,
    hoja,
    datos,
    fila_inicio=3,
):

    fila = fila_inicio

    for etiqueta, valor in datos:

        celda = escribir_celda(
            hoja=hoja,
            fila=fila,
            columna=1,
            valor=etiqueta,
        )

        celda.font = Font(
            name="Calibri",
            size=11,
            bold=True,
            color=COLOR_TEXTO,
        )

        escribir_celda(
            hoja=hoja,
            fila=fila,
            columna=2,
            valor=valor,
        )

        fila += 1

    return fila


# ==============================================
# ENCABEZADOS DE TABLA
# ==============================================

def escribir_encabezados(
    *,
    hoja,
    fila,
    encabezados,
):

    for columna, encabezado in enumerate(
        encabezados,
        start=1,
    ):

        celda = escribir_celda(
            hoja=hoja,
            fila=fila,
            columna=columna,
            valor=encabezado,
        )

        celda.font = Font(
            name="Calibri",
            size=11,
            bold=True,
            color=COLOR_BLANCO,
        )

        celda.fill = PatternFill(
            fill_type="solid",
            fgColor=COLOR_PRINCIPAL,
        )

        celda.alignment = Alignment(
            horizontal="center",
            vertical="center",
            wrap_text=True,
        )

    hoja.row_dimensions[fila].height = 30


# ==============================================
# RENGLONES DE DATOS
# ==============================================

def escribir_fila(
    *,
    hoja,
    fila,
    valores,
    formatos=None,
    alterna=False,
):

    formatos = formatos or {}

    for columna, valor in enumerate(
        valores,
        start=1,
    ):

        celda = escribir_celda(
            hoja=hoja,
            fila=fila,
            columna=columna,
            valor=valor,
            formato=formatos.get(columna),
        )

        celda.border = Border(
            bottom=Side(
                style="thin",
                color=COLOR_BORDE,
            ),
        )

        if alterna:

            celda.fill = PatternFill(
                fill_type="solid",
                fgColor=COLOR_ALTERNO,
            )

    hoja.row_dimensions[fila].height = 20


# ==============================================
# RENGLONES DE TOTALES
# ==============================================

def escribir_totales(
    *,
    hoja,
    fila,
    valores,
    formatos=None,
):

    escribir_fila(
        hoja=hoja,
        fila=fila,
        valores=valores,
        formatos=formatos,
    )

    for columna in range(
        1,
        len(valores) + 1,
    ):

        celda = hoja.cell(
            row=fila,
            column=columna,
        )

        celda.font = Font(
            name="Calibri",
            size=11,
            bold=True,
            color=COLOR_TEXTO,
        )

        celda.fill = PatternFill(
            fill_type="solid",
            fgColor=COLOR_SECUNDARIO,
        )

        celda.border = Border(
            top=Side(
                style="thin",
                color=COLOR_PRINCIPAL,
            ),
        )

    hoja.row_dimensions[fila].height = 24


# ==============================================
# ADVERTENCIAS
# ==============================================

def escribir_advertencia(
    *,
    hoja,
    fila,
    mensaje,
    total_columnas,
):

    hoja.merge_cells(
        start_row=fila,
        start_column=1,
        end_row=fila,
        end_column=total_columnas,
    )

    celda = escribir_celda(
        hoja=hoja,
        fila=fila,
        columna=1,
        valor=mensaje,
    )

    celda.fill = PatternFill(
        fill_type="solid",
        fgColor=COLOR_ADVERTENCIA,
    )

    celda.font = Font(
        name="Calibri",
        size=11,
        bold=True,
        color="7F6000",
    )

    celda.alignment = Alignment(
        vertical="center",
        wrap_text=True,
    )

    hoja.row_dimensions[fila].height = 42


# ==============================================
# CONFIGURACION DE HOJA
# ==============================================

def configurar_hoja(
    *,
    hoja,
    anchos_columnas,
    fila_encabezados=None,
    ultima_fila_datos=None,
):

    hoja.sheet_view.showGridLines = False

    for columna, ancho in enumerate(
        anchos_columnas,
        start=1,
    ):

        letra = get_column_letter(columna)

        hoja.column_dimensions[letra].width = ancho

    if fila_encabezados is not None:

        hoja.freeze_panes = (
            f"A{fila_encabezados + 1}"
        )

        if (
            ultima_fila_datos is not None
            and ultima_fila_datos > fila_encabezados
        ):

            ultima_columna = get_column_letter(
                len(anchos_columnas)
            )

            hoja.auto_filter.ref = (
                f"A{fila_encabezados}:"
                f"{ultima_columna}{ultima_fila_datos}"
            )

        hoja.print_title_rows = (
            f"{fila_encabezados}:{fila_encabezados}"
        )

    hoja.page_setup.orientation = (
        hoja.ORIENTATION_LANDSCAPE
    )

    hoja.page_setup.paperSize = hoja.PAPERSIZE_A4

    hoja.page_setup.fitToWidth = 1
    hoja.page_setup.fitToHeight = 0

    hoja.sheet_properties.pageSetUpPr.fitToPage = True


# ==============================================
# RESPUESTA HTTP
# ==============================================

def generar_respuesta_excel(
    *,
    libro,
    nombre_archivo,
):

    with BytesIO() as archivo:

        libro.save(archivo)

        contenido = archivo.getvalue()

    respuesta = HttpResponse(
        contenido,
        content_type=CONTENT_TYPE_EXCEL,
    )

    respuesta["Content-Disposition"] = (
        f'attachment; filename="{nombre_archivo}"'
    )

    respuesta["Cache-Control"] = "private, no-store"

    respuesta["X-Content-Type-Options"] = "nosniff"

    return respuesta
