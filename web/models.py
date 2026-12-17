from django.db import models, router
from django.db.models import F, Q
from django.utils import timezone
from decimal import Decimal
from django.conf import settings
from django.core.validators import MinValueValidator
from web.storage import private_media_storage
from django.core.exceptions import ValidationError

class Estado(models.Model):
    nombre = models.CharField(max_length=50, unique=True)
    abreviacion = models.CharField(max_length=10, unique=True)

    def __str__(self):
        return self.nombre


class Ciudad(models.Model):
    codigo_ciudad = models.CharField(max_length=6, unique=True)
    estado = models.ForeignKey(Estado, on_delete=models.PROTECT, related_name='ciudades')
    nombre = models.CharField(max_length=120)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['estado', 'nombre'], name='uq_ciudad_estado_nombre')]

    def __str__(self):
        return f'{self.nombre}, {self.estado.abreviacion}'


class Sector(models.Model):
    ciudad = models.ForeignKey(Ciudad, on_delete=models.PROTECT, related_name='sectores')
    codigo_sector = models.CharField(max_length=9, unique=True) # codigo_ciudad + nnn consecutivo
    nombre = models.CharField(max_length=120)
    usuario = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='sector', null=True, blank=True)
    representante = models.CharField(max_length=160)
    telefono1 = models.CharField(max_length=25)
    telefono2 = models.CharField(max_length=25, blank=True)
    email = models.EmailField(blank=True)
    instagram = models.CharField(max_length=120, blank=True)
    direccion = models.TextField(blank=True)
    ine = models.ImageField(
        upload_to="sectores/ine/%Y/%m/",
        storage=private_media_storage,
        blank=True,
        null=True,
    )

    class Meta:
        constraints = [models.UniqueConstraint(fields=['ciudad', 'nombre'], name='uq_sector_ciudad_nombre')]

    @property
    def estado(self):
        return self.ciudad.estado

    def __str__(self):
        return f'{self.nombre} - {self.ciudad}'


class UnidadVenta(models.Model):

    sector = models.ForeignKey(
        Sector,
        on_delete=models.PROTECT,
        related_name="unidades_venta",
    )

    usuario = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="unidad_venta",
        verbose_name="Usuario de la Unidad de Venta",
    )

    nombre = models.CharField(max_length=160)

    whatsapp = models.CharField(max_length=25)

    comentarios = models.TextField(blank=True)

    activo = models.BooleanField(
        default=True,
        db_index=True,
        verbose_name="Activo",
        help_text=(
            "Indica si la Unidad de Venta "
            "puede solicitar el procesamiento de fotografías."
        ),
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["sector", "nombre"],
                name="uq_unidad_venta_sector_nombre",
                violation_error_message=(
                    "Ya existe una Unidad de Venta "
                    "con este nombre en el Sector seleccionado."
                ),
            ),
        ]

    def _validar_sector_inmutable(self, *, using=None):

        if self.pk is None:
            return

        using = using or router.db_for_write(
            type(self),
            instance=self,
        )

        sector_original_id = (
            type(self)._base_manager
            .using(using)
            .filter(pk=self.pk)
            .values_list("sector_id", flat=True)
            .first()
        )

        if (
            sector_original_id is not None
            and self.sector_id != sector_original_id
        ):

            raise ValidationError({
                "sector": (
                    "No se permite cambiar el Sector "
                    "de una Unidad de Venta existente."
                ),
            })

    def clean(self):

        super().clean()

        self._validar_sector_inmutable()

    def save(self, *args, **kwargs):

        self._validar_sector_inmutable(
            using=kwargs.get("using"),
        )

        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.nombre} ({self.sector.nombre})"


class Precio(models.Model):
    fecha_inicio = models.DateField(unique=True)
    precio_vigente = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal('0.01'))])

    class Meta:
        ordering = ['-fecha_inicio']

    def __str__(self):
        return f'{self.fecha_inicio}: {self.precio_vigente}'


