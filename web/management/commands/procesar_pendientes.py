
import logging
import subprocess
import sys

from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db.models import Q, Count
from django.utils import timezone

from web.models import PaqueteImagen

from web.services.incidencias import (
    puede_reintentar_procesamiento,
)

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Procesa las fotografías pendientes de IMAGE ENGINE."

    def handle(self, *args, **options):

        ahora = timezone.now()

        # Operaciones recibidas con créditos reservados.
        filtro_recibidos = Q(
            estado=PaqueteImagen.EstadoPaquete.RECIBIDO,
            estado_credito=PaqueteImagen.EstadoCredito.RESERVADO,
            token_procesamiento__isnull=True,
            lease_procesamiento_hasta__isnull=True,
        )

        # Operaciones abandonadas con lease vencido.
        filtro_vencidos = Q(
            estado=PaqueteImagen.EstadoPaquete.PROCESANDO,
            estado_credito=PaqueteImagen.EstadoCredito.RESERVADO,
            token_procesamiento__isnull=False,
            lease_procesamiento_hasta__isnull=False,
            lease_procesamiento_hasta__lte=ahora,
        )

        # Agrupar todos los paquetes de cada operación.
        operaciones_pendientes = (
            PaqueteImagen.objects
            .values("codigo_proceso")
            .annotate(
                total=Count("pk"),
                recibidos=Count(
                    "pk",
                    filter=filtro_recibidos,
                ),
                vencidos=Count(
                    "pk",
                    filter=filtro_vencidos,
                ),
                tokens=Count(
                    "token_procesamiento",
                    distinct=True,
                ),
            )
            .filter(total__in=(1, 2))
            .filter(
                Q(recibidos=1, total=1)
                | Q(recibidos=2, total=2)
                | Q(vencidos=1, total=1, tokens=1)
                | Q(vencidos=2, total=2, tokens=1)
            )
            .order_by("codigo_proceso")
        )

        operaciones = list(operaciones_pendientes)

        if not operaciones:

            self.stdout.write(
                self.style.SUCCESS(
                    "No hay operaciones pendientes."
                )
            )

            return

        self.stdout.write(
            f"Operaciones pendientes: {len(operaciones)}"
        )

        manage_py = Path(settings.BASE_DIR) / "manage.py"

        for operacion in operaciones:

            codigo = operacion["codigo_proceso"]

            try:

                es_recuperacion = (
                    operacion["vencidos"]
                    == operacion["total"]
                )

                # El intervalo de reintentos solamente
                # aplica a operaciones recibidas.
                # Las operaciones abandonadas deben ser
                # evaluadas por el servicio de procesamiento.

                if not es_recuperacion:

                    if not puede_reintentar_procesamiento(
                        codigo,
                    ):

                        self.stdout.write(
                            f"Operación {codigo} diferida."
                        )

                        continue

                if es_recuperacion:

                    self.stdout.write(
                        f"Evaluando recuperación de "
                        f"operación {codigo}..."
                    )

                else:

                    self.stdout.write(
                        f"Iniciando operación {codigo}..."
                    )

                subprocess.run(
                    [
                        sys.executable,
                        str(manage_py),
                        "procesar_operacion",
                        codigo,
                    ],
                    cwd=str(settings.BASE_DIR),
                    timeout=(
                        settings.IMAGEN_SUBPROCESO_TIMEOUT_SEGUNDOS
                    ),
                    check=True,
                )

                self.stdout.write(
                    self.style.SUCCESS(
                        f"Subproceso de operación "
                        f"{codigo} finalizado."
                    )
                )

            except subprocess.TimeoutExpired:

                logger.error(
                    "Tiempo máximo agotado. Operación=%s",
                    codigo,
                )

                self.stderr.write(
                    self.style.ERROR(
                        f"Operación {codigo}: "
                        "tiempo máximo de ejecución agotado. "
                        "Subproceso terminado."
                    )
                )

            except subprocess.CalledProcessError as exc:

                logger.error(
                    "Subproceso fallido. "
                    "Operación=%s Código de salida=%s",
                    codigo,
                    exc.returncode,
                )

                self.stderr.write(
                    self.style.ERROR(
                        f"Error procesando la operación {codigo}. "
                        "Consulta el registro de errores."
                    )
                )

            except Exception:

                logger.exception(
                    "Error inesperado procesando la operación %s",
                    codigo,
                )

                self.stderr.write(
                    self.style.ERROR(
                        f"Error inesperado en la operación {codigo}."
                    )
                )
