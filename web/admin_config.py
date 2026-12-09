from django.contrib.admin.apps import AdminConfig


class ImageEngineAdminConfig(AdminConfig):

    default_site = "web.admin_site.ImageEngineAdminSite"
