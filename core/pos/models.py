import os
from datetime import datetime

from django.db import models
from django.db.models import Sum, FloatField
from django.db.models.functions import Coalesce
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.forms import model_to_dict
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo
from django.utils import timezone

from config import settings
from core.pos.choices import GENDER
from core.pos.choices import PAYMENTMETHODS
from core.pos.choices import TRANSFERMETHODS
from core.pos.choices import EXPENSES
from core.pos.choices import SERVICE_TYPE
from core.pos.choices import TYPETMETHODS
from core.pos.choices import TIPO_CONTRATO
from core.pos.choices import PERIODO_NOMINA
from core.pos.choices import STATUS_CHOICES
from core.pos.choices import EMPLOYEE_TRANSACTION_CHOICES
from core.pos.choices import AUTORIZATION_DISCOUNT
from core.pos.choices import PERSON_TYPE
from core.pos.choices import TAX_RESPONSIBILITY
from core.pos.choices import CREDIT_NOTE_OPERATION_TYPE
from core.pos.choices import CREDIT_NOTE_CORRECTION_CONCEPT
from core.pos.choices import FACTUS_ENVIRONMENT
from core.pos.choices import FACTUS_PURPOSE
from core.pos.choices import PAYROLL_DOCUMENT_TYPES
from core.pos.choices import PAYROLL_WORKER_TYPES
from core.pos.choices import PAYROLL_WORKER_SUBTYPES
from core.pos.choices import PAYROLL_PAYMENT_METHODS
from core.pos.choices import PAYROLL_ACCOUNT_TYPES
from core.pos.choices import PAYROLL_PERIOD_CODES
from core.pos.choices import CONTRACT_TO_FACTUS
from core.pos.choices import ELECTRONIC_PAYROLL_STATUS
from core.pos.choices import NON_SALARY_CONCEPTS
from core.pos.choices import PAYROLL_FREQUENCY
from core.pos.choices import PAYROLL_SS_MODE
from core.pos.choices import ARL_RISK_CLASSES
from core.pos.choices import PAYROLL_RUN_STATUS
from core.user.models import User
from core.security.registry import perms_for

class Departamento(models.Model):
    nombre = models.CharField(max_length=100)
    codigo = models.CharField(max_length=10, unique=True)

    def __str__(self):
        return self.nombre


class Municipio(models.Model):
    departamento = models.ForeignKey(Departamento, on_delete=models.CASCADE, related_name='municipios')
    nombre = models.CharField(max_length=100)
    codigo = models.CharField(max_length=10, unique=True)

    def __str__(self):
        # AQUÍ LOGRAS EL FORMATO QUE NECESITAS AUTOMÁTICAMENTE
        return f"{self.departamento.nombre} - {self.nombre}"

class Category(models.Model):
    name = models.CharField(max_length=50, unique=True, verbose_name='Nombre')
    description = models.CharField(max_length=500, null=True, blank=True, verbose_name='Descripción')
    is_active = models.BooleanField(default=True, verbose_name='Estado')

    def __str__(self):
        return self.name

    def toJSON(self):
        item = model_to_dict(self)
        return item

    class Meta:
        verbose_name = 'Categoría'
        verbose_name_plural = 'Categorías'
        default_permissions = ()
        permissions = perms_for('pos.Category')


