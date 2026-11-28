"""Nómina electrónica (Factus v2): catálogo de conceptos, cálculo y armado del JSON.

Un documento (``ElectronicPayroll``) es UNO por empleado y por mes. Sus líneas (``ElectronicPayrollConcept``) son:

* **automáticas** (``is_auto``): sueldo, auxilio de transporte, salud, pensión y fondo de solidaridad. Se recalculan solas
  cada vez que cambia algo (``recalculate``);
* **manuales**: lo que digita el usuario (horas extra, vacaciones, licencias, incapacidades, prima, cesantías, bonos,
  retención en la fuente, libranzas...). ``suggest`` propone el valor, pero el usuario siempre puede corregirlo.

Referencia: https://developers.factus.com.co/nomina/crear-y-validar/
"""
import calendar
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from django.utils import timezone

from core.pos.choices import CONTRACT_TO_FACTUS

BOGOTA = ZoneInfo('America/Bogota')

CENT = Decimal('0.01')
ZERO = Decimal('0')

# Valores legales por año (se usan solo si el año no tiene fila en ``PayrollParameter``; el usuario los edita desde la pantalla).
DEFAULT_PARAMETERS = {
    2025: {'minimum_wage': Decimal('1423500'), 'transport_allowance': Decimal('200000'), 'monthly_hours': Decimal('220')},
    2026: {'minimum_wage': Decimal('1750905'), 'transport_allowance': Decimal('249095'), 'monthly_hours': Decimal('220')},
}

# Formato de fecha y hora de las horas extra. El ejemplo de la documentación de Factus usa espacio («2026-05-06 18:00:00»)
# aunque el texto dice «T»: si el sandbox lo rechaza, es lo único que hay que cambiar.
HOUR_DATETIME_FORMAT = '%Y-%m-%d %H:%M:%S'


# ----------------------------------------------------------------------------------------------------------------------
# Catálogo de conceptos
# ----------------------------------------------------------------------------------------------------------------------
def _types(*pairs):
    return {code: label for code, label in pairs}


HOUR_TYPES = _types(('1', 'Hora extra diurna'), ('2', 'Hora extra nocturna'), ('3', 'Recargo nocturno'),
                    ('4', 'Hora extra diurna dominical/festiva'), ('5', 'Recargo diurno dominical/festivo'),
                    ('6', 'Hora extra nocturna dominical/festiva'), ('7', 'Recargo nocturno dominical/festivo'))
# Porcentaje legal de cada tipo y si es «hora extra» (se paga la hora completa + el recargo) o solo «recargo» (el recargo).
HOUR_PERCENT = {'1': Decimal('25'), '2': Decimal('75'), '3': Decimal('35'), '4': Decimal('100'),
                '5': Decimal('75'), '6': Decimal('150'), '7': Decimal('110')}
HOUR_IS_EXTRA = {'1': True, '2': True, '3': False, '4': True, '5': False, '6': True, '7': False}

