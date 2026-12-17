from django import forms

from django.contrib.auth import get_user_model
from django.db.models import Q
from django.core.exceptions import PermissionDenied
from django.contrib.auth.password_validation import (
    validate_password,
)

from web.models import Estado, Ciudad, Sector, UnidadVenta
from web.services.catalogos import validar_usuario_sector
from web.services.unidades_venta import (
    es_administrador_unidades_venta,
    validar_permiso_unidades_venta,
    validar_usuario_unidad_venta,
)
from web.services.cuentas import (
    obtener_usuarios_comerciales,
)


class EstadoForm(forms.ModelForm):

    class Meta:
        model = Estado

        fields = (
            "nombre",
            "abreviacion",
        )

        labels = {
            "nombre": "Nombre del Estado",
            "abreviacion": "Abreviación",
        }

        widgets = {
            "nombre": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "autocomplete": "off",
                    "autofocus": True,
                }
            ),
            "abreviacion": forms.TextInput(
                attrs={
                    "class": "form-control text-uppercase",
                    "autocomplete": "off",
                }
            ),
        }

    def clean_nombre(self):
        return self.cleaned_data["nombre"].strip()

    def clean_abreviacion(self):
        return self.cleaned_data["abreviacion"].strip().upper()


class CiudadForm(forms.ModelForm):

    class Meta:
        model = Ciudad

        fields = (
            "estado",
            "codigo_ciudad",
            "nombre",
        )

        labels = {
            "estado": "Estado",
            "codigo_ciudad": "Código de Ciudad",
            "nombre": "Nombre de la Ciudad",
        }

        widgets = {
            "estado": forms.Select(
                attrs={
                    "class": "form-select",
                }
            ),
            "codigo_ciudad": forms.TextInput(
                attrs={
                    "class": "form-control text-uppercase",
                    "autocomplete": "off",
                }
            ),
            "nombre": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "autocomplete": "off",
                }
            ),
        }

        help_texts = {
            "codigo_ciudad": (
                "Máximo 6 caracteres. "
                "No podrá modificarse después del alta."
            ),
        }

    def __init__(self, *args, **kwargs):

        super().__init__(*args, **kwargs)

        self.fields["estado"].queryset = (
            Estado.objects.order_by("nombre")
        )

        self.fields["estado"].empty_label = (
            "Seleccione un Estado"
        )

        if self.instance.pk:

            self.fields["codigo_ciudad"].disabled = True

            if self.instance.sectores.exists():

                self.fields["estado"].disabled = True

                self.fields["estado"].help_text = (
                    "No se puede cambiar el Estado porque "
                    "la Ciudad tiene Sectores relacionados."
                )

    def clean_codigo_ciudad(self):

        return self.cleaned_data["codigo_ciudad"].strip().upper()

    def clean_nombre(self):

        return self.cleaned_data["nombre"].strip()