class Product(models.Model):
    name = models.CharField(max_length=100, verbose_name='Nombre')
    code = models.CharField(max_length=20, unique=True, verbose_name='Código')
    barcode = models.CharField(max_length=50, null=True, blank=True, verbose_name='Código de Barras')
    description = models.CharField(max_length=500, null=True, blank=True, db_index=True, verbose_name='Descripción')
    category = models.ForeignKey(Category, on_delete=models.PROTECT, verbose_name='Categoría')
    price = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Precio de Compra')
    pvp = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Precio de Venta')
    image = models.ImageField(upload_to='product/%Y/%m/%d', null=True, blank=True, verbose_name='Imagen')
    is_service = models.BooleanField(default=False, verbose_name='¿Sin Inventario?')
    # ``with_tax`` ya no se edita: lo calcula ``save()`` a partir de ``tax`` (cobra impuesto si la tarifa es mayor que 0).
    with_tax = models.BooleanField(default=True, verbose_name='¿Se cobra impuesto?')
    # Impuesto del producto (catálogo en core/pos/taxes.py). Vacío = producto anterior a este campo: se deduce de ``with_tax``.
    tax = models.CharField(max_length=20, blank=True, default='', verbose_name='Impuesto')
    # Retenciones que aplican al producto: lista de textos «código:tarifa», p. ej. ['06:0.50', '05:15.00'].
    retentions = models.JSONField(default=list, blank=True, verbose_name='Retenciones')
    stock = models.DecimalField(max_digits=12, decimal_places=3, default=0, verbose_name='Stock')
    is_active = models.BooleanField(default=True, verbose_name='Estado')
    unit_name = models.CharField(max_length=30, default='Unidad', verbose_name='Nombre de la unidad base')
    # Opcional: bajo este nivel el producto se marca "bajo" en los reportes de inventario.
    # Conversión de unidades: en unidad base. Stock por variante: se aplica a cada variante.
    min_stock = models.DecimalField(max_digits=12, decimal_places=3, null=True, blank=True, verbose_name='Stock mínimo')
    # Productos que se venden por peso o fracciones (kilos, litros...): la cantidad vendida admite hasta 3 decimales
    allow_decimals = models.BooleanField(default=False, verbose_name='¿Permite cantidades decimales?')
    uses_presentations = models.BooleanField(default=False, verbose_name='¿Maneja presentaciones?')
    MODE_CONVERSION = 'conversion'
    MODE_VARIANTS = 'variants'
    PRESENTATION_MODES = (
        (MODE_CONVERSION, 'Conversión de unidades (un solo stock)'),
        (MODE_VARIANTS, 'Stock por tamaño o variante'),
    )
    presentation_mode = models.CharField(max_length=20, choices=PRESENTATION_MODES, default=MODE_CONVERSION,
                                         verbose_name='Tipo de presentaciones')

    def __str__(self):
        return self.get_full_name()

    def effective_tax(self):
        """Clave del impuesto del producto. Los anteriores al campo ``tax`` se deducen de «¿se cobra impuesto?»:
        los que cobraban quedan en IVA 19 % y los que no, en Excluido (ver el comando ``sync_product_taxes``)."""
        from core.pos import taxes
        if self.tax in taxes.TAX_BY_KEY:
            return self.tax
        return taxes.DEFAULT_TAX if self.with_tax else taxes.LEGACY_NO_TAX

    def tax_data(self):
        from core.pos import taxes
        return taxes.TAX_BY_KEY[self.effective_tax()]

    def tax_fraction(self):
        """Tarifa de impuesto de una línea de este producto, como fracción (0.19 = 19 %). 0 si no cobra (Excluido o Exento)."""
        return float(self.tax_data().rate) / 100

    def tax_snapshot(self):
        """(impuesto, retenciones) que se copian a la línea de la venta: quedan fijos aunque luego se edite el producto."""
        return self.effective_tax(), list(self.retentions or [])

    def save(self, *args, **kwargs):
        # ``with_tax`` se mantiene sincronizado con el impuesto: el resto del sistema (ventas, compras, facturas) lo sigue leyendo.
        from core.pos import taxes
        update_fields = kwargs.get('update_fields')
        if update_fields is None or {'tax', 'with_tax'} & set(update_fields):
            self.tax = self.effective_tax()
            self.with_tax = taxes.is_taxed(self.tax)
            if update_fields is not None:
                kwargs['update_fields'] = set(update_fields) | {'tax', 'with_tax'}
        super().save(*args, **kwargs)

    def get_full_name(self):
        return f'{self.code} - {self.name} ({self.category.name})'

    def get_short_name(self):
        return f'{self.name} ({self.category.name})'

    def get_image(self):
        if self.image:
            return f'{settings.MEDIA_URL}{self.image}'
        return f'{settings.STATIC_URL}img/default/empty.png'

    def toJSON(self):
        item = model_to_dict(self)
        item['full_name'] = self.get_full_name()
        item['short_name'] = self.get_short_name()
        item['category'] = self.category.toJSON()
        item['price'] = float(self.price)
        item['pvp'] = float(self.pvp)
        item['stock'] = float(self.stock) 
        item['min_stock'] = float(self.min_stock) if self.min_stock is not None else None
        item['image'] = self.get_image()
        tax = self.tax_data()
        item['tax'] = tax.key
        item['tax_label'] = tax.label
        item['tax_rate'] = float(tax.rate)
        item['retentions'] = list(self.retentions or [])
        return item

    def cost_per_sale_unit(self, presentation=None, factor=1, own_stock=False):
        """Costo de UNA unidad vendida (la presentación elegida), para guardarlo en el detalle de la venta.

        None = no se conoce (producto sin precio de compra).
        """
        if own_stock and presentation is not None:
            cost = presentation.price
        else:
            cost = self.price * Decimal(str(factor))
        return cost.quantize(Decimal('0.01')) if cost and cost > 0 else None

    def has_own_stock_variants(self):
        """¿Cada presentación lleva su propio stock (modo variantes)?"""
        return self.uses_presentations and self.presentation_mode == self.MODE_VARIANTS

    def sale_options(self):
        """Formas de vender el producto: la unidad base y, si maneja presentaciones, las activas.

        Modo conversión: ``factor`` = cuántas unidades base descuenta del stock cada unidad vendida.
        Modo variantes: cada opción (incluida la base) tiene su propio ``stock`` y el factor es 1.
        """
        own = self.has_own_stock_variants()
        options = [{
            'presentation_id': None, 'name': self.unit_name or 'Unidad', 'factor': 1.0,
            'pvp': float(self.pvp), 'price': float(self.price), 'barcode': self.barcode, 'is_base': True,
            'own_stock': own, 'stock': float(self.stock) if own else None,
        }]
        if self.uses_presentations:
            order = ('id',) if own else ('factor', 'id')
            options += [p.toOption(own) for p in self.presentations.filter(is_active=True).order_by(*order)]
        return options

    def stock_summary(self):
        """Stock listo para mostrar: {'mode', 'total', 'unit', 'items': [{'name', 'stock'}]}."""
        if self.is_service:
            return {'mode': 'service', 'total': None, 'unit': '', 'items': []}
        if self.has_own_stock_variants():
            items = [{'name': self.unit_name or 'Unidad', 'stock': float(self.stock)}]
            items += [{'name': p.name, 'stock': float(p.stock)}
                      for p in sorted((p for p in self.presentations.all() if p.is_active), key=lambda p: p.id)]
            return {'mode': 'variants', 'total': sum(i['stock'] for i in items), 'unit': '', 'items': items}
        items = []
        if self.uses_presentations:
            # Cuántas de cada presentación caben hoy en el stock (solo enteras)
            for p in sorted((p for p in self.presentations.all() if p.is_active), key=lambda p: (-p.factor, p.id)):
                items.append({'name': p.name, 'stock': int(self.stock // p.factor) if p.factor else 0})
        return {'mode': 'conversion', 'total': float(self.stock), 'unit': self.unit_name or 'Unidad', 'items': items}

    def total_stock(self):
        """Unidades vendibles en total (suma de variantes, o stock base en conversión)."""
        if self.has_own_stock_variants():
            return self.stock + sum((p.stock for p in self.presentations.all() if p.is_active), Decimal(0))
        return self.stock

    class Meta:
        verbose_name = 'Producto'
        verbose_name_plural = 'Productos'
        default_permissions = ()
        permissions = perms_for('pos.Product')


class ProductPresentation(models.Model):
    """Forma adicional de vender un producto (caja, six pack, media...).

    El stock del producto siempre se lleva en su unidad base. ``factor`` indica cuántas unidades
    base contiene la presentación: vender 2 "Caja x12" descuenta 24 del stock.
    """
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='presentations')
    name = models.CharField(max_length=50, verbose_name='Presentación')
    factor = models.DecimalField(max_digits=9, decimal_places=3, default=1, verbose_name='Unidades base que contiene')
    price = models.DecimalField(max_digits=11, decimal_places=2, default=0.00, verbose_name='Precio de Compra')
    pvp = models.DecimalField(max_digits=11, decimal_places=2, default=0.00, verbose_name='Precio de Venta')
    barcode = models.CharField(max_length=50, null=True, blank=True, unique=True, verbose_name='Código de Barras')
    # Solo se usa en el modo "Stock por tamaño o variante"; en conversión el stock es el del producto.
    stock = models.DecimalField(max_digits=12, decimal_places=3, default=0, verbose_name='Stock propio')
    is_active = models.BooleanField(default=True, verbose_name='Estado')

    def __str__(self):
        return f'{self.product.name} - {self.name}'

    def toOption(self, own_stock=False):
        return {
            'presentation_id': self.pk, 'name': self.name, 'factor': 1.0 if own_stock else float(self.factor),
            'pvp': float(self.pvp), 'price': float(self.price), 'barcode': self.barcode, 'is_base': False,
            'own_stock': own_stock, 'stock': float(self.stock) if own_stock else None,
        }

    class Meta:
        verbose_name = 'Presentación'
        verbose_name_plural = 'Presentaciones'
        default_permissions = ()
        unique_together = ('product', 'name')


class Company(models.Model):
    name = models.CharField(max_length=50, verbose_name='Razón social')
    ruc = models.CharField(max_length=13, verbose_name='Número de RUC')
    address = models.CharField(max_length=200, verbose_name='Dirección')
    mobile = models.CharField(max_length=10, verbose_name='Teléfono celular')
    phone = models.CharField(max_length=10, verbose_name='Teléfono convencional')
    email = models.CharField(max_length=50, verbose_name='Email')
    website = models.CharField(max_length=250, verbose_name='Dirección de página web')
    description = models.CharField(max_length=500, null=True, blank=True, verbose_name='Descripción')
    iva = models.DecimalField(default=0.00, decimal_places=2, max_digits=9, verbose_name='IVA')
    image = models.ImageField(null=True, blank=True, upload_to='company/%Y/%m/%d', verbose_name='Logotipo de la empresa')
    is_active = models.BooleanField(default=True, verbose_name='Estado')
    enable_barcode_reader = models.BooleanField(
        default=False,
        verbose_name='Activar lector de código de barras'
    )

    def __str__(self):
        return self.name

    def get_iva(self):
        return float(self.iva)

    def get_image(self):
        if self.image:
            # Ruta absoluta en el disco para que xhtml2pdf la lea sin problemas
            return os.path.join(settings.MEDIA_ROOT, self.image.name)
        return os.path.join(settings.STATIC_URL, 'img/default/empty.png')

    def get_image_url(self):
        # URL pública del logo, para las tirillas que se muestran en el navegador (get_image devuelve la ruta en disco).
        if self.image:
            return f'{settings.MEDIA_URL}{self.image.name}'
        return f'{settings.STATIC_URL}img/default/empty.png'

    def toJSON(self):
        item = model_to_dict(self)
        item['image'] = self.get_image()
        item['iva'] = float(self.iva)
        return item

    class Meta:
        verbose_name = 'Compañia'
        verbose_name_plural = 'Compañias'
        default_permissions = ()
        permissions = perms_for('pos.Company')

class DocumentType(models.Model):
    name = models.CharField(max_length=100, verbose_name='Nombre')
    abbreviation = models.CharField(max_length=10, unique=True, verbose_name='Acrónimo')
    code = models.CharField(max_length=10, unique=True, verbose_name='Código DIAN')
    is_active = models.BooleanField(default=True, verbose_name='Estado')

    def toJSON(self):
        item = {
            'id': self.id,
            'name': self.name,
            'abbreviation': self.abbreviation,
            'code': self.code,
            'is_active': self.is_active
        }
        return item

    def __str__(self):
        return f"{self.name} ({self.abbreviation})"

    class Meta:
        verbose_name = 'Tipo de Documento'
        verbose_name_plural = 'Tipos de Documentos'
        ordering = ['id']

class Client(models.Model):
    document_type = models.ForeignKey(DocumentType, on_delete=models.PROTECT, verbose_name='Tipo de documento')
    dni = models.CharField(max_length=20, unique=True, verbose_name='Número de documento')
    dv = models.CharField(max_length=1, null=True, blank=True, verbose_name='Dígito de verificación')
    
    person_type = models.CharField(max_length=20, choices=PERSON_TYPE, default=PERSON_TYPE[0][0], verbose_name='Tipo de persona')
    tax_responsibility = models.CharField(max_length=30, choices=TAX_RESPONSIBILITY, default=TAX_RESPONSIBILITY[0][0], verbose_name='Responsabilidad tributaria')
    
    names = models.CharField(max_length=150, verbose_name='Nombre o Razón social')
    commercial_name = models.CharField(max_length=150, null=True, blank=True, verbose_name='Nombre comercial')
    
    gender = models.CharField(max_length=50, choices=GENDER, default=GENDER[0][0], verbose_name='Género')
    birthdate = models.DateField(default=datetime.now, verbose_name='Fecha de nacimiento')
    
    country = models.CharField(max_length=100, default='Colombia', verbose_name='País')
    municipality = models.ForeignKey(Municipio, on_delete=models.PROTECT, null=True, blank=True, verbose_name='Municipio / Ciudad')
    address = models.CharField(max_length=500, null=True, blank=True, verbose_name='Dirección')
    
    mobile = models.CharField(max_length=10, null=True, blank=True, verbose_name='Teléfono')
    email = models.CharField(max_length=50, null=True, blank=True, verbose_name='Email')
    is_active = models.BooleanField(default=True, verbose_name='Estado')

    def __str__(self):
        return self.get_full_name()

    FINAL_CONSUMER_DNI = '222222222222'

    @classmethod
    def get_final_consumer(cls):
        """Cliente "Consumidor final" (documento 222222222222); se crea si el tenant aún no lo tiene."""
        client = cls.objects.filter(dni=cls.FINAL_CONSUMER_DNI).first()
        if client is None:
            document_type = DocumentType.objects.filter(code='13').first() or DocumentType.objects.first()
            if document_type is None:
                raise Exception('No hay tipos de documento configurados para crear el cliente Consumidor final.')
            client = cls.objects.create(document_type=document_type, dni=cls.FINAL_CONSUMER_DNI,
                                        names='CONSUMIDOR FINAL')
        return client

    def get_full_name(self):
        doc_abbr = self.document_type.abbreviation if self.document_type else ''
        if self.dv:
            return f'{self.names} - {doc_abbr}: {self.dni}-{self.dv}'
        return f'{self.names} - {doc_abbr}: {self.dni}'

    def birthdate_format(self):
        return self.birthdate.strftime('%Y-%m-%d')

    def toJSON(self):
        item = model_to_dict(self)
        item['text'] = self.get_full_name()
        item['document_type'] = self.document_type.toJSON() if self.document_type else None
        item['person_type'] = {'id': self.person_type, 'name': self.get_person_type_display()}
        item['tax_responsibility'] = {'id': self.tax_responsibility, 'name': self.get_tax_responsibility_display()}
        item['gender'] = {'id': self.gender, 'name': self.get_gender_display()}
        item['birthdate'] = self.birthdate.strftime('%Y-%m-%d')
        if self.municipality:
            item['municipality'] = {
                'id': self.municipality.id,
                'name': str(self.municipality), # Esto usará el __str__ de Municipio (DEPTO - Mun)
                'code': self.municipality.codigo # El código necesario para Factus
            }
        else:
            item['municipality'] = None
        return item

    class Meta:
        verbose_name = 'Cliente'
        verbose_name_plural = 'Clientes'
        ordering = ['id']
        default_permissions = ()
        permissions = perms_for('pos.Client')

class ClientContact(models.Model):
    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name='contacts', verbose_name="Cliente")
    names = models.CharField(max_length=150, verbose_name="Nombres y Apellidos")
    email = models.EmailField(verbose_name="Correo electrónico")
    position = models.CharField(max_length=100, blank=True, null=True, verbose_name="Cargo")
    phone = models.CharField(max_length=20, blank=True, null=True, verbose_name="Teléfono")

    def __str__(self):
        return f"{self.names} ({self.client.names})"

    class Meta:
        verbose_name = "Contacto de Cliente"
        verbose_name_plural = "Contactos de Clientes"

class Provider(models.Model):
    names = models.CharField(max_length=150, verbose_name='Nombre')
    dni = models.CharField(max_length=13, unique=True, verbose_name='Número de identificacion')
    gender = models.CharField(max_length=50, choices=GENDER, default=GENDER[0][0], verbose_name='Genero')
    mobile = models.CharField(max_length=10, null=True, blank=True, verbose_name='Teléfono')
    email = models.CharField(max_length=50, null=True, blank=True, verbose_name='Email')
    address = models.CharField(max_length=500, null=True, blank=True, verbose_name='Dirección')
    is_active = models.BooleanField(default=True, verbose_name='Estado')

    def __str__(self):
        return self.get_full_name()

    def get_full_name(self):
        return f'{self.names} ({self.dni})'

    def toJSON(self):
        item = model_to_dict(self)
        item['text'] = self.get_full_name()
        item['gender'] = {'id': self.gender, 'name': self.get_gender_display()}
        return item

    class Meta:
        verbose_name = 'Proveedor'
        verbose_name_plural = 'Proveedores'
        default_permissions = ()
        permissions = perms_for('pos.Provider')

class Sale(models.Model):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, verbose_name='Compañia')
    client = models.ForeignKey(Client, on_delete=models.PROTECT, verbose_name='Cliente')
    employee = models.ForeignKey(User, on_delete=models.PROTECT, verbose_name='Empleado')
    creation_date = models.DateTimeField(auto_now_add=True, verbose_name='Fecha y hora de registro')
    date_joined = models.DateField(default=datetime.now, verbose_name='Fecha de registro')
    subtotal_12 = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Subtotal 12%')
    subtotal_12_sin_iva = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Valor Bruto')
    subtotal_0 = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Subtotal 0%')
    dscto = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Descuento')
    total_dscto = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Valor del descuento')
    iva = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Iva')
    total_iva = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Valor de iva')
    total = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Total a pagar')
    cash = models.DecimalField(max_digits=14, decimal_places=2, null=True, default=0.00, verbose_name='Efectivo recibido')
    change = models.DecimalField(max_digits=14, decimal_places=2, null=True, default=0.00, verbose_name='Cambio')
    paymentmethod = models.CharField(max_length=50, choices=PAYMENTMETHODS, default=PAYMENTMETHODS[0][0], verbose_name='Método de pago')
    transfermethods = models.CharField(max_length=50, choices=TRANSFERMETHODS, default=TRANSFERMETHODS[0][0], verbose_name='Tipo transferencia', null=True)
    typemethods = models.CharField(max_length=50, choices=TYPETMETHODS, default=TYPETMETHODS[0][0], verbose_name='Tipo pago', null=True)
    autorization_discount = models.CharField(max_length=50, choices=AUTORIZATION_DISCOUNT, default=AUTORIZATION_DISCOUNT[0][0], verbose_name='Autorización Descuento', null=True)
    discount_value = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Valor Descuento', null = True)
    expiration_date = models.DateField(null = True, blank=True , verbose_name='Fecha de vencimiento')
    service_type = models.CharField(max_length=50, choices=SERVICE_TYPE, default=SERVICE_TYPE[0][0], verbose_name='Tipo Servicio', null=True)
    delivered = models.BooleanField(default=False, verbose_name='Entregado')
    propina = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Propina')
    nequi_value = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Valor Nequi')
    daviplata_value = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Valor Daviplata')
    description = models.CharField(max_length=500, null=True, blank=True, verbose_name='Descripción')
    is_active = models.BooleanField(default=True, verbose_name='Estado')
    # campos para integrar con Factus
    factus_invoice_id = models.CharField(max_length=50, null=True, blank=True)
    factus_status = models.CharField(max_length=20, null=True, blank=True)
    factus_pdf_url = models.URLField(max_length=500, null=True, blank=True)
    factus_xml_url = models.URLField(max_length=500, null=True, blank=True)
    factus_cufe = models.TextField(null=True, blank=True)
    factus_resolution = models.TextField(null=True, blank=True)
    factus_prefix = models.TextField(null=True, blank=True)
    factus_range_from = models.TextField(null=True, blank=True)
    factus_range_to = models.TextField(null=True, blank=True)
    factus_date_from = models.TextField(null=True, blank=True)
    factus_date_to = models.TextField(null=True, blank=True)
    factus_qr_url = models.URLField(null=True, blank=True) 
    is_electronicinvoice = models.BooleanField(default=False, verbose_name='Electronica')
    email_sent_count = models.PositiveIntegerField(default=0, verbose_name="Correos enviados")
    attachment = models.FileField(upload_to='sales/attachments/', null=True, blank=True, verbose_name="Archivo adjunto")

    def __str__(self):
        return self.client.get_full_name()

    def get_subtotal_without_taxes(self):
        return float(self.saledetail_set.filter().aggregate(result=Coalesce(Sum('subtotal'), 0.00, output_field=FloatField())).get('result'))

    def get_full_subtotal(self):
        return float(self.subtotal_0) + float(self.subtotal_12)

    def get_total_discounts(self):
        """Todos los descuentos de la venta: los de cada línea más el global."""
        lines = self.saledetail_set.aggregate(result=Coalesce(Sum('total_dscto'), 0.00, output_field=FloatField())).get('result')
        return float(lines) + float(self.total_dscto)

    def calculate_invoice(self):
        self.subtotal_0 = float(self.saledetail_set.filter(product__with_tax=False).aggregate(result=Coalesce(Sum('total'), 0.00, output_field=FloatField())).get('result'))
        self.subtotal_12 = float(self.saledetail_set.filter(product__with_tax=True).aggregate(result=Coalesce(Sum('total'), 0.00, output_field=FloatField())).get('result'))
        subtotal = float(self.get_full_subtotal())
        discount_rate = float(self.dscto or 0)
        self.total_dscto = subtotal * discount_rate

        # El IVA se calcula sobre la base ya descontada. El total de una venta
        # siempre debe incluirlo; de lo contrario difiere del total validado por DIAN/Factus.
        iva_before_global_discount = float(self.saledetail_set.filter(product__with_tax=True).aggregate(result=Coalesce(Sum('total_iva'), 0.00, output_field=FloatField())).get('result'))
        self.total_iva = iva_before_global_discount * (1 - discount_rate)
        self.subtotal_12_sin_iva = self.subtotal_12 * (1 - discount_rate)
        self.total = (subtotal - float(self.total_dscto)) + float(self.total_iva)
        self.save()

    def tax_breakdown(self):
        """Impuestos agrupados por tarifa, para los comprobantes (ver core/pos/taxes.py)."""
        from core.pos import taxes
        return taxes.breakdown(self.saledetail_set.select_related('product'), self.dscto)

    def calculate_detail(self):
        for detail in self.saledetail_set.select_related('product'):
            detail.price = float(detail.price)
            # Cada producto con su propio impuesto
            detail.iva = detail.product.tax_fraction()
            detail.tax_key, detail.retentions = detail.product.tax_snapshot()
            detail.price_with_vat = detail.price + (detail.price * detail.iva)
            detail.subtotal = detail.price * float(detail.cant)
            detail.total_dscto = detail.subtotal * float(detail.dscto)
            detail.total_iva = (detail.subtotal - detail.total_dscto) * detail.iva
            detail.total = detail.subtotal - detail.total_dscto
            detail.save()

    def total_paid(self):
        result = self.salecreditpayment_set.aggregate(s=Sum('total'))['s']
        return result if result else 0

    def pending(self):
        return self.total - self.total_paid()

    def toJSON(self):
        item = model_to_dict(self, exclude=['company', 'creation_date'])
        item['client'] = self.client.toJSON()
        item['employee'] = self.employee.toJSON()
        item['date_joined'] = self.date_joined.strftime('%Y-%m-%d')
        item['date_joined'] = self.date_joined.strftime('%Y-%m-%d')
        local_date = self.creation_date.astimezone(ZoneInfo("America/Bogota"))
        item['creation_time'] = local_date.strftime('%I:%M:%S %p')
        item['datetime_full'] = local_date.strftime('%Y-%m-%d %I:%M %p')
        item['subtotal_12'] = float(self.subtotal_12)
        item['subtotal_12_sin_iva'] = float(self.subtotal_12_sin_iva)
        item['subtotal_0'] = float(self.subtotal_0)
        item['subtotal'] = float(self.get_subtotal_without_taxes())
        item['dscto'] = float(self.dscto)
        item['total_dscto'] = float(self.total_dscto)
        item['iva'] = float(self.iva)
        item['total_iva'] = float(self.total_iva)
        item['total'] = float(self.total)
        item['cash'] = float(self.cash)
        item['change'] = float(self.change)
        item['paymentmethod'] = {'id': self.paymentmethod, 'name': self.get_paymentmethod_display()}
        item['transfermethods'] = {'id': self.transfermethods, 'name': self.get_transfermethods_display()}
        item['autorization_discount'] = {'id': self.autorization_discount, 'name': self.get_autorization_discount_display()}
        item['discount_value'] = float(self.discount_value or 0)
        item['typemethods'] = {'id': self.typemethods, 'name': self.get_typemethods_display()}
        item['expiration_date'] = (self.expiration_date.strftime('%Y-%m-%d') if self.expiration_date else None)
        item['service_type'] = {'id': self.service_type, 'name': self.get_service_type_display()}
        item['delivered'] = self.delivered
        item['total_paid'] = float(self.total_paid())
        item['pending'] = float(self.pending())
        item['propina'] = float(self.propina)
        item['nequi_value'] = float(self.nequi_value)
        item['daviplata_value'] = float(self.daviplata_value)
        item['factus_invoice_id'] = self.factus_invoice_id
        item['factus_status'] = self.factus_status
        item['factus_pdf_url'] = self.factus_pdf_url
        item['factus_xml_url'] = self.factus_xml_url
        item['factus_cufe'] = self.factus_cufe
        item['factus_resolution'] = self.factus_resolution
        item['factus_qr_url'] = self.factus_qr_url
        item['is_electronicinvoice'] = self.is_electronicinvoice
        item['email_sent_count'] = self.email_sent_count
        if self.attachment:
            item['attachment'] = self.attachment.url
        else:
            item['attachment'] = None

        return item

    def ensure_attachment_rows(self):
        """Pasa el archivo del campo antiguo ``attachment`` a ``SaleAttachment`` (una sola vez) para poder
        listarlo, quitarlo o sumarle más anexos."""
        if self.attachment and not self.attachments.exists():
            SaleAttachment.objects.create(sale=self, file=self.attachment.name, name=os.path.basename(self.attachment.name))

    def get_attachments(self):
        """Documentos anexos disponibles de la factura: los de ``SaleAttachment`` que no se han eliminado y, en facturas
        antiguas que solo guardaban un archivo, el campo ``attachment``."""
        if self.attachments.exists():
            return list(self.attachments.filter(purged_at__isnull=True))
        if self.attachment:
            return [self.attachment]
        return []

    def get_purged_attachment_names(self):
        """Nombres de los anexos que ya se eliminaron (pasaron los días de conservación)."""
        return [a.get_name() for a in self.attachments.filter(purged_at__isnull=False)]

    class Meta:
        verbose_name = 'Venta'
        verbose_name_plural = 'Ventas'
        default_permissions = ()
        permissions = perms_for('pos.Sale')