class Pago(models.Model):
    class FormaPago(models.TextChoices):
        TRANSFERENCIA = "TRANSFERENCIA", "Transferencia SPEI"
        DEPOSITO = "DEPOSITO", "Depósito bancario"
        EFECTIVO = "EFECTIVO", "Efectivo"

    codigo_pago = models.CharField(max_length=40, unique=True)
    sector = models.ForeignKey(Sector, on_delete=models.PROTECT, related_name='pagos')
    anio = models.PositiveSmallIntegerField()
    semana = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    importe_pagado = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal('0.01'))])
    fecha_pago = models.DateTimeField(default=timezone.now)
    paquetes_pagados = models.PositiveIntegerField() # importe_pagado / precio
    creditos_usados = models.PositiveIntegerField(default=0) # 1 credito incluye  3 imagenes
    creditos_reservados = models.PositiveIntegerField(default=0)
    precio_unitario = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal('0.01'))])
    pago_consumido = models.BooleanField(
        default=False,
        db_index=True,
        verbose_name="Pago consumido",
        help_text="Indica que todos los créditos del pago fueron utilizados."
    )

    # Datos del pago
    forma_pago = models.CharField(
        max_length=15,
        choices=FormaPago.choices,
        null=True,
        blank=True,
        verbose_name="Forma de pago",
    )

    referencia_pago = models.CharField(
        max_length=150,
        null=True,
        blank=True,
        unique=True,
        verbose_name="Referencia del pago",
    )

    observaciones = models.TextField(
        blank=True,
        default="",
        verbose_name="Observaciones",
    )

    # Auditoría del registro
    registrado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="pagos_registrados",
        verbose_name="Registrado por",
    )

    fecha_registro = models.DateTimeField(
        null=True,
        blank=True,
        editable=False,
        verbose_name="Fecha de registro",
    )

    # Prevención de registros duplicados
    clave_idempotencia = models.UUIDField(
        null=True,
        blank=True,
        unique=True,
        editable=False,
    )

    # Cancelación del pago
    cancelado = models.BooleanField(
        default=False,
        db_index=True,
        verbose_name="Pago cancelado",
    )

    fecha_cancelacion = models.DateTimeField(
        null=True,
        blank=True,
        editable=False,
        verbose_name="Fecha de cancelación",
    )

    cancelado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="pagos_cancelados",
        verbose_name="Cancelado por",
    )

    motivo_cancelacion = models.TextField(
        blank=True,
        default="",
        verbose_name="Motivo de cancelación",
    )

    # Reposición de pagos
    pago_origen = models.OneToOneField(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="pago_reposicion",
        verbose_name="Pago original",
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(semana__gte=1, semana__lte=53),
                name="ck_pago_semana"
            ),
            models.CheckConstraint(
                condition=Q(
                    paquetes_pagados__gte=1,
                    creditos_usados__lte=(
                        F("paquetes_pagados") -
                        F("creditos_reservados")
                    )
                ),
                name="ck_pago_consumo"
            ),
            models.CheckConstraint(
                condition=Q(
                    importe_pagado__gt=0,
                    precio_unitario__gt=0,
                ),
                name="ck_pago_importes"
            ),
            models.CheckConstraint(
                condition=(
                    Q(forma_pago__isnull=True)
                    | Q(forma_pago__in=[
                        "TRANSFERENCIA",
                        "DEPOSITO",
                        "EFECTIVO",
                    ])
                ),
                name="ck_pago_forma"
            ),
            models.CheckConstraint(
                condition=(
                    Q(forma_pago__isnull=True)
                    | Q(forma_pago="EFECTIVO")
                    | (
                        Q(referencia_pago__isnull=False)
                        & ~Q(referencia_pago="")
                    )
                ),
                name="ck_pago_referencia"
            ),
            models.CheckConstraint(
                condition=(
                    Q(forma_pago__isnull=True)
                    | Q(
                        registrado_por__isnull=False,
                        fecha_registro__isnull=False,
                        clave_idempotencia__isnull=False,
                    )
                ),
                name="ck_pago_registro"
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        cancelado=False,
                        fecha_cancelacion__isnull=True,
                        cancelado_por__isnull=True,
                        motivo_cancelacion="",
                    )
                    | (
                        Q(
                            cancelado=True,
                            fecha_cancelacion__isnull=False,
                            cancelado_por__isnull=False,
                            creditos_usados=0,
                            creditos_reservados=0,
                        )
                        & ~Q(motivo_cancelacion="")
                    )
                ),
                name="ck_pago_cancelacion"
            ),
        ]

    def _validar_sector_inmutable(self, *, using=None):

        if self.pk is None:
            return

        using = using or router.db_for_write(
            type(self),
            instance=self,
        )

        sector_original_id = (
            type(self)._base_manager
            .using(using)
            .filter(pk=self.pk)
            .values_list("sector_id", flat=True)
            .first()
        )

        if (
            sector_original_id is not None
            and self.sector_id != sector_original_id
        ):

            raise ValidationError({
                "sector": (
                    "No se permite cambiar el Sector "
                    "propietario de un Pago registrado."
                ),
            })

    def clean(self):

        super().clean()

        self._validar_sector_inmutable()

    def save(self, *args, **kwargs):

        self._validar_sector_inmutable(
            using=kwargs.get("using"),
        )

        return super().save(*args, **kwargs)

    @property
    def creditos_disponibles(self):
        return (
            self.paquetes_pagados
            - self.creditos_usados
            - self.creditos_reservados
        )

    def __str__(self):
        return self.codigo_pago

