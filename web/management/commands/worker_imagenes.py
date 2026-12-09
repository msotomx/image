
import logging
import time

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import close_old_connections, connections


logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Worker automático de procesamiento de imágenes."

    def handle(self, *args, **options):

        intervalo = settings.IMAGEN_WORKER_INTERVALO_SEGUNDOS

        self.stdout.write(
            self.style.SUCCESS(
                "IMAGE ENGINE - Worker iniciado."
            )
        )

        self.stdout.write(
            f"Revisando fotografías pendientes "
            f"cada {intervalo} segundos."
        )

        self.stdout.write(
            f"Timeout por operación: "
            f"{settings.IMAGEN_SUBPROCESO_TIMEOUT_SEGUNDOS} "
            "segundos."
        )

        try:
            while True:

                try:
                    close_old_connections()

                    call_command("procesar_pendientes")

                except Exception:
                    logger.exception(
                        "Error durante el ciclo del worker."
                    )

                    self.stderr.write(
                        self.style.ERROR(
                            "Error en el worker. "
                            "Consulta el registro de errores."
                        )
                    )

                finally:
                    connections.close_all()

                time.sleep(intervalo)

        except KeyboardInterrupt:
            self.stdout.write(
                self.style.WARNING(
                    "\nIMAGE ENGINE - Worker detenido."
                )
            )

        finally:
            connections.close_all()