# shape: 'object' (un solo elemento) o 'array' (varios). fields: datos extra que pide Factus además del valor.
# salary: si el concepto es salarial (entra al IBC de salud y pensión); puede ser un set de tipos que sí lo son.
ACCRUALS = {
    'suel': {'label': 'Sueldo', 'shape': 'object', 'auto': True, 'salary': True},
    'tra': {'label': 'Auxilio de transporte', 'shape': 'array', 'types': _types(('1', 'Auxilio de transporte'), ('2', 'Viático salarial'), ('3', 'Viático no salarial')), 'salary': {'2'}},
    'hora': {'label': 'Horas extra y recargos', 'shape': 'array', 'types': HOUR_TYPES, 'fields': ('quantity_dec', 'percentage', 'datetimes'), 'salary': True},
    'vaca': {'label': 'Vacaciones', 'shape': 'array', 'types': _types(('1', 'Disfrutadas'), ('2', 'Compensadas en dinero')), 'fields': ('quantity_int', 'dates'), 'salary': True},
    'lice': {'label': 'Licencias', 'shape': 'array', 'types': _types(('1', 'Maternidad o paternidad'), ('2', 'Remunerada'), ('3', 'No remunerada')), 'fields': ('quantity_int', 'dates'), 'salary': {'1', '2'}},
    'inca': {'label': 'Incapacidades', 'shape': 'array', 'types': _types(('1', 'Común'), ('2', 'Profesional'), ('3', 'Laboral')), 'fields': ('quantity_int', 'dates'), 'salary': True},
    'prim': {'label': 'Prima de servicios', 'shape': 'object', 'types': _types(('1', 'Prima'), ('2', 'Prima no salarial')), 'fields': ('quantity_int',), 'salary': False},
    'cesa': {'label': 'Cesantías e intereses', 'shape': 'array', 'types': _types(('1', 'Cesantías'), ('2', 'Intereses a las cesantías')), 'fields': ('percentage',), 'salary': False},
    'boni': {'label': 'Bonificaciones', 'shape': 'array', 'types': _types(('1', 'Bonificación salarial'), ('2', 'Bonificación no salarial')), 'salary': {'1'}},
    'bono': {'label': 'Bonos electrónicos, vales o cheques', 'shape': 'array', 'types': _types(('1', 'Pago salarial'), ('2', 'Pago no salarial'), ('3', 'Alimentación salarial'), ('4', 'Alimentación no salarial')), 'salary': {'1', '3'}},
    'comp': {'label': 'Compensaciones', 'shape': 'array', 'types': _types(('1', 'Ordinarias'), ('2', 'Extraordinarias')), 'salary': True},
    'auxi': {'label': 'Auxilios', 'shape': 'array', 'types': _types(('1', 'Salarial'), ('2', 'No salarial')), 'salary': {'1'}},
    'otro': {'label': 'Otros conceptos', 'shape': 'array', 'types': _types(('1', 'Salarial'), ('2', 'No salarial')), 'fields': ('description',), 'salary': {'1'}},
    'comi': {'label': 'Comisiones', 'shape': 'array', 'salary': True},
    'anti': {'label': 'Anticipos recibidos', 'shape': 'array', 'salary': False},
    'dota': {'label': 'Dotación', 'shape': 'object', 'salary': False},
    'tele': {'label': 'Teletrabajo', 'shape': 'object', 'salary': False},
    'apoy': {'label': 'Apoyo de sostenimiento', 'shape': 'object', 'salary': False},
    'reti': {'label': 'Bonificación por retiro (mutuo acuerdo)', 'shape': 'object', 'salary': False},
    'inde': {'label': 'Indemnización', 'shape': 'object', 'salary': False},
    'rein': {'label': 'Reintegro a favor del trabajador', 'shape': 'object', 'salary': False},
}

DEDUCTIONS = {
    'salu': {'label': 'Salud', 'shape': 'object', 'auto': True, 'fields': ('percentage',)},
    'pens': {'label': 'Pensión', 'shape': 'object', 'auto': True, 'fields': ('percentage',)},
    'dedu': {'label': 'Fondo de solidaridad pensional', 'shape': 'array', 'auto': True, 'types': _types(('1', 'Solidaridad'), ('2', 'Subsistencia')), 'fields': ('percentage',)},
    'rete': {'label': 'Retención en la fuente', 'shape': 'object'},
    'libr': {'label': 'Libranzas', 'shape': 'array', 'fields': ('description',)},
    'sind': {'label': 'Aporte a sindicato', 'shape': 'array', 'fields': ('percentage',)},
    'sanc': {'label': 'Sanciones', 'shape': 'array', 'types': _types(('1', 'Pública'), ('2', 'Privada'))},
    'anti': {'label': 'Descuento de anticipos', 'shape': 'array'},
    'otra': {'label': 'Otras deducciones', 'shape': 'array'},
    'pevo': {'label': 'Pensión voluntaria', 'shape': 'object'},
    'afco': {'label': 'Ahorro en cuenta AFC', 'shape': 'object'},
    'coop': {'label': 'Cooperativas', 'shape': 'object'},
    'emba': {'label': 'Embargo fiscal', 'shape': 'object'},
    'plan': {'label': 'Planes complementarios', 'shape': 'object'},
    'educ': {'label': 'Servicios educativos', 'shape': 'object'},
    'rein': {'label': 'Reintegro de un devengo mal pagado', 'shape': 'object'},
    'deud': {'label': 'Deuda con la empresa', 'shape': 'object'},
}

CATALOG = {'accrual': ACCRUALS, 'deduction': DEDUCTIONS}


def catalog_for_ui():
    """Conceptos que el usuario puede agregar a mano (los automáticos se calculan solos)."""
    out = {}
    for kind, items in CATALOG.items():
        out[kind] = [{'code': code, 'label': spec['label'], 'types': [{'id': k, 'name': v} for k, v in (spec.get('types') or {}).items()],
                      'fields': list(spec.get('fields', ()))}
                     for code, spec in items.items() if not spec.get('auto')]
    return out


# ----------------------------------------------------------------------------------------------------------------------
# Utilidades
# ----------------------------------------------------------------------------------------------------------------------
def local(moment):
    """Fecha y hora de Colombia de un valor guardado (las fechas de novedades se digitan en hora local)."""
    if moment is None:
        return None
    return timezone.localtime(moment, BOGOTA) if timezone.is_aware(moment) else moment


