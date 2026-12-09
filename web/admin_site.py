from django.contrib.admin import AdminSite

from web.services.permisos import es_administrador


class ImageEngineAdminSite(AdminSite):

    site_header = "IMAGE ENGINE - Administración"
    site_title = "IMAGE ENGINE"
    index_title = "Administración del sistema"

    def has_permission(self, request):
        """
        Restringe el administrador nativo de Django
        a superusuarios activos de IMAGE ENGINE.
        """
        return es_administrador(request.user)
