from django import forms
from django.utils import timezone

from web.models import Pago, UnidadVenta

from web.forms_comunes import (
    CiudadSectorPeriodoFiltroForm,
)

from web.services.permisos_reportes import (
    REPORTE_PAGOS_SECTOR,
    REPORTE_CONSUMO_UNIDAD,
    validar_permiso_reporte,
    obtener_ciudades_reportes,
    obtener_sectores_reportes,
    obtener_unidades_venta_reportes,
)


class ReporteFiltroForm(
    CiudadSectorPeriodoFiltroForm
):

    unidad_venta = forms.ModelChoiceField(
        queryset=UnidadVenta.objects.none(),
        required=False,
        label="Unidad de Venta",
        empty_label="Todas las unidades de venta",
        widget=forms.Select(
            attrs={"class": "form-select"}
        ),
    )
    forma_pago = forms.ChoiceField(
        choices=[
            ("", "Todas las formas de pago"),
            *Pago.FormaPago.choices,
        ],
        required=False,
        label="Forma de pago",
        widget=forms.Select(
            attrs={"class": "form-select"}
        ),
    )

    field_order = (
        "ciudad",
        "sector",
        "unidad_venta",
        "periodo",
        "fecha_desde",
        "fecha_hasta",
        "forma_pago",
    )

    def __init__(
        self,
        *args,
        usuario,
        reporte,
        **kwargs,
    ):

        super().__init__(*args, **kwargs)

        self.reporte = reporte

        self.ambito = validar_permiso_reporte(
            usuario=usuario,
            reporte=reporte,
        )

        self.fields["ciudad"].queryset = (
            obtener_ciudades_reportes(
                ambito=self.ambito
            )
        )

        self.fields["sector"].queryset = (
            obtener_sectores_reportes(
                ambito=self.ambito
            )
        )

        self.fields["unidad_venta"].queryset = (
            obtener_unidades_venta_reportes(
                ambito=self.ambito
            )
        )

        if not self.ambito.es_global:

            self.fields["ciudad"].initial = (
                self.ambito.ciudad_id
            )

            self.fields["ciudad"].disabled = True

            self.fields["sector"].initial = (
                self.ambito.sector_id
            )

            self.fields["sector"].disabled = True

        if reporte == REPORTE_CONSUMO_UNIDAD:

            self.fields["unidad_venta"].required = True

            self.fields["unidad_venta"].empty_label = (
                "Selecciona una Unidad de Venta"
            )

            if self.ambito.perfil == "UNIDAD_VENTA":

                self.fields["unidad_venta"].initial = (
                    self.ambito.unidad_venta_id
                )

                self.fields["unidad_venta"].disabled = True

        else:

            self.fields.pop("unidad_venta")

        if reporte != REPORTE_PAGOS_SECTOR:

            self.fields.pop("forma_pago")

        # Relaciones geograficas autorizadas
        # para los filtros dependientes.

        self.relaciones_geograficas = {
            "sectores": {
                str(sector_id): str(ciudad_id)
                for sector_id, ciudad_id in (
                    self.fields["sector"]
                    .queryset
                    .values_list(
                        "pk",
                        "ciudad_id",
                    )
                )
            },
            "unidades": {},
        }

        if "unidad_venta" in self.fields:

            self.relaciones_geograficas["unidades"] = {
                str(unidad_id): {
                    "sector_id": str(sector_id),
                    "ciudad_id": str(ciudad_id),
                }
                for unidad_id, sector_id, ciudad_id in (
                    self.fields["unidad_venta"]
                    .queryset
                    .values_list(
                        "pk",
                        "sector_id",
                        "sector__ciudad_id",
                    )
                )
            }

    def clean(self):

        cleaned_data = super().clean()

        fecha_desde = cleaned_data.get("fecha_desde")

        if (
            fecha_desde
            and fecha_desde > timezone.localdate()
        ):
            self.add_error(
                "fecha_desde",
                "La fecha inicial no puede ser futura.",
            )

        ciudad = cleaned_data.get("ciudad")
        sector = cleaned_data.get("sector")

        unidad_venta = cleaned_data.get(
            "unidad_venta"
        )

        if unidad_venta is not None:

            if (
                sector is not None
                and unidad_venta.sector_id != sector.pk
            ):
                self.add_error(
                    "unidad_venta",
                    "La Unidad de Venta no pertenece "
                    "al Sector seleccionado.",
                )

            elif (
                ciudad is not None
                and unidad_venta.sector.ciudad_id != ciudad.pk
            ):
                self.add_error(
                    "unidad_venta",
                    "La Unidad de Venta no pertenece "
                    "a la Ciudad seleccionada.",
                )

        return cleaned_data