class SaleAttachment(models.Model):
    """Documento anexo (PDF) de una factura: se envía por correo junto con la factura cada vez que se envía.
    Pasados ``attachments.RETENTION_DAYS`` días el archivo se elimina del servidor (``purge``); la fila queda para poder
    avisar que ya no está."""
    sale = models.ForeignKey(Sale, on_delete=models.CASCADE, related_name='attachments')
    file = models.FileField(upload_to='sales/attachments/', blank=True, verbose_name='Archivo')
    name = models.CharField(max_length=255, blank=True, verbose_name='Nombre original')
    created = models.DateTimeField(auto_now_add=True)
    purged_at = models.DateTimeField(null=True, blank=True, verbose_name='Eliminado el')

    def __str__(self):
        return self.get_name()

    def get_name(self):
        return self.name or (os.path.basename(self.file.name) if self.file else '')

    def purge(self):
        """Borra el archivo del disco y deja constancia (se conserva el nombre para avisar al reenviar)."""
        if not self.name and self.file:
            self.name = os.path.basename(self.file.name)
        if self.file:
            self.file.delete(save=False)
        self.purged_at = timezone.now()
        self.save()

    class Meta:
        verbose_name = 'Anexo de venta'
        verbose_name_plural = 'Anexos de ventas'
        default_permissions = ()
        ordering = ['id']


@receiver(post_delete, sender=SaleAttachment)
def delete_attachment_file(sender, instance, **kwargs):
    """Al borrar la fila (o la venta) también se borra el archivo: no quedan PDF huérfanos ocupando disco."""
    if instance.file:
        instance.file.delete(save=False)


class SaleDetail(models.Model):
    sale = models.ForeignKey(Sale, on_delete=models.CASCADE)
    product = models.ForeignKey(Product, on_delete=models.PROTECT)
    # Presentación vendida; nombre y factor quedan copiados por si luego se edita o borra.
    presentation = models.ForeignKey('ProductPresentation', on_delete=models.SET_NULL, null=True, blank=True)
    presentation_name = models.CharField(max_length=50, blank=True, default='')
    factor = models.DecimalField(max_digits=9, decimal_places=3, default=1)
    own_stock = models.BooleanField(default=False)  # True: descontó del stock propio de la presentación
    # Costo de una unidad vendida al momento de la venta (para márgenes exactos); None = desconocido
    cost = models.DecimalField(max_digits=11, decimal_places=2, null=True, blank=True)
    cant = models.DecimalField(max_digits=12, decimal_places=3, default=0)  # admite decimales (kilos, litros)
    price = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    price_with_vat = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    subtotal = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    iva = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    total_iva = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    dscto = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    total_dscto = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    total = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    is_active = models.BooleanField(default=True, verbose_name='Estado')
    # Impuesto y retenciones del producto al momento de vender (vacío = línea anterior a este campo)
    tax_key = models.CharField(max_length=20, blank=True, default='')
    retentions = models.JSONField(default=list, blank=True)

    def __str__(self):
        return self.product.name

    def display_name(self):
        if self.presentation_name:
            return f'{self.product.name} - {self.presentation_name}'
        return self.product.name

    def get_iva_percent(self):
        return round(float(self.iva) * 100)

    def toJSON(self):
        item = model_to_dict(self, exclude=['sale'])
        item['product'] = self.product.toJSON()
        item['cant'] = float(self.cant)
        item['factor'] = float(self.factor)
        item['cost'] = float(self.cost) if self.cost is not None else None
        item['display_name'] = self.display_name()
        item['price'] = float(self.price)
        item['price_with_vat'] = float(self.price_with_vat)
        item['subtotal'] = float(self.subtotal)
        item['iva'] = float(self.subtotal)
        item['total_iva'] = float(self.subtotal)
        item['dscto'] = float(self.dscto)
        item['total_dscto'] = float(self.total_dscto)
        item['total'] = float(self.total)
        item['tax_rate'] = float(self.iva) * 100   # tarifa con que se facturó la línea (en %)
        return item

    class Meta:
        verbose_name = 'Detalle de Venta'
        verbose_name_plural = 'Detalle de Ventas'
        default_permissions = ()

class Price(models.Model):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, verbose_name='Compañia')
    client = models.ForeignKey(Client, on_delete=models.PROTECT, verbose_name='Cliente')
    employee = models.ForeignKey(User, on_delete=models.PROTECT, verbose_name='Empleado')
    creation_date = models.DateTimeField(auto_now_add=True, verbose_name='Fecha y hora de registro')
    date_joined = models.DateField(default=datetime.now, verbose_name='Fecha de registro')
    subtotal_12 = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Subtotal 12%')
    subtotal_0 = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Subtotal 0%')
    dscto = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Descuento')
    total_dscto = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Valor del descuento')
    iva = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Iva')
    total_iva = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Valor de iva')
    total = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Total a pagar')
    cash = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Efectivo recibido')
    change = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Cambio')
    is_active = models.BooleanField(default=True, verbose_name='Estado')

    def __str__(self):
        return self.client.get_full_name()

    def get_subtotal_without_taxes(self):
        return float(self.pricedetail_set.filter().aggregate(result=Coalesce(Sum('subtotal'), 0.00, output_field=FloatField())).get('result'))

    def get_full_subtotal(self):
        return float(self.subtotal_0) + float(self.subtotal_12)

    def calculate_invoice(self):
        self.subtotal_0 = float(self.pricedetail_set.filter(product__with_tax=False).aggregate(result=Coalesce(Sum('total'), 0.00, output_field=FloatField())).get('result'))
        self.subtotal_12 = float(self.pricedetail_set.filter(product__with_tax=True).aggregate(result=Coalesce(Sum('total'), 0.00, output_field=FloatField())).get('result'))
        self.total_iva = float(self.pricedetail_set.filter(product__with_tax=True).aggregate(result=Coalesce(Sum('total_iva'), 0.00, output_field=FloatField())).get('result'))
        self.total_dscto = float(self.get_full_subtotal()) * float(self.dscto)
        self.total = float(self.get_full_subtotal()) + float(self.total_iva) - float(self.total_dscto)
        self.save()

    def tax_breakdown(self):
        from core.pos import taxes
        return taxes.breakdown(self.pricedetail_set.select_related('product'), self.dscto)

    def calculate_detail(self):
        for detail in self.pricedetail_set.select_related('product'):
            detail.price = float(detail.price)
            detail.iva = detail.product.tax_fraction()
            detail.price_with_vat = detail.price + (detail.price * detail.iva)
            detail.subtotal = detail.price * detail.cant
            detail.total_dscto = detail.subtotal * float(detail.dscto)
            detail.total_iva = (detail.subtotal - detail.total_dscto) * detail.iva
            detail.total = detail.subtotal - detail.total_dscto
            detail.save()

    def toJSON(self):
        item = model_to_dict(self, exclude=['company', 'creation_date'])
        item['client'] = self.client.toJSON()
        item['employee'] = self.employee.toJSON()
        item['date_joined'] = self.date_joined.strftime('%Y-%m-%d')
        item['subtotal_12'] = float(self.subtotal_12)
        item['subtotal_0'] = float(self.subtotal_0)
        item['subtotal'] = float(self.get_subtotal_without_taxes())
        item['dscto'] = float(self.dscto)
        item['total_dscto'] = float(self.total_dscto)
        item['iva'] = float(self.iva)
        item['total_iva'] = float(self.total_iva)
        item['total'] = float(self.total)
        item['cash'] = float(self.cash)
        item['change'] = float(self.change)
        return item

    class Meta:
        verbose_name = 'Cotización'
        verbose_name_plural = 'Cotizaciones'
        default_permissions = ()
        permissions = perms_for('pos.Price')


