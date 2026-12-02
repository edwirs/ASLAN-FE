"""Importar a Factus una factura electrónica que se emitió con OTRO proveedor tecnológico (Siigo, Alegra, etc.).

Para qué sirve: Factus solo deja hacer notas crédito (o débito) sobre facturas que existan en su plataforma. Si la
factura se emitió en otro sistema, primero hay que *registrarla* en Factus con ``POST /v2/bills/import``. No genera
un documento nuevo ante la DIAN, no gasta consecutivo de ningún rango y no le envía correo al cliente.

Factus compara lo que enviamos con la copia de la DIAN (número, identificación del cliente, tipo de documento y total
con 1 peso de tolerancia) y rechaza todo si algo no coincide; por eso la pantalla pide los datos tal cual salen en la
factura y revisa el total antes de enviar.

Además de registrarla en Factus se guarda una **copia local** (``Sale`` validada) para que el formulario de notas
crédito la encuentre por su número y pueda referenciarla. Los ítems se crean como servicios en la categoría
``IMPORTED_CATEGORY`` (que los buscadores de venta ignoran) porque ``SaleDetail`` exige un producto. Sin inventario.
"""
import hashlib
import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import transaction

from core.pos import taxes
from core.pos.models import Category, Client, Company, DocumentType, Municipio, Product, Sale, SaleDetail
from core.pos.salefe_service import SaleFeError, _factus_message
from core.services import factus

IMPORTED_CATEGORY = 'Facturas importadas'
# Impuestos que se ofrecen al importar (los de IVA; las facturas de otro proveedor casi siempre son IVA)
ALLOWED_TAXES = ('iva_excluido', 'iva_exento', 'iva_5', 'iva_19')
CUFE_RE = re.compile(r'^[0-9a-f]{96}$')
NUMBER_RE = re.compile(r'^[A-Z]{0,10}[0-9]{1,12}$')
TOLERANCE = Decimal('1')   # Factus acepta 1 peso de diferencia contra la DIAN
CENT = Decimal('0.01')


def _decimal(value, label):
    text = str(value if value is not None else '').strip().replace(' ', '')
    if ',' in text and '.' not in text:
        text = text.replace(',', '.')
    try:
        return Decimal(text)
    except (InvalidOperation, ValueError):
        raise SaleFeError(f'«{value}» no es un número válido en {label}.')


