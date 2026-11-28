"""Edición de conceptos de nómina (devengados y deducciones digitados a mano), compartida por la liquidación y la nómina electrónica."""
from decimal import Decimal, InvalidOperation

from django.db import transaction

from core.pos import payroll_electronic as engine


def to_decimal(value, default=None):
    text = str(value if value is not None else '').strip().replace(',', '.')
    if text == '':
        return default
    try:
        return Decimal(text)
    except InvalidOperation:
        raise ValueError(f'«{value}» no es un número válido.')


def concept_from_post(payroll, post):
    """Arma (sin guardar) el concepto que describe el formulario. Lanza ``ValueError`` con un mensaje para el usuario."""
    Concept = payroll.concepts.model
    kind = post.get('kind')
    code = post.get('code')
    spec = engine.CATALOG.get(kind, {}).get(code)
    if not spec or spec.get('auto'):
        raise ValueError('Ese concepto no se puede agregar a mano.')
    type_code = post.get('type_code', '')
    if spec.get('types') and type_code not in spec['types']:
        raise ValueError('Seleccione el tipo del concepto.')
    fields = spec.get('fields', ())
    concept = Concept(payroll=payroll, kind=kind, code=code, type_code=type_code if spec.get('types') else '')
    concept.quantity = to_decimal(post.get('quantity'))
    concept.percentage = to_decimal(post.get('percentage'))
    concept.description = post.get('description', '').strip()[:150]
    concept.start_date = engine.parse_local(post.get('start_date'))
    concept.end_date = engine.parse_local(post.get('end_date'))
    if code in ('otro', 'libr') and not concept.description:
        raise ValueError('Escriba la descripción del concepto.')
    needs_qty = ('quantity_int' in fields or 'quantity_dec' in fields) and not (code == 'prim' and type_code == '2')
    if needs_qty and not concept.quantity:
        raise ValueError('Indique la cantidad.')
    amount = to_decimal(post.get('amount'))
    if amount is None:   # sin valor digitado: se usa el sugerido
        amount = engine.suggest(payroll, code, concept.type_code, concept.quantity)['amount']
    if amount is None:
        raise ValueError('Indique el valor.')
    concept.amount = engine.money(amount)
    if concept.amount < 0:
        raise ValueError('El valor no puede ser negativo.')
    if 'percentage' in fields and code == 'hora' and concept.percentage is None:
        concept.percentage = engine.HOUR_PERCENT.get(type_code)
    if code == 'cesa' and type_code == '2' and concept.percentage is None:
        concept.percentage = Decimal('12')
    if concept.start_date and concept.end_date and concept.end_date < concept.start_date:
        raise ValueError('La fecha final no puede ser anterior a la inicial.')
    if spec['shape'] == 'object' and payroll.concepts.filter(kind=kind, code=code).exclude(pk=post.get('id') or 0).exists():
        raise ValueError(f'«{spec["label"]}» solo puede registrarse una vez; edite el existente.')
    return concept


@transaction.atomic
def save_concept(payroll, post):
    """Crea o edita un concepto manual y recalcula el documento."""
    concept = concept_from_post(payroll, post)
    if post.get('id'):
        old = payroll.concepts.filter(pk=post['id'], is_auto=False).first()
        if not old:
            raise ValueError('El concepto no existe o es automático.')
        if getattr(old, 'leave_id', None):
            raise ValueError('Este concepto viene de una ausencia con fechas: edítelo en «Ausencias».')
        if getattr(old, 'benefit_id', None):
            raise ValueError('Este concepto viene de una prestación social: edítelo en «Prestaciones» (o en la liquidación de contrato).')
        concept.pk = old.pk
    concept.save()
    engine.recalculate(payroll)


@transaction.atomic
def delete_concept(payroll, concept_id):
    if getattr(payroll.concepts.model, 'leave', None) and payroll.concepts.filter(pk=concept_id, leave__isnull=False).exists():
        raise ValueError('Este concepto viene de una ausencia con fechas: quítelo en «Ausencias».')
    if getattr(payroll.concepts.model, 'benefit', None) and payroll.concepts.filter(pk=concept_id, benefit__isnull=False).exists():
        raise ValueError('Este concepto viene de una prestación social: quítelo en «Prestaciones».')
    deleted, _ = payroll.concepts.filter(pk=concept_id, is_auto=False).delete()
    if not deleted:
        raise ValueError('El concepto no existe o es automático (se recalcula solo).')
    engine.recalculate(payroll)


def suggestion(payroll, post):
    result = engine.suggest(payroll, post.get('code'), post.get('type_code', ''), post.get('quantity'))
    return {k: (float(v) if v is not None else None) for k, v in result.items()}


def concept_rows(payroll):
    """Conceptos del documento listos para mostrar: ``{'accrual': [...], 'deduction': [...]}``."""
    rows = {'accrual': [], 'deduction': []}
    for c in payroll.concepts.all():
        spec = engine.CATALOG[c.kind].get(c.code, {})
        rows[c.kind].append({
            'id': c.id, 'kind': c.kind, 'code': c.code, 'label': spec.get('label', c.code),
            'type': (spec.get('types') or {}).get(c.type_code, ''), 'type_code': c.type_code, 'description': c.description,
            'quantity': c.quantity, 'percentage': c.percentage, 'amount': c.amount, 'is_auto': c.is_auto, 'from_leave': bool(getattr(c, 'leave_id', None)), 'from_benefit': bool(getattr(c, 'benefit_id', None)),
            'start': engine.local(c.start_date).strftime('%Y-%m-%dT%H:%M') if c.start_date else '',
            'end': engine.local(c.end_date).strftime('%Y-%m-%dT%H:%M') if c.end_date else ''})
    return rows
