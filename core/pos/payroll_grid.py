"""Grilla de novedades de una liquidación: empleados en filas y conceptos en columnas, para digitar rápido.

Cada celda corresponde a UN concepto (código + tipo) de UN empleado:

* horas y días: se digita la cantidad y el valor se calcula con el salario del empleado (``payroll_electronic.suggest``);
* dinero: se digita el valor.

Una celda es editable si el empleado tiene a lo sumo un concepto de ese tipo y no viene de una ausencia con fechas; si hay varios o
viene de «Ausencias», se muestra la suma y se edita en el detalle del empleado.
"""
from decimal import Decimal

from django.db import transaction

from core.pos import payroll_electronic as engine
from core.pos import payroll_period as period

ZERO = Decimal('0')
MAX_HOURS = Decimal('300')


def _columns():
    cols = []

    def add(kind, code, type_code, label, unit, default=False, group=''):
        cols.append({'key': f'{kind[0]}:{code}:{type_code}', 'kind': kind, 'code': code, 'type': type_code, 'label': label, 'unit': unit,
                     'default': default, 'group': group})

    for type_code, label in (('1', 'H. extra diurna'), ('2', 'H. extra nocturna'), ('3', 'Recargo nocturno'), ('4', 'H. extra dom/fest diurna'),
                             ('5', 'Recargo dom/fest diurno'), ('6', 'H. extra dom/fest nocturna'), ('7', 'Recargo nocturno dom/fest')):
        add('accrual', 'hora', type_code, label, 'h', default=type_code in ('1', '2', '3'), group='Horas extra y recargos')
    add('accrual', 'vaca', '1', 'Vacaciones', 'd', default=True, group='Ausencias (días)')
    add('accrual', 'lice', '1', 'Lic. maternidad/paternidad', 'd', group='Ausencias (días)')
    add('accrual', 'lice', '2', 'Licencia remunerada', 'd', default=True, group='Ausencias (días)')
    add('accrual', 'lice', '3', 'Licencia no remunerada', 'd', group='Ausencias (días)')
    add('accrual', 'inca', '1', 'Incapacidad común', 'd', default=True, group='Ausencias (días)')
    add('accrual', 'inca', '2', 'Incapacidad profesional', 'd', group='Ausencias (días)')
    add('accrual', 'inca', '3', 'Incapacidad laboral', 'd', group='Ausencias (días)')
    add('accrual', 'comi', '', 'Comisiones', '$', default=True, group='Otros devengados ($)')
    add('accrual', 'boni', '1', 'Bonificación salarial', '$', group='Otros devengados ($)')
    add('accrual', 'boni', '2', 'Bonificación no salarial', '$', default=True, group='Otros devengados ($)')
    add('accrual', 'bono', '2', 'Bono no salarial', '$', group='Otros devengados ($)')
    add('accrual', 'bono', '4', 'Bono de alimentación', '$', group='Otros devengados ($)')
    add('accrual', 'auxi', '2', 'Auxilio no salarial', '$', group='Otros devengados ($)')
    add('deduction', 'otra', '', 'Otras deducciones', '$', default=True, group='Deducciones ($)')
    add('deduction', 'rete', '', 'Retención en la fuente', '$', group='Deducciones ($)')
    add('deduction', 'anti', '', 'Descuento de anticipos', '$', group='Deducciones ($)')
    add('deduction', 'pevo', '', 'Pensión voluntaria', '$', group='Deducciones ($)')
    add('deduction', 'afco', '', 'Ahorro AFC', '$', group='Deducciones ($)')
    return cols


COLUMNS = _columns()
COLUMN_BY_KEY = {c['key']: c for c in COLUMNS}


def _matching(line, column):
    """Conceptos manuales de la línea que pertenecen a esa columna (sin los automáticos ni el descuento de préstamos)."""
    qs = line.concepts.filter(kind=column['kind'], code=column['code'], is_auto=False)
    if column['type']:
        qs = qs.filter(type_code=column['type'])
    return [c for c in qs if c.description != period.LOANS_DESCRIPTION]


def cell(line, column):
    """Valor de una celda: ``{'value', 'editable', 'count', 'from_leave'}`` (value es la suma de cantidades u valores)."""
    rows = _matching(line, column)
    total = sum(((c.amount if column['unit'] == '$' else (c.quantity or ZERO)) for c in rows), ZERO)
    from_leave = any(getattr(c, 'leave_id', None) for c in rows)
    return {'value': total, 'count': len(rows), 'from_leave': from_leave,
            'editable': line.is_editable and len(rows) <= 1 and not from_leave}


def grid_rows(run):
    """Filas de la grilla: ``[{'line', 'cells': {clave: celda}}]`` en orden alfabético."""
    rows = []
    for line in run.lines.select_related('employee').prefetch_related('concepts').order_by('employee__names'):
        cells = {c['key']: cell(line, c) for c in COLUMNS}
        rows.append({'line': line, 'deductions_total': line.total_earned - line.total_payable, 'cells': cells, 'cells_list': [{'col': c, 'info': cells[c['key']]} for c in COLUMNS]})
    return rows


