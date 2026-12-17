from django.contrib.auth import get_user_model
from django.test import TestCase

from web.models import (
    Estado,
    Ciudad,
    Sector,
    UnidadVenta,
)

from web.forms_usuarios import UsuarioNuevoForm

from web.services.consulta_usuarios import (
    consultar_usuarios,
)

from web.services.cuentas import (
    crear_cuenta_acceso,
    crear_usuario_staff,
)


class UsuariosTests(TestCase):

    @classmethod
    def setUpTestData(cls):

        User = get_user_model()

        # ======================================
        # USUARIOS
        # ======================================

        cls.administrador = User.objects.create_superuser(
            username="admin_usuarios",
            password="Test12345!",
        )

        cls.usuario_sector = User.objects.create_user(
            username="tijuana-sector",
        )

        cls.usuario_unidad = User.objects.create_user(
            username="tijuana-lomas",
        )

        cls.usuario_externo = User.objects.create_user(
            username="mexicali-sector",
        )

        cls.usuario_sin_asignar = User.objects.create_user(
            username="sin-asignar",
        )

        # ======================================
        # GEOGRAFIA
        # ======================================

        cls.estado = Estado.objects.create(
            nombre="Baja California",
            abreviacion="BC",
        )

        cls.ciudad = Ciudad.objects.create(
            estado=cls.estado,
            codigo_ciudad="TIJUAN",
            nombre="Tijuana",
        )

        cls.ciudad_externa = Ciudad.objects.create(
            estado=cls.estado,
            codigo_ciudad="MEXICA",
            nombre="Mexicali",
        )

        # ======================================
        # SECTORES
        # ======================================

        cls.sector = Sector.objects.create(
            ciudad=cls.ciudad,
            codigo_sector="TIJUAN001",
            nombre="Sector Tijuana",
            usuario=cls.usuario_sector,
            representante="Representante Tijuana",
            telefono1="6640000001",
        )

        cls.sector_externo = Sector.objects.create(
            ciudad=cls.ciudad_externa,
            codigo_sector="MEXICA001",
            nombre="Sector Mexicali",
            usuario=cls.usuario_externo,
            representante="Representante Mexicali",
            telefono1="6860000001",
        )

        # ======================================
        # UNIDAD DE VENTA
        # ======================================

        cls.unidad_venta = UnidadVenta.objects.create(
            sector=cls.sector,
            usuario=cls.usuario_unidad,
            nombre="Tijuana Lomas",
            whatsapp="6640000002",
        )

    # ==========================================
    # CONSULTA DE USUARIOS
    # ==========================================

    def test_consultar_usuarios_por_ciudad(self):

        casos = (
            (
                str(self.ciudad.pk),
                {
                    self.usuario_sector.pk,
                    self.usuario_unidad.pk,
                },
            ),
            (
                str(self.ciudad_externa.pk),
                {
                    self.usuario_externo.pk,
                },
            ),
            (
                "invalido",
                set(),
            ),
            (
                "-1",
                set(),
            ),
        )

        for ciudad_id, esperados in casos:

            with self.subTest(ciudad=ciudad_id):

                usuarios = consultar_usuarios(
                    usuario=self.administrador,
                    ciudad=ciudad_id,
                )

                self.assertEqual(
                    set(
                        usuarios.values_list(
                            "pk",
                            flat=True,
                        )
                    ),
                    esperados,
                )

        # Combinacion de ciudad y perfil.

        usuarios = consultar_usuarios(
            usuario=self.administrador,
            ciudad=str(self.ciudad.pk),
            perfil="UNIDAD_VENTA",
        )

        self.assertEqual(
            set(
                usuarios.values_list(
                    "pk",
                    flat=True,
                )
            ),
            {
                self.usuario_unidad.pk,
            },
        )

    def test_consultar_usuarios_sin_filtro_ciudad(self):

        usuarios = consultar_usuarios(
            usuario=self.administrador,
        )

        self.assertEqual(
            set(
                usuarios.values_list(
                    "pk",
                    flat=True,
                )
            ),
            {
                self.administrador.pk,
                self.usuario_sector.pk,
                self.usuario_unidad.pk,
                self.usuario_externo.pk,
                self.usuario_sin_asignar.pk,
            },
        )

    # ==========================================
    # NORMALIZACION DE NOMBRE DE USUARIO
    # ==========================================

    def test_formulario_normaliza_username(self):

        password = "R7!k29Zp#4mQ"

        formulario = UsuarioNuevoForm(
            usuario=self.administrador,
            data={
                "perfil": "STAFF",
                "username": "  STAFF-OPERATIVO  ",
                "email": "",
                "password1": password,
                "password2": password,
            },
        )

        self.assertTrue(
            formulario.is_valid(),
            formulario.errors.as_json(),
        )

        self.assertEqual(
            formulario.cleaned_data["username"],
            "staff-operativo",
        )

    def test_servicio_normaliza_username(self):

        password = "R7!k29Zp#4mQ"

        casos = (
            (
                crear_cuenta_acceso,
                {
                    "username": "  TIJUANA-CERROS  ",
                    "password": password,
                },
                "tijuana-cerros",
            ),
            (
                crear_usuario_staff,
                {
                    "usuario": self.administrador,
                    "username": "  STAFF-OPERATIVO  ",
                    "password": password,
                },
                "staff-operativo",
            ),
        )

        for servicio, datos, esperado in casos:

            with self.subTest(servicio=servicio.__name__):

                cuenta = servicio(**datos)

                cuenta.refresh_from_db()

                self.assertEqual(
                    cuenta.username,
                    esperado,
                )
