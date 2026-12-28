"""Documentos soporte (compras a quien no está obligado a facturar) y sus notas de ajuste, validados por la DIAN con Factus.

Siguen el mismo flujo de la factura electrónica: «Registrar» guarda el documento en el sistema y «Validar» (en el listado)
lo envía a la DIAN. No se envían por correo (Factus tampoco lo hace): se imprimen. Mientras no esté validado se puede editar (el documento soporte) o eliminar.
"""
from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils import timezone

from core.pos import taxes
from core.security.registry import perms_for

FORMAS_PAGO = (('contado', 'Contado'), ('credito', 'Crédito'))
MEDIOS_PAGO = (('cash', 'Efectivo'), ('creditCard', 'Tarjeta Crédito'), ('debitCard', 'Tarjeta Débito'),
               ('transfer', 'Transferencia'))
# Impuestos que admite el documento soporte: solo IVA (código 01)
IMPUESTOS = tuple((t.key, t.label) for t in taxes.TAXES if t.code == '01')
# Conceptos de corrección de la nota de ajuste (tabla de Factus)
CONCEPTOS_AJUSTE = (
    ('1', 'Devolución parcial de los bienes y/o no aceptación parcial del servicio'),
    ('2', 'Anulación del documento soporte en adquisiciones efectuadas a sujetos no obligados a expedir factura de venta o documento equivalente'),
    ('3', 'Rebaja o descuento parcial o total'),
    ('4', 'Ajuste de precio'),
    ('5', 'Otros'),
)
CONCEPTO_ANULACION = '2'
ESTADOS_DIAN = (('pendiente', 'Sin enviar'), ('error', 'Falló el último envío'), ('validado', 'Validado por la DIAN'))
CENT = Decimal('0.01')


class DocumentoBase(models.Model):
    proveedor = models.ForeignKey('pos.Client', on_delete=models.PROTECT, verbose_name='Proveedor')
    fecha = models.DateField(default=timezone.localdate, verbose_name='Fecha')
    forma_pago = models.CharField(max_length=10, choices=FORMAS_PAGO, default='contado', verbose_name='Forma de pago')
    vencimiento = models.DateField(null=True, blank=True, verbose_name='Fecha de vencimiento')
    medio_pago = models.CharField(max_length=20, choices=MEDIOS_PAGO, default='cash', verbose_name='Medio de pago')
    observaciones = models.CharField(max_length=250, blank=True, default='', verbose_name='Observaciones')
    total_bruto = models.DecimalField(max_digits=16, decimal_places=2, default=0, verbose_name='Total bruto')
    total_impuestos = models.DecimalField(max_digits=16, decimal_places=2, default=0, verbose_name='Impuestos')
    total_retenciones = models.DecimalField(max_digits=16, decimal_places=2, default=0, verbose_name='Total retenciones')
    total = models.DecimalField(max_digits=16, decimal_places=2, default=0, verbose_name='Total')
    estado_dian = models.CharField(max_length=10, choices=ESTADOS_DIAN, default='pendiente', verbose_name='Estado DIAN')
    error_dian = models.TextField(blank=True, default='', verbose_name='Último error de Factus')
    numero = models.CharField(max_length=40, blank=True, default='', db_index=True, verbose_name='Número DIAN')
    prefijo = models.CharField(max_length=20, blank=True, default='', verbose_name='Prefijo')
    resolucion = models.CharField(max_length=40, blank=True, default='', verbose_name='Resolución')
    cuds = models.CharField(max_length=200, blank=True, default='', verbose_name='CUDS')
    qr_url = models.URLField(max_length=500, blank=True, default='', verbose_name='QR')
    pdf_url = models.URLField(max_length=500, blank=True, default='', verbose_name='Enlace público')
    validado_en = models.DateTimeField(null=True, blank=True, verbose_name='Validado el')
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True

    @property
    def validado(self):
        return self.estado_dian == 'validado'

    def recalcular(self):
        lineas = list(self.lineas.all())
        self.total_bruto = sum((l.base for l in lineas), Decimal(0))
        self.total_impuestos = sum((l.valor_impuesto for l in lineas), Decimal(0))
        self.total_retenciones = sum((l.valor_retenciones for l in lineas), Decimal(0))
        self.total = self.total_bruto + self.total_impuestos
        self.save(update_fields=['total_bruto', 'total_impuestos', 'total_retenciones', 'total', 'actualizado'])

    def proveedor_json(self):
        p = self.proveedor
        doc = p.document_type
        return {'id': p.id, 'dni': p.dni, 'dv': p.dv or '', 'names': p.names, 'email': p.email or '',
                'document_type': doc.abbreviation if doc else '', 'text': p.get_full_name()}

    def base_json(self):
        return {
            'id': self.id, 'fecha': self.fecha.strftime('%Y-%m-%d'), 'proveedor': self.proveedor_json(),
            'forma_pago': self.forma_pago, 'forma_pago_nombre': self.get_forma_pago_display(),
            'vencimiento': self.vencimiento.strftime('%Y-%m-%d') if self.vencimiento else '',
            'medio_pago': self.medio_pago, 'medio_pago_nombre': self.get_medio_pago_display(),
            'observaciones': self.observaciones,
            'total_bruto': float(self.total_bruto), 'total_impuestos': float(self.total_impuestos),
            'total_retenciones': float(self.total_retenciones), 'total': float(self.total),
            'estado_dian': self.estado_dian, 'estado_dian_nombre': self.get_estado_dian_display(), 'error_dian': self.error_dian,
            'validado': self.validado, 'numero': self.numero, 'cuds': self.cuds, 'pdf_url': self.pdf_url,
            'creado': timezone.localtime(self.creado).strftime('%Y-%m-%d %H:%M'),
        }