class SectorForm(forms.ModelForm):

    estado = forms.ModelChoiceField(
        queryset=Estado.objects.none(),
        label="Estado",
        widget=forms.Select(
            attrs={"class": "form-select"}
        ),
    )

    class Meta:

        model = Sector

        fields = (
            "estado",
            "ciudad",
            "nombre",
            "representante",
            "telefono1",
            "telefono2",
            "email",
            "instagram",
            "direccion",
            "usuario",
        )

        labels = {
            "ciudad": "Ciudad",
            "nombre": "Nombre del Sector",
            "representante": "Representante",
            "telefono1": "Teléfono principal",
            "telefono2": "Teléfono adicional",
            "email": "Correo electrónico",
            "instagram": "Instagram",
            "direccion": "Dirección",
            "usuario": "Usuario asociado",
        }

        widgets = {
            "ciudad": forms.Select(
                attrs={"class": "form-select"}
            ),
            "usuario": forms.Select(
                attrs={"class": "form-select"}
            ),
            "direccion": forms.Textarea(
                attrs={
                    "class": "form-control",
                    "rows": 3,
                }
            ),
        }

    def __init__(self, *args, **kwargs):

        super().__init__(*args, **kwargs)

        User = get_user_model()

        self.fields["estado"].queryset = (
            Estado.objects.order_by("nombre")
        )

        self.fields["estado"].empty_label = (
            "Seleccione un Estado"
        )

        self.fields["ciudad"].empty_label = (
            "Seleccione una Ciudad"
        )

        self.fields["usuario"].empty_label = (
            "Sin usuario asociado"
        )

        usuarios_comerciales = obtener_usuarios_comerciales()

        usuarios = usuarios_comerciales.filter(
            sector__isnull=True,
            unidad_venta__isnull=True,
        )

        if self.instance.pk:

            usuarios = usuarios_comerciales.filter(
                Q(
                    sector__isnull=True,
                    unidad_venta__isnull=True,
                )
                | Q(
                    pk=self.instance.usuario_id,
                    unidad_venta__isnull=True,
                )
            )

            self.fields["estado"].initial = (
                self.instance.ciudad.estado_id
            )

            self.fields["estado"].disabled = True
            self.fields["ciudad"].disabled = True

        self.fields["usuario"].queryset = (
            usuarios.order_by(User.USERNAME_FIELD)
        )

        ciudades = (
            Ciudad.objects
            .select_related("estado")
            .order_by("nombre", "pk")
        )

        if self.instance.pk:

            self.fields["ciudad"].queryset = (
                ciudades.filter(
                    pk=self.instance.ciudad_id
                )
            )

        else:

            estado_id = (
                self.data.get(self.add_prefix("estado"))
                if self.is_bound
                else self.initial.get("estado")
            )

            if isinstance(estado_id, Estado):
                estado_id = estado_id.pk

            try:

                estado_id = int(estado_id)

                if not 0 < estado_id <= 9223372036854775807:
                    raise ValueError

            except (TypeError, ValueError, OverflowError):

                self.fields["ciudad"].queryset = (
                    Ciudad.objects.none()
                )

            else:

                self.fields["ciudad"].queryset = (
                    ciudades.filter(
                        estado_id=estado_id
                    )
                )

        self.fields["usuario"].help_text = (
            "Seleccione una cuenta sin privilegios "
            "administrativos y que no pertenezca "
            "a otro Sector ni a una Unidad de Venta."
        )

        for field in self.fields.values():

            if not isinstance(
                field.widget,
                forms.Select,
            ):
                field.widget.attrs.setdefault(
                    "class",
                    "form-control",
                )

    def clean(self):

        cleaned_data = super().clean()

        estado = cleaned_data.get("estado")
        ciudad = cleaned_data.get("ciudad")
        usuario = cleaned_data.get("usuario")

        if estado and ciudad:

            if ciudad.estado_id != estado.pk:

                self.add_error(
                    "ciudad",
                    "La Ciudad no pertenece "
                    "al Estado seleccionado.",
                )

        if usuario:

            try:

                validar_usuario_sector(
                    usuario_id=usuario.pk,
                    sector_id=self.instance.pk,
                )

            except forms.ValidationError as error:

                self.add_error("usuario", error)

        return cleaned_data

    def obtener_datos_sector(self):

        datos = self.cleaned_data

        return {
            "nombre": datos["nombre"],
            "representante": datos["representante"],
            "telefono1": datos["telefono1"],
            "telefono2": datos["telefono2"],
            "email": datos["email"],
            "instagram": datos["instagram"],
            "direccion": datos["direccion"],
            "usuario_id": (
                datos["usuario"].pk
                if datos["usuario"]
                else None
            ),
        }


class SectorINEForm(forms.Form):

    ine = forms.ImageField(
        label="Documento INE",
        required=True,
        widget=forms.ClearableFileInput(
            attrs={
                "class": "form-control",
                "accept": "image/jpeg,image/png",
            }
        ),
        help_text=(
            "Formatos permitidos: JPG, JPEG y PNG. "
            "Tamaño máximo: 5 MB."
        ),
    )

    def clean_ine(self):

        archivo = self.cleaned_data["ine"]

        if archivo.size > 5 * 1024 * 1024:
            raise forms.ValidationError(
                "El documento no debe superar los 5 MB."
            )

        formato = archivo.image.format

        if formato not in ("JPEG", "PNG"):
            raise forms.ValidationError(
                "Solo se permiten imágenes JPEG y PNG."
            )

        archivo.seek(0)

        return archivo


