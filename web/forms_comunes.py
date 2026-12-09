from datetime import timedelta

from django import forms
from django.utils import timezone

from web.models import Ciudad, Sector


class PeriodoFiltroForm(forms.Form):

    PERIODOS = (
        ("HOY", "Hoy"),
        ("SEMANA", "Semana actual"),
        ("SEMANA_ANTERIOR", "Semana anterior"),
        ("MES", "Mes actual"),
        ("MES_ANTERIOR", "Mes anterior"),
        ("ANIO", "Año actual"),
        ("PERSONALIZADO", "Periodo personalizado"),
    )

    periodo = forms.ChoiceField(
        choices=PERIODOS,
        required=False,
        initial="MES",
        label="Periodo",
        widget=forms.Select(
            attrs={"class": "form-select"}
        ),
    )

    fecha_desde = forms.DateField(
        required=False,
        label="Fecha desde",
        input_formats=["%Y-%m-%d"],
        widget=forms.DateInput(
            format="%Y-%m-%d",
            attrs={
                "class": "form-control",
                "type": "date",
            },
        ),
    )

    fecha_hasta = forms.DateField(
        required=False,
        label="Fecha hasta",
        input_formats=["%Y-%m-%d"],
        widget=forms.DateInput(
            format="%Y-%m-%d",
            attrs={
                "class": "form-control",
                "type": "date",
            },
        ),
    )

    def clean(self):

        cleaned_data = super().clean()

        periodo = (
            cleaned_data.get("periodo")
            or "MES"
        )

        cleaned_data["periodo"] = periodo

        hoy = timezone.localdate()

        if periodo == "HOY":

            fecha_desde = hoy
            fecha_hasta = hoy

        elif periodo == "SEMANA":

            fecha_desde = (
                hoy - timedelta(days=hoy.weekday())
            )

            fecha_hasta = (
                fecha_desde + timedelta(days=6)
            )

        elif periodo == "SEMANA_ANTERIOR":

            inicio_semana_actual = (
                hoy - timedelta(days=hoy.weekday())
            )

            fecha_desde = (
                inicio_semana_actual - timedelta(days=7)
            )

            fecha_hasta = (
                inicio_semana_actual - timedelta(days=1)
            )

        elif periodo == "MES":

            fecha_desde = hoy.replace(day=1)

            if hoy.month == 12:

                siguiente_mes = hoy.replace(
                    year=hoy.year + 1,
                    month=1,
                    day=1,
                )

            else:

                siguiente_mes = hoy.replace(
                    month=hoy.month + 1,
                    day=1,
                )

            fecha_hasta = (
                siguiente_mes - timedelta(days=1)
            )

        elif periodo == "MES_ANTERIOR":

            inicio_mes_actual = hoy.replace(day=1)

            fecha_hasta = (
                inicio_mes_actual - timedelta(days=1)
            )

            fecha_desde = fecha_hasta.replace(day=1)

        elif periodo == "ANIO":

            fecha_desde = hoy.replace(
                month=1,
                day=1,
            )

            fecha_hasta = hoy.replace(
                month=12,
                day=31,
            )

        else:

            fecha_desde = cleaned_data.get(
                "fecha_desde"
            )

            fecha_hasta = cleaned_data.get(
                "fecha_hasta"
            )

            if (
                fecha_desde is None
                and "fecha_desde" not in self.errors
            ):
                self.add_error(
                    "fecha_desde",
                    "Indica la fecha inicial.",
                )

            if (
                fecha_hasta is None
                and "fecha_hasta" not in self.errors
            ):
                self.add_error(
                    "fecha_hasta",
                    "Indica la fecha final.",
                )

        if (
            fecha_desde is not None
            and fecha_hasta is not None
            and fecha_desde > fecha_hasta
        ):
            self.add_error(
                "fecha_hasta",
                "La fecha final no puede ser anterior "
                "a la inicial.",
            )

        if "fecha_desde" not in self.errors:
            cleaned_data["fecha_desde"] = fecha_desde

        if "fecha_hasta" not in self.errors:
            cleaned_data["fecha_hasta"] = fecha_hasta

        return cleaned_data


class CiudadSectorPeriodoFiltroForm(PeriodoFiltroForm):

    ciudad = forms.ModelChoiceField(
        queryset=Ciudad.objects.none(),
        required=False,
        label="Ciudad",
        empty_label="Todas las ciudades",
        widget=forms.Select(
            attrs={"class": "form-select"}
        ),
    )

    sector = forms.ModelChoiceField(
        queryset=Sector.objects.none(),
        required=False,
        label="Sector",
        empty_label="Todos los sectores",
        widget=forms.Select(
            attrs={"class": "form-select"}
        ),
    )

    field_order = (
        "ciudad",
        "sector",
        "periodo",
        "fecha_desde",
        "fecha_hasta",
    )

    def clean(self):

        cleaned_data = super().clean()

        ciudad = cleaned_data.get("ciudad")
        sector = cleaned_data.get("sector")

        if (
            ciudad is not None
            and sector is not None
            and sector.ciudad_id != ciudad.pk
        ):
            self.add_error(
                "sector",
                "El Sector no pertenece a la "
                "Ciudad seleccionada.",
            )

        return cleaned_data
