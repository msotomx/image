from web.models import Ciudad, Sector

from web.forms_comunes import (
    CiudadSectorPeriodoFiltroForm,
)


class DashboardAdminFiltroForm(
    CiudadSectorPeriodoFiltroForm
):

    def __init__(self, *args, **kwargs):

        super().__init__(*args, **kwargs)

        self.fields["ciudad"].queryset = (
            Ciudad.objects
            .select_related("estado")
            .order_by("nombre", "pk")
        )

        self.fields["sector"].queryset = (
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