class UnidadVentaForm(forms.ModelForm):

    estado = forms.ModelChoiceField(
        queryset=Estado.objects.none(),
        label="Estado",
        widget=forms.Select(
            attrs={"class": "form-select"}
        ),
    )

    ciudad = forms.ModelChoiceField(
        queryset=Ciudad.objects.none(),
        label="Ciudad",
        widget=forms.Select(
            attrs={"class": "form-select"}
        ),
    )

    class Meta:

        model = UnidadVenta

        fields = (
            "estado",
            "ciudad",
            "sector",
            "nombre",
            "whatsapp",
            "comentarios",
            "usuario",
            "activo",
        )

        labels = {
            "sector": "Sector",
            "nombre": "Nombre de la Unidad de Venta",
            "whatsapp": "WhatsApp",
            "comentarios": "Comentarios",
            "usuario": "Usuario asociado",
            "activo": "Unidad de Venta activa",
        }

        widgets = {
            "sector": forms.Select(
                attrs={"class": "form-select"}
            ),
            "nombre": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "autocomplete": "off",
                }
            ),
            "whatsapp": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "autocomplete": "off",
                    "inputmode": "tel",
                }
            ),
            "comentarios": forms.Textarea(
                attrs={
                    "class": "form-control",
                    "rows": 3,
                }
            ),
            "usuario": forms.Select(
                attrs={"class": "form-select"}
            ),
            "activo": forms.CheckboxInput(
                attrs={"class": "form-check-input"}
            ),
        }

    def __init__(self, *args, usuario, **kwargs):

        super().__init__(*args, **kwargs)

        validar_permiso_unidades_venta(usuario)

        self.usuario_actual = usuario

        self.es_administrador = (
            es_administrador_unidades_venta(usuario)
        )

        self.es_edicion = bool(self.instance.pk)

        self.fields["estado"].empty_label = (
            "Seleccione un Estado"
        )

        self.fields["ciudad"].empty_label = (
            "Seleccione una Ciudad"
        )

        self.fields["sector"].empty_label = (
            "Seleccione un Sector"
        )

        self.fields["usuario"].empty_label = (
            "Sin usuario asociado"
        )

        self.fields["sector"].help_text = (
            "El Sector no podrá modificarse "
            "después del registro."
        )

        self.fields["activo"].help_text = (
            "Una Unidad inactiva no puede iniciar "
            "nuevas operaciones de procesamiento."
        )

        sector_fijo = None

        if self.es_edicion:

            sector_fijo = self.instance.sector

            if (
                not self.es_administrador
                and sector_fijo.usuario_id != usuario.pk
            ):
                raise PermissionDenied(
                    "No tiene autorización sobre "
                    "esta Unidad de Venta."
                )

        elif not self.es_administrador:

            try:

                sector_fijo = (
                    Sector.objects
                    .select_related("ciudad__estado")
                    .get(usuario_id=usuario.pk)
                )

            except Sector.DoesNotExist as error:

                raise PermissionDenied(
                    "No tiene un Sector asignado."
                ) from error

        if sector_fijo is not None:

            self._configurar_ubicacion_fija(
                sector_fijo
            )

        else:

            self._configurar_ubicacion_editable()

        self._configurar_usuarios()

    def _obtener_id(self, campo):

        valor = (
            self.data.get(self.add_prefix(campo))
            if self.is_bound
            else self.initial.get(campo)
        )

        if hasattr(valor, "pk"):
            valor = valor.pk

        try:

            valor = int(valor)

            if not 0 < valor <= 9223372036854775807:
                return None

        except (TypeError, ValueError, OverflowError):

            return None

        return valor

    def _configurar_ubicacion_fija(self, sector):

        ciudad = sector.ciudad
        estado_id = ciudad.estado_id

        self.fields["estado"].queryset = (
            Estado.objects.filter(pk=estado_id)
        )

        self.fields["ciudad"].queryset = (
            Ciudad.objects.filter(pk=ciudad.pk)
        )

        self.fields["sector"].queryset = (
            Sector.objects.filter(pk=sector.pk)
        )

        self.initial["estado"] = estado_id
        self.initial["ciudad"] = ciudad.pk
        self.initial["sector"] = sector.pk

        for campo in ("estado", "ciudad", "sector"):

            self.fields[campo].disabled = True

    def _configurar_ubicacion_editable(self):

        self.fields["estado"].queryset = (
            Estado.objects.order_by("nombre", "pk")
        )

        estado_id = self._obtener_id("estado")
        ciudad_id = self._obtener_id("ciudad")

        self.fields["ciudad"].queryset = (
            Ciudad.objects.none()
        )

        self.fields["sector"].queryset = (
            Sector.objects.none()
        )

        if estado_id is not None:

            self.fields["ciudad"].queryset = (
                Ciudad.objects
                .filter(estado_id=estado_id)
                .select_related("estado")
                .order_by("nombre", "pk")
            )

        if estado_id is not None and ciudad_id is not None:

            self.fields["sector"].queryset = (
                Sector.objects
                .filter(
                    ciudad_id=ciudad_id,
                    ciudad__estado_id=estado_id,
                )
                .select_related("ciudad__estado")
                .order_by("nombre", "pk")
            )

    def _configurar_usuarios(self):

        if not self.es_administrador:

            self.fields.pop("usuario")
            return

        User = get_user_model()

        usuarios_comerciales = obtener_usuarios_comerciales()

        disponibles = Q(
            sector__isnull=True,
            unidad_venta__isnull=True,
        )

        if self.es_edicion and self.instance.usuario_id:

            disponibles |= Q(
                pk=self.instance.usuario_id,
                sector__isnull=True,
            )

        self.fields["usuario"].queryset = (
            usuarios_comerciales
            .filter(disponibles)
            .order_by(User.USERNAME_FIELD)
        )

        self.fields["usuario"].help_text = (
            "Seleccione una cuenta sin privilegios "
            "administrativos y que no pertenezca "
            "a un Sector ni a otra Unidad de Venta."
        )

    def clean(self):

        cleaned_data = super().clean()

        estado = cleaned_data.get("estado")
        ciudad = cleaned_data.get("ciudad")
        sector = cleaned_data.get("sector")
        usuario = cleaned_data.get("usuario")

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

        if self.es_edicion and sector:

            if sector.pk != self.instance.sector_id:

                self.add_error(
                    "sector",
                    "No se permite cambiar el Sector "
                    "de una Unidad de Venta.",
                )

        if sector and not self.es_administrador:

            if sector.usuario_id != self.usuario_actual.pk:

                self.add_error(
                    "sector",
                    "No tiene autorización "
                    "sobre el Sector seleccionado.",
                )

        if usuario:

            try:

                validar_usuario_unidad_venta(
                    usuario_id=usuario.pk,
                    unidad_id=self.instance.pk,
                )

            except forms.ValidationError as error:

                self.add_error("usuario", error)

        return cleaned_data

    def obtener_datos_unidad_venta(self):

        datos = self.cleaned_data

        resultado = {
            "sector_id": datos["sector"].pk,
            "nombre": datos["nombre"],
            "whatsapp": datos["whatsapp"],
            "comentarios": datos["comentarios"],
            "activo": datos["activo"],
        }

        if self.es_administrador:

            resultado["usuario_id"] = (
                datos["usuario"].pk
                if datos["usuario"]
                else None
            )

        return resultado