class LineaBase(models.Model):
    producto = models.ForeignKey('pos.Product', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    codigo = models.CharField(max_length=40, verbose_name='Referencia')
    nombre = models.CharField(max_length=250, verbose_name='Nombre')
    cantidad = models.DecimalField(max_digits=12, decimal_places=2, default=1, verbose_name='Cantidad')
    precio = models.DecimalField(max_digits=16, decimal_places=2, default=0, verbose_name='Precio unidad')
    descuento = models.DecimalField(max_digits=5, decimal_places=2, default=0, verbose_name='Descuento %')
    impuesto = models.CharField(max_length=20, default=taxes.LEGACY_NO_TAX, verbose_name='Impuesto')
    retenciones = models.JSONField(default=list, blank=True, verbose_name='Retenciones')
    base = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    valor_impuesto = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    valor_retenciones = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    total = models.DecimalField(max_digits=16, decimal_places=2, default=0)

    class Meta:
        abstract = True

    def calcular(self):
        """Base = precio × cantidad − descuento; impuesto y retenciones sobre la base. Total = base + impuesto."""
        bruto = self.precio * self.cantidad
        self.base = (bruto - bruto * self.descuento / 100).quantize(CENT)
        info = taxes.TAX_BY_KEY.get(self.impuesto) or taxes.TAX_BY_KEY[taxes.LEGACY_NO_TAX]
        self.valor_impuesto = (self.base * info.rate / 100).quantize(CENT)
        self.valor_retenciones = sum((self.base * Decimal(str(r).partition(':')[2] or 0) / 100 for r in self.retenciones or []),
                                     Decimal(0)).quantize(CENT)
        self.total = self.base + self.valor_impuesto

    def toJSON(self):
        info = taxes.TAX_BY_KEY.get(self.impuesto)
        return {'id': self.id, 'producto': self.producto_id, 'codigo': self.codigo, 'nombre': self.nombre,
                'cantidad': float(self.cantidad), 'precio': float(self.precio), 'descuento': float(self.descuento),
                'impuesto': self.impuesto, 'impuesto_nombre': info.label if info else self.impuesto,
                'retenciones': list(self.retenciones or []), 'base': float(self.base),
                'valor_impuesto': float(self.valor_impuesto), 'valor_retenciones': float(self.valor_retenciones),
                'total': float(self.total)}


class DocumentoSoporte(DocumentoBase):
    proveedor = models.ForeignKey('pos.Client', on_delete=models.PROTECT, related_name='documentos_soporte', verbose_name='Proveedor')

    class Meta:
        verbose_name = 'Documento soporte'
        verbose_name_plural = 'Documentos soporte'
        ordering = ['-id']
        default_permissions = ()
        permissions = perms_for('documentos.DocumentoSoporte')

    def __str__(self):
        return self.numero or f'DS #{self.id}'

    @property
    def referencia(self):
        return f'DS-{self.id}'

    def toJSON(self, detalle=False):
        item = self.base_json()
        notas = sorted(self.notas_ajuste.all(), key=lambda n: n.id)   # usa el prefetch del listado
        item['tiene_notas'] = bool(notas)
        item['notas'] = [{'id': n.id, 'numero': n.numero or n.referencia, 'validado': n.validado} for n in notas]
        if detalle:
            item['lineas'] = [l.toJSON() for l in self.lineas.order_by('id')]
        return item


class DocumentoSoporteLinea(LineaBase):
    documento = models.ForeignKey(DocumentoSoporte, on_delete=models.CASCADE, related_name='lineas')

    class Meta:
        default_permissions = ()


class NotaAjuste(DocumentoBase):
    documento = models.ForeignKey(DocumentoSoporte, on_delete=models.PROTECT, related_name='notas_ajuste',
                                  verbose_name='Documento soporte')
    proveedor = models.ForeignKey('pos.Client', on_delete=models.PROTECT, related_name='notas_ajuste_soporte', verbose_name='Proveedor')
    concepto = models.CharField(max_length=2, choices=CONCEPTOS_AJUSTE, default=CONCEPTO_ANULACION, verbose_name='Motivo')

    class Meta:
        verbose_name = 'Nota de ajuste'
        verbose_name_plural = 'Notas de ajuste'
        ordering = ['-id']
        default_permissions = ()
        permissions = perms_for('documentos.NotaAjuste')

    def __str__(self):
        return self.numero or f'NA #{self.id}'

    @property
    def referencia(self):
        return f'NA-{self.id}'

    def toJSON(self, detalle=False):
        item = self.base_json()
        item.update({'concepto': self.concepto, 'concepto_nombre': self.get_concepto_display(),
                     'documento': {'id': self.documento_id, 'numero': self.documento.numero}})
        if detalle:
            item['lineas'] = [l.toJSON() for l in self.lineas.order_by('id')]
        return item


class NotaAjusteLinea(LineaBase):
    nota = models.ForeignKey(NotaAjuste, on_delete=models.CASCADE, related_name='lineas')

    class Meta:
        default_permissions = ()
