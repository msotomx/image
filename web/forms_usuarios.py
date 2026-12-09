from django import forms

from web.forms_catalogos import CuentaAccesoForm
from web.models import Estado, Ciudad, Sector
from web.services.permisos import (
    validar_permiso_administrativo,
)


class UsuarioNuevoForm(CuentaAccesoForm):

    PERFIL_SECTOR = "SECTOR"
    PERFIL_STAFF = "STAFF"

    perfil = forms.ChoiceField(
        label="Tipo de usuario",
        choices=(
            (PERFIL_SECTOR, "Sector"),
            (PERFIL_STAFF, "Staff"),
        ),
        initial=PERFIL_SECTOR,
        widget=forms.RadioSelect(
            attrs={
                "class": "form-check-input",
            }
        ),
    )

    estado = forms.ModelChoiceField(
        label="Estado",
        queryset=Estado.objects.none(),
        required=False,
        empty_label="Seleccione un Estado",
        widget=forms.Select(
            attrs={"class": "form-select"}
        ),
    )

    ciudad = forms.ModelChoiceField(
        label="Ciudad",
        queryset=Ciudad.objects.none(),
        required=False,
        empty_label="Seleccione una Ciudad",
        widget=forms.Select(
            attrs={"class": "form-select"}
        ),
    )

    sector = forms.ModelChoiceField(
        label="Sector",
        queryset=Sector.objects.none(),
        required=False,
        empty_label="Seleccione un Sector",
        widget=forms.Select(
            attrs={"class": "form-select"}
        ),
    )

    field_order = (
        "perfil",
        "estado",
        "ciudad",
        "sector",
        "username",
        "email",
        "password1",
        "password2",
    )

    def __init__(self, *args, usuario, **kwargs):

        validar_permiso_administrativo(usuario)

        super().__init__(*args, **kwargs)

        self.fields["estado"].queryset = (
            Estado.objects.order_by("nombre", "pk")
        )

        self.fields["sector"].help_text = (
            "Únicamente se muestran Sectores "
            "sin cuenta de acceso asociada."
        )

        self._configurar_querysets()

    def _obtener_id(self, campo):

        if self.is_bound:

            valor = self.data.get(
                self.add_prefix(campo)
            )

        else:

            valor = self.initial.get(campo)

        if isinstance(valor, (Estado, Ciudad, Sector)):

            valor = valor.pk

        try:

            valor = int(valor)

        except (TypeError, ValueError, OverflowError):

            return None

        if not 0 < valor <= 9223372036854775807:

            return None

        return valor

    def _configurar_querysets(self):

        estado_id = self._obtener_id("estado")
        ciudad_id = self._obtener_id("ciudad")

        if estado_id:

            self.fields["ciudad"].queryset = (
                Ciudad.objects
                .select_related("estado")
                .filter(
                    estado_id=estado_id,
                )
                .order_by("nombre", "pk")
            )

        if estado_id and ciudad_id:

            self.fields["sector"].queryset = (
                Sector.objects
                .select_related("ciudad__estado")
                .filter(
                    ciudad_id=ciudad_id,
                    ciudad__estado_id=estado_id,
                    usuario__isnull=True,
                )
                .order_by("nombre", "pk")
            )

    def clean(self):

        cleaned_data = super().clean()

        perfil = cleaned_data.get("perfil")
        estado = cleaned_data.get("estado")
        ciudad = cleaned_data.get("ciudad")
        sector = cleaned_data.get("sector")

        if perfil == self.PERFIL_STAFF:

            if estado or ciudad or sector:

                self.add_error(
                    None,
                    "Una cuenta Staff no puede estar "
                    "asociada a una entidad comercial.",
                )

        elif perfil == self.PERFIL_SECTOR:

            campos = (
                ("estado", estado),
                ("ciudad", ciudad),
                ("sector", sector),
            )

            for campo, valor in campos:

                if valor is None and campo not in self.errors:

                    self.add_error(
                        campo,
                        "Este campo es obligatorio.",
                    )

            if estado and ciudad:

                if ciudad.estado_id != estado.pk:

                    self.add_error(
                        "ciudad",
                        "La Ciudad no pertenece "
                        "al Estado seleccionado.",
                    )

            if ciudad and sector:

                if sector.ciudad_id != ciudad.pk:

                    self.add_error(
                        "sector",
                        "El Sector no pertenece "
                        "a la Ciudad seleccionada.",
                    )

            if sector and sector.usuario_id is not None:

                self.add_error(
                    "sector",
                    "El Sector ya tiene una "
                    "cuenta de acceso.",
                )

        return cleaned_data