# Fechas en PaqueteImagen
# fecha_creacion        Se crea el proceso
# fecha_cierre          El cliente selecciona las imagenes y se le envian 
# fecha_inicio_proceso	Cuando el paquete cambie a PROCESANDO.
# fecha_fin_proceso	    Cuando termine exitosamente la generación de imágenes y cambie a LISTO.
class PaqueteImagen(models.Model):

    class EstadoPaquete(models.TextChoices):
        RECIBIDO = "RECIBIDO", "Recibido"
        PROCESANDO = "PROCESANDO", "Procesando"
        LISTO = "LISTO", "Listo para seleccionar"
        CERRADO = "CERRADO", "Cerrado"
        ERROR = "ERROR", "Error"
        CANCELADO = "CANCELADO", "Cancelado"

    class EstadoCredito(models.TextChoices):
        NUEVO = "NUEVO", "Nuevo"
        RESERVADO = "RESERVADO", "Reservado"
        CONSUMIDO = "CONSUMIDO", "Consumido"
        LIBERADO = "LIBERADO", "Liberado"

    numero_paquete = models.PositiveSmallIntegerField()
    unidad_venta = models.ForeignKey(
        UnidadVenta,
        on_delete=models.PROTECT,
        related_name="paquetes"
    )

    pago = models.ForeignKey(
        Pago,
        on_delete=models.PROTECT,
        related_name="paquetes",
        null=True,
        blank=True
    )
    codigo_proceso = models.CharField(
        max_length=40,
        db_index=True
    ) # liga los 2 paquetes especialmente util cuando el Pago viene de diferentes Pagos
    imagen_original = models.ImageField(
        upload_to="imagenes/originales/%Y/%m/",
        blank=True,
    )
    fecha_creacion = models.DateTimeField(
        default=timezone.now
    )

    estado = models.CharField(
        max_length=12,
        choices=EstadoPaquete.choices,
        default=EstadoPaquete.RECIBIDO
    )

    estado_credito = models.CharField(
        max_length=12,
        choices=EstadoCredito.choices,
        default=EstadoCredito.NUEVO
    )

    email_destino = models.EmailField(blank=True)

    whatsapp_destino = models.CharField(
        max_length=25,
        blank=True
    )

    fecha_cierre = models.DateTimeField(
        null=True,
        blank=True
    )

    fecha_inicio_proceso = models.DateTimeField(
        null=True,
        blank=True,
        db_index=True,
        verbose_name="Fecha de inicio de procesamiento",
    )

    fecha_fin_proceso = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Fecha de fin de procesamiento",
    )

    fecha_liberacion_credito = models.DateTimeField(
        null=True,
        blank=True,
        db_index=True,
        editable=False,
        verbose_name="Fecha de liberación del crédito",
    )

    token_procesamiento = models.UUIDField(
        null=True,
        blank=True,
        editable=False,
        verbose_name="Token de procesamiento",
    )

    lease_procesamiento_hasta = models.DateTimeField(
        null=True,
        blank=True,
        db_index=True,
        verbose_name="Vencimiento del permiso de procesamiento",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["codigo_proceso", "numero_paquete"],
                name="uq_proceso_numero_paquete"
            ),
        ]

    def __str__(self):
        return (
            f"{self.codigo_proceso} - "
            f"Paquete {self.numero_paquete}"
        )