class PriceDetail(models.Model):
    price_id = models.ForeignKey(Price, on_delete=models.CASCADE)
    product = models.ForeignKey(Product, on_delete=models.PROTECT)
    cant = models.IntegerField(default=0)
    price = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    price_with_vat = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    subtotal = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    iva = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    total_iva = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    dscto = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    total_dscto = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    total = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    is_active = models.BooleanField(default=True, verbose_name='Estado')

    def __str__(self):
        return self.product.name

    def get_iva_percent(self):
        return round(float(self.iva) * 100)

    def toJSON(self):
        item = model_to_dict(self, exclude=['price'])
        item['product'] = self.product.toJSON()
        item['price'] = float(self.price)
        item['price_with_vat'] = float(self.price_with_vat)
        item['subtotal'] = float(self.subtotal)
        item['iva'] = float(self.subtotal)
        item['total_iva'] = float(self.subtotal)
        item['dscto'] = float(self.dscto)
        item['total_dscto'] = float(self.total_dscto)
        item['total'] = float(self.total)
        return item

    class Meta:
        verbose_name = 'Detalle de Cotización'
        verbose_name_plural = 'Detalle de Cotización'
        default_permissions = ()


class Buy(models.Model):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, verbose_name='Compañia')
    provider = models.ForeignKey(Provider, on_delete=models.PROTECT, verbose_name='Proveedor')
    employee = models.ForeignKey(User, on_delete=models.PROTECT, verbose_name='Empleado')
    creation_date = models.DateTimeField(auto_now_add=True, verbose_name='Fecha y hora de registro')
    date_joined = models.DateField(default=datetime.now, verbose_name='Fecha de registro')
    subtotal_12 = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Subtotal 12%')
    subtotal_0 = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Subtotal 0%')
    dscto = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Descuento')
    total_dscto = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Valor del descuento')
    iva = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Iva')
    total_iva = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Valor de iva')
    total = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Total a pagar')
    cash = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Efectivo pagado')
    change = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Cambio')
    paymentmethod = models.CharField(max_length=50, choices=PAYMENTMETHODS, default=PAYMENTMETHODS[0][0], verbose_name='Método de pago')
    transfermethods = models.CharField(max_length=50, choices=TRANSFERMETHODS, default=TRANSFERMETHODS[0][0], verbose_name='Tipo transferencia', null=True)
    description = models.CharField(max_length=500, null=True, blank=True, verbose_name='Observaciones')
    is_active = models.BooleanField(default=True, verbose_name='Estado')

    def __str__(self):
        return self.provider.get_full_name()

    def get_subtotal_without_taxes(self):
        return float(self.buydetail_set.filter().aggregate(result=Coalesce(Sum('subtotal'), 0.00, output_field=FloatField())).get('result'))

    def get_full_subtotal(self):
        return float(self.subtotal_0) + float(self.subtotal_12)

    def get_iva_percent(self):
        return round(float(self.iva) * 100)

    def calculate_invoice(self):
        self.subtotal_0 = float(self.buydetail_set.filter(product__with_tax=False).aggregate(result=Coalesce(Sum('total'), 0.00, output_field=FloatField())).get('result'))
        self.subtotal_12 = float(self.buydetail_set.filter(product__with_tax=True).aggregate(result=Coalesce(Sum('total'), 0.00, output_field=FloatField())).get('result'))
        self.total_iva = float(self.buydetail_set.filter(product__with_tax=True).aggregate(result=Coalesce(Sum('total_iva'), 0.00, output_field=FloatField())).get('result'))
        self.total_dscto = float(self.get_full_subtotal()) * float(self.dscto)
        self.total = float(self.get_full_subtotal()) - float(self.total_dscto)
        self.save()

    def tax_breakdown(self):
        from core.pos import taxes
        return taxes.breakdown(self.buydetail_set.select_related('product'), self.dscto)

    def calculate_detail(self):
        for detail in self.buydetail_set.select_related('product'):
            detail.price = float(detail.price)
            detail.iva = detail.product.tax_fraction()
            detail.price_with_vat = detail.price + (detail.price * detail.iva)
            detail.subtotal = detail.price * float(detail.cant)
            detail.total_dscto = detail.subtotal * float(detail.dscto)
            detail.total_iva = (detail.subtotal - detail.total_dscto) * detail.iva
            detail.total = detail.subtotal - detail.total_dscto
            detail.save()

    def toJSON(self):
        item = model_to_dict(self, exclude=['company', 'creation_date'])
        item['provider'] = self.provider.toJSON()
        item['employee'] = self.employee.toJSON()
        item['date_joined'] = self.date_joined.strftime('%Y-%m-%d')
        item['subtotal_12'] = float(self.subtotal_12)
        item['subtotal_0'] = float(self.subtotal_0)
        item['subtotal'] = float(self.get_subtotal_without_taxes())
        item['dscto'] = float(self.dscto)
        item['total_dscto'] = float(self.total_dscto)
        item['iva'] = float(self.iva)
        item['total_iva'] = float(self.total_iva)
        item['total'] = float(self.total)
        item['cash'] = float(self.cash)
        item['change'] = float(self.change)
        item['paymentmethod'] = {'id': self.paymentmethod, 'name': self.get_paymentmethod_display()}
        item['transfermethods'] = {'id': self.transfermethods, 'name': self.get_transfermethods_display()}
        return item

    class Meta:
        verbose_name = 'Compra'
        verbose_name_plural = 'Compras'
        default_permissions = ()
        permissions = perms_for('pos.Buy')


class BuyDetail(models.Model):
    buy_id = models.ForeignKey(Buy, on_delete=models.CASCADE)
    product = models.ForeignKey(Product, on_delete=models.PROTECT)
    # Presentación comprada; nombre y factor quedan copiados por si luego se edita o borra.
    presentation = models.ForeignKey('ProductPresentation', on_delete=models.SET_NULL, null=True, blank=True)
    presentation_name = models.CharField(max_length=50, blank=True, default='')
    factor = models.DecimalField(max_digits=9, decimal_places=3, default=1)
    own_stock = models.BooleanField(default=False)  # True: subió el stock propio de la presentación
    cant = models.DecimalField(max_digits=12, decimal_places=3, default=0)   # hasta 3 decimales (1,987 kg)
    price = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    price_with_vat = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    subtotal = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    iva = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    total_iva = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    dscto = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    total_dscto = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    total = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    is_active = models.BooleanField(default=True, verbose_name='Estado')

    def __str__(self):
        return self.product.name

    def display_name(self):
        if self.presentation_name:
            return f'{self.product.name} - {self.presentation_name}'
        return self.product.name

    def get_iva_percent(self):
        return round(float(self.iva) * 100)

    def toJSON(self):
        item = model_to_dict(self, exclude=['buy'])
        item['product'] = self.product.toJSON()
        item['factor'] = float(self.factor)
        item['cant'] = float(self.cant)
        item['display_name'] = self.display_name()
        item['price'] = float(self.price)
        item['price_with_vat'] = float(self.price_with_vat)
        item['subtotal'] = float(self.subtotal)
        item['iva'] = float(self.subtotal)
        item['total_iva'] = float(self.subtotal)
        item['dscto'] = float(self.dscto)
        item['total_dscto'] = float(self.total_dscto)
        item['total'] = float(self.total)
        return item

    class Meta:
        verbose_name = 'Detalle de Compra'
        verbose_name_plural = 'Detalle de Compra'
        default_permissions = ()

class Expenses(models.Model):
    source = models.CharField(max_length=50, choices=EXPENSES, default=EXPENSES[0][0], verbose_name='Fuente', null=True)
    user = models.ForeignKey(User, on_delete=models.PROTECT, verbose_name='Responsable')
    reason = models.CharField(max_length=200, verbose_name='Motivo')
    description = models.TextField(null=True, blank=True, verbose_name='Descripción')
    amount = models.DecimalField(max_digits=10, decimal_places=2, verbose_name='Valor')
    created_at = models.DateField(default=datetime.now, verbose_name='Fecha de creación')

    def __str__(self):
        return self.source

    def toJSON(self):
        item = model_to_dict(self)
        item['user'] = self.user.names or self.user.username
        item['created_at'] = self.created_at.strftime('%Y-%m-%d')
        item['amount'] = float(self.amount)
        item['source'] = {'id': self.source, 'name': self.get_source_display()}
        return item

    class Meta:
        verbose_name = 'Gasto'
        verbose_name_plural = 'Gastos'
        default_permissions = ()
        permissions = perms_for('pos.Expenses')

class ProductAutoAdd(models.Model):
    trigger_product = models.ForeignKey(Product, related_name='auto_triggers', on_delete=models.CASCADE, verbose_name='Producto base')
    auto_product = models.ForeignKey(Product, related_name='auto_adds', on_delete=models.CASCADE, verbose_name='Producto descuento')
    quantity = models.DecimalField(max_digits=9, decimal_places=2, default=0.00, verbose_name='Cantidad')    

    def __str__(self):
        return f'{self.trigger_product} -> {self.auto_product} (x{self.quantity})'

    class Meta:
        default_permissions = ()
        permissions = perms_for('pos.ProductAutoAdd')
    
class SaleCreditPayment(models.Model):
    sale = models.ForeignKey(Sale, on_delete=models.CASCADE)
    paymentmethod = models.CharField(max_length=50, choices=PAYMENTMETHODS, default=PAYMENTMETHODS[0][0], verbose_name='Método de pago')
    transfermethods = models.CharField(max_length=50, choices=TRANSFERMETHODS, default=TRANSFERMETHODS[0][0], verbose_name='Tipo transferencia', null=True)
    total = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Valor pago')
    date_payment = models.DateField(default=datetime.now, verbose_name='Fecha de pago')
    # Momento exacto en que se registró el abono (para el cierre de caja); los abonos anteriores quedan sin valor.
    created_at = models.DateTimeField(auto_now_add=True, null=True, editable=False)

    def __str__(self):
        return f"{self.sale.client.get_full_name()}"
    
    def toJSON(self):
        item = model_to_dict(self, exclude=['sale'])
        item['paymentmethod'] = {'id': self.paymentmethod, 'name': self.get_paymentmethod_display()}
        item['transfermethods'] = {'id': self.transfermethods, 'name': self.get_transfermethods_display()}
        item['total'] = float(self.total)
        item['date_payment'] = self.date_payment.strftime('%Y-%m-%d')
        return item

    class Meta:
        verbose_name = 'Pago Crédito'
        verbose_name_plural = 'Pagos Créditos'
        default_permissions = ()
        permissions = perms_for('pos.SaleCreditPayment')