def parse_local(text):
    """Texto «YYYY-MM-DD» o «YYYY-MM-DDTHH:MM» (de los campos del formulario) -> datetime con zona de Colombia (o None)."""
    text = (text or '').strip().replace(' ', 'T')
    if not text:
        return None
    moment = datetime.fromisoformat(text if 'T' in text else text + 'T00:00')
    return timezone.make_aware(moment, BOGOTA) if timezone.is_naive(moment) else moment


def money(value):
    return Decimal(str(value or 0)).quantize(CENT, rounding=ROUND_HALF_UP)


def fmt(value):
    return f'{money(value):.2f}'


def month_bounds(year, month):
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


# Días comerciales que cubre cada periodo (el mes se cuenta siempre de 30 días).
COMMERCIAL_RANGE = {'Q1': (1, 15), 'Q2': (16, 30), 'M': (1, 30)}


def commercial_day(day, last_day):
    """Día comercial (1-30) de una fecha: el último día del mes cuenta siempre como 30."""
    return 30 if day.day == last_day else min(day.day, 30)


def employee_worked_range(employee, year, month, low, high):
    """Rango de días comerciales ``(desde, hasta)`` del periodo en que el empleado estuvo vinculado, o None."""
    first, last = month_bounds(year, month)
    start, end = employee.start_date, employee.retire_date
    if start and start > last or end and end < first:
        return None
    start_day = low if not start or start <= first else commercial_day(start, last.day)
    end_day = high if not end or end >= last else commercial_day(end, last.day)
    start_day, end_day = max(low, start_day), min(high, end_day)
    return (start_day, end_day) if end_day >= start_day else None


def split_salary_segments(history, year, month, low, high, worked, days_total, fallback):
    """Reparte los días del documento según el salario vigente en cada tramo del periodo.

    ``history``: ``[(vigente_desde, remuneración_total, salario_base)]`` ordenado por fecha. Un cambio vigente un día del periodo parte
    los días: los anteriores con el salario viejo y desde ese día con el nuevo. ``worked`` es el rango trabajado ``(desde, hasta)`` y
    ``fallback`` el ``(total, base)`` a usar sin historial. Devuelve ``[(días, total, base)]``.
    """
    if days_total <= 0:
        return [(0, *fallback)]
    if not history:
        return [(days_total, *fallback)]
    last = calendar.monthrange(year, month)[1]

    def value_on(day):
        chosen = history[0]
        for row in history:
            if row[0] <= day:
                chosen = row
        return chosen[1], chosen[2]

    starts = {low: value_on(date(year, month, min(low, last)))}
    for effective, salary, base in history:
        if effective.year == year and effective.month == month:
            point = commercial_day(effective, last)
            if low < point <= high:
                starts[point] = (salary, base)
    points = sorted(starts)
    worked_from, worked_to = worked if worked else (low, high)
    segments = []
    for index, point in enumerate(points):
        end = points[index + 1] - 1 if index + 1 < len(points) else high
        segments.append([max(0, min(end, worked_to) - max(point, worked_from) + 1), *starts[point]])
    difference = days_total - sum(seg[0] for seg in segments)   # los días del documento pueden haberse editado a mano
    if difference:
        target = next((seg for seg in reversed(segments) if seg[0] > 0), segments[-1])
        target[0] = max(0, target[0] + difference)
    merged = []
    for days, salary, base in segments:
        if days <= 0 and len(segments) > 1:
            continue
        if merged and merged[-1][1:] == [salary, base]:
            merged[-1][0] += days
        else:
            merged.append([days, salary, base])
    return [tuple(seg) for seg in (merged or [[days_total, *fallback]])]


def salary_segments(payroll):
    """Tramos de salario del documento: ``[(días, remuneración total, salario base)]`` (uno solo si no hubo cambios de salario)."""
    employee = payroll.employee
    base = Decimal(getattr(employee, 'base_salary', None) or employee.salary or 0)
    fallback = (Decimal(employee.salary or 0), base)
    history = []
    if getattr(employee, 'pk', None) and hasattr(employee, 'salary_history'):
        history = [(h.effective_date, h.salary, h.base_salary) for h in employee.salary_history.all()]
    low, high = COMMERCIAL_RANGE.get(getattr(payroll, 'period_type', None), (1, 30))
    worked = employee_worked_range(employee, payroll.year, payroll.month, low, high) if history else None
    return split_salary_segments(history, payroll.year, payroll.month, low, high, worked, int(getattr(payroll, 'days_worked', 0) or 0), fallback)


def default_payment_dates(year, month, period_code):
    """Fechas de pago por defecto: quincenal = día 15 y último del mes; mensual = último día del mes."""
    last = calendar.monthrange(year, month)[1]
    if period_code == '4':
        return [date(year, month, 15).isoformat(), date(year, month, last).isoformat()]
    return [date(year, month, last).isoformat()]


