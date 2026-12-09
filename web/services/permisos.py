from django.core.exceptions import PermissionDenied


def es_usuario_activo(usuario):
    """
    Determina si existe una sesión autenticada
    correspondiente a un usuario activo.
    """
    return bool(
        usuario
        and usuario.is_authenticated
        and usuario.is_active
    )


def es_administrador(usuario):
    """
    Administrador de IMAGE ENGINE.
    """
    return bool(
        es_usuario_activo(usuario)
        and usuario.is_staff
        and usuario.is_superuser
    )


def es_staff_operativo(usuario):
    """
    Usuario interno con permisos operativos,
    sin privilegios de superusuario.
    """
    return bool(
        es_usuario_activo(usuario)
        and usuario.is_staff
        and not usuario.is_superuser
    )


def puede_consultar_globalmente(usuario):
    """
    Permite consultar información global
    de IMAGE ENGINE.
    """
    return (
        es_administrador(usuario)
        or es_staff_operativo(usuario)
    )


def puede_gestionar_incidencias(usuario):
    """
    Permite gestionar incidencias de
    procesamiento de fotografías.

    No concede permisos para modificar créditos
    ni autorizar reintentos de entrega.
    """
    return (
        es_administrador(usuario)
        or es_staff_operativo(usuario)
    )


def validar_permiso_administrativo(usuario):

    if not es_administrador(usuario):

        raise PermissionDenied(
            "No tiene autorización para realizar "
            "operaciones administrativas."
        )


def validar_permiso_consulta_global(usuario):

    if not puede_consultar_globalmente(usuario):

        raise PermissionDenied(
            "No tiene autorización para consultar "
            "información global."
        )


def validar_permiso_gestion_incidencias(usuario):

    if not puede_gestionar_incidencias(usuario):

        raise PermissionDenied(
            "No tiene autorización para gestionar "
            "incidencias de procesamiento."
        )
