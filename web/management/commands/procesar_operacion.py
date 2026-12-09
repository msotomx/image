
import logging

from django.core.management.base import (
    BaseCommand,
    CommandError,
)

from web.services.procesamiento import procesar_variantes


logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = (
        "Procesa una sola operación de IMAGE ENGINE "
        "en un proceso independiente."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "codigo_proceso",
            type=str,
            help="Código de la operación a procesar.",
        )

    def handle(self, *args, **options):

        codigo = options["codigo_proceso"]

        try:
            imagenes = procesar_variantes(codigo)

        except Exception as exc:
            logger.exception(
                "Error procesando la operación %s",
                codigo,
            )

            raise CommandError(
                f"Error procesando la operación {codigo}."
            ) from exc

        if not imagenes:
            self.stdout.write(
                "Operación diferida o recuperada "
                "sin generar nuevas fotografías."
            )
            return
            
        self.stdout.write(
            self.style.SUCCESS(
                f"Operación {codigo}: "
                f"{len(imagenes)} imágenes generadas."
            )
        )