class Employee(models.Model):
    dni = models.CharField(max_length=13, unique=True, verbose_name='Número de documento')
    names = models.CharField(max_length=150, null=True, blank=True, verbose_name='Nombres')
    image = models.ImageField(upload_to='user/%Y/%m/%d', null=True, blank=True, verbose_name='Imagen')
    email = models.EmailField(null=True, blank=True, verbose_name='Correo electrónico')
    phone = models.CharField(max_length=15, blank=True, null=True, verbose_name='Telefono')
    address = models.CharField(max_length=255, blank=True, null=True,verbose_name='Dirección')
    birth_date = models.DateField(verbose_name='Fecha de nacimiento')
    contract_type = models.CharField(max_length=50, choices=TIPO_CONTRATO, default=TIPO_CONTRATO[0][0], verbose_name='Tipo de contrato')
    salary = models.DecimalField(max_digits=10, decimal_places=2, verbose_name='Remuneración total mensual',
                                 help_text='Todo lo que recibe el empleado al mes: parte salarial más parte no salarial (si maneja 70/30).')
    base_salary = models.DecimalField(max_digits=10, decimal_places=2, verbose_name='Salario base (parte salarial)',default='1423500',
                                      help_text='La parte salarial (p. ej. el 70 %): es el sueldo y la base de salud, pensión, prima y cesantías. Si no maneja 70/30, es igual a la remuneración total.')
    start_date = models.DateField(verbose_name='Fecha de ingreso')
    retire_date = models.DateField(blank=True, null=True,verbose_name='Fecha de retiro')
    eps = models.CharField(max_length=100,null=True, verbose_name="Entidad Promotora de Salud")
    afp = models.CharField(max_length=100,null=True, verbose_name="Fondo de pensiones")
    arl = models.CharField(max_length=100,null=True, verbose_name="Administradora de Riesgos Laborales")
    caja_compensacion = models.CharField(max_length=100, blank=True, null=True,verbose_name='Caja de compensacion')
    cesantias_fund = models.CharField(max_length=100, blank=True, default='', verbose_name='Fondo de cesantías')
    is_active = models.BooleanField(default=True, verbose_name='Estado')
    social_security = models.BooleanField(default=True, verbose_name='Seguridad social')
    register_date = models.DateTimeField(auto_now_add=True, verbose_name='Fecha de registro')
    updated_date = models.DateTimeField(auto_now_add=True, null=True)

    # --- Datos para la nómina electrónica (solo se exigen si la empresa tiene ese módulo) ---
    first_name = models.CharField(max_length=60, blank=True, default='', verbose_name='Primer nombre')
    other_names = models.CharField(max_length=60, blank=True, default='', verbose_name='Otros nombres')
    first_surname = models.CharField(max_length=60, blank=True, default='', verbose_name='Primer apellido')
    second_surname = models.CharField(max_length=60, blank=True, default='', verbose_name='Segundo apellido')
    identification_document_code = models.CharField(max_length=2, choices=PAYROLL_DOCUMENT_TYPES, default='13', verbose_name='Tipo de documento')
    country_code = models.CharField(max_length=2, default='CO', verbose_name='País (código)')
    municipality = models.ForeignKey('Municipio', null=True, blank=True, on_delete=models.SET_NULL, related_name='employees', verbose_name='Municipio de residencia')
    has_integral_salary = models.BooleanField(default=False, verbose_name='Salario integral')
    has_high_risk = models.BooleanField(default=False, verbose_name='Actividad de alto riesgo')
    worker_type_code = models.CharField(max_length=2, choices=PAYROLL_WORKER_TYPES, default='01', verbose_name='Tipo de trabajador')
    worker_subtype = models.CharField(max_length=2, choices=PAYROLL_WORKER_SUBTYPES, default='00', verbose_name='Subtipo de trabajador')
    employee_code = models.CharField(max_length=20, blank=True, default='', verbose_name='Código interno')
    non_salary_concept = models.CharField(max_length=8, choices=NON_SALARY_CONCEPTS, default='bono:4', verbose_name='Concepto de la parte no salarial',
                                          help_text='Cómo se reporta a la DIAN lo que se paga por encima del salario base (esquema 70/30).')
    payment_method_code = models.CharField(max_length=3, choices=PAYROLL_PAYMENT_METHODS, default='10', verbose_name='Forma de pago')
    bank_name = models.CharField(max_length=80, blank=True, default='', verbose_name='Banco')
    account_type = models.CharField(max_length=1, choices=PAYROLL_ACCOUNT_TYPES, blank=True, default='', verbose_name='Tipo de cuenta')
    account_number = models.CharField(max_length=30, blank=True, default='', verbose_name='Número de cuenta')

    class Meta:
        verbose_name = 'Empleado'
        verbose_name_plural = 'Empleados'
        ordering = ['names']
        default_permissions = ()
        permissions = perms_for('pos.Employee')

    def __str__(self):
        return f"{self.names}"

    @property
    def non_salary_amount(self):
        """Parte no salarial mensual (esquema 70/30): remuneración total menos salario base."""
        return max(Decimal(self.salary or 0) - Decimal(self.base_salary or 0), Decimal('0'))

    def composed_name(self):
        """Nombre completo armado con las partes que exige la DIAN (vacío si no se llenaron)."""
        return ' '.join(p for p in (self.first_name, self.other_names, self.first_surname, self.second_surname) if p)

    def suggested_name_parts(self):
        """Parte ``names`` en nombre/apellidos para precargar el formulario (el usuario siempre lo confirma)."""
        words = (self.names or '').split()
        if len(words) >= 4:
            return {'first_name': words[0], 'other_names': ' '.join(words[1:-2]), 'first_surname': words[-2], 'second_surname': words[-1]}
        if len(words) == 3:
            return {'first_name': words[0], 'other_names': '', 'first_surname': words[1], 'second_surname': words[2]}
        if len(words) == 2:
            return {'first_name': words[0], 'other_names': '', 'first_surname': words[1], 'second_surname': ''}
        return {'first_name': words[0] if words else '', 'other_names': '', 'first_surname': '', 'second_surname': ''}

    def electronic_payroll_problems(self):
        """Datos que faltan o no sirven para enviar a este empleado en nómina electrónica (lista vacía = todo bien)."""
        problems = []
        if self.contract_type not in CONTRACT_TO_FACTUS:
            problems.append('El tipo de contrato «%s» no existe en nómina electrónica (los contratistas se reportan con documento soporte).' % self.get_contract_type_display())
        if not self.first_name:
            problems.append('Falta el primer nombre.')
        if not self.first_surname:
            problems.append('Falta el primer apellido.')
        if not self.address:
            problems.append('Falta la dirección.')
        if self.country_code == 'CO' and not self.municipality_id:
            problems.append('Falta el municipio de residencia.')
        if not self.salary or self.salary <= 0:
            problems.append('Falta la remuneración total.')
        if not self.base_salary or self.base_salary <= 0:
            problems.append('Falta el salario base.')
        elif self.salary and self.base_salary > self.salary:
            problems.append('El salario base (parte salarial) no puede ser mayor que la remuneración total.')
        if not self.start_date:
            problems.append('Falta la fecha de ingreso.')
        if self.payment_method_code in ('42', '47', '98') and not (self.bank_name and self.account_type and self.account_number):
            problems.append('La forma de pago exige banco, tipo y número de cuenta.')
        return problems

    def save(self, *args, **kwargs):
        # «names» es el nombre completo para mostrar y buscar: se arma siempre con las partes (una sola captura).
        if self.composed_name():
            self.names = self.composed_name()
        super().save(*args, **kwargs)

    def toJSON(self):
        item = model_to_dict(self)
        # Si usas un campo con choices, mostrar su texto legible:
        item['contract_type'] = self.get_contract_type_display()
        # Convertir decimales a float para evitar errores con json.dumps
        item['salary'] = float(self.salary)
        item['base_salary'] = float(self.base_salary)
        # Añadir campos calculados si quieres mostrarlos en la tabla o reportes
        item['aporte_salud_empleado'] = float(self.aporte_salud_empleado)
        item['aporte_pension_empleado'] = float(self.aporte_pension_empleado)
        item['aporte_salud_empresa'] = float(self.aporte_salud_empresa)
        item['aporte_pension_empresa'] = float(self.aporte_pension_empresa)
        item['aporte_arl_empresa'] = float(self.aporte_arl_empresa)
        item['total_empleado'] = float(self.total_empleado)
        item['total_empresa'] = float(self.total_empresa)
        item['total_seguridad_social'] = float(self.total_seguridad_social)

        item['birth_date'] = self.birth_date.strftime("%Y-%m-%d") if self.birth_date else ""
        item['start_date'] = self.start_date.strftime("%Y-%m-%d") if self.start_date else ""
        item['retire_date'] = self.retire_date.strftime("%Y-%m-%d") if self.retire_date else ""
        item['register_date'] = self.register_date.strftime("%Y-%m-%d %H:%M:%S") if self.register_date else ""
        item['updated_date'] = self.updated_date.strftime("%Y-%m-%d %H:%M:%S") if self.updated_date else ""

        item['image'] = self.image.url if self.image else None
        return item
    
    # --- Cálculos automáticos ---
    @property
    def aporte_salud_empleado(self):
        return round(self.base_salary * Decimal('0.04'), 2)

    @property
    def aporte_pension_empleado(self):
        return round(self.base_salary * Decimal('0.04'), 2)

    @property
    def aporte_salud_empresa(self):
        return round(self.base_salary * Decimal('0.085'), 2)

    @property
    def aporte_pension_empresa(self):
        return round(self.base_salary * Decimal('0.12'), 2)

    @property
    def aporte_arl_empresa(self):
        # Nivel de riesgo 1 por defecto (0.522%)
        return round(self.base_salary * Decimal('0.00522'), 2)

    @property
    def aporte_caja_empresa(self):
        return round(self.base_salary * Decimal('0.04'), 2)

    @property
    def aporte_sena_empresa(self):
        return round(self.base_salary * Decimal('0.02'), 2)

    @property
    def aporte_icbf_empresa(self):
        return round(self.base_salary * Decimal('0.03'), 2)

    @property
    def total_empleado(self):
        return self.aporte_salud_empleado + self.aporte_pension_empleado

    @property
    def total_empresa(self):
        return (
            self.aporte_salud_empresa +
            self.aporte_pension_empresa +
            self.aporte_arl_empresa 
            #+
            #self.aporte_caja_empresa 
            #+
            #self.aporte_sena_empresa +
            #self.aporte_icbf_empresa
        )

    @property
    def total_seguridad_social(self):
        return self.total_empleado + self.total_empresa
    
class EmployeeSalaryHistory(models.Model):
    """Salario de un empleado «vigente desde» una fecha. Con el historial, las nóminas de periodos pasados usan el salario que regía entonces.

    ``salary`` es la remuneración total y ``base_salary`` la parte salarial (igual a la total si no maneja 70/30). La primera fila (línea
    base) se crea sola, con la fecha de ingreso, cuando se registra el primer cambio. Los campos ``salary`` y ``base_salary`` del
    empleado guardan el valor vigente hoy.
    """
    employee = models.ForeignKey('Employee', on_delete=models.CASCADE, related_name='salary_history', verbose_name='Empleado')
    effective_date = models.DateField(verbose_name='Vigente desde')
    salary = models.DecimalField(max_digits=12, decimal_places=2, verbose_name='Remuneración total mensual')
    base_salary = models.DecimalField(max_digits=12, decimal_places=2, verbose_name='Salario base (parte salarial)')
    is_baseline = models.BooleanField(default=False, verbose_name='Valor inicial')
    note = models.CharField(max_length=200, blank=True, default='', verbose_name='Motivo')
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Historial de salario'
        verbose_name_plural = 'Historial de salarios'
        ordering = ['effective_date', 'id']
        default_permissions = ()
        constraints = [models.UniqueConstraint(fields=['employee', 'effective_date'], name='unique_salary_change_per_day')]

    @property
    def non_salary(self):
        return max(self.salary - self.base_salary, Decimal('0'))

    def __str__(self):
        return f'{self.employee.names} · {self.effective_date:%d/%m/%Y} · ${self.salary:,.0f}'


class Payroll(models.Model):
    employee = models.ForeignKey('Employee', on_delete=models.CASCADE, related_name='payrolls', verbose_name='Empleado')
    period = models.DateField(help_text="Mes y año de la nómina (usar el primer día del mes)", verbose_name='Periodo')
    period_type = models.CharField(max_length=2, choices=PERIODO_NOMINA, default='Q1', verbose_name='Tipo periodo')

    days_worked = models.PositiveIntegerField(default=15, verbose_name='Dias trabajados')
    base_salary = models.DecimalField(max_digits=12, decimal_places=2, verbose_name='Salario base')
    transportation_allowance = models.DecimalField(max_digits=12, decimal_places=2, default=0, verbose_name='Auxilio transporte')

    overtime_hours_value = models.DecimalField(max_digits=12, decimal_places=2, default=0, verbose_name='Valor horas extras')
    other_earnings = models.DecimalField(max_digits=12, decimal_places=2, default=0, verbose_name='Otros ingresos')
    deductions = models.DecimalField(max_digits=12, decimal_places=2, default=0, verbose_name='Deducciones')

    total_earned = models.DecimalField(max_digits=12, decimal_places=2, editable=False, verbose_name='Total devengado')
    total_payable = models.DecimalField(max_digits=12, decimal_places=2, editable=False, verbose_name='Total a pagar')
    social_security = models.DecimalField(max_digits=12, decimal_places=2, default=0, verbose_name='Seguridad social')

    generated_at = models.DateTimeField(auto_now_add=True)

    # --- Liquidación por periodos (las filas anteriores no tienen ``run`` y se muestran como históricas) ---
    run = models.ForeignKey('PayrollRun', null=True, blank=True, on_delete=models.CASCADE, related_name='lines', verbose_name='Liquidación')
    ibc = models.DecimalField(max_digits=14, decimal_places=2, default=0, editable=False, verbose_name='IBC del periodo')
    loans_applied = models.JSONField(default=list, blank=True, editable=False)   # [{"id": movimiento, "amount": valor}] descontados al cerrar
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Nomina'
        verbose_name_plural = 'Nominas'
        ordering = ['-period', 'period_type']
        default_permissions = ()
        permissions = perms_for('pos.Payroll')

    @property
    def year(self):
        return self.period.year

    @property
    def month(self):
        return self.period.month

    @property
    def is_editable(self):
        return self.run_id is not None and self.run.status == 'draft'

    def sync_totals(self, accruals, deductions, concepts):
        """Llamado por el motor de cálculo: deja los totales y el resumen por rubros (compatibles con la nómina anterior)."""
        suel = sum((c.amount for c in concepts if c.kind == 'accrual' and c.code == 'suel'), Decimal('0'))
        trans = sum((c.amount for c in concepts if c.kind == 'accrual' and c.code == 'tra' and c.type_code == '1'), Decimal('0'))
        overtime = sum((c.amount for c in concepts if c.kind == 'accrual' and c.code == 'hora'), Decimal('0'))
        ss = sum((c.amount for c in concepts if c.kind == 'deduction' and c.code in ('salu', 'pens', 'dedu')), Decimal('0'))
        self.base_salary = suel
        self.transportation_allowance = trans
        self.overtime_hours_value = overtime
        self.other_earnings = accruals - suel - trans - overtime
        self.social_security = ss
        self.deductions = deductions - ss
        self.total_earned = accruals
        self.total_payable = accruals - deductions

    def save_totals(self):
        super().save(update_fields=['base_salary', 'transportation_allowance', 'overtime_hours_value', 'other_earnings', 'social_security',
                                    'deductions', 'total_earned', 'total_payable', 'ibc', 'updated_at'])

    def __str__(self):
        return f"Payroll {self.get_period_type_display()} {self.period.strftime('%Y-%m')} - {self.employee.names}"

    from decimal import Decimal, ROUND_HALF_UP

    def calculate_totals(self):
        employee = self.employee

        # 🔹 salario proporcional real según días trabajados
        proportional_salary = (employee.salary / Decimal('30')) * Decimal(self.days_worked)

        transportation = Decimal(self.transportation_allowance or 0)
        overtime = Decimal(self.overtime_hours_value or 0)
        others = Decimal(self.other_earnings or 0)
        deductions = Decimal(self.deductions or 0)

        # 🔹 IBC (Ingreso Base Cotización)
        ibc = (employee.base_salary / Decimal('30')) * Decimal(self.days_worked)

        # 🔹 Seguridad social sobre IBC
        if employee.social_security:
            eps = ibc * Decimal('0.04')
            afp = ibc * Decimal('0.04')
            arl = ibc * Decimal('0.00522')
            seguridad_social = eps + afp + arl
        else:
            seguridad_social = Decimal('0.00')

        # 🔹 Total devengado
        total_earned = proportional_salary + transportation + overtime + others

        # 🔹 Total a pagar
        total_payable = total_earned - deductions - seguridad_social

        # 🔹 Guardar valores redondeados
        self.base_salary = proportional_salary.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        self.social_security = seguridad_social.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        self.total_earned = total_earned.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        self.total_payable = total_payable.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

    def save(self, *args, **kwargs):
        if not self.run_id:   # nómina anterior (sin liquidación por periodos): se calcula como siempre
            self.calculate_totals()
        else:   # línea de una liquidación por periodos: el motor de cálculo llena los valores; aquí solo se inicializan
            for name in ('base_salary', 'total_earned', 'total_payable'):
                if getattr(self, name) is None:
                    setattr(self, name, Decimal('0'))
        super().save(*args, **kwargs)

