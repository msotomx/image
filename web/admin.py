from django.contrib import admin

from web.models import Precio


@admin.register(Precio)
class PrecioAdmin(admin.ModelAdmin):

    list_display = (
        "fecha_inicio",
        "precio_vigente",
    )

    fields = (
        "fecha_inicio",
        "precio_vigente",
    )

    ordering = ("-fecha_inicio",)

    list_per_page = 25

    def has_view_permission(self, request, obj=None):
        return (
            request.user.is_active
            and request.user.is_staff
            and request.user.is_superuser
        )

    def has_add_permission(self, request):
        return (
            request.user.is_active
            and request.user.is_staff
            and request.user.is_superuser
        )

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