@transaction.atomic
def set_cell(line, key, raw_value):
    """Guarda lo digitado en una celda y recalcula la línea. Lanza ``ValueError`` con el motivo si no se puede."""
    column = COLUMN_BY_KEY.get(key)
    if not column:
        raise ValueError('La columna no existe.')
    if not line.is_editable:
        raise ValueError('La liquidación está cerrada: reábrala para modificarla.')
    info = cell(line, column)
    if info['from_leave']:
        raise ValueError('Estos días vienen de una ausencia con fechas: edítelos en «Ausencias».')
    if info['count'] > 1:
        raise ValueError('Hay varios registros de este concepto: edítelos en el detalle del empleado.')

    text = str(raw_value if raw_value is not None else '').strip().replace(',', '.')
    try:
        value = Decimal(text) if text else ZERO
    except Exception:
        raise ValueError(f'«{raw_value}» no es un número válido.')
    if value < 0:
        raise ValueError('El valor no puede ser negativo.')

    existing = _matching(line, column)
    if value == 0:
        for concept in existing:
            concept.delete()
        engine.recalculate(line)
        return

    unit = column['unit']
    if unit == 'h':
        if value > MAX_HOURS:
            raise ValueError(f'Las horas no pueden pasar de {MAX_HOURS:.0f} en un periodo.')
    elif unit == 'd':
        if value != value.to_integral_value():
            raise ValueError('Los días deben ser un número entero.')
        other_days = sum((c.quantity or ZERO for c in line.concepts.filter(code__in=('vaca', 'lice', 'inca'), is_auto=False)
                          if not existing or c.pk != existing[0].pk), ZERO)
        if value + other_days > Decimal(line.days_worked or 0):
            raise ValueError(f'Entre vacaciones, licencias e incapacidades no pueden pasar de {line.days_worked} días (los del periodo).')

    concept = existing[0] if existing else line.concepts.model(payroll=line, kind=column['kind'], code=column['code'], type_code=column['type'])
    if unit == '$':
        concept.amount = engine.money(value)
    else:
        concept.quantity = value
        suggestion = engine.suggest(line, column['code'], column['type'], value)
        concept.amount = engine.money(suggestion['amount'] or ZERO)
        if column['code'] == 'hora':
            concept.percentage = engine.HOUR_PERCENT.get(column['type'])
    concept.save()
    engine.recalculate(line)


# ----------------------------------------------------------------------------------------------------------------------
# Copiar del periodo anterior
# ----------------------------------------------------------------------------------------------------------------------
# Lo que normalmente se repite de un periodo a otro (el resto —horas, ausencias— cambia cada vez).
RECURRING_CODES = {'comi', 'boni', 'bono', 'comp', 'auxi', 'otro', 'libr', 'sind', 'rete', 'afco', 'pevo', 'coop', 'plan', 'educ', 'deud', 'anti', 'otra'}


def previous_run(run):
    from core.pos.models import PayrollRun, PayrollSetting

    year, month, ptype = period.neighbor_period(run.year, run.month, run.period_type, -1, PayrollSetting.get().period_types)
    return PayrollRun.objects.filter(year=year, month=month, period_type=ptype).first()


def _copyable(line):
    """Conceptos manuales de una línea que se pueden copiar (sin automáticos, préstamos ni ausencias con fechas)."""
    return [c for c in line.concepts.all() if not c.is_auto and c.description != period.LOANS_DESCRIPTION and not getattr(c, 'leave_id', None) and not getattr(c, 'benefit_id', None)]


def _label(concept):
    spec = engine.CATALOG[concept.kind].get(concept.code, {})
    type_name = (spec.get('types') or {}).get(concept.type_code, '')
    base = spec.get('label', concept.code)
    return f'{base} · {type_name}' if type_name and type_name != base else base


def previous_summary(run):
    """Qué se puede copiar del periodo anterior: ``{'previous': nombre, 'items': [{key, label, employees, recurring}]}``."""
    previous = previous_run(run)
    if not previous:
        return {'previous': None, 'items': []}
    current = set(run.lines.values_list('employee_id', flat=True))
    found = {}
    for line in previous.lines.prefetch_related('concepts'):
        if line.employee_id not in current:
            continue
        for c in _copyable(line):
            key = f'{c.kind}:{c.code}:{c.type_code}'
            item = found.setdefault(key, {'key': key, 'label': _label(c), 'employees': set(), 'recurring': c.code in RECURRING_CODES})
            item['employees'].add(line.employee_id)
    items = sorted(found.values(), key=lambda i: (not i['recurring'], i['label']))
    return {'previous': previous.label, 'items': [{**i, 'employees': len(i['employees'])} for i in items]}


@transaction.atomic
def copy_previous(run, keys):
    """Copia a esta liquidación los conceptos elegidos del periodo anterior (los mismos empleados). Devuelve ``(copiados, omitidos)``."""
    if not run.is_editable:
        raise ValueError('La liquidación está cerrada: reábrala para modificarla.')
    previous = previous_run(run)
    if not previous:
        raise ValueError('No hay una liquidación del periodo anterior de la cual copiar.')
    wanted = set(keys)
    copied = skipped = 0
    for line in run.lines.select_related('employee'):
        before = previous.lines.filter(employee=line.employee).first()
        if not before:
            continue
        for c in _copyable(before):
            if f'{c.kind}:{c.code}:{c.type_code}' not in wanted:
                continue
            if line.concepts.filter(kind=c.kind, code=c.code, type_code=c.type_code, description=c.description, is_auto=False).exists():
                skipped += 1   # ya está (no se duplica)
                continue
            line.concepts.model.objects.create(payroll=line, kind=c.kind, code=c.code, type_code=c.type_code, description=c.description,
                                               quantity=c.quantity, percentage=c.percentage, amount=c.amount)
            copied += 1
        engine.recalculate(line)
    return copied, skipped