class CuentaAccesoForm(forms.Form):

    username = forms.CharField(
        label="Nombre de usuario",
        max_length=150,
        widget=forms.TextInput(
            attrs={
                "class": "form-control",
                "autocomplete": "off",
                "autocapitalize": "none",
                "spellcheck": "false",
                "oninput": "this.value = this.value.toLowerCase();",
            }
        ),
    )

    email = forms.EmailField(
        label="Correo electrónico",
        required=False,
        max_length=254,
        widget=forms.EmailInput(
            attrs={
                "class": "form-control",
                "autocomplete": "off",
            }
        ),
    )

    password1 = forms.CharField(
        label="Contraseña",
        strip=False,
        widget=forms.PasswordInput(
            attrs={
                "class": "form-control",
                "autocomplete": "new-password",
            }
        ),
    )

    password2 = forms.CharField(
        label="Confirmar contraseña",
        strip=False,
        widget=forms.PasswordInput(
            attrs={
                "class": "form-control",
                "autocomplete": "new-password",
            }
        ),
    )

    def clean_username(self):

        username = self.cleaned_data["username"].strip().lower()

        User = get_user_model()

        campo = User._meta.get_field(
            User.USERNAME_FIELD
        )

        username = campo.clean(username, None)

        if User.objects.filter(
            username__iexact=username
        ).exists():

            raise forms.ValidationError(
                "El nombre de usuario ya está registrado."
            )

        return username

    def clean(self):

        cleaned_data = super().clean()

        password1 = cleaned_data.get("password1")
        password2 = cleaned_data.get("password2")

        if password1 and password2:

            if password1 != password2:

                self.add_error(
                    "password2",
                    "Las contraseñas no coinciden.",
                )

                return cleaned_data

        if password1:

            User = get_user_model()

            cuenta = User(
                username=cleaned_data.get("username", ""),
                email=cleaned_data.get("email", ""),
            )

            try:

                validate_password(
                    password1,
                    user=cuenta,
                )

            except forms.ValidationError as error:

                self.add_error("password1", error)

        return cleaned_data

    def obtener_datos_usuario(self):

        return {
            "username": self.cleaned_data["username"],
            "email": self.cleaned_data["email"],
            "password": self.cleaned_data["password1"],
        }


class UnidadVentaEstadoForm(forms.Form):

    activo = forms.TypedChoiceField(
        label="Estado de la Unidad de Venta",
        choices=(
            ("1", "Activa"),
            ("0", "Inactiva"),
        ),
        coerce=lambda valor: valor == "1",
        widget=forms.RadioSelect(
            attrs={"class": "form-check-input"}
        ),
    )

