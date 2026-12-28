"""Módulo Servicio funerario.

Los servicios que se venden son los productos de Bodega > Productos: un solo catálogo para todo el sistema.

- ``ProductoFunerario``: lo que el módulo agrega a un producto: si ocupa una sala de velación y si hace parte de la tabla
  particular (básico o adicional, y su grupo). Los valores particulares son el precio de venta y el de compra del producto.
- ``ClienteFunerario``: clasifica un cliente (de Personas > Clientes) como convenio, particular o plan exequial, y guarda
  sus ``Tarifa``: el valor que se le cobra por cada producto (el mismo servicio vale distinto por cliente).
- ``Sala``: salas de velación, cada una con su color para la agenda.
- ``ServicioFunerario``: un servicio recepcionado (o una cotización particular), con los datos del fallecido, sus líneas
  (``ServicioFunerarioLinea``) y las salas asignadas (``ReservaSala``).
"""
from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils import timezone

from core.pos.models import Client, DocumentType, Municipio, Product
from core.security.registry import perms_for
from core.tenants.estado import TZ_NEGOCIO

TIPOS = (('convenio', 'Convenio'), ('particular', 'Particular'), ('plan_exequial', 'Plan exequial'))
SITIOS = (('hospital', 'Hospital'), ('casa', 'Casa'), ('accidente', 'Accidente'), ('muerte_violenta', 'Muerte violenta'))
GRUPOS = (('funerario', 'Funerario'), ('agencia', 'Servicio de agencia'), ('destino', 'Destino final'))
TABLA_PARTICULAR = (('', 'No está en la tabla particular'), ('basico', 'Básico'), ('adicional', 'Adicional'))
ESTADOS = (('cotizacion', 'Cotización'), ('registrado', 'Registrado'))
COLOR_SALA = '#2563eb'


def _num(valor):
    return float(valor or 0)


def _local(fecha):
    """Fecha y hora en la hora de Colombia, como la escribe un <input type="datetime-local">."""
    return timezone.localtime(fecha, TZ_NEGOCIO).strftime('%Y-%m-%dT%H:%M') if fecha else None


def config_de(producto):
    """Parametrización funeraria de un producto (None si no la tiene: no ocupa sala ni está en la tabla particular)."""
    try:
        return producto.funeraria
    except ProductoFunerario.DoesNotExist:
        return None


class ProductoFunerario(models.Model):
    """Lo que el módulo necesita saber de un producto o servicio de Bodega > Productos (que sigue siendo el único catálogo
    del sistema): si ocupa una sala de velación y si hace parte de la tabla particular. Los valores son los del producto:
    venta particular = precio de venta, costo = precio de compra."""
    producto = models.OneToOneField(Product, on_delete=models.CASCADE, related_name='funeraria', verbose_name='Producto')
    grupo = models.CharField(max_length=12, choices=GRUPOS, default='funerario', verbose_name='Grupo')
    tabla_particular = models.CharField(max_length=10, choices=TABLA_PARTICULAR, blank=True, default='',
                                        verbose_name='En la tabla particular')
    usa_sala = models.BooleanField(default=False, verbose_name='Ocupa una sala de velación')
    horas_sala = models.PositiveSmallIntegerField(default=24, verbose_name='Horas de sala por defecto')
    orden = models.PositiveIntegerField(default=0, verbose_name='Orden')

    @property
    def en_tabla_particular(self):
        return bool(self.tabla_particular) or self.grupo == 'destino'

    def __str__(self):
        return self.producto.name

    def toJSON(self):
        p = self.producto
        return {
            'id': self.id, 'producto': {'id': p.id, 'text': p.name, 'code': p.code, 'activo': p.is_active},
            'nombre': p.name, 'grupo': self.grupo, 'grupo_nombre': self.get_grupo_display(), 'usa_sala': self.usa_sala,
            'horas_sala': self.horas_sala, 'tabla_particular': self.tabla_particular,
            'precio_particular': _num(p.pvp), 'costo': _num(p.price), 'orden': self.orden, 'activo': p.is_active,
        }

    class Meta:
        verbose_name = 'Parametrización funeraria de un producto'
        verbose_name_plural = 'Parametrización de productos'
        ordering = ['grupo', 'orden', 'producto__name']
        default_permissions = ()
        permissions = perms_for('funeraria.ProductoFunerario')