def get_parameters(year):
    """Parámetros legales del año: la fila de ``PayrollParameter`` o, si no existe, los valores por defecto conocidos."""
    from core.pos.models import PayrollParameter

    row = PayrollParameter.objects.filter(year=year).first()
    if row:
        return {'year': year, 'minimum_wage': row.minimum_wage, 'transport_allowance': row.transport_allowance,
                'monthly_hours': row.monthly_hours, 'source': 'configurado'}
    known = DEFAULT_PARAMETERS.get(year) or DEFAULT_PARAMETERS[max(DEFAULT_PARAMETERS)]
    return {'year': year, **known, 'source': 'por defecto' if year in DEFAULT_PARAMETERS else 'por defecto (año sin configurar)'}


def worked_days_in_month(employee, year, month):
    """Días del mes en que el empleado estuvo vinculado, en base comercial (mes completo = 30)."""
    first, last = month_bounds(year, month)
    start = max(employee.start_date, first) if employee.start_date else first
    end = min(employee.retire_date, last) if employee.retire_date else last
    if end < start:
        return 0
    start_day = min(start.day, 30)
    end_day = 30 if end == last else min(end.day, 30)
    return max(0, min(30, end_day - start_day + 1))


# ----------------------------------------------------------------------------------------------------------------------
# Sugerencias de valor (el usuario puede cambiarlas)
# ----------------------------------------------------------------------------------------------------------------------
def _salary(payroll):
    """Salario base = la parte SALARIAL (p. ej. el 70 % del esquema 70/30): es el sueldo y la base de aportes y prestaciones.

    Es el vigente al final del periodo (si hubo un cambio de salario dentro del periodo, el tramo más reciente). Lo que el empleado
    recibe por encima (remuneración total − salario base) es la parte no salarial y se reporta aparte.
    """
    employee = payroll.employee
    base = Decimal(getattr(employee, 'base_salary', None) or employee.salary or 0)
    if getattr(employee, 'pk', None) and hasattr(employee, 'salary_history'):
        rows = list(employee.salary_history.all())
        if rows:
            low, high = COMMERCIAL_RANGE.get(getattr(payroll, 'period_type', None), (1, 30))
            last = calendar.monthrange(payroll.year, payroll.month)[1]
            end = date(payroll.year, payroll.month, last if high >= 30 else high)
            chosen = rows[0]
            for row in rows:
                if row.effective_date <= end:
                    chosen = row
            return Decimal(chosen.base_salary)
    return base


def _transport_base(payroll, params):
    """Auxilio de transporte que entra a la base de prima y cesantías (solo si gana hasta 2 salarios mínimos)."""
    emp = payroll.employee
    if emp.has_integral_salary or _salary(payroll) > 2 * Decimal(params['minimum_wage']):
        return ZERO
    return Decimal(params['transport_allowance'])


def suggest(payroll, code, type_code='', quantity=None):
    """Valor sugerido para un concepto manual: ``{'amount', 'percentage', 'quantity'}`` (lo que no aplica va en None).

    * horas: valor de la hora (salario ÷ horas del mes) × horas × (1 + %) para horas extra, o × % para recargos;
    * vacaciones, licencias e incapacidades: salario diario × días (la incapacidad común paga 66,67 % desde el día 3);
    * prima: (salario + auxilio) × días ÷ 360; cesantías: igual; intereses: cesantías × días × 12 % ÷ 360.
    """
    params = get_parameters(payroll.year)
    salary = _salary(payroll)
    daily = salary / 30
    qty = Decimal(str(quantity)) if quantity not in (None, '') else None
    out = {'amount': None, 'percentage': None, 'quantity': qty}

    if code == 'hora' and type_code in HOUR_PERCENT and qty is not None:
        pct = HOUR_PERCENT[type_code]
        hourly = salary / Decimal(params['monthly_hours'])
        factor = (1 + pct / 100) if HOUR_IS_EXTRA[type_code] else pct / 100
        out.update(amount=money(hourly * qty * factor), percentage=pct)
    elif code == 'vaca' and qty is not None:
        out['amount'] = money(daily * qty)
    elif code == 'lice' and qty is not None:
        out['amount'] = ZERO if type_code == '3' else money(daily * qty)
    elif code == 'inca' and qty is not None:
        if type_code == '1':   # común: 2 primeros días a cargo de la empresa al 100 %, luego 66,67 % (nunca menos del mínimo diario)
            first = min(qty, Decimal('2'))
            rest = qty - first
            floor = Decimal(params['minimum_wage']) / 30
            out['amount'] = money(daily * first + max(daily * Decimal('0.6667'), floor) * rest)
        else:
            out['amount'] = money(daily * qty)
    elif code == 'prim' and qty is not None and type_code != '2':
        base = salary + _transport_base(payroll, params)
        out['amount'] = money(base * qty / 360)
    elif code == 'cesa' and qty is not None:
        base = salary + _transport_base(payroll, params)
        cesantias = base * qty / 360
        if type_code == '2':
            out.update(amount=money(cesantias * qty * Decimal('0.12') / 360), percentage=Decimal('12'))
        else:
            out['amount'] = money(cesantias)
    return out


