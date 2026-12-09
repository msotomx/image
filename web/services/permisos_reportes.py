from dataclasses import dataclass

from django.core.exceptions import PermissionDenied

from web.models import Ciudad, Sector, UnidadVenta

from web.services.permisos import (
    es_usuario_activo,
    puede_consultar_globalmente,
)


REPORTE_PAGOS_SECTOR = "PAGOS_SECTOR"
REPORTE_CONSUMO_SECTOR = "CONSUMO_SECTOR"
REPORTE_CONSUMO_UNIDAD = "CONSUMO_UNIDAD"


REPORTES_DISPONIBLES = (
    REPORTE_PAGOS_SECTOR,
    REPORTE_CONSUMO_SECTOR,
    REPORTE_CONSUMO_UNIDAD,
)


@dataclass(frozen=True)
class AmbitoReportes:

    perfil: str

    ciudad_id: int | None = None
    sector_id: int | None = None
    unidad_venta_id: int | None = None

    @property
    def es_global(self):

        return self.perfil == "GLOBAL"

    def permite_reporte(self, reporte):

        if reporte not in REPORTES_DISPONIBLES:
            return False

        if self.perfil in ("GLOBAL", "SECTOR"):
            return True

        if self.perfil == "UNIDAD_VENTA":
            return reporte == REPORTE_CONSUMO_UNIDAD

        return False


def obtener_ambito_reportes(usuario):

    if not es_usuario_activo(usuario):

        raise PermissionDenied(
            "No tiene autorización para consultar reportes."
        )

    if puede_consultar_globalmente(usuario):

        return AmbitoReportes(
            perfil="GLOBAL",
        )

    if usuario.is_staff or usuario.is_superuser:

        raise PermissionDenied(
            "El perfil del usuario no está autorizado."
        )

    sector = (
        Sector.objects
        .filter(usuario_id=usuario.pk)
        .first()
    )

    unidad_venta = (
        UnidadVenta.objects
        .filter(usuario_id=usuario.pk)
        .select_related("sector")
        .first()
    )

    if sector is not None and unidad_venta is not None:

        raise PermissionDenied(
            "El usuario tiene una asignación comercial "
            "ambigua."
        )

    if sector is not None:

        return AmbitoReportes(
            perfil="SECTOR",
            ciudad_id=sector.ciudad_id,
            sector_id=sector.pk,
        )

    if unidad_venta is not None:

        return AmbitoReportes(
            perfil="UNIDAD_VENTA",
            ciudad_id=unidad_venta.sector.ciudad_id,
            sector_id=unidad_venta.sector_id,
            unidad_venta_id=unidad_venta.pk,
        )

    raise PermissionDenied(
        "El usuario no tiene una asignación comercial."
    )


def validar_permiso_reporte(*, usuario, reporte):

    ambito = obtener_ambito_reportes(usuario)

    if not ambito.permite_reporte(reporte):

        raise PermissionDenied(
            "No tiene autorización para consultar "
            "este reporte."
        )

    return ambito


def obtener_ciudades_reportes(*, ambito):

    ciudades = (
        Ciudad.objects
        .select_related("estado")
        .order_by("nombre", "pk")
    )

    if ambito.es_global:
        return ciudades

    return ciudades.filter(
        pk=ambito.ciudad_id
    )


def obtener_sectores_reportes(*, ambito):

    sectores = (
        Sector.objects
        .select_related(
            "ciudad",
            "ciudad__estado",
        )
        .order_by(
            "ciudad__nombre",
            "nombre",
            "pk",
        )
    )

    if ambito.es_global:
        return sectores

    return sectores.filter(
        pk=ambito.sector_id
    )


def obtener_unidades_venta_reportes(*, ambito):

    unidades = (
        UnidadVenta.objects
        .select_related(
            "sector",
            "sector__ciudad",
        )
        .order_by(
            "sector__ciudad__nombre",
            "sector__nombre",
            "nombre",
            "pk",
        )
    )

    if ambito.es_global:
        return unidades

    if ambito.perfil == "SECTOR":

        return unidades.filter(
            sector_id=ambito.sector_id
        )

    if ambito.perfil == "UNIDAD_VENTA":

        return unidades.filter(
            pk=ambito.unidad_venta_id
        )

    return unidades.none()

def restringir_pagos_reportes(*, pagos, ambito):

    if ambito.es_global:
        return pagos

    if ambito.perfil == "SECTOR":

        return pagos.filter(
            sector_id=ambito.sector_id
        )

    raise PermissionDenied(
        "No tiene autorización para consultar pagos."
    )


def restringir_paquetes_reportes(*, paquetes, ambito):

    if ambito.es_global:
        return paquetes

    if ambito.perfil == "SECTOR":

        return paquetes.filter(
            unidad_venta__sector_id=ambito.sector_id
        )

    if ambito.perfil == "UNIDAD_VENTA":

        return paquetes.filter(
            unidad_venta_id=ambito.unidad_venta_id
        )

    raise PermissionDenied(
        "No tiene autorización para consultar "
        "el consumo de créditos."
    )
