
import posixpath

from django.core.management.base import BaseCommand

from web.models import Imagen
from web.services.limpieza_huerfanas import (
    es_archivo_huerfano,
)


class Command(BaseCommand):
    help = (
        "Identifica y elimina archivos procesados "
        "huérfanos de intentos anteriores."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Simula la limpieza sin eliminar archivos.",
        )

        parser.add_argument(
            "--eliminar",
            action="store_true",
            help="Autoriza la eliminación física de archivos.",
        )

    def recorrer_archivos(self, storage, directorio):
        try:
            directorios, archivos = storage.listdir(directorio)
        except FileNotFoundError:
            return

        for archivo in archivos:
            yield posixpath.join(directorio, archivo)

        for subdirectorio in directorios:
            yield from self.recorrer_archivos(
                storage,
                posixpath.join(directorio, subdirectorio),
            )

    def handle(self, *args, **options):
        eliminar = (
            options["eliminar"]
            and not options["dry_run"]
        )

        storage = Imagen._meta.get_field(
            "imagen_procesada"
        ).storage

        revisados = 0
        candidatos = 0
        eliminados = 0
        errores = 0

        self.stdout.write(
            "Modo: ELIMINACIÓN"
            if eliminar
            else "Modo: SIMULACIÓN"
        )

        for nombre in self.recorrer_archivos(
            storage,
            "imagenes/procesadas",
        ):
            revisados += 1

            try:
                if not es_archivo_huerfano(nombre):
                    continue

                candidatos += 1

                if eliminar:
                    # Revalidar antes de eliminar.
                    if es_archivo_huerfano(nombre):
                        storage.delete(nombre)
                        eliminados += 1

                        self.stdout.write(
                            f"Eliminado: {nombre}"
                        )
                else:
                    self.stdout.write(
                        f"Candidato: {nombre}"
                    )

            except Exception as exc:
                errores += 1

                self.stderr.write(
                    f"Error en {nombre}: {exc}"
                )

        self.stdout.write("")
        self.stdout.write("Resumen de limpieza")
        self.stdout.write(f"Archivos revisados: {revisados}")
        self.stdout.write(f"Candidatos: {candidatos}")
        self.stdout.write(f"Eliminados: {eliminados}")
        self.stdout.write(f"Errores: {errores}")