class Fondo(models.Model):
    codigo_fondo = models.CharField(
        max_length=30,
        unique=True
    )
    imagen = models.ImageField(
        upload_to="fondos/%Y/%m/"
    )
    activo = models.BooleanField(
        default=True,
        db_index=True,
        verbose_name="Activo",
    )


    def __str__(self):
        return self.codigo_fondo


class Imagen(models.Model):
# Cada registro de Imagen representará una de las seis imágenes generadas con un fondo diferente.
    class EstadoProceso(models.TextChoices):
        PROCESANDO = "PROCESANDO", "Procesando"
        PROCESADA = "PROCESADA", "Procesada"
        ERROR = "ERROR", "Error"
        ENVIADA = "ENVIADA", "Enviada"

    paquete = models.ForeignKey(
        PaqueteImagen,
        on_delete=models.PROTECT,
        related_name="imagenes"
    )

    codigo_imagen = models.CharField(
        max_length=50,
        unique=True
    )

    fondo = models.ForeignKey(
        Fondo,
        on_delete=models.PROTECT,
        related_name="imagenes"
    )

    imagen_procesada = models.ImageField(
        upload_to="imagenes/procesadas/%Y/%m/",
        blank=True,
        null=True
    )

    estado_proceso = models.CharField(
        max_length=12,
        choices=EstadoProceso.choices,
        default=EstadoProceso.PROCESANDO
    )

    seleccionada = models.BooleanField(
        default=False
    )

    fecha_envio = models.DateTimeField(
        null=True,
        blank=True
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["paquete", "fondo"],
                name="uq_imagen_paquete_fondo"
            )
        ]

    def __str__(self):
        return self.codigo_imagen


class IntentoEntrega(models.Model):

    class Canal(models.TextChoices):
        EMAIL = "EMAIL", "Correo electrónico"
        WHATSAPP = "WHATSAPP", "WhatsApp"

    class Estado(models.TextChoices):
        PENDIENTE = "PENDIENTE", "Pendiente"
        ENVIANDO = "ENVIANDO", "Enviando"
        ENVIADO = "ENVIADO", "Enviado"
        ERROR = "ERROR", "Error"

    class ResultadoRevision(models.TextChoices):
        CONFIRMADA = "CONFIRMADA", "Entrega confirmada"
        NO_REALIZADA = "NO_REALIZADA", "Entrega no realizada"
        INCIERTA = "INCIERTA", "Resultado incierto"

    revisado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="intentos_entrega_revisados",
    )

    fecha_revision = models.DateTimeField(
        null=True,
        blank=True,
    )

    resultado_revision = models.CharField(
        max_length=20,
        choices=ResultadoRevision.choices,
        blank=True,
        default="",
    )

    observaciones_revision = models.TextField(
        blank=True,
        default="",
    )

    codigo_proceso = models.CharField(
        max_length=40,
        db_index=True,
    )

    canal = models.CharField(
        max_length=10,
        choices=Canal.choices,
    )

    destinatario = models.CharField(
        max_length=254,
    )

    estado = models.CharField(
        max_length=12,
        choices=Estado.choices,
        default=Estado.PENDIENTE,
    )

    clave_idempotencia = models.CharField(
        max_length=100,
        unique=True,
    )

    fecha_creacion = models.DateTimeField(
        default=timezone.now,
    )

    fecha_envio = models.DateTimeField(
        null=True,
        blank=True,
    )

    fecha_autorizacion = models.DateTimeField(
        null=True,
        blank=True,
    )

    fecha_inicio_envio = models.DateTimeField(
        null=True,
        blank=True,
    )

    mensaje_error = models.TextField(
        blank=True,
    )

    autorizado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="intentos_entrega_autorizados",
    )

    motivo_autorizacion = models.TextField(
        blank=True,
    )

    def __str__(self):
        return (
            f"{self.codigo_proceso} - "
            f"{self.canal} - {self.estado}"
        )

