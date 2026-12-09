import logging
from threading import Event, Thread

from django.db import close_old_connections, connections

from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from web.models import PaqueteImagen

logger = logging.getLogger(__name__)

def renovar_lease_procesamiento(
    codigo_proceso: str,
    token_procesamiento,
) -> bool:
    """
    Renueva el lease de una operación de procesamiento.

    Devuelve True si todos los paquetes siguen perteneciendo
    al mismo intento y su lease continúa vigente.

    Devuelve False si se perdió la propiedad de la operación.
    """

    with transaction.atomic():
        paquetes = list(
            PaqueteImagen.objects.select_for_update()
            .filter(codigo_proceso=codigo_proceso)
            .order_by("pk")
        )

        if len(paquetes) not in (1, 2):
            return False

        ahora = timezone.now()

        if token_procesamiento is None:
            return False

        if not all(
            paquete.estado
            == PaqueteImagen.EstadoPaquete.PROCESANDO
            and paquete.estado_credito
            == PaqueteImagen.EstadoCredito.RESERVADO
            and paquete.token_procesamiento
            == token_procesamiento
            and paquete.lease_procesamiento_hasta is not None
            and paquete.lease_procesamiento_hasta > ahora
            for paquete in paquetes
        ):
            return False

        # Todos los paquetes deben tener fecha de inicio.
        if any(
            paquete.fecha_inicio_proceso is None
            for paquete in paquetes
        ):
            return False

        fecha_inicio = min(
            paquete.fecha_inicio_proceso
            for paquete in paquetes
        )

        limite_procesamiento = fecha_inicio + timedelta(
            seconds=settings.IMAGEN_PROCESAMIENTO_MAX_SEGUNDOS
        )

        if ahora >= limite_procesamiento:
            return False

        nuevo_vencimiento = min(
            ahora + timedelta(
                seconds=settings.IMAGEN_LEASE_SEGUNDOS
            ),
            limite_procesamiento,
        )

        PaqueteImagen.objects.filter(
            pk__in=[p.pk for p in paquetes],
            token_procesamiento=token_procesamiento,
        ).update(
            lease_procesamiento_hasta=nuevo_vencimiento,
        )

        return True


class HeartbeatProcesamiento:
    """
    Mantiene vigente el lease mientras se ejecuta
    el procesamiento de imágenes.
    """

    def __init__(
        self,
        codigo_proceso: str,
        token_procesamiento,
    ):
        self.codigo_proceso = codigo_proceso
        self.token_procesamiento = token_procesamiento

        self._detener = Event()
        self._propiedad_perdida = Event()
        self._hilo = None

    @property
    def propiedad_perdida(self) -> bool:
        return self._propiedad_perdida.is_set()

    def iniciar(self):
        if self._hilo is not None:
            raise RuntimeError(
                "El heartbeat ya fue iniciado."
            )

        self._hilo = Thread(
            target=self._ejecutar,
            name=f"heartbeat-{self.codigo_proceso}",
            daemon=True,
        )

        self._hilo.start()

    def detener(self):
        self._detener.set()

        if self._hilo is not None:
            self._hilo.join(timeout=5)

    def _ejecutar(self):
        try:
            while not self._detener.wait(
                settings.IMAGEN_HEARTBEAT_SEGUNDOS
            ):
                close_old_connections()

                renovado = renovar_lease_procesamiento(
                    codigo_proceso=self.codigo_proceso,
                    token_procesamiento=self.token_procesamiento,
                )

                if not renovado:
                    self._propiedad_perdida.set()

                    logger.warning(
                        "Lease perdido. Proceso=%s Token=%s",
                        self.codigo_proceso,
                        self.token_procesamiento,
                    )

                    break

        except Exception:
            self._propiedad_perdida.set()

            logger.exception(
                "Error en heartbeat. Proceso=%s",
                self.codigo_proceso,
            )

        finally:
            connections.close_all()
