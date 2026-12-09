from django import forms
from django.utils import timezone

from web.models import Ciudad, Pago, Sector


class PagoManualForm(forms.Form):

    ciudad = forms.ModelChoiceField(
        queryset=Ciudad.objects.none(),
        label="Ciudad",
        empty_label="Selecciona una ciudad",
        widget=forms.Select(
            attrs={"class": "form-select"}
        ),
    )

    sector = forms.ModelChoiceField(
        queryset=Sector.objects.none(),
        label="Sector",
        empty_label="Selecciona un Sector",
        widget=forms.Select(
            attrs={"class": "form-select"}
        ),
    )

    fecha_pago = forms.DateField(
        label="Fecha real del pago",
        widget=forms.DateInput(
            format="%Y-%m-%d",
            attrs={
                "class": "form-control",
                "type": "date",
            },
        ),
    )

    forma_pago = forms.ChoiceField(
        label="Forma de pago",
        choices=[
            ("", "Selecciona una forma de pago"),
            *Pago.FormaPago.choices,
        ],
        widget=forms.Select(
            attrs={"class": "form-select"}
        ),
    )

    importe_pagado = forms.DecimalField(
        label="Importe recibido (MXN)",
        max_digits=12,
        decimal_places=2,
        min_value=0.01,
        widget=forms.NumberInput(
            attrs={
                "class": "form-control",
                "step": "0.01",
                "min": "0.01",
                "placeholder": "0.00",
            },
        ),
    )

    referencia_pago = forms.CharField(
        label="Referencia del pago",
        max_length=150,
        required=False,
        widget=forms.TextInput(
            attrs={
                "class": "form-control",
                "autocomplete": "off",
            },
        ),
    )

    observaciones = forms.CharField(
        label="Observaciones",
        required=False,
        max_length=2000,
        widget=forms.Textarea(
            attrs={
                "class": "form-control",
                "rows": 3,
            },
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        hoy = timezone.localdate()

        self.fields["ciudad"].queryset = (
            Ciudad.objects
            .select_related("estado")
            .order_by("nombre", "estado__nombre")
        )

        self.fields["sector"].queryset = (
            Sector.objects
            .select_related("ciudad", "ciudad__estado")
            .order_by("ciudad__nombre", "nombre")
        )

        self.fields["fecha_pago"].initial = hoy

        self.fields["fecha_pago"].widget.attrs["max"] = (
            hoy.isoformat()
        )

    def clean(self):
        datos = super().clean()

        ciudad = datos.get("ciudad")
        sector = datos.get("sector")

        if (
            ciudad
            and sector
            and sector.ciudad_id != ciudad.pk
        ):
            self.add_error(
                "sector",
                "El Sector no pertenece a la ciudad seleccionada.",
            )

        forma = datos.get("forma_pago")
        referencia = datos.get("referencia_pago")

        if (
            forma
            and forma != Pago.FormaPago.EFECTIVO
            and not referencia
        ):
            self.add_error(
                "referencia_pago",
                "La referencia es obligatoria para esta forma de pago.",
            )

        return datos


class ConfirmacionPagoManualForm(forms.Form):

    pago_confirmado = forms.BooleanField(
        required=True,
        label="Confirmo que el dinero fue recibido y verificado.",
        widget=forms.CheckboxInput(
            attrs={"class": "form-check-input"}
        ),
    )

    confirmar_coincidencia_efectivo = forms.BooleanField(
        required=False,
        label="Confirmo que corresponde a otro pago en efectivo.",
        widget=forms.CheckboxInput(
            attrs={"class": "form-check-input"}
        ),
    )

    def __init__(
        self,
        *args,
        requiere_confirmacion_efectivo=False,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)

        if requiere_confirmacion_efectivo:
            self.fields[
                "confirmar_coincidencia_efectivo"
            ].required = True
        else:
            self.fields.pop(
                "confirmar_coincidencia_efectivo"
            )

class ConsultaPagosForm(forms.Form):

    TIPO_REGISTRO = (
        ("REALES", "Pagos reales"),
        ("PRUEBA", "Recargas de prueba"),
        ("ANTERIORES", "Registros anteriores"),
        ("TODOS", "Todos los registros"),
    )

    ciudad = forms.ModelChoiceField(
        queryset=Ciudad.objects.none(),
        label="Ciudad",
        required=False,
        empty_label="Todas las ciudades",
        widget=forms.Select(
            attrs={"class": "form-select"}
        ),
    )

    sector = forms.ModelChoiceField(
        queryset=Sector.objects.none(),
        label="Sector",
        required=False,
        empty_label="Todos los Sectores",
        widget=forms.Select(
            attrs={"class": "form-select"}
        ),
    )

    fecha_desde = forms.DateField(
        label="Fecha desde",
        required=False,
        widget=forms.DateInput(
            format="%Y-%m-%d",
            attrs={
                "class": "form-control",
                "type": "date",
            },
        ),
    )

    fecha_hasta = forms.DateField(
        label="Fecha hasta",
        required=False,
        widget=forms.DateInput(
            format="%Y-%m-%d",
            attrs={
                "class": "form-control",
                "type": "date",
            },
        ),
    )

    forma_pago = forms.ChoiceField(
        label="Forma de pago",
        required=False,
        choices=[
            ("", "Todas las formas de pago"),
            *Pago.FormaPago.choices,
        ],
        widget=forms.Select(
            attrs={"class": "form-select"}
        ),
    )

    tipo_registro = forms.ChoiceField(
        label="Tipo de registro",
        choices=TIPO_REGISTRO,
        required=False,
        initial="REALES",
        widget=forms.Select(
            attrs={"class": "form-select"}
        ),
    )

    q = forms.CharField(
        label="Buscar",
        required=False,
        max_length=150,
        widget=forms.TextInput(
            attrs={
                "class": "form-control",
                "placeholder": "Código de pago o referencia",
                "autocomplete": "off",
            },
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields["ciudad"].queryset = (
            Ciudad.objects
            .select_related("estado")
            .order_by("nombre", "estado__nombre")
        )

        self.fields["sector"].queryset = (
            Sector.objects
            .select_related("ciudad")
            .order_by("ciudad__nombre", "nombre")
        )

    def clean(self):
        datos = super().clean()

        ciudad = datos.get("ciudad")
        sector = datos.get("sector")

        fecha_desde = datos.get("fecha_desde")
        fecha_hasta = datos.get("fecha_hasta")

        if (
            ciudad
            and sector
            and sector.ciudad_id != ciudad.pk
        ):
            self.add_error(
                "sector",
                "El Sector no pertenece a la ciudad seleccionada.",
            )

        if (
            fecha_desde
            and fecha_hasta
            and fecha_desde > fecha_hasta
        ):
            self.add_error(
                "fecha_hasta",
                "La fecha final no puede ser anterior "
                "a la fecha inicial.",
            )

        return datos