class EventoWhatsApp(models.Model):

    class Tipo(models.TextChoices):
        MENSAJE = "MENSAJE", "Mensaje entrante"
        ESTADO = "ESTADO", "Estado de mensaje"

    class EstadoProcesamiento(models.TextChoices):
        PENDIENTE = "PENDIENTE", "Pendiente"
        PROCESANDO = "PROCESANDO", "Procesando"
        PROCESADO = "PROCESADO", "Procesado"
        ERROR = "ERROR", "Error"

    clave_evento = models.CharField(
        max_length=64,
        unique=True,
    )

    tipo = models.CharField(
        max_length=10,
        choices=Tipo.choices,
    )

    mensaje_id = models.CharField(
        max_length=255,
        db_index=True,
    )

    telefono = models.CharField(
        max_length=30,
        blank=True,
        default="",
    )

    estado_mensaje = models.CharField(
        max_length=30,
        blank=True,
        default="",
    )

    contenido = models.JSONField()

    estado_procesamiento = models.CharField(
        max_length=12,
        choices=EstadoProcesamiento.choices,
        default=EstadoProcesamiento.PENDIENTE,
        db_index=True,
    )

    fecha_recepcion = models.DateTimeField(
        default=timezone.now,
    )

    fecha_procesamiento = models.DateTimeField(
        null=True,
        blank=True,
    )

    mensaje_error = models.TextField(
        blank=True,
        default="",
    )

    intentos_procesamiento = models.PositiveSmallIntegerField(
        default=0,
    )

    fecha_proximo_intento = models.DateTimeField(
        null=True,
        blank=True,
        default=None,
    )

    fecha_ultimo_intento = models.DateTimeField(
        null=True,
        blank=True,
        default=None,
    )

    class Meta:
        ordering = ["-fecha_recepcion"]
        verbose_name = "Evento de WhatsApp"
        verbose_name_plural = "Eventos de WhatsApp"

    def __str__(self):
        return (
            f"{self.tipo} - "
            f"{self.mensaje_id} - "
            f"{self.estado_procesamiento}"
        )

class IntentoEntregaImagen(models.Model):

    class Estado(models.TextChoices):
        PENDIENTE = "PENDIENTE", "Pendiente"
        ENVIANDO = "ENVIANDO", "Enviando"
        ACEPTADA = "ACEPTADA", "Aceptada por Meta"
        ENVIADA = "ENVIADA", "Enviada por Meta"
        ENTREGADA = "ENTREGADA", "Entregada"
        LEIDA = "LEIDA", "Leída"
        ERROR = "ERROR", "Error"
        INCIERTA = "INCIERTA", "Resultado incierto"

    intento = models.ForeignKey(
        IntentoEntrega,
        on_delete=models.PROTECT,
        related_name="imagenes_entrega",
    )

    imagen = models.ForeignKey(
        Imagen,
        on_delete=models.PROTECT,
        related_name="intentos_entrega",
    )

    estado = models.CharField(
        max_length=12,
        choices=Estado.choices,
        default=Estado.PENDIENTE,
        db_index=True,
    )

    meta_message_id = models.CharField(
        max_length=255,
        null=True,
        blank=True,
        default=None,
        unique=True,
    )

    fecha_creacion = models.DateTimeField(
        default=timezone.now,
    )

    fecha_inicio_envio = models.DateTimeField(
        null=True,
        blank=True,
    )

    fecha_aceptacion = models.DateTimeField(
        null=True,
        blank=True,
    )

    fecha_entrega = models.DateTimeField(
        null=True,
        blank=True,
    )

    fecha_lectura = models.DateTimeField(
        null=True,
        blank=True,
    )

    mensaje_error = models.TextField(
        blank=True,
        default="",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["intento", "imagen"],
                name="uq_intento_entrega_imagen",
            ),
        ]
        ordering = ["pk"]

    def __str__(self):
        return (
            f"{self.intento_id} - "
            f"{self.imagen.codigo_imagen} - "
            f"{self.estado}"
        )