class ClienteFunerario(models.Model):
    cliente = models.OneToOneField(Client, on_delete=models.CASCADE, related_name='perfil_funerario', verbose_name='Cliente')
    tipo = models.CharField(max_length=15, choices=TIPOS, verbose_name='Tipo de cliente')
    zona = models.CharField(max_length=80, blank=True, default='', verbose_name='Prestación en')
    nota = models.CharField(max_length=300, blank=True, default='', verbose_name='Nota')
    activo = models.BooleanField(default=True, verbose_name='Activo')

    def __str__(self):
        return f'{self.cliente.names} ({self.get_tipo_display()})'

    def toJSON(self, con_tarifas=False):
        c = self.cliente
        item = {
            'id': self.id, 'tipo': self.tipo, 'tipo_nombre': self.get_tipo_display(), 'zona': self.zona, 'nota': self.nota,
            'activo': self.activo,
            'cliente': {'id': c.id, 'text': c.get_full_name(), 'names': c.names, 'dni': c.dni, 'mobile': c.mobile or '',
                        'address': c.address or ''},
        }
        if con_tarifas:
            item['tarifas'] = [t.toJSON() for t in self.tarifas.select_related('producto', 'producto__funeraria').order_by('producto__name')]
        else:
            item['num_tarifas'] = self.tarifas.count()
        return item

    class Meta:
        verbose_name = 'Cliente funerario'
        verbose_name_plural = 'Convenios y particulares'
        default_permissions = ()
        permissions = perms_for('funeraria.ClienteFunerario')


class Tarifa(models.Model):
    cliente = models.ForeignKey(ClienteFunerario, on_delete=models.CASCADE, related_name='tarifas')
    producto = models.ForeignKey(Product, on_delete=models.PROTECT, related_name='tarifas_funerarias')
    valor = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor')

    def toJSON(self):
        p = self.producto
        cfg = config_de(p)
        return {'id': self.id, 'servicio': p.id, 'nombre': p.name, 'code': p.code, 'valor': _num(self.valor),
                'usa_sala': bool(cfg and cfg.usa_sala), 'horas_sala': cfg.horas_sala if cfg else 24, 'costo': _num(p.price),
                'activo': p.is_active}

    class Meta:
        unique_together = ('cliente', 'producto')
        default_permissions = ()


class Sala(models.Model):
    nombre = models.CharField(max_length=60, unique=True, verbose_name='Nombre')
    color = models.CharField(max_length=7, default=COLOR_SALA, verbose_name='Color')
    descripcion = models.CharField(max_length=200, blank=True, default='', verbose_name='Descripción')
    orden = models.PositiveIntegerField(default=0, verbose_name='Orden')
    activa = models.BooleanField(default=True, verbose_name='Activa')

    def __str__(self):
        return self.nombre

    def toJSON(self):
        return {'id': self.id, 'nombre': self.nombre, 'color': self.color, 'descripcion': self.descripcion,
                'orden': self.orden, 'activa': self.activa}

    class Meta:
        verbose_name = 'Sala de velación'
        verbose_name_plural = 'Salas de velación'
        ordering = ['orden', 'nombre']
        default_permissions = ()
        permissions = perms_for('funeraria.Sala')


