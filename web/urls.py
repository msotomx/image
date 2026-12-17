from django.urls import path
from django.contrib.auth import views as auth_views
from web import views
from web.views_whatsapp import webhook_whatsapp
from web import views_pagos
from web import views_catalogos
from web import views_usuarios
from web import views_entregas
from web import views_incidencias
from web import views_reportes

app_name = "web"

urlpatterns = [
    path("", views.inicio, name="inicio"),
    path("login/", auth_views.LoginView.as_view(template_name="web/login.html"), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("recibir-fotografia/", views.recibir_fotografia, name="recibir_fotografia"),
    path("imagenes/<str:codigo_proceso>/", views.ver_imagenes, name="ver_imagenes"),
    path("historial/", views.historial_operaciones, name="historial_operaciones"),
        path(
        "historial-ventas/",
        views.historial_ventas,
        name="historial_ventas",
    ),
    path(
        "entregas/pendientes-revision/",
        views.entregas_pendientes_revision,
        name="entregas_pendientes_revision",
    ),
    path(
        "entregas/intentos/<int:intento_id>/",
        views.detalle_intento_entrega,
        name="detalle_intento_entrega",
    ),
    path(
        "webhooks/whatsapp/",
        webhook_whatsapp,
        name="webhook_whatsapp",
    ),
    path(
        "pagos/nuevo/",
        views_pagos.pago_manual_captura,
        name="pago_manual_captura",
    ),
    path(
        "pagos/confirmar/<uuid:clave>/",
        views_pagos.pago_manual_confirmacion,
        name="pago_manual_confirmacion",
    ),
    path(
        "pagos/resultado/<uuid:clave>/",
        views_pagos.pago_manual_resultado,
        name="pago_manual_resultado",
    ),
    path(
        "pagos/",
        views_pagos.pagos_lista,
        name="pagos_lista",
    ),
    path(
        "pagos/<int:pago_id>/",
        views_pagos.pago_detalle,
        name="pago_detalle",
    ),
    # Catálogo de Estados
    path(
        "catalogos/estados/",
        views_catalogos.estados_lista,
        name="estados_lista",
    ),
    path(
        "catalogos/estados/nuevo/",
        views_catalogos.estado_nuevo,
        name="estado_nuevo",
    ),
    path(
        "catalogos/estados/<int:pk>/",
        views_catalogos.estado_detalle,
        name="estado_detalle",
    ),
    path(
        "catalogos/estados/<int:pk>/editar/",
        views_catalogos.estado_editar,
        name="estado_editar",
    ),
    path(
        "catalogos/estados/<int:pk>/eliminar/",
        views_catalogos.estado_eliminar,
        name="estado_eliminar",
    ),
    # Catálogo de Ciudades
    path(
        "catalogos/ciudades/",
        views_catalogos.ciudades_lista,
        name="ciudades_lista",
    ),
    path(
        "catalogos/ciudades/nueva/",
        views_catalogos.ciudad_nueva,
        name="ciudad_nueva",
    ),
    path(
        "catalogos/ciudades/<int:pk>/",
        views_catalogos.ciudad_detalle,
        name="ciudad_detalle",
    ),
    path(
        "catalogos/ciudades/<int:pk>/editar/",
        views_catalogos.ciudad_editar,
        name="ciudad_editar",
    ),
    path(
        "catalogos/ciudades/<int:pk>/eliminar/",
        views_catalogos.ciudad_eliminar,
        name="ciudad_eliminar",
    ),
    # Catálogo de Sectores
    path(
        "catalogos/sectores/",
        views_catalogos.sectores_lista,
        name="sectores_lista",
    ),
    path(
        "catalogos/sectores/nuevo/",
        views_catalogos.sector_nuevo,
        name="sector_nuevo",
    ),
    path(
        "catalogos/sectores/<int:pk>/",
        views_catalogos.sector_detalle,
        name="sector_detalle",
    ),
    path(
        "catalogos/sectores/<int:pk>/editar/",
        views_catalogos.sector_editar,
        name="sector_editar",
    ),
    path(
        "catalogos/sectores/<int:pk>/eliminar/",
        views_catalogos.sector_eliminar,
        name="sector_eliminar",
    ),
    # Documentos privados de Sectores
    path(
        "catalogos/sectores/<int:pk>/ine/cargar/",
        views_catalogos.sector_ine_cargar,
        name="sector_ine_cargar",
    ),
    path(
        "catalogos/sectores/<int:pk>/ine/ver/",
        views_catalogos.sector_ine_ver,
        name="sector_ine_ver",
    ),
    path(
        "catalogos/sectores/<int:pk>/ine/eliminar/",
        views_catalogos.sector_ine_eliminar,
        name="sector_ine_eliminar",
    ),    
    path(
        "catalogos/estados/<int:estado_id>/ciudades/",
        views_catalogos.ciudades_por_estado,
        name="ciudades_por_estado",
    ),
    # ==================================================
    # CATÁLOGO DE UNIDADES DE VENTA
    # ==================================================

    path(
        "catalogos/unidades-venta/",
        views_catalogos.unidades_venta_lista,
        name="unidades_venta_lista",
    ),

    path(
        "catalogos/unidades-venta/nueva/",
        views_catalogos.unidad_venta_nueva,
        name="unidad_venta_nueva",
    ),

    path(
        "catalogos/unidades-venta/<int:pk>/",
        views_catalogos.unidad_venta_detalle,
        name="unidad_venta_detalle",
    ),

    path(
        "catalogos/unidades-venta/<int:pk>/editar/",
        views_catalogos.unidad_venta_editar,
        name="unidad_venta_editar",
    ),

    path(
        "catalogos/unidades-venta/<int:pk>/eliminar/",
        views_catalogos.unidad_venta_eliminar,
        name="unidad_venta_eliminar",
    ),

    path(
        "catalogos/unidades-venta/<int:pk>/crear-usuario/",
        views_catalogos.unidad_venta_crear_usuario,
        name="unidad_venta_crear_usuario",
    ),

    path(
        "catalogos/unidades-venta/<int:pk>/cambiar-estado/",
        views_catalogos.unidad_venta_cambiar_estado,
        name="unidad_venta_cambiar_estado",
    ),

    # ==================================================
    # ENDPOINTS DE CATÁLOGOS
    # ==================================================

    path(
        "catalogos/ciudades/<int:ciudad_id>/sectores/",
        views_catalogos.sectores_por_ciudad,
        name="sectores_por_ciudad",
    ),
    path(
        "catalogos/sectores/<int:pk>/crear-usuario/",
        views_catalogos.sector_crear_usuario,
        name="sector_crear_usuario",
    ),
    # Administración de usuarios
    path(
        "usuarios/",
        views_usuarios.usuarios_lista,
        name="usuarios_lista",
    ),

    path(
        "usuarios/nuevo/",
        views_usuarios.usuario_nuevo,
        name="usuario_nuevo",
    ),
    path(
        "operaciones/<str:codigo_proceso>/",
        views.operacion_detalle,
        name="operacion_detalle",
    ),
    path(
        "usuarios/ciudades/<int:ciudad_id>/sectores-disponibles/",
        views_usuarios.sectores_disponibles_por_ciudad,
        name="sectores_disponibles_por_ciudad",
    ),
    # ==================================================
    # CONSULTA ADMINISTRATIVA DE ENTREGAS WHATSAPP
    # ==================================================

    path(
        "entregas/whatsapp/",
        views_entregas.entregas_whatsapp_lista,
        name="entregas_whatsapp_lista",
    ),

    path(
        "entregas/whatsapp/eventos/",
        views_entregas.eventos_whatsapp_lista,
        name="eventos_whatsapp_lista",
    ),

    path(
        "entregas/whatsapp/eventos/<int:evento_id>/",
        views_entregas.evento_whatsapp_detalle,
        name="evento_whatsapp_detalle",
    ),

    path(
        "entregas/whatsapp/<int:intento_id>/",
        views_entregas.entrega_whatsapp_detalle,
        name="entrega_whatsapp_detalle",
    ),
    # Incidencias de procesamiento

    path(
        "incidencias/",
        views_incidencias.incidencias_lista,
        name="incidencias_lista",
    ),

    path(
        "incidencias/<str:codigo_proceso>/",
        views_incidencias.incidencia_detalle,
        name="incidencia_detalle",
    ),

    path(
        "incidencias/<str:codigo_proceso>/reintentar/",
        views_incidencias.incidencia_reintentar,
        name="incidencia_reintentar",
    ),

    path(
        "incidencias/<str:codigo_proceso>/cancelar/",
        views_incidencias.incidencia_cancelar,
        name="incidencia_cancelar",
    ),
    # ==================================================
    # REPORTES
    # ==================================================    
    path(
        "reportes/",
        views_reportes.reportes_inicio,
        name="reportes_inicio",
    ),
    path(
        "reportes/pagos-sector/",
        views_reportes.reporte_pagos_sector,
        name="reporte_pagos_sector",
    ),
    path(
        "reportes/consumo-sector/",
        views_reportes.reporte_consumo_sector,
        name="reporte_consumo_sector",
    ),
    path(
        "reportes/consumo-unidad/",
        views_reportes.reporte_consumo_unidad,
        name="reporte_consumo_unidad",
    ),
    path(
        "caja/",
        views.caja,
        name="caja",
    ),
    path(
        "caja/<str:codigo_proceso>/confirmar-pago/",
        views.confirmar_pago,
        name="confirmar_pago",
    ),
]