# ----------------------------------------------------------------------------------------------------------------------
# Cálculo
# ----------------------------------------------------------------------------------------------------------------------
def _is_salary(concept):
    spec = ACCRUALS.get(concept.code, {})
    rule = spec.get('salary', False)
    return concept.type_code in rule if isinstance(rule, set) else bool(rule)


def _is_non_salary_payment(concept):
    """Pagos no salariales que cuentan para el tope del 40 % (Ley 1393 de 2010, art. 30)."""
    if concept.kind != 'accrual' or _is_salary(concept):
        return False
    return concept.code in ('bono', 'auxi', 'otro', 'boni') or (concept.code == 'tra' and concept.type_code == '3')


NON_SALARY_LIMIT = Decimal('0.4')   # lo no salarial no puede pasar del 40 % de la remuneración total


def solidarity_rates(ibc_in_smmlv):
    """(% solidaridad, % subsistencia) del fondo de solidaridad pensional según el IBC mensual en salarios mínimos, o None.

    De 4 a 16 SMMLV es 1 % (0,5 + 0,5); luego sube 0,2 puntos por cada salario mínimo (a subsistencia) hasta 2 % pasados 20.
    """
    x = Decimal(ibc_in_smmlv)
    if x < 4:
        return None
    if x <= 16:
        extra = ZERO
    elif x < 17:
        extra = Decimal('0.2')
    elif x < 18:
        extra = Decimal('0.4')
    elif x < 19:
        extra = Decimal('0.6')
    elif x <= 20:
        extra = Decimal('0.8')
    else:
        extra = Decimal('1.0')
    return Decimal('0.5'), Decimal('0.5') + extra


def compute_ibc(payroll, params, suel_amount, manual, non_salary_extra=ZERO, integral_amount=None):
    """Ingreso base de cotización (IBC) de salud y pensión.

    Es lo salarial del mes (sueldo + horas extra, comisiones, vacaciones...), más el exceso de lo no salarial sobre el 40 % de
    la remuneración total, con piso de 1 SMMLV y tope de 25.
    """
    emp = payroll.employee
    smmlv = Decimal(params['minimum_wage'])
    days = Decimal(payroll.days_worked or 0)
    if emp.has_integral_salary:
        full = integral_amount if integral_amount is not None else _salary(payroll) / 30 * days
        ibc = full * Decimal('0.7')
    else:
        salarial = suel_amount + sum((c.amount for c in manual if c.kind == 'accrual' and _is_salary(c)), ZERO)
        non_salary = non_salary_extra + sum((c.amount for c in manual if _is_non_salary_payment(c)), ZERO)
        excess = max(non_salary - (salarial + non_salary) * NON_SALARY_LIMIT, ZERO)
        ibc = salarial + excess
    floor = smmlv / 30 * days
    return money(min(max(ibc, floor), smmlv * 25 / 30 * days if days else ibc))


def _period_context(payroll):
    """Para las liquidaciones por periodo: ``(modo de seguridad social, hermana Q1/Q2 del mismo mes)``; (None, None) en el documento electrónico."""
    from core.pos import payroll_period as period
    from core.pos.models import Payroll, PayrollSetting

    ptype = getattr(payroll, 'period_type', None)
    if not hasattr(payroll, 'run_id') or ptype not in ('Q1', 'Q2'):
        return None, None
    mode = PayrollSetting.get().social_security_mode
    other = 'Q1' if ptype == 'Q2' else 'Q2'
    sibling = Payroll.objects.filter(employee=payroll.employee, run__year=payroll.year, run__month=payroll.month, period_type=other).exclude(pk=payroll.pk).select_related('run').first()
    return mode, sibling