def _money(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def normalize_identification(text, document_code):
    """Solo dígitos. En un NIT se descarta el dígito de verificación (lo que va después del guion)."""
    text = str(text or '').strip()
    if str(document_code) == '31' and '-' in text:
        text = text.split('-')[0]
    return re.sub(r'\D', '', text)


def parse_form(raw, today=None):
    """Valida lo digitado y lo deja normalizado. Lanza ``SaleFeError`` con un mensaje claro para el usuario."""
    today = today or date.today()
    number = re.sub(r'\s+', '', str(raw.get('number', ''))).upper()
    if not NUMBER_RE.match(number):
        raise SaleFeError('El número de la factura debe llevar el prefijo y el consecutivo, por ejemplo FE2680.')
    cufe = re.sub(r'\s+', '', str(raw.get('cufe', ''))).lower()
    if not CUFE_RE.match(cufe):
        raise SaleFeError('El CUFE debe tener 96 caracteres (números y letras de la a a la f). '
                          'Lo encuentra en el QR de la factura o en su XML.')
    try:
        issue_date = date.fromisoformat(str(raw.get('issue_date', '')))
    except ValueError:
        raise SaleFeError('Indique la fecha de emisión de la factura.')
    if issue_date > today:
        raise SaleFeError('La fecha de emisión no puede ser futura.')

    customer = raw.get('customer') or {}
    document_code = str(customer.get('document_code', '')).strip()
    identification = normalize_identification(customer.get('identification'), document_code)
    if not document_code or not identification:
        raise SaleFeError('Indique el tipo y el número de documento del cliente.')
    names = str(customer.get('names', '')).strip()
    if not names:
        raise SaleFeError('Indique el nombre o la razón social del cliente.')
    person_type = customer.get('person_type') if customer.get('person_type') in ('natural', 'juridica') else (
        'juridica' if document_code == '31' else 'natural')

    items = []
    total = Decimal('0')
    for position, entry in enumerate(raw.get('items') or [], start=1):
        name = str(entry.get('name', '')).strip()
        if not name:
            raise SaleFeError(f'Falta la descripción del ítem {position}.')
        quantity = _decimal(entry.get('quantity'), f'la cantidad del ítem {position}')
        price = _decimal(entry.get('price'), f'el valor unitario del ítem {position}')
        tax_key = entry.get('tax') if entry.get('tax') in ALLOWED_TAXES else 'iva_excluido'
        if quantity <= 0:
            raise SaleFeError(f'La cantidad del ítem {position} debe ser mayor que cero.')
        if price < 0:
            raise SaleFeError(f'El valor del ítem {position} no puede ser negativo.')
        subtotal = _money(quantity * price)
        total += subtotal + _money(subtotal * taxes.TAX_BY_KEY[tax_key].rate / 100)
        items.append({'name': name[:100], 'quantity': quantity, 'price': price, 'tax': tax_key})
    if not items:
        raise SaleFeError('Agregue al menos un ítem.')

    expected = _decimal(raw.get('expected_total'), 'el total de la factura')
    if abs(total - expected) > TOLERANCE:
        raise SaleFeError(f'Los ítems suman ${total:,.2f} y el total de la factura es ${expected:,.2f}. Revise cantidades, '
                          'valores e impuestos: Factus rechaza la importación si el total no coincide con la DIAN.')

    payment = raw.get('payment') or {}
    credit = payment.get('type') == 'credit'
    due_date = None
    if credit:
        try:
            due_date = date.fromisoformat(str(payment.get('due_date', '')))
        except ValueError:
            raise SaleFeError('La factura es a crédito: indique la fecha de vencimiento.')
        if due_date < issue_date:
            raise SaleFeError('El vencimiento no puede ser anterior a la fecha de emisión.')

    observation = str(raw.get('observation', '')).strip()
    if len(observation) > 500:
        raise SaleFeError('Las observaciones no pueden pasar de 500 caracteres.')
    return {
        'number': number, 'cufe': cufe, 'issue_date': issue_date, 'observation': observation, 'total': total,
        'customer': {'document_code': document_code, 'identification': identification, 'names': names[:150],
                     'person_type': person_type, 'address': str(customer.get('address', '')).strip()[:500],
                     'email': str(customer.get('email', '')).strip()[:50]},
        'items': items,
        'payment': {'credit': credit, 'due_date': due_date,
                    'method': 'transfer' if payment.get('method') == 'transfer' else 'cash'},
    }


def _get_or_create_client(data):
    client = Client.objects.filter(dni=data['identification']).first()
    if client:
        return client
    document_type = DocumentType.objects.filter(code=data['document_code']).first()
    if not document_type:
        raise SaleFeError('El tipo de documento del cliente no existe en el sistema.')
    return Client.objects.create(
        document_type=document_type, dni=data['identification'],
        dv=factus._nit_dv(data['identification']) if data['document_code'] == '31' else None,
        person_type=data['person_type'], names=data['names'], address=data['address'] or None,
        email=data['email'] or None, municipality=Municipio.objects.filter(codigo='11001').first())


def _product_for(item):
    """Servicio sin inventario, uno por descripción + impuesto (se reutiliza entre importaciones)."""
    category, _ = Category.objects.get_or_create(name=IMPORTED_CATEGORY, defaults={
        'description': 'Ítems de facturas emitidas con otro proveedor (solo para notas crédito).'})
    code = 'IMP' + hashlib.md5(f"{item['name'].lower()}|{item['tax']}".encode()).hexdigest()[:10].upper()
    product = Product.objects.filter(code=code).first()
    if product:
        return product
    return Product.objects.create(code=code, name=item['name'], category=category, is_service=True, tax=item['tax'],
                                  price=0, pvp=item['price'], description='Importado de otra factura electrónica')


def _create_local_sale(data, client, user):
    payment = data['payment']
    sale = Sale(company=Company.objects.first(), client=client, employee=user, date_joined=data['issue_date'],
                iva=0, dscto=0, paymentmethod=payment['method'], transfermethods=None,
                typemethods='credit' if payment['credit'] else 'fullpayment', expiration_date=payment['due_date'],
                description=data['observation'][:500] or None, is_electronicinvoice=True, factus_status='pending')
    sale.save()
    for item in data['items']:
        product = _product_for(item)
        SaleDetail.objects.create(sale=sale, product=product, cant=item['quantity'], price=item['price'], dscto=0)
    sale.calculate_detail()
    sale.calculate_invoice()
    return sale


def import_invoice(raw, user):
    """Registra la factura en Factus y guarda su copia local. Devuelve ``{'number', 'cufe', 'sale_id'}``.

    Todo ocurre en una transacción: si Factus la rechaza no queda nada en la base local.
    """
    data = parse_form(raw)
    if Sale.objects.filter(factus_invoice_id__iexact=data['number'], is_electronicinvoice=True).exists():
        raise SaleFeError(f"La factura {data['number']} ya está registrada en el sistema.")
    with transaction.atomic():
        client = _get_or_create_client(data['customer'])
        sale = _create_local_sale(data, client, user)
        if abs(Decimal(str(sale.total)) - data['total']) > TOLERANCE:
            raise SaleFeError(f"El total calculado (${sale.total:,.2f}) no coincide con lo digitado (${data['total']:,.2f}).")
        response = factus.import_invoice(sale, data['number'], data['cufe'])
        if 'error' in response:
            raise SaleFeError(_factus_message(response))
        body = response.get('data') or {}
        bill = body.get('bill', body) if isinstance(body, dict) else {}
        links = (bill.get('links') or {}) if isinstance(bill, dict) else {}
        sale.factus_invoice_id = data['number']
        sale.factus_cufe = data['cufe']
        sale.factus_status = 'validated'
        sale.factus_prefix = re.sub(r'\d', '', data['number']) or None
        sale.factus_pdf_url = links.get('public_url')
        sale.factus_qr_url = links.get('qr')
        sale.save()
    return {'number': sale.factus_invoice_id, 'cufe': sale.factus_cufe, 'sale_id': sale.pk}
