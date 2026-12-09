from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from web.services.creditos import cancelar_operacion

from web.services.incidencias import (
    cancelar_incidencia_vencida,
    IncidenciaNoElegible,
)

from web.services.limpieza import (
    eliminar_archivos_operacion,
    identificar_operaciones_vencidas,
    identificar_incidencias_vencidas,
    identificar_operaciones_para_limpieza,
)


class Command(BaseCommand):
    help = (
        "Cancela operaciones e incidencias vencidas "
        "y elimina fotografías según el periodo "
        "de conservación configurado."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help=(
                "Simula la limpieza sin cancelar "
                "operaciones ni eliminar archivos."
            ),
        )

    def handle(self, *args, **options):
        dry_run = options["dry_run"]

        if dry_run:
            self.stdout.write(
                self.style.WARNING(
                    "MODO SIMULACIÓN: no se modificarán "
                    "registros, créditos ni archivos."
                )
            )

        limite = timezone.now() - timedelta(
            hours=settings.HORAS_CONSERVACION_IMAGENES
        )

        canceladas = 0
        operaciones_omitidas = 0
        incidencias_canceladas = 0
        incidencias_omitidas = 0
        operaciones_limpiadas = 0
        limpiezas_omitidas = 0
        archivos_eliminados = 0
        errores = 0

        # 1. Identificar operaciones LISTO vencidas.
        operaciones_pendientes = (
            identificar_operaciones_vencidas(
                limite,
            )
        )

        # 2. Identificar incidencias ERROR vencidas.
        incidencias_pendientes = (
            identificar_incidencias_vencidas(
                limite,
            )
        )

        # 3. Cancelar operaciones LISTO vencidas.
        for codigo_proceso in operaciones_pendientes:
            if dry_run:
                self.stdout.write(
                    "[SIMULACIÓN] Se cancelaría: "
                    f"{codigo_proceso}"
                )
                continue

            try:
                cancelacion_realizada = cancelar_operacion(
                    codigo_proceso,
                    validar_vencimiento=True,
                )

                if cancelacion_realizada:
                    canceladas += 1

                    self.stdout.write(
                        f"Operación cancelada: {codigo_proceso}"
                    )

                else:
                    operaciones_omitidas += 1

                    self.stdout.write(
                        self.style.WARNING(
                            f"Operación omitida "
                            f"{codigo_proceso}: "
                            "ya estaba cancelada."
                        )
                    )

            except Exception as exc:
                errores += 1

                self.stderr.write(
                    self.style.ERROR(
                        f"Error al cancelar "
                        f"{codigo_proceso}: {exc}"
                    )
                )

        # 4. Cancelar incidencias ERROR vencidas.
        for codigo_proceso in incidencias_pendientes:
            if dry_run:
                self.stdout.write(
                    "[SIMULACIÓN] Se cancelaría "
                    "automáticamente la incidencia: "
                    f"{codigo_proceso}"
                )
                continue

            try:
                cancelacion_realizada = (
                    cancelar_incidencia_vencida(
                        codigo_proceso,
                    )
                )

                if cancelacion_realizada:
                    incidencias_canceladas += 1

                    self.stdout.write(
                        "Incidencia cancelada automáticamente: "
                        f"{codigo_proceso}"
                    )

                else:
                    incidencias_omitidas += 1

                    self.stdout.write(
                        self.style.WARNING(
                            f"Incidencia omitida "
                            f"{codigo_proceso}: "
                            "ya estaba cancelada."
                        )
                    )

            except IncidenciaNoElegible as exc:
                incidencias_omitidas += 1

                self.stdout.write(
                    self.style.WARNING(
                        f"Incidencia omitida "
                        f"{codigo_proceso}: {exc}"
                    )
                )

            except Exception as exc:
                errores += 1

                self.stderr.write(
                    self.style.ERROR(
                        f"Error al cancelar incidencia "
                        f"{codigo_proceso}: {exc}"
                    )
                )

        # 5. Identificar operaciones elegibles
        # para limpieza después de las cancelaciones.
        operaciones_limpieza = (
            identificar_operaciones_para_limpieza(
                limite,
            )
        )

        operaciones_limpieza_simulada = []

        if dry_run:
            operaciones_limpieza_simulada = (
                identificar_operaciones_para_limpieza(
                    limite,
                    simular_cancelacion=True,
                )
            )

            for codigo_proceso in operaciones_limpieza_simulada:
                self.stdout.write(
                    "[SIMULACIÓN] Se revisarían archivos "
                    f"después de cancelar: {codigo_proceso}"
                )

        # 6. Eliminar archivos físicos.
        for codigo_proceso in operaciones_limpieza:
            if dry_run:
                self.stdout.write(
                    "[SIMULACIÓN] Se revisarían archivos de: "
                    f"{codigo_proceso}"
                )
                continue

            try:
                resultado = eliminar_archivos_operacion(
                    codigo_proceso,
                    resultado_detallado=True,
                )

                archivos_eliminados += (
                    resultado.archivos_eliminados
                )

                if resultado.operacion_limpiada:
                    operaciones_limpiadas += 1

                    self.stdout.write(
                        f"Archivos eliminados de "
                        f"{codigo_proceso}: "
                        f"{resultado.archivos_eliminados}"
                    )

                else:
                    limpiezas_omitidas += 1

                    self.stdout.write(
                        self.style.WARNING(
                            f"Limpieza omitida "
                            f"{codigo_proceso}: "
                            "sin referencias pendientes "
                            "o con entregas activas."
                        )
                    )

            except Exception as exc:
                errores += 1

                self.stderr.write(
                    self.style.ERROR(
                        f"Error al limpiar "
                        f"{codigo_proceso}: {exc}"
                    )
                )

        # 7. Reporte de simulación.
        if dry_run:
            self.stdout.write(
                self.style.SUCCESS(
                    "Simulación terminada. "
                    f"Operaciones por cancelar: "
                    f"{len(operaciones_pendientes)}. "
                    f"Incidencias por cancelar: "
                    f"{len(incidencias_pendientes)}. "
                    "Operaciones actualmente elegibles "
                    "para limpieza: "
                    f"{len(operaciones_limpieza)}. "
                    "Operaciones elegibles para limpieza "
                    "después de cancelar: "
                    f"{len(operaciones_limpieza_simulada)}. "
                    "No se realizaron cambios."
                )
            )
            return

        # 8. Reporte de ejecución real.
        resumen = (
            f"Operaciones canceladas: {canceladas}. "
            f"Operaciones omitidas: {operaciones_omitidas}. "
            f"Incidencias canceladas: {incidencias_canceladas}. "
            f"Incidencias omitidas: {incidencias_omitidas}. "
            f"Operaciones limpiadas: {operaciones_limpiadas}. "
            f"Limpiezas omitidas: {limpiezas_omitidas}. "
            f"Archivos eliminados: {archivos_eliminados}. "
            f"Errores: {errores}."
        )

        if errores:
            self.stdout.write(
                self.style.WARNING(resumen)
            )

            raise CommandError(
                f"La limpieza terminó con {errores} error(es)."
            )

        self.stdout.write(
            self.style.SUCCESS(resumen)
        )