def recalculate(payroll):
    """Recalcula los conceptos automáticos y los totales de un documento (liquidación de un periodo o nómina electrónica del mes).

    Debe llamarse tras cualquier cambio. En una liquidación quincenal con seguridad social «solo en la segunda quincena», la
    primera no descuenta aportes y la segunda los descuenta sobre todo el mes.
    """
    Concept = payroll.concepts.model

    params = get_parameters(payroll.year)
    emp = payroll.employee
    smmlv = Decimal(params['minimum_wage'])
    days = int(payroll.days_worked or 0)

    payroll.concepts.filter(is_auto=True).delete()
    manual = list(payroll.concepts.all())

    # Tramos de salario (si hubo un cambio de salario en el periodo, los días se reparten entre el salario viejo y el nuevo).
    segments = [list(seg) for seg in salary_segments(payroll)]
    full_integral_amount = sum((base / 30 * d for d, _, base in segments), ZERO)

    # Los días de vacaciones, licencias e incapacidades se pagan aparte: no se cuentan otra vez como sueldo (se descuentan del último tramo hacia atrás).
    novelty_days = int(sum((c.quantity or ZERO for c in manual if c.code in ('vaca', 'lice', 'inca') and not (c.code == 'vaca' and c.type_code == '2')), ZERO))
    for seg in reversed(segments):
        take = min(seg[0], novelty_days)
        seg[0] -= take
        novelty_days -= take
    worked = sum(seg[0] for seg in segments)
    suel = money(sum((base / 30 * d for d, _, base in segments), ZERO))

    auto = [Concept(payroll=payroll, kind='accrual', code='suel', amount=suel, is_auto=True)]
    if not emp.has_integral_salary:
        transport = sum((Decimal(params['transport_allowance']) / 30 * d for d, _, base in segments if base <= 2 * smmlv), ZERO)
        if transport > 0:
            auto.append(Concept(payroll=payroll, kind='accrual', code='tra', type_code='1', is_auto=True, amount=money(transport)))

    # Esquema 70/30: lo que se paga por encima del salario base se reporta como devengado NO salarial (no entra a aportes ni prestaciones).
    non_salary = ZERO
    if not emp.has_integral_salary:
        non_salary = money(sum(((total - base) / 30 * d for d, total, base in segments if total > base), ZERO))
        if non_salary > 0:
            code, type_code = (emp.non_salary_concept or 'bono:4').split(':')
            auto.append(Concept(payroll=payroll, kind='accrual', code=code, type_code=type_code, is_auto=True, amount=non_salary,
                                description='Parte no salarial' if code == 'otro' else ''))

    ibc = compute_ibc(payroll, params, suel, manual, non_salary, full_integral_amount) if days else ZERO
    payroll.ibc = ibc

    # Base sobre la que se descuentan los aportes en ESTE documento.
    deduct_ibc, deduct_days = ibc, days
    mode, sibling = _period_context(payroll)
    if mode == 'last' and emp.social_security:
        from core.pos import payroll_period as period
        start, end = period.period_bounds(payroll.year, payroll.month, payroll.period_type)
        if payroll.period_type == 'Q1':
            retires_here = bool(emp.retire_date and start <= emp.retire_date <= end)
            if not retires_here:
                deduct_ibc, deduct_days = ZERO, 0
        elif sibling is not None:
            deduct_ibc, deduct_days = ibc + Decimal(sibling.ibc or 0), days + int(sibling.days_worked or 0)

    if emp.social_security and deduct_ibc > 0 and deduct_days > 0:
        pension_rate = ZERO if emp.worker_subtype == '01' else Decimal('4')   # el pensionado activo no cotiza a pensión
        auto.append(Concept(payroll=payroll, kind='deduction', code='salu', percentage=Decimal('4'), amount=money(deduct_ibc * Decimal('4') / 100), is_auto=True))
        auto.append(Concept(payroll=payroll, kind='deduction', code='pens', percentage=pension_rate, amount=money(deduct_ibc * pension_rate / 100), is_auto=True))
        monthly_ibc = deduct_ibc if deduct_days >= 30 else deduct_ibc * 30 / deduct_days
        rates = solidarity_rates(monthly_ibc / smmlv)
        if rates and emp.worker_subtype != '01':
            for type_code, rate in zip(('1', '2'), rates):
                auto.append(Concept(payroll=payroll, kind='deduction', code='dedu', type_code=type_code, percentage=rate,
                                    amount=money(deduct_ibc * rate / 100), is_auto=True))
    Concept.objects.bulk_create(auto)

    concepts = list(payroll.concepts.all())
    accruals = money(sum((c.amount for c in concepts if c.kind == 'accrual'), ZERO))
    deductions = money(sum((c.amount for c in concepts if c.kind == 'deduction'), ZERO))
    payroll.sync_totals(accruals, deductions, concepts)
    payroll.save_totals()

    # Aportes «solo en la segunda quincena»: si cambia la primera, la segunda (si sigue abierta) debe recalcularse.
    if mode == 'last' and payroll.period_type == 'Q1' and sibling is not None and sibling.run.status == 'draft':
        recalculate(sibling)
    return payroll