class IntentoProcesamiento(models.Model):

    class Estado(models.TextChoices):
        PENDIENTE = "PENDIENTE", "Pendiente"
        EN_PROCESO = "EN_PROCESO", "En proceso"
        EXITOSO = "EXITOSO", "Exitoso"
        ERROR = "ERROR", "Error"
        TIMEOUT = "TIMEOUT", "Tiempo agotado"
        INTERRUMPIDO = "INTERRUMPIDO", "Interrumpido"

    class OrigenCancelacion(models.TextChoices):
        ADMINISTRATIVA = "ADMINISTRATIVA", "Administrativa"
        AUTOMATICA = "AUTOMATICA", "Automática"

    codigo_proceso = models.CharField(
        max_length=40,
        db_index=True,
    )

    numero_intento = models.PositiveIntegerField()

    token_procesamiento = models.UUIDField(
        null=True,
        blank=True,
        unique=True,
        editable=False,
    )

    estado = models.CharField(
        max_length=16,
        choices=Estado.choices,
        default=Estado.EN_PROCESO,
    )

    fecha_creacion = models.DateTimeField(
        default=timezone.now,
    )

    fecha_inicio = models.DateTimeField(
        null=True,
        blank=True,
    )

    fecha_fin = models.DateTimeField(
        null=True,
        blank=True,
    )

    tipo_error = models.CharField(
        max_length=120,
        blank=True,
        default="",
    )

    mensaje_error = models.TextField(
        blank=True,
        default="",
    )

    autorizado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="intentos_procesamiento_autorizados",
        null=True,
        blank=True,
    )

    fecha_autorizacion = models.DateTimeField(
        null=True,
        blank=True,
    )

    motivo_autorizacion = models.TextField(
        blank=True,
        default="",
    )

    cancelado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="procesamientos_cancelados",
        null=True,
        blank=True,
    )

    origen_cancelacion = models.CharField(
        max_length=16,
        choices=OrigenCancelacion.choices,
        blank=True,
        default="",
    )

    fecha_cancelacion = models.DateTimeField(
        null=True,
        blank=True,
    )

    motivo_cancelacion = models.TextField(
        blank=True,
        default="",
    )

    class Meta:
        ordering = ["numero_intento", "pk"]

        verbose_name = "Intento de procesamiento"
        verbose_name_plural = "Intentos de procesamiento"

        constraints = [
            models.UniqueConstraint(
                fields=["codigo_proceso", "numero_intento"],
                name="uq_proceso_intento",
            ),
            models.CheckConstraint(
                condition=Q(numero_intento__gte=1),
                name="ck_proc_intento_numero",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        estado="PENDIENTE",
                        autorizado_por__isnull=False,
                        token_procesamiento__isnull=True,
                        fecha_inicio__isnull=True,
                        fecha_fin__isnull=True,
                    )
                    | Q(
                        estado="EN_PROCESO",
                        token_procesamiento__isnull=False,
                        fecha_inicio__isnull=False,
                        fecha_fin__isnull=True,
                    )
                    | Q(
                        estado__in=[
                            "EXITOSO",
                            "ERROR",
                            "TIMEOUT",
                            "INTERRUMPIDO",
                        ],
                        token_procesamiento__isnull=False,
                        fecha_inicio__isnull=False,
                        fecha_fin__isnull=False,
                    )
                ),
                name="ck_proc_intento_ciclo",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        autorizado_por__isnull=True,
                        fecha_autorizacion__isnull=True,
                        motivo_autorizacion="",
                    )
                    | (
                        Q(
                            autorizado_por__isnull=False,
                            fecha_autorizacion__isnull=False,
                        )
                        & ~Q(motivo_autorizacion="")
                    )
                ),
                name="ck_proc_intento_autorizacion",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        origen_cancelacion="",
                        cancelado_por__isnull=True,
                        fecha_cancelacion__isnull=True,
                        motivo_cancelacion="",
                    )
                    | (
                        Q(
                            estado__in=[
                                "ERROR",
                                "TIMEOUT",
                                "INTERRUMPIDO",
                            ],
                            origen_cancelacion="ADMINISTRATIVA",
                            cancelado_por__isnull=False,
                            fecha_cancelacion__isnull=False,
                        )
                        & ~Q(motivo_cancelacion="")
                    )
                    | (
                        Q(
                            estado__in=[
                                "ERROR",
                                "TIMEOUT",
                                "INTERRUMPIDO",
                            ],
                            origen_cancelacion="AUTOMATICA",
                            cancelado_por__isnull=True,
                            fecha_cancelacion__isnull=False,
                        )
                        & ~Q(motivo_cancelacion="")
                    )
                ),
                name="ck_proc_intento_cancelacion",
            ),
            models.CheckConstraint(
                condition=(
                    Q(fecha_fin__isnull=True)
                    | Q(fecha_fin__gte=F("fecha_inicio"))
                ),
                name="ck_proc_intento_fechas",
            ),
        ]

    def __str__(self):
        return (
            f"{self.codigo_proceso} - "
            f"Intento {self.numero_intento} - "
            f"{self.get_estado_display()}"
        )

