from django.db import migrations
from django.db.models import F


def recuperar_fechas_liberacion(apps, schema_editor):

    PaqueteImagen = apps.get_model(
        "web",
        "PaqueteImagen",
    )

    alias = schema_editor.connection.alias

    PaqueteImagen.objects.using(alias).filter(
        estado="CERRADO",
        estado_credito="LIBERADO",
        fecha_cierre__isnull=False,
        fecha_liberacion_credito__isnull=True,
    ).update(
        fecha_liberacion_credito=F("fecha_cierre"),
    )


class Migration(migrations.Migration):

    dependencies = [
        (
            "web",
            "0023_paqueteimagen_fecha_liberacion_credito",
        ),
    ]

    operations = [
        migrations.RunPython(
            recuperar_fechas_liberacion,
            reverse_code=migrations.RunPython.noop,
        ),
    ]