class ServicioFunerario(models.Model):
    tipo = models.CharField(max_length=15, choices=TIPOS, verbose_name='Tipo de servicio')
    estado = models.CharField(max_length=12, choices=ESTADOS, default='registrado', verbose_name='Estado')
    cliente = models.ForeignKey(Client, on_delete=models.PROTECT, null=True, blank=True, related_name='servicios_funerarios',
                                verbose_name='Cliente')
    solicitante = models.CharField(max_length=150, blank=True, default='', verbose_name='Quién llama')
    fallecido_nombre = models.CharField(max_length=150, blank=True, default='', verbose_name='Nombre del fallecido')
    fallecido_tipo_documento = models.ForeignKey(DocumentType, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                                 verbose_name='Tipo de documento')
    fallecido_documento = models.CharField(max_length=20, blank=True, default='', verbose_name='Número de documento')
    ciudad_fallecimiento = models.ForeignKey(Municipio, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                             verbose_name='Ciudad de fallecimiento')
    sitio_fallecimiento = models.CharField(max_length=20, choices=SITIOS, blank=True, default='', verbose_name='Sitio de fallecimiento')
    ciudad_velacion = models.ForeignKey(Municipio, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                        verbose_name='Ciudad de velación')
    ciudad_destino = models.ForeignKey(Municipio, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                       verbose_name='Ciudad de destino final')
    observaciones = models.TextField(blank=True, default='', verbose_name='Observaciones')
    total = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Total')
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    # Lo que falta por diligenciar (para el listado y para la edición). El cliente solo falta en una cotización particular.
    CAMPOS_OPCIONALES = (
        ('solicitante', 'Quién llama'),
        ('fallecido_tipo_documento', 'Tipo de documento del fallecido'),
        ('fallecido_documento', 'Documento del fallecido'),
        ('ciudad_fallecimiento', 'Ciudad de fallecimiento'),
        ('sitio_fallecimiento', 'Sitio de fallecimiento'),
        ('ciudad_velacion', 'Ciudad de velación'),
        ('ciudad_destino', 'Ciudad de destino final'),
    )

    @property
    def numero(self):
        return f'SF-{self.id:05d}' if self.id else ''

    def faltantes(self):
        faltan = []
        if not self.cliente_id:
            faltan.append('Cliente')
        if not self.fallecido_nombre:
            faltan.append('Nombre del fallecido')
        for campo, nombre in self.CAMPOS_OPCIONALES:
            if campo == 'solicitante' and self.tipo != 'convenio':
                continue
            if not getattr(self, campo + '_id' if campo in ('fallecido_tipo_documento', 'ciudad_fallecimiento', 'ciudad_velacion', 'ciudad_destino') else campo):
                faltan.append(nombre)
        lineas = list(self.lineas.all())
        if not lineas:
            faltan.append('Servicios')
        reservados = {r.producto_id for r in self.reservas.all()}
        for linea in lineas:
            if linea.usa_sala and linea.producto_id not in reservados:
                faltan.append(f'Sala para «{linea.nombre}»')
        return faltan

    def recalcular_total(self):
        self.total = sum((l.subtotal for l in self.lineas.all()), Decimal(0))
        self.save(update_fields=['total'])

    @staticmethod
    def _municipio(m):
        return {'id': m.id, 'text': str(m)} if m else None

    def toJSON(self, detalle=False):
        c = self.cliente
        item = {
            'id': self.id, 'numero': self.numero, 'tipo': self.tipo, 'tipo_nombre': self.get_tipo_display(),
            'estado': self.estado, 'estado_nombre': self.get_estado_display(),
            'cliente': {'id': c.id, 'text': c.get_full_name(), 'names': c.names} if c else None,
            'solicitante': self.solicitante, 'fallecido_nombre': self.fallecido_nombre,
            'total': _num(self.total), 'creado': timezone.localtime(self.creado, TZ_NEGOCIO).strftime('%Y-%m-%d %H:%M'),
            'faltantes': self.faltantes(),
            'servicios': [l.nombre + (f' x{l.cantidad}' if l.cantidad != 1 else '') for l in self.lineas.all()],
            'salas': [{'sala': r.sala.nombre, 'color': r.sala.color, 'inicio': _local(r.inicio), 'fin': _local(r.fin)}
                      for r in self.reservas.all()],
        }
        if detalle:
            item.update({
                'fallecido_tipo_documento': self.fallecido_tipo_documento_id,
                'fallecido_documento': self.fallecido_documento,
                'ciudad_fallecimiento': self._municipio(self.ciudad_fallecimiento),
                'sitio_fallecimiento': self.sitio_fallecimiento,
                'ciudad_velacion': self._municipio(self.ciudad_velacion),
                'ciudad_destino': self._municipio(self.ciudad_destino),
                'observaciones': self.observaciones,
                'lineas': [l.toJSON() for l in self.lineas.all()],
                'reservas': [r.toJSON() for r in self.reservas.all()],
            })
        return item

    def __str__(self):
        return f'{self.numero} {self.fallecido_nombre}'

    class Meta:
        verbose_name = 'Servicio funerario'
        verbose_name_plural = 'Servicios funerarios'
        ordering = ['-id']
        default_permissions = ()
        permissions = perms_for('funeraria.ServicioFunerario')


class ServicioFunerarioLinea(models.Model):
    servicio = models.ForeignKey(ServicioFunerario, on_delete=models.CASCADE, related_name='lineas')
    producto = models.ForeignKey(Product, on_delete=models.PROTECT, related_name='+')
    nombre = models.CharField(max_length=150)
    cantidad = models.PositiveIntegerField(default=1)
    valor = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    costo = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    usa_sala = models.BooleanField(default=False)

    @property
    def subtotal(self):
        return self.valor * self.cantidad

    def toJSON(self):
        return {'concepto': self.producto_id, 'nombre': self.nombre, 'cantidad': self.cantidad, 'valor': _num(self.valor),
                'costo': _num(self.costo), 'usa_sala': self.usa_sala}

    class Meta:
        ordering = ['id']
        default_permissions = ()


class ReservaSala(models.Model):
    servicio = models.ForeignKey(ServicioFunerario, on_delete=models.CASCADE, related_name='reservas')
    producto = models.ForeignKey(Product, on_delete=models.PROTECT, related_name='+')
    sala = models.ForeignKey(Sala, on_delete=models.PROTECT, related_name='reservas')
    inicio = models.DateTimeField()
    fin = models.DateTimeField()

    def toJSON(self):
        return {'id': self.id, 'concepto': self.producto_id, 'sala': self.sala_id, 'sala_nombre': self.sala.nombre,
                'color': self.sala.color, 'inicio': _local(self.inicio), 'fin': _local(self.fin)}

    class Meta:
        ordering = ['inicio']
        default_permissions = ()