class VentaFotografias(models.Model):

    class EstadoVenta(models.TextChoices):
        PENDIENTE = "PENDIENTE", "Pendiente de pago"
        PAGADO = "PAGADO", "Pagado"
        CANCELADO = "CANCELADO", "Cancelado"

    codigo_proceso = models.CharField(
        max_length=40,
        unique=True,
    )

    unidad_venta = models.ForeignKey(
        UnidadVenta,
        on_delete=models.PROTECT,
        related_name="ventas_fotografias",
    )

    estado = models.CharField(
        max_length=12,
        choices=EstadoVenta.choices,
        default=EstadoVenta.PENDIENTE,
        db_index=True,
    )

    fecha_creacion = models.DateTimeField(
        default=timezone.now,
    )

    fecha_pago = models.DateTimeField(
        null=True,
        blank=True,
    )

    confirmado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="ventas_fotografias_confirmadas",
    )

    version_autorizacion = models.PositiveIntegerField(
        default=1,
    )

    evento_solicitud = models.ForeignKey(
        EventoWhatsApp,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="ventas_fotografias",
    )

    class Meta:
        ordering = ["-fecha_creacion", "-pk"]

        verbose_name = "Venta de fotografías"
        verbose_name_plural = "Ventas de fotografías"

        constraints = [
            models.CheckConstraint(
                condition=Q(
                    version_autorizacion__gte=1,
                ),
                name="ck_venta_version_autorizacion",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        estado="PAGADO",
                        fecha_pago__isnull=False,
                        confirmado_por__isnull=False,
                    )
                    |
                    Q(
                        estado__in=[
                            "PENDIENTE",
                            "CANCELADO",
                        ],
                        fecha_pago__isnull=True,
                        confirmado_por__isnull=True,
                    )
                ),
                name="ck_venta_estado_pago",
            ),
        ]

        indexes = [
            models.Index(
                fields=["unidad_venta", "estado"],
                name="idx_venta_uv_estado",
            ),
        ]

    def __str__(self):
        return (
            f"{self.codigo_proceso} - "
            f"{self.get_estado_display()}"
        )