class PayrollParameter(models.Model):
    """Valores legales de un año para calcular la nómina electrónica (se actualizan cada enero)."""
    year = models.PositiveSmallIntegerField(unique=True, verbose_name='Año')
    minimum_wage = models.DecimalField(max_digits=12, decimal_places=2, verbose_name='Salario mínimo mensual')
    transport_allowance = models.DecimalField(max_digits=12, decimal_places=2, verbose_name='Auxilio de transporte mensual')
    monthly_hours = models.DecimalField(max_digits=6, decimal_places=2, default=220, verbose_name='Horas laborales al mes',
                                        help_text='Divisor del valor de la hora (220 con jornada de 44 h semanales).')

    class Meta:
        verbose_name = 'Parámetro de nómina'
        verbose_name_plural = 'Parámetros de nómina'
        ordering = ['-year']
        default_permissions = ()

    def __str__(self):
        return f'Parámetros {self.year}'


class PayrollSetting(models.Model):
    """Cómo liquida la nómina esta empresa (una sola fila por empresa): periodicidad y reglas de aportes."""
    frequency = models.CharField(max_length=1, choices=PAYROLL_FREQUENCY, default='Q', verbose_name='Periodicidad de la nómina')
    social_security_mode = models.CharField(max_length=4, choices=PAYROLL_SS_MODE, default='each', verbose_name='Seguridad social del empleado (quincenal)')
    arl_risk_class = models.PositiveSmallIntegerField(choices=ARL_RISK_CLASSES, default=1, verbose_name='Clase de riesgo ARL')
    exonerated = models.BooleanField(default=True, verbose_name='Exonerada de salud, SENA e ICBF',
                                     help_text='Art. 114-1 del Estatuto Tributario: personas jurídicas (y naturales con 2 o más trabajadores) por empleados que ganen menos de 10 salarios mínimos.')

    class Meta:
        verbose_name = 'Configuración de nómina'
        verbose_name_plural = 'Configuración de nómina'
        default_permissions = ()

    def __str__(self):
        return f'Nómina {self.get_frequency_display().lower()}'

    @classmethod
    def get(cls):
        setting, _ = cls.objects.get_or_create(pk=1)
        return setting

    @property
    def period_types(self):
        return ['Q1', 'Q2'] if self.frequency == 'Q' else ['M']


class PayrollRun(models.Model):
    """Liquidación de nómina de UN periodo (primera quincena, segunda quincena o mes) para todos los empleados."""
    year = models.PositiveSmallIntegerField(verbose_name='Año')
    month = models.PositiveSmallIntegerField(verbose_name='Mes')
    period_type = models.CharField(max_length=2, choices=PERIODO_NOMINA, verbose_name='Periodo')
    status = models.CharField(max_length=6, choices=PAYROLL_RUN_STATUS, default='draft', verbose_name='Estado')
    payment_date = models.DateField(null=True, blank=True, verbose_name='Fecha de pago')
    notes = models.CharField(max_length=250, blank=True, default='', verbose_name='Observaciones')
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    closed_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = 'Liquidación de nómina'
        verbose_name_plural = 'Liquidaciones de nómina'
        ordering = ['-year', '-month', 'period_type']
        default_permissions = ()
        constraints = [models.UniqueConstraint(fields=['year', 'month', 'period_type'], name='unique_payroll_run_period')]

    def __str__(self):
        return self.label

    MONTHS = ['Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio', 'Julio', 'Agosto', 'Septiembre', 'Octubre', 'Noviembre', 'Diciembre']
    PERIOD_NAMES = {'Q1': 'Primera quincena', 'Q2': 'Segunda quincena', 'M': 'Mes completo'}

    @property
    def label(self):
        return f'{self.PERIOD_NAMES[self.period_type]} de {self.MONTHS[self.month - 1]} {self.year}'

    @property
    def period_key(self):
        return f'{self.year}-{self.month:02d}'

    @property
    def is_editable(self):
        return self.status == 'draft'


class EmployeeLeave(models.Model):
    """Ausencia de un empleado con rango de fechas (vacaciones, licencia o incapacidad).

    Se registra UNA sola vez: al liquidar, sus días se reparten solos entre las quincenas (o meses) que toca y generan los conceptos
    de cada liquidación (``PayrollConcept.leave``).
    """
    KINDS = (
        ('vaca:1', 'Vacaciones disfrutadas'),
        ('lice:1', 'Licencia de maternidad o paternidad'),
        ('lice:2', 'Licencia remunerada'),
        ('lice:3', 'Licencia no remunerada'),
        ('inca:1', 'Incapacidad común (EPS)'),
        ('inca:2', 'Incapacidad profesional (ARL)'),
        ('inca:3', 'Incapacidad laboral (ARL)'),
    )
    employee = models.ForeignKey('Employee', on_delete=models.CASCADE, related_name='leaves', verbose_name='Empleado')
    kind = models.CharField(max_length=8, choices=KINDS, verbose_name='Tipo')
    start_date = models.DateField(verbose_name='Desde')
    end_date = models.DateField(verbose_name='Hasta')
    note = models.CharField(max_length=150, blank=True, default='', verbose_name='Observación')
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Ausencia'
        verbose_name_plural = 'Ausencias'
        ordering = ['-start_date', '-id']
        default_permissions = ()

    def __str__(self):
        return f'{self.employee.names} · {self.get_kind_display()} · {self.start_date:%d/%m/%Y} al {self.end_date:%d/%m/%Y}'


class EmployeeBenefit(models.Model):
    """Prestación social liquidada a un empleado: prima, cesantías, intereses a las cesantías o vacaciones en dinero.

    Se calcula para un periodo (semestre o año) o hasta el retiro (``contract_end``) y, cuando se paga con la nómina, se aplica a la
    línea de una liquidación (``run``) como concepto. Hay una sola por empleado, tipo, año y semestre: así no se paga dos veces.
    """
    KINDS = (('prima', 'Prima de servicios'), ('cesantias', 'Cesantías'), ('intereses', 'Intereses a las cesantías'), ('vacaciones', 'Vacaciones en dinero'))
    employee = models.ForeignKey('Employee', on_delete=models.CASCADE, related_name='benefits', verbose_name='Empleado')
    kind = models.CharField(max_length=12, choices=KINDS, verbose_name='Prestación')
    year = models.PositiveSmallIntegerField(verbose_name='Año')
    semester = models.PositiveSmallIntegerField(default=0, verbose_name='Semestre', help_text='1 o 2 para la prima; 0 para lo anual (cesantías, intereses, vacaciones)')
    start_date = models.DateField(verbose_name='Desde')
    end_date = models.DateField(verbose_name='Hasta')
    days = models.DecimalField(max_digits=7, decimal_places=2, default=0, verbose_name='Días')
    base_salary = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Salario base')
    variable_average = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Promedio variable')
    transport = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Auxilio de transporte')
    amount = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor')
    contract_end = models.BooleanField(default=False, verbose_name='Liquidación de contrato')
    note = models.CharField(max_length=250, blank=True, default='')
    run = models.ForeignKey('PayrollRun', null=True, blank=True, on_delete=models.SET_NULL, related_name='benefits', verbose_name='Aplicada a la liquidación')
    consigned_on = models.DateField(null=True, blank=True, verbose_name='Consignada al fondo el')
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Prestación social'
        verbose_name_plural = 'Prestaciones sociales'
        ordering = ['-year', '-semester', 'employee__names']
        default_permissions = ()
        constraints = [models.UniqueConstraint(fields=['employee', 'kind', 'year', 'semester'], name='unique_benefit_per_period')]

    def __str__(self):
        return f'{self.employee.names} · {self.get_kind_display()} {self.year}{f"-{self.semester}" if self.semester else ""} · ${self.amount:,.0f}'

    @property
    def base_total(self):
        return self.base_salary + self.variable_average + self.transport

    @property
    def state(self):
        """sin aplicar · en la liquidación (borrador) · pagada · consignada."""
        if self.consigned_on:
            return 'consigned'
        if not self.run_id:
            return 'pending'
        return 'paid' if self.run.status == 'closed' else 'draft'


class PayrollConcept(models.Model):
    """Una línea (devengado o deducción) de la liquidación de un empleado. Las ``is_auto`` se recalculan solas."""
    KINDS = (('accrual', 'Devengado'), ('deduction', 'Deducción'))
    payroll = models.ForeignKey(Payroll, on_delete=models.CASCADE, related_name='concepts')
    kind = models.CharField(max_length=10, choices=KINDS)
    code = models.CharField(max_length=6, verbose_name='Concepto')
    type_code = models.CharField(max_length=2, blank=True, default='', verbose_name='Tipo')
    description = models.CharField(max_length=150, blank=True, default='', verbose_name='Descripción')
    quantity = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, verbose_name='Cantidad')
    percentage = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True, verbose_name='Porcentaje')
    amount = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor')
    start_date = models.DateTimeField(null=True, blank=True, verbose_name='Desde')
    end_date = models.DateTimeField(null=True, blank=True, verbose_name='Hasta')
    is_auto = models.BooleanField(default=False)
    leave = models.ForeignKey(EmployeeLeave, null=True, blank=True, on_delete=models.SET_NULL, related_name='+', verbose_name='Ausencia de origen')
    benefit = models.ForeignKey(EmployeeBenefit, null=True, blank=True, on_delete=models.SET_NULL, related_name='concepts', verbose_name='Prestación de origen')

    class Meta:
        verbose_name = 'Concepto de liquidación'
        verbose_name_plural = 'Conceptos de liquidación'
        ordering = ['kind', 'id']
        default_permissions = ()

    def __str__(self):
        return f'{self.kind}:{self.code} {self.amount}'


class ElectronicPayroll(models.Model):
    """Documento soporte de nómina electrónica: UNO por empleado y por mes (una nómina quincenal lleva las dos fechas de pago)."""
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name='electronic_payrolls', verbose_name='Empleado')
    year = models.PositiveSmallIntegerField(verbose_name='Año')
    month = models.PositiveSmallIntegerField(verbose_name='Mes')
    period_code = models.CharField(max_length=1, choices=PAYROLL_PERIOD_CODES, default='4', verbose_name='Periodicidad')
    payment_dates = models.JSONField(default=list, blank=True, verbose_name='Fechas de pago')
    days_worked = models.PositiveSmallIntegerField(default=30, verbose_name='Días del periodo')
    observation = models.CharField(max_length=250, blank=True, default='', verbose_name='Observación')
    status = models.CharField(max_length=10, choices=ELECTRONIC_PAYROLL_STATUS, default='draft', verbose_name='Estado')

    total_accruals = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Total devengado')
    total_deductions = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Total deducciones')
    net_balance = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Neto a pagar')
    ibc = models.DecimalField(max_digits=14, decimal_places=2, default=0, editable=False, verbose_name='IBC del mes')

    # Respuesta de Factus / DIAN
    send_attempts = models.PositiveSmallIntegerField(default=0)
    reference_code = models.CharField(max_length=60, blank=True, default='', verbose_name='Código de referencia')
    number = models.CharField(max_length=40, blank=True, default='', verbose_name='Número')
    cune = models.CharField(max_length=200, blank=True, default='', verbose_name='CUNE')
    qr = models.CharField(max_length=500, blank=True, default='', verbose_name='QR DIAN')
    validated_at = models.DateTimeField(null=True, blank=True, verbose_name='Validada el')
    dian_errors = models.JSONField(default=dict, blank=True, verbose_name='Notificaciones DIAN')
    last_error = models.TextField(blank=True, default='', verbose_name='Último error')
    request_payload = models.JSONField(default=dict, blank=True)
    response_body = models.JSONField(default=dict, blank=True)

    # Nota de ajuste (eliminación ante la DIAN)
    adjustment_reference = models.CharField(max_length=60, blank=True, default='')
    adjustment_number = models.CharField(max_length=40, blank=True, default='')
    adjustment_cune = models.CharField(max_length=200, blank=True, default='')
    adjustment_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Nómina electrónica'
        verbose_name_plural = 'Nóminas electrónicas'
        ordering = ['-year', '-month', 'employee__names']
        default_permissions = ()
        permissions = perms_for('pos.ElectronicPayroll')
        constraints = [
            models.UniqueConstraint(fields=['employee', 'year', 'month'], condition=~models.Q(status='deleted'),
                                    name='unique_active_electronic_payroll_per_month'),
        ]

    def __str__(self):
        return f'Nómina {self.year}-{self.month:02d} · {self.employee.names}'

    @property
    def is_editable(self):
        return self.status in ('draft', 'rejected')

    def sync_totals(self, accruals, deductions, concepts):
        """Llamado por el motor de cálculo."""
        self.total_accruals, self.total_deductions, self.net_balance = accruals, deductions, accruals - deductions

    def save_totals(self):
        super().save(update_fields=['total_accruals', 'total_deductions', 'net_balance', 'ibc', 'updated_at'])

    @property
    def period_label(self):
        return f'{self.year}-{self.month:02d}'

    def toJSON(self):
        return {
            'id': self.id,
            'employee': self.employee.names,
            'employee_id': self.employee_id,
            'dni': self.employee.dni,
            'period': self.period_label,
            'period_code': self.get_period_code_display(),
            'days_worked': self.days_worked,
            'status': {'id': self.status, 'name': self.get_status_display()},
            'number': self.number,
            'cune': self.cune,
            'total_accruals': float(self.total_accruals),
            'total_deductions': float(self.total_deductions),
            'net_balance': float(self.net_balance),
            'has_adjustment': bool(self.adjustment_number),
            'adjustment_number': self.adjustment_number,
            'last_error': self.last_error,
        }


