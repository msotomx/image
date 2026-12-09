from io import BytesIO

from django.test import SimpleTestCase
from PIL import Image


class WhatsAppPreparacionTests(SimpleTestCase):

    def test_convertir_png_a_jpeg_conserva_dimensiones(self):
        from web.services.whatsapp_preparacion import (
            preparar_imagen_whatsapp,
        )

        dimensiones = (1200, 1600)

        # Generar una fotografía PNG de prueba.
        with BytesIO() as origen:
            with Image.new(
                "RGBA",
                dimensiones,
                (100, 150, 200, 255),
            ) as imagen:
                imagen.save(
                    origen,
                    format="PNG",
                )

            contenido = origen.getvalue()

        # Preparar fotografía para WhatsApp.
        with preparar_imagen_whatsapp(
            contenido=contenido,
            nombre_archivo="fotografia.png",
        ) as archivo:

            self.assertIsInstance(
                archivo,
                BytesIO,
            )

            self.assertEqual(
                archivo.name,
                "fotografia.jpg",
            )

            self.assertEqual(
                archivo.tell(),
                0,
            )

            self.assertGreater(
                archivo.getbuffer().nbytes,
                0,
            )

            self.assertLessEqual(
                archivo.getbuffer().nbytes,
                4_500_000,
            )

            with Image.open(archivo) as resultado:
                self.assertEqual(
                    resultado.format,
                    "JPEG",
                )

                self.assertEqual(
                    resultado.mode,
                    "RGB",
                )

                self.assertEqual(
                    resultado.size,
                    dimensiones,
                )

                resultado.load()

        # Verificar que el contenido original sigue siendo PNG.
        with Image.open(BytesIO(contenido)) as original:
            self.assertEqual(
                original.format,
                "PNG",
            )

            self.assertEqual(
                original.size,
                dimensiones,
            )

    def test_reduce_calidad_si_supera_limite(self):
        from unittest.mock import patch

        from web.services.whatsapp_preparacion import (
            preparar_imagen_whatsapp,
        )

        dimensiones = (800, 600)

        # Generar una imagen con suficiente detalle.
        with Image.effect_noise(
            dimensiones,
            100,
        ) as imagen:

            with BytesIO() as origen:
                imagen.save(origen, format="PNG")
                contenido = origen.getvalue()

            # Obtener tamaños reales para ambas calidades.
            with imagen.convert("RGB") as rgb:

                with BytesIO() as buffer_95:
                    rgb.save(
                        buffer_95,
                        format="JPEG",
                        quality=95,
                        optimize=True,
                    )
                    tamanio_95 = buffer_95.tell()

                with BytesIO() as buffer_92:
                    rgb.save(
                        buffer_92,
                        format="JPEG",
                        quality=92,
                        optimize=True,
                    )
                    tamanio_92 = buffer_92.tell()

        self.assertLess(tamanio_92, tamanio_95)

        # Simular un límite que obliga a reducir la calidad.
        limite = (tamanio_95 + tamanio_92) // 2

        with patch(
            "web.services.whatsapp_preparacion."
            "MAX_BYTES_IMAGEN_WHATSAPP",
            limite,
        ):
            with preparar_imagen_whatsapp(
                contenido=contenido,
                nombre_archivo="fotografia.png",
            ) as archivo:

                self.assertLessEqual(
                    archivo.getbuffer().nbytes,
                    limite,
                )

                self.assertEqual(
                    archivo.getbuffer().nbytes,
                    tamanio_92,
                )

                self.assertEqual(archivo.tell(), 0)

                with Image.open(archivo) as resultado:
                    self.assertEqual(
                        resultado.format,
                        "JPEG",
                    )

                    self.assertEqual(
                        resultado.size,
                        dimensiones,
                    )

    def test_rechaza_imagen_si_ninguna_calidad_cumple_limite(self):
        from unittest.mock import patch

        from web.services.whatsapp_preparacion import (
            preparar_imagen_whatsapp,
        )

        with BytesIO() as origen:
            with Image.new(
                "RGB",
                (800, 600),
                (100, 150, 200),
            ) as imagen:
                imagen.save(
                    origen,
                    format="PNG",
                )

            contenido = origen.getvalue()

        # Establecer un límite imposible de cumplir.
        with patch(
            "web.services.whatsapp_preparacion."
            "MAX_BYTES_IMAGEN_WHATSAPP",
            1,
        ):
            with self.assertRaisesMessage(
                ValueError,
                "La fotografía supera el tamaño "
                "máximo permitido para WhatsApp.",
            ):
                preparar_imagen_whatsapp(
                    contenido=contenido,
                    nombre_archivo="fotografia.png",
                )

    def test_rechaza_contenido_vacio_o_invalido(self):
        from web.services.whatsapp_preparacion import (
            preparar_imagen_whatsapp,
        )

        casos = (
            (
                b"",
                "El contenido de la fotografía está vacío.",
            ),
            (
                b"contenido que no corresponde a una imagen",
                "No fue posible preparar la fotografía para WhatsApp.",
            ),
        )

        for contenido, mensaje in casos:
            with self.subTest(contenido=contenido):
                with self.assertRaisesMessage(
                    ValueError,
                    mensaje,
                ):
                    preparar_imagen_whatsapp(
                        contenido=contenido,
                        nombre_archivo="fotografia.png",
                    )

    def test_transparencia_se_convierte_en_fondo_blanco(self):
        from web.services.whatsapp_preparacion import (
            preparar_imagen_whatsapp,
        )

        dimensiones = (200, 200)

        with BytesIO() as origen:
            with Image.new(
                "RGBA",
                dimensiones,
                (0, 0, 0, 0),
            ) as imagen:

                # Agregar una región completamente opaca.
                imagen.paste(
                    (200, 50, 50, 255),
                    (50, 50, 150, 150),
                )

                imagen.save(
                    origen,
                    format="PNG",
                )

            contenido = origen.getvalue()

        with preparar_imagen_whatsapp(
            contenido=contenido,
            nombre_archivo="fotografia.png",
        ) as archivo:

            with Image.open(archivo) as resultado:

                self.assertEqual(
                    resultado.mode,
                    "RGB",
                )

                self.assertEqual(
                    resultado.size,
                    dimensiones,
                )

                # La región transparente debe ser blanca.
                pixel_fondo = resultado.getpixel((10, 10))

                for canal in pixel_fondo:
                    self.assertGreaterEqual(canal, 250)

                # La región opaca debe conservar su color.
                pixel_sujeto = resultado.getpixel((100, 100))

                color_esperado = (200, 50, 50)

                for actual, esperado in zip(
                    pixel_sujeto,
                    color_esperado,
                ):
                    self.assertLessEqual(
                        abs(actual - esperado),
                        5,
                    )

    def test_rechaza_contenido_que_supera_limite_entrada(self):
        from unittest.mock import patch

        from web.services.whatsapp_preparacion import (
            preparar_imagen_whatsapp,
        )

        with BytesIO() as origen:
            with Image.new(
                "RGB",
                (800, 600),
                (100, 150, 200),
            ) as imagen:
                imagen.save(
                    origen,
                    format="PNG",
                )

            contenido = origen.getvalue()

        limite = len(contenido) - 1

        with patch(
            "web.services.whatsapp_preparacion."
            "MAX_BYTES_IMAGEN_ENTRADA",
            limite,
            create=True,
        ):
            with patch(
                "web.services.whatsapp_preparacion.Image.open",
            ) as abrir_imagen:

                with self.assertRaisesMessage(
                    ValueError,
                    "La fotografía supera el tamaño "
                    "máximo permitido de entrada.",
                ):
                    preparar_imagen_whatsapp(
                        contenido=contenido,
                        nombre_archivo="fotografia.png",
                    )

                abrir_imagen.assert_not_called()

    def test_rechaza_imagen_que_supera_limite_pixeles(self):
        from unittest.mock import patch

        from web.services.whatsapp_preparacion import (
            preparar_imagen_whatsapp,
        )

        dimensiones = (800, 600)

        with BytesIO() as origen:
            with Image.new(
                "RGB",
                dimensiones,
                (100, 150, 200),
            ) as imagen:
                imagen.save(
                    origen,
                    format="PNG",
                )

            contenido = origen.getvalue()

        # Simular un límite inferior a la resolución.
        limite = (
            dimensiones[0] * dimensiones[1]
        ) - 1

        with patch(
            "web.services.whatsapp_preparacion."
            "MAX_PIXELES_IMAGEN_ENTRADA",
            limite,
            create=True,
        ):
            with patch(
                "web.services.whatsapp_preparacion."
                "convertir_imagen_a_rgb",
            ) as convertir:

                with self.assertRaisesMessage(
                    ValueError,
                    "La fotografía supera la resolución "
                    "máxima permitida.",
                ):
                    preparar_imagen_whatsapp(
                        contenido=contenido,
                        nombre_archivo="fotografia.png",
                    )

                convertir.assert_not_called()