# ----------------------------------------------------------------------------------------------------------------------
# Avisos (no impiden enviar, pero conviene revisarlos)
# ----------------------------------------------------------------------------------------------------------------------
def warnings(payroll):
    """Avisos sobre la composición salarial / no salarial: ``[{'level': 'info'|'warning', 'text': ...}]``."""
    emp = payroll.employee
    params = get_parameters(payroll.year)
    concepts = list(payroll.concepts.all())
    out = []
    salarial = sum((c.amount for c in concepts if c.kind == 'accrual' and _is_salary(c)), ZERO)
    non_salary = sum((c.amount for c in concepts if _is_non_salary_payment(c)), ZERO)
    total = salarial + non_salary
    segments = salary_segments(payroll)
    if len(segments) > 1:
        parts = ' y '.join(f'{d} día(s) con salario base ${base:,.0f}' for d, _, base in segments)
        out.append({'level': 'info', 'text': f'Cambio de salario dentro del periodo: {parts}.'})
    if emp.non_salary_amount > 0 and not emp.has_integral_salary:
        share = non_salary / total * 100 if total else ZERO
        out.append({'level': 'info', 'text': 'Esquema 70/30: parte salarial $%s y parte no salarial $%s (%s %% de lo devengado). La salarial es la que se reporta como sueldo y la base de aportes.'
                    % (f'{salarial:,.0f}', f'{non_salary:,.0f}', f'{share:.0f}')})
        if total and non_salary > total * NON_SALARY_LIMIT:
            out.append({'level': 'warning', 'text': 'Lo no salarial supera el 40 % de la remuneración: el exceso ya se sumó a la base de salud y pensión (Ley 1393 de 2010, art. 30).'})
    if emp.worker_type_code == '01' and not emp.has_integral_salary and _salary(payroll) < Decimal(params['minimum_wage']):
        out.append({'level': 'warning', 'text': 'El salario base ($%s) es menor que el salario mínimo %s ($%s): la parte salarial de un trabajador de tiempo completo no puede ser inferior. Revise el salario base del empleado.'
                    % (f'{_salary(payroll):,.0f}', payroll.year, f'{Decimal(params["minimum_wage"]):,.0f}')})
    return out


# ----------------------------------------------------------------------------------------------------------------------
# Validación previa al envío
# ----------------------------------------------------------------------------------------------------------------------
def validate_for_send(payroll):
    """Lista de problemas que impiden enviar el documento (vacía = listo)."""
    emp = payroll.employee
    problems = emp.electronic_payroll_problems()
    first, last = month_bounds(payroll.year, payroll.month)
    if not 1 <= payroll.days_worked <= 30:
        problems.append('Los días del periodo deben estar entre 1 y 30.')
    if not payroll.payment_dates:
        problems.append('Indique al menos una fecha de pago.')
    for raw in payroll.payment_dates:
        try:
            when = date.fromisoformat(raw)
        except (TypeError, ValueError):
            problems.append(f'La fecha de pago «{raw}» no es válida.')
            continue
        if not first <= when <= last:
            problems.append(f'La fecha de pago {when:%d/%m/%Y} no pertenece al mes de la nómina.')
    if payroll.period_code == '4' and len(payroll.payment_dates) != 2:
        problems.append('Una nómina quincenal lleva dos fechas de pago.')
    if payroll.net_balance < 0:
        problems.append('El neto a pagar es negativo: revise las deducciones.')
    if not payroll.concepts.filter(kind='accrual', code='suel').exists():
        problems.append('Falta el sueldo: recalcule la nómina.')
    for concept in payroll.concepts.all():
        spec = CATALOG[concept.kind].get(concept.code)
        if not spec:
            problems.append(f'El concepto «{concept.code}» no existe.')
            continue
        fields = spec.get('fields', ())
        label = spec['label']
        if spec.get('types') and concept.type_code not in spec['types']:
            problems.append(f'{label}: falta el tipo.')
        if concept.code == 'otro' and not concept.description:
            problems.append(f'{label}: falta la descripción.')
        if concept.code == 'libr' and not concept.description:
            problems.append(f'{label}: falta el nombre de la libranza.')
        if 'quantity_int' in fields or 'quantity_dec' in fields:
            needs_qty = not (concept.code == 'prim' and concept.type_code == '2')
            if needs_qty and not concept.quantity:
                problems.append(f'{label}: falta la cantidad.')
        if concept.code == 'cesa' and concept.type_code == '2' and not concept.percentage:
            problems.append(f'{label}: los intereses exigen el porcentaje.')
        if concept.code == 'hora' and not concept.percentage:
            problems.append(f'{label}: falta el porcentaje.')
        if concept.amount <= 0 and not (concept.code == 'lice' and concept.type_code == '3') and not concept.is_auto:
            problems.append(f'{label}: el valor debe ser mayor a cero.')
    # Los conceptos de un solo elemento no pueden repetirse.
    for kind, items in CATALOG.items():
        for code, spec in items.items():
            if spec['shape'] == 'object' and payroll.concepts.filter(kind=kind, code=code).count() > 1:
                problems.append(f'{spec["label"]}: solo puede ir una vez.')
    return problems