class ElectronicPayrollConcept(models.Model):
    """Una línea (devengado o deducción) de la nómina electrónica. Las ``is_auto`` se recalculan solas; las demás las digita el usuario."""
    KINDS = (('accrual', 'Devengado'), ('deduction', 'Deducción'))
    payroll = models.ForeignKey(ElectronicPayroll, on_delete=models.CASCADE, related_name='concepts')
    kind = models.CharField(max_length=10, choices=KINDS)
    code = models.CharField(max_length=6, verbose_name='Concepto')
    type_code = models.CharField(max_length=2, blank=True, default='', verbose_name='Tipo')
    description = models.CharField(max_length=150, blank=True, default='', verbose_name='Descripción')
    quantity = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, verbose_name='Cantidad')
    percentage = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True, verbose_name='Porcentaje')
    amount = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor')
    start_date = models.DateTimeField(null=True, blank=True, verbose_name='Desde')
    end_date = models.DateTimeField(null=True, blank=True, verbose_name='Hasta')
    is_auto = models.BooleanField(default=False)

    class Meta:
        verbose_name = 'Concepto de nómina electrónica'
        verbose_name_plural = 'Conceptos de nómina electrónica'
        ordering = ['kind', 'id']
        default_permissions = ()

    def __str__(self):
        return f'{self.kind}:{self.code} {self.amount}'


class InventoryGroup(models.Model):
    name = models.CharField(max_length=50, unique=True, verbose_name='Grupo Inventario')

    def __str__(self):
        return self.name

    class Meta:
        default_permissions = ()
        permissions = perms_for('pos.InventoryGroup')
    
class UserInventoryGroup(models.Model):
    user = models.ForeignKey(User, on_delete=models.PROTECT, verbose_name='Empleado')
    group = models.ForeignKey(InventoryGroup, on_delete=models.CASCADE, verbose_name='Grupo Inventario')

    def __str__(self):
        return f'{self.user.username} - {self.group.name}'
    
class ProductInventoryGroupStock(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE)
    group = models.ForeignKey(InventoryGroup, on_delete=models.CASCADE)
    stock = models.IntegerField(default=0, verbose_name='Stock')

    class Meta:
        unique_together = ('product', 'group')

    def __str__(self):
        return f'{self.product.name} - {self.group.name} ({self.stock})'

class Table(models.Model):
    name = models.CharField(max_length=50, verbose_name='Nombre mesa')
    capacity = models.PositiveIntegerField(default=1, verbose_name ='Capacidad')
    is_active = models.BooleanField(default=True, verbose_name='Estado')

    def toJSON(self):
        item = model_to_dict(self)
        return item

    def __str__(self):
        return self.name

    class Meta:
        verbose_name = 'Mesa'
        verbose_name_plural = 'Mesas'
        default_permissions = ()
        permissions = perms_for('pos.Table')

class Order(models.Model):
    table = models.ForeignKey(Table, on_delete=models.PROTECT)
    employee = models.ForeignKey(User, on_delete=models.PROTECT)
    client = models.ForeignKey(Client, null=True, blank=True, on_delete=models.PROTECT)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_CHOICES[0][0], verbose_name='Estado')
    total = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    observations = models.TextField(null=True,blank=True,verbose_name='Observaciones')

    def toJSON(self):
        item = model_to_dict(self)
        item['employee'] = self.employee.toJSON()
        item['status_display'] = self.get_status_display()
        item['created_at'] = self.created_at.strftime('%Y-%m-%d %H:%M:%S')
        return item
    
    def __str__(self):
        return f'Orden #{self.id} - {self.get_status_display()}'

    class Meta:
        verbose_name = 'Orden'
        verbose_name_plural = 'Órdenes'
        default_permissions = ()
        permissions = perms_for('pos.Order')

class OrderDetail(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE)
    product = models.ForeignKey(Product, on_delete=models.PROTECT, verbose_name='Producto')
    # Presentación pedida; nombre, factor y tipo de stock quedan copiados por si luego se edita o borra.
    presentation = models.ForeignKey('ProductPresentation', on_delete=models.SET_NULL, null=True, blank=True)
    presentation_name = models.CharField(max_length=50, blank=True, default='')
    factor = models.DecimalField(max_digits=9, decimal_places=3, default=1)
    own_stock = models.BooleanField(default=False)
    cant = models.DecimalField(max_digits=12, decimal_places=3, verbose_name='Cantidad')
    price = models.DecimalField(max_digits=10, decimal_places=2, verbose_name='Precio unitario')
    dscto = models.DecimalField(max_digits=5, decimal_places=2, default=0, verbose_name='Descuento (%)')

    def display_name(self):
        if self.presentation_name:
            return f'{self.product.name} - {self.presentation_name}'
        return self.product.name

    def subtotal(self):
        return round(self.cant * self.price, 2)

    def get_discount_value(self):
        return round(self.get_subtotal() * (self.dscto / 100), 2)

    def get_subtotal_with_discount(self):
        return round(self.get_subtotal() - self.get_discount_value(), 2)

    def get_iva_value(self):
        return round(self.get_subtotal_with_discount() * (self.iva_rate / 100), 2)

    def get_total(self):
        return round(self.get_subtotal_with_discount() + self.get_iva_value(), 2)

    def toJSON(self):
        item = model_to_dict(self, exclude=['order'])
        item['product'] = self.product.toJSON()
        item['subtotal'] = float(self.get_subtotal())
        item['discount_value'] = float(self.get_discount_value())
        item['iva_value'] = float(self.get_iva_value())
        item['total'] = float(self.get_total())
        return item

    def __str__(self):
        return f'{self.product} x {self.cant}'

    class Meta:
        verbose_name = 'Detalle de orden'
        verbose_name_plural = 'Detalles de orden'

class EmployeeTransaction(models.Model):
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, verbose_name='Empleado')
    transaction_type = models.CharField(max_length=20, choices=EMPLOYEE_TRANSACTION_CHOICES, verbose_name='Tipo')
    source = models.CharField(max_length=20, choices=EXPENSES, verbose_name='Desde')
    amount = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor')
    description = models.TextField(blank=True, verbose_name='Description')
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name='created_transactions')
    created_at = models.DateTimeField(auto_now_add=True)
    is_paid = models.BooleanField(default=False)
    balance = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    # Descuento en cuotas: sin cuota, en cada nómina se propone descontar todo el saldo; con cuota, solo la cuota por periodo de nómina.
    installments = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name='Número de cuotas')
    installment_amount = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True, verbose_name='Valor de la cuota')
    first_deduction_date = models.DateField(null=True, blank=True, verbose_name='Descontar desde')

    def save(self, *args, **kwargs):
        if not self.balance:
            self.balance = self.amount
        super().save(*args, **kwargs)

    @property
    def remaining_installments(self):
        """Cuotas que faltan por descontar (según el saldo); None si no tiene cuotas."""
        if not self.installment_amount or self.is_paid:
            return None
        balance = Decimal(self.balance or self.amount or 0)
        return int((balance / self.installment_amount).to_integral_value(rounding='ROUND_CEILING')) if balance > 0 else 0

    def __str__(self):
        return f"{self.employee} - {self.get_transaction_type_display()} - {self.amount}"

    def toJSON(self):
        return {
            "id": self.id,
            "employee": self.employee.names,
            "transaction_type": self.get_transaction_type_display(),
            "source": self.get_source_display(),
            "amount": float(self.amount),
            "balance": float(self.balance),
            "products": [
                {
                    "name": d.product.name,
                    "quantity": d.quantity
                } for d in self.employeetransactiondetail_set.all()
            ],
            "description": self.description,
            "created_by": self.created_by.username,
            "created_at": self.created_at.strftime("%Y-%m-%d %H:%M"),
            "is_paid": self.is_paid,
            "installments": self.installments,
            "installment_amount": float(self.installment_amount) if self.installment_amount else None,
            "remaining_installments": self.remaining_installments,
            "first_deduction_date": self.first_deduction_date.strftime("%Y-%m-%d") if self.first_deduction_date else None,
        }

    class Meta:
        verbose_name = "Movimiento empleado"
        verbose_name_plural = "Movimientos empleados"
        default_permissions = ()
        permissions = perms_for('pos.EmployeeTransaction')

class EmployeeTransactionDetail(models.Model):
    transaction = models.ForeignKey(EmployeeTransaction, on_delete=models.CASCADE)
    product = models.ForeignKey(Product, on_delete=models.PROTECT, verbose_name='Producto')
    quantity = models.IntegerField(default=1, verbose_name='Cantidad')

    def save(self, *args, **kwargs):

        if not self.product.is_service:
            if self.product.stock < self.quantity:
                raise Exception(f"No hay suficiente stock de {self.product.name}")

            self.product.stock -= self.quantity
            self.product.save()

        super().save(*args, **kwargs)
        