# ----------------------------------------------------------------------------------------------------------------------
# Armado del JSON de Factus
# ----------------------------------------------------------------------------------------------------------------------
def _fmt_qty_int(value):
    return int(Decimal(value or 0))


def _fmt_qty_dec(value):
    return f'{Decimal(value or 0):.2f}'


def _item(concept, spec, type_key):
    item = {'amount': fmt(concept.amount)}
    fields = spec.get('fields', ())
    if spec.get('types'):
        item[type_key] = str(concept.type_code)
    if 'quantity_int' in fields and concept.quantity is not None:
        item['quantity'] = _fmt_qty_int(concept.quantity)
    if 'quantity_dec' in fields:
        item['quantity'] = _fmt_qty_dec(concept.quantity)
    if 'percentage' in fields and concept.percentage is not None:
        item['percentage'] = f'{Decimal(concept.percentage):.2f}'
    if 'description' in fields and concept.description:
        item['description'] = concept.description
    if 'dates' in fields:
        if concept.start_date:
            item['start_date'] = local(concept.start_date).date().isoformat()
        if concept.end_date:
            item['end_date'] = local(concept.end_date).date().isoformat()
    if 'datetimes' in fields:
        if concept.start_date:
            item['start_date'] = local(concept.start_date).strftime(HOUR_DATETIME_FORMAT)
        if concept.end_date:
            item['end_date'] = local(concept.end_date).strftime(HOUR_DATETIME_FORMAT)
    if concept.code == 'lice' and concept.type_code == '3':
        item.pop('amount', None)   # la licencia no remunerada no lleva valor
    return item


def _section(concepts, catalog, type_key):
    result = {}
    for concept in concepts:
        spec = catalog[concept.code]
        item = _item(concept, spec, type_key)
        if spec['shape'] == 'object':
            result[concept.code] = item
        else:
            result.setdefault(concept.code, []).append(item)
    return result


def build_payload(payroll, numbering_range_id=None):
    """Cuerpo de ``POST /v2/payrolls`` para este documento."""
    emp = payroll.employee
    first, last = month_bounds(payroll.year, payroll.month)

    payment = {'payment_method_code': emp.payment_method_code, 'payment_dates': list(payroll.payment_dates)}
    if emp.payment_method_code in ('42', '47', '98'):
        payment.update(bank_name=emp.bank_name, account_type=emp.account_type, account_number=emp.account_number)

    worker = {
        'identification_document_code': emp.identification_document_code,
        'identification_number': emp.dni,
        'first_name': emp.first_name,
        'first_surname': emp.first_surname,
        'address': emp.address,
        'country_code': emp.country_code or 'CO',
        'has_integral_salary': bool(emp.has_integral_salary),
        'has_high_risk': bool(emp.has_high_risk),
        'worker_subtype': emp.worker_subtype,
        'worker_type_code': emp.worker_type_code,
        'contract_type': CONTRACT_TO_FACTUS[emp.contract_type],
        'salary': fmt(_salary(payroll)),
        'entry_date': emp.start_date.isoformat(),
        'days_worked': int(payroll.days_worked),
    }
    if emp.other_names:
        worker['other_names'] = emp.other_names
    if emp.second_surname:
        worker['second_surname'] = emp.second_surname
    if (emp.country_code or 'CO') == 'CO' and emp.municipality_id:
        worker['municipality_code'] = emp.municipality.codigo
    if emp.employee_code:
        worker['employee_code'] = emp.employee_code
    if emp.retire_date and first <= emp.retire_date <= last:
        worker['retirement_date'] = emp.retire_date.isoformat()

    concepts = list(payroll.concepts.all().order_by('id'))
    payload = {
        'reference_code': payroll.reference_code,
        'settlement_period': {'month': str(payroll.month), 'year': str(payroll.year), 'payroll_period_code': str(payroll.period_code)},
        'payment': payment,
        'worker': worker,
        'accruals': _section([c for c in concepts if c.kind == 'accrual'], ACCRUALS, 'accrual_type_code'),
        'deductions': _section([c for c in concepts if c.kind == 'deduction'], DEDUCTIONS, 'deduction_type_code'),
    }
    if payroll.observation:
        payload['observation'] = payroll.observation
    if numbering_range_id:
        payload['numbering_range_id'] = numbering_range_id
    return payload


def make_reference_code(payroll):
    """Código único por envío: se cambia en cada intento para que un rechazo no bloquee el reenvío."""
    return f'NOM{payroll.pk}-{datetime.now():%y%m%d%H%M%S}'