class CashClosing(models.Model):

    user = models.ForeignKey(User, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    total_sales = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    cash_sales = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    credit_sales = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    debit_sales = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    transfer_sales = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    # Abonos recibidos por ventas a crédito (ya incluidos en los valores por medio de pago y en el total)
    credit_payments = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    expenses = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    expected_cash = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    base_cash = models.DecimalField(max_digits=14,decimal_places=2,default=0.00,verbose_name='Base Inicial')
    real_cash = models.DecimalField(max_digits=10, decimal_places=2)
    difference = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    observations = models.TextField(blank=True, null=True)
    is_active = models.BooleanField(default=True)

    def save(self, *args, **kwargs):
        self.difference = self.real_cash - self.expected_cash
        super().save(*args, **kwargs)

    def __str__(self):
        return f'Cierre #{self.id} - {self.user.username}'

    def toJSON(self):
        item = model_to_dict(self)
        item['user'] = {
            'id': self.user.id,
            'names': self.user.names
        }
        item['created_at'] = self.created_at.strftime('%Y-%m-%d %H:%M')
        item['total_sales'] = float(self.total_sales)
        item['cash_sales'] = float(self.cash_sales)
        item['credit_sales'] = float(self.credit_sales)
        item['debit_sales'] = float(self.debit_sales)
        item['transfer_sales'] = float(self.transfer_sales)
        item['credit_payments'] = float(self.credit_payments)
        item['expenses'] = float(self.expenses)
        item['expected_cash'] = float(self.expected_cash)
        item['base_cash'] = float(self.base_cash)
        item['real_cash'] = float(self.real_cash)
        item['difference'] = float(self.difference)
        return item

    class Meta:
        verbose_name = 'Cierre de Caja'
        verbose_name_plural = 'Cierres de Caja'
        ordering = ['-created_at']
        default_permissions = ()
        permissions = perms_for('pos.CashClosing')

class ObservationTemplate(models.Model):
    name = models.CharField(max_length=150, verbose_name='Nombre de la plantilla')
    code = models.CharField(max_length=50, unique=True, verbose_name='Código único (ej: contado, credito)')
    content = models.TextField(verbose_name='Contenido de la observación')
    is_active = models.BooleanField(default=True, verbose_name='Está activa')

    def __str__(self):
        return self.title

    class Meta:
        verbose_name = 'Plantilla de Observación'
        verbose_name_plural = 'Plantillas de Observaciones'


class CreditNote(models.Model):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, verbose_name='Compañia')
    client = models.ForeignKey(Client, on_delete=models.PROTECT, verbose_name='Cliente')
    employee = models.ForeignKey(User, on_delete=models.PROTECT, verbose_name='Empleado')
    creation_date = models.DateTimeField(auto_now_add=True, verbose_name='Fecha y hora de registro')
    date_joined = models.DateField(default=datetime.now, verbose_name='Fecha de registro')

    # Tipo de operación DIAN/Factus: '20' con referencia a factura, '22' sin referencia
    operation_type = models.CharField(max_length=2, choices=CREDIT_NOTE_OPERATION_TYPE, default=CREDIT_NOTE_OPERATION_TYPE[0][0], verbose_name='Tipo de operación')
    correction_concept = models.CharField(max_length=1, choices=CREDIT_NOTE_CORRECTION_CONCEPT, default=CREDIT_NOTE_CORRECTION_CONCEPT[0][0], verbose_name='Motivo')

    # Solo aplica cuando operation_type == '20' (con referencia a factura)
    reference_sale = models.ForeignKey(Sale, on_delete=models.PROTECT, null=True, blank=True, verbose_name='Factura referenciada')
    reference_bill_number = models.CharField(max_length=50, null=True, blank=True, verbose_name='N° de factura referenciada')
    reference_cufe = models.TextField(null=True, blank=True, verbose_name='CUFE de la factura referenciada')

    # Solo obligatorio cuando operation_type == '22' (sin referencia a factura)
    billing_period_start_date = models.DateField(null=True, blank=True, verbose_name='Periodo de facturación - Inicio')
    billing_period_end_date = models.DateField(null=True, blank=True, verbose_name='Periodo de facturación - Fin')

    subtotal_12 = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Subtotal 12%')
    subtotal_12_sin_iva = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Valor Bruto')
    subtotal_0 = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Subtotal 0%')
    dscto = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Descuento')
    total_dscto = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Valor del descuento')
    iva = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Iva')
    total_iva = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Valor de iva')
    total = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Total nota crédito')

    paymentmethod = models.CharField(max_length=50, choices=PAYMENTMETHODS, default=PAYMENTMETHODS[0][0], verbose_name='Método de pago')
    transfermethods = models.CharField(max_length=50, choices=TRANSFERMETHODS, default=TRANSFERMETHODS[0][0], verbose_name='Tipo transferencia', null=True, blank=True)
    typemethods = models.CharField(max_length=50, choices=TYPETMETHODS, default=TYPETMETHODS[0][0], verbose_name='Tipo pago', null=True, blank=True)
    expiration_date = models.DateField(null=True, blank=True, verbose_name='Fecha de vencimiento')
    nequi_value = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Valor Nequi')
    daviplata_value = models.DecimalField(max_digits=14, decimal_places=2, default=0.00, verbose_name='Valor Daviplata')

    description = models.CharField(max_length=500, null=True, blank=True, verbose_name='Observación')
    is_active = models.BooleanField(default=True, verbose_name='Estado')

    # Campos de integración con Factus
    factus_credit_note_number = models.CharField(max_length=50, null=True, blank=True)
    factus_status = models.CharField(max_length=20, null=True, blank=True)
    factus_pdf_url = models.URLField(max_length=500, null=True, blank=True)
    factus_xml_url = models.URLField(max_length=500, null=True, blank=True)
    factus_cufe = models.TextField(null=True, blank=True)
    factus_resolution = models.TextField(null=True, blank=True)
    factus_prefix = models.TextField(null=True, blank=True)
    factus_range_from = models.TextField(null=True, blank=True)
    factus_range_to = models.TextField(null=True, blank=True)
    factus_date_from = models.TextField(null=True, blank=True)
    factus_date_to = models.TextField(null=True, blank=True)
    factus_qr_url = models.URLField(null=True, blank=True)
    email_sent_count = models.PositiveIntegerField(default=0, verbose_name="Correos enviados")

    def __str__(self):
        return self.client.get_full_name()

    def is_with_reference(self):
        return self.operation_type == '20'

    def can_edit_items(self):
        """Solo la anulación de factura (motivo 2) bloquea la edición de ítems:
        la nota debe reflejar exactamente lo facturado."""
        return self.correction_concept != '2'

    def get_full_subtotal(self):
        return float(self.subtotal_0) + float(self.subtotal_12)

    def tax_breakdown(self):
        from core.pos import taxes
        return taxes.breakdown(self.creditnotedetail_set.select_related('product'), self.dscto)

    def calculate_detail(self):
        for detail in self.creditnotedetail_set.select_related('product', 'sale_detail'):
            detail.price = float(detail.price)
            origin = detail.sale_detail
            if origin is not None and origin.tax_key:
                # La nota crédito repite EXACTAMENTE el impuesto y las retenciones con que se facturó la línea
                detail.iva = float(origin.iva)
                detail.tax_key, detail.retentions = origin.tax_key, list(origin.retentions or [])
            else:
                detail.iva = detail.product.tax_fraction()
                detail.tax_key, detail.retentions = detail.product.tax_snapshot()
            detail.price_with_vat = detail.price + (detail.price * detail.iva)
            detail.subtotal = detail.price * detail.cant
            detail.total_dscto = detail.subtotal * float(detail.dscto)
            detail.total_iva = (detail.subtotal - detail.total_dscto) * detail.iva
            detail.total = detail.subtotal - detail.total_dscto
            detail.save()

    def calculate_invoice(self):
        self.subtotal_0 = float(self.creditnotedetail_set.filter(product__with_tax=False).aggregate(result=Coalesce(Sum('total'), 0.00, output_field=FloatField())).get('result'))
        self.subtotal_12 = float(self.creditnotedetail_set.filter(product__with_tax=True).aggregate(result=Coalesce(Sum('total'), 0.00, output_field=FloatField())).get('result'))
        subtotal = float(self.get_full_subtotal())
        discount_rate = float(self.dscto or 0)
        self.total_dscto = subtotal * discount_rate

        iva_before_global_discount = float(self.creditnotedetail_set.filter(product__with_tax=True).aggregate(result=Coalesce(Sum('total_iva'), 0.00, output_field=FloatField())).get('result'))
        self.total_iva = iva_before_global_discount * (1 - discount_rate)
        self.subtotal_12_sin_iva = self.subtotal_12 * (1 - discount_rate)
        self.total = (subtotal - float(self.total_dscto)) + float(self.total_iva)
        self.save()

    def toJSON(self):
        item = model_to_dict(self, exclude=['company', 'creation_date'])
        item['client'] = self.client.toJSON()
        item['employee'] = self.employee.toJSON()
        item['date_joined'] = self.date_joined.strftime('%Y-%m-%d')
        local_date = self.creation_date.astimezone(ZoneInfo("America/Bogota"))
        item['creation_time'] = local_date.strftime('%I:%M:%S %p')
        item['datetime_full'] = local_date.strftime('%Y-%m-%d %I:%M %p')
        item['operation_type'] = {'id': self.operation_type, 'name': self.get_operation_type_display()}
        item['correction_concept'] = {'id': self.correction_concept, 'name': self.get_correction_concept_display()}
        item['reference_sale_id'] = self.reference_sale_id
        item['reference_bill_number'] = self.reference_bill_number
        item['reference_cufe'] = self.reference_cufe
        item['billing_period_start_date'] = (self.billing_period_start_date.strftime('%Y-%m-%d') if self.billing_period_start_date else None)
        item['billing_period_end_date'] = (self.billing_period_end_date.strftime('%Y-%m-%d') if self.billing_period_end_date else None)
        item['subtotal_12'] = float(self.subtotal_12)
        item['subtotal_12_sin_iva'] = float(self.subtotal_12_sin_iva)
        item['subtotal_0'] = float(self.subtotal_0)
        item['subtotal'] = float(self.get_full_subtotal())
        item['dscto'] = float(self.dscto)
        item['total_dscto'] = float(self.total_dscto)
        item['iva'] = float(self.iva)
        item['total_iva'] = float(self.total_iva)
        item['total'] = float(self.total)
        item['paymentmethod'] = {'id': self.paymentmethod, 'name': self.get_paymentmethod_display()}
        item['transfermethods'] = {'id': self.transfermethods, 'name': self.get_transfermethods_display()}
        item['typemethods'] = {'id': self.typemethods, 'name': self.get_typemethods_display()}
        item['expiration_date'] = (self.expiration_date.strftime('%Y-%m-%d') if self.expiration_date else None)
        item['nequi_value'] = float(self.nequi_value)
        item['daviplata_value'] = float(self.daviplata_value)
        item['factus_credit_note_number'] = self.factus_credit_note_number
        item['factus_status'] = self.factus_status
        item['factus_pdf_url'] = self.factus_pdf_url
        item['factus_xml_url'] = self.factus_xml_url
        item['factus_cufe'] = self.factus_cufe
        item['factus_resolution'] = self.factus_resolution
        item['factus_qr_url'] = self.factus_qr_url
        item['email_sent_count'] = self.email_sent_count
        return item

    class Meta:
        verbose_name = 'Nota Crédito'
        verbose_name_plural = 'Notas Crédito'
        default_permissions = ()
        permissions = perms_for('pos.CreditNote')


class CreditNoteDetail(models.Model):
    credit_note = models.ForeignKey(CreditNote, on_delete=models.CASCADE)
    sale_detail = models.ForeignKey(SaleDetail, on_delete=models.SET_NULL, null=True, blank=True, verbose_name='Línea de factura de origen')
    product = models.ForeignKey(Product, on_delete=models.PROTECT)
    cant = models.IntegerField(default=0)
    price = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    price_with_vat = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    subtotal = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    iva = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    total_iva = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    dscto = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    total_dscto = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    total = models.DecimalField(max_digits=14, decimal_places=2, default=0.00)
    # Impuesto y retenciones de la línea (copiados de la factura de origen o del producto)
    tax_key = models.CharField(max_length=20, blank=True, default='')
    retentions = models.JSONField(default=list, blank=True)

    def __str__(self):
        return self.product.name

    def get_iva_percent(self):
        return round(float(self.iva) * 100)

    def toJSON(self):
        item = model_to_dict(self, exclude=['credit_note'])
        item['product'] = self.product.toJSON()
        item['price'] = float(self.price)
        item['price_with_vat'] = float(self.price_with_vat)
        item['subtotal'] = float(self.subtotal)
        item['iva'] = float(self.iva)
        item['total_iva'] = float(self.total_iva)
        item['dscto'] = float(self.dscto)
        item['total_dscto'] = float(self.total_dscto)
        item['total'] = float(self.total)
        return item

    class Meta:
        verbose_name = 'Detalle de Nota Crédito'
        verbose_name_plural = 'Detalle de Notas Crédito'
        default_permissions = ()


class FactusCredential(models.Model):
    """Credenciales propias de esta empresa (tenant) para conectarse a la API
    de Factus. Al vivir en una app de TENANT_APPS, cada tenant solo ve y
    administra sus propias filas — no requiere relación explícita al tenant.

    Puede haber varias filas (ej. una de Sandbox y otra de Producción); la
    marcada como activa (``is_active``) es la que usa ``core.services.factus``
    en cada llamada. El ``save()`` garantiza que solo una quede activa a la vez
    POR USO: una para facturación y otra para nómina electrónica. Son
    independientes (la nómina nunca usa la credencial de facturación).
    """
    name = models.CharField(max_length=100, verbose_name='Nombre', help_text='Ej: Producción, Sandbox de pruebas')
    purpose = models.CharField(max_length=10, choices=FACTUS_PURPOSE, default=FACTUS_PURPOSE[0][0], verbose_name='Uso',
                               help_text='Cada uso tiene sus propias credenciales y su propia credencial activa.')
    environment = models.CharField(max_length=20, choices=FACTUS_ENVIRONMENT, default=FACTUS_ENVIRONMENT[1][0], verbose_name='Ambiente')
    api_url = models.URLField(max_length=200, verbose_name='URL de la API')
    client_id = models.CharField(max_length=100, verbose_name='Client ID')
    client_secret = models.CharField(max_length=200, verbose_name='Client Secret')
    username = models.CharField(max_length=150, verbose_name='Usuario')
    password = models.CharField(max_length=200, verbose_name='Contraseña')
    is_active = models.BooleanField(default=False, verbose_name='Activa')
    creation_date = models.DateTimeField(auto_now_add=True, verbose_name='Fecha de creación')

    def __str__(self):
        return f"{self.name} ({self.get_environment_display()})"

    def save(self, *args, **kwargs):
        if self.is_active:
            # Garantiza que nunca haya dos credenciales activas a la vez: al
            # activar esta, se desactivan todas las demás del mismo tenant.
            FactusCredential.objects.exclude(pk=self.pk).filter(purpose=self.purpose).update(is_active=False)
        super().save(*args, **kwargs)

    def toJSON(self):
        item = model_to_dict(self, exclude=['client_secret', 'password'])
        item['environment'] = {'id': self.environment, 'name': self.get_environment_display()}
        item['purpose'] = {'id': self.purpose, 'name': self.get_purpose_display()}
        item['creation_date'] = self.creation_date.strftime('%Y-%m-%d %H:%M') if self.creation_date else None
        return item

    class Meta:
        verbose_name = 'Credencial de Factus'
        verbose_name_plural = 'Credenciales de Factus'
        default_permissions = ()
        permissions = perms_for('pos.FactusCredential')


class CashDrawerLog(models.Model):
    user = models.ForeignKey(User, on_delete=models.PROTECT, verbose_name='Usuario')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Fecha')
    source = models.CharField(max_length=20, verbose_name='Pantalla')
    printer = models.CharField(max_length=150, blank=True, default='', verbose_name='Impresora')

    def __str__(self):
        return f'{self.user} - {self.created_at:%Y-%m-%d %H:%M}'

    class Meta:
        verbose_name = 'Apertura de cajón'
        verbose_name_plural = 'Aperturas de cajón'
        ordering = ['-created_at']
        default_permissions = ()
