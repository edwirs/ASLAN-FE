"""Prestaciones sociales: prima de servicios, cesantías, intereses a las cesantías y vacaciones en dinero (liquidación de contrato).

Reglas que se aplican (Código Sustantivo del Trabajo):

* **Prima**: ``base × días trabajados del semestre ÷ 360`` (máximo 180 días). Se paga a más tardar el 30 de junio y el 20 de diciembre.
* **Cesantías**: ``base × días trabajados del año ÷ 360``. Se consignan al fondo antes del 14 de febrero (no se pagan al empleado, salvo retiro).
* **Intereses a las cesantías**: ``cesantías × días ÷ 360 × 12 %``. Se pagan al empleado antes del 31 de enero.
* **Vacaciones**: 15 días hábiles por año (``15 × días trabajados ÷ 360``); al retiro se pagan en dinero los pendientes: ``salario ÷ 30 × días``.
* **Base**: salario base + auxilio de transporte (si lo recibe) + promedio mensual de lo variable (horas extra, comisiones...). Si el salario
  cambió en los últimos 3 meses o hay pagos variables se promedia el salario del periodo; si no, rige el último.
* Los días sin pago (licencia no remunerada) no cuentan; el salario integral no causa prima ni cesantías.

Los días se cuentan en base comercial (30 al mes). Todo valor se puede corregir antes de aplicarlo a una liquidación.
"""
import calendar
from datetime import date, timedelta
from decimal import Decimal

from django.db import transaction

from core.pos import payroll_electronic as engine
from core.pos import payroll_leaves as leaves
from core.pos import payroll_period as period

ZERO = Decimal('0')
MAX_PRIMA_DAYS = 180
MAX_YEAR_DAYS = 360
VARIABLE_CODES = {'hora', 'comi', 'boni', 'comp', 'auxi', 'otro', 'bono', 'tra'}   # devengados salariales que varían de un periodo a otro
INTEREST_RATE = Decimal('0.12')


# ----------------------------------------------------------------------------------------------------------------------
# Periodos y días
# ----------------------------------------------------------------------------------------------------------------------
def semester_bounds(year, semester):
    return (date(year, 1, 1), date(year, 6, 30)) if semester == 1 else (date(year, 7, 1), date(year, 12, 31))


def year_bounds(year):
    return date(year, 1, 1), date(year, 12, 31)


def commercial_index(day):
    """Número de día comercial absoluto (años de 360 días): permite restar fechas en base comercial."""
    last = calendar.monthrange(day.year, day.month)[1]
    return day.year * 360 + (day.month - 1) * 30 + engine.commercial_day(day, last)


def worked_days(employee, start, end):
    """Días comerciales en que el empleado estuvo vinculado entre ``start`` y ``end``."""
    s = max(start, employee.start_date) if employee.start_date else start
    e = min(end, employee.retire_date) if employee.retire_date else end
    return max(0, commercial_index(e) - commercial_index(s) + 1) if e >= s else 0


def unpaid_days(employee, start, end):
    """Días de licencia NO remunerada en el rango (no cuentan para prima ni cesantías)."""
    from core.pos.models import EmployeeLeave, PayrollConcept

    total, months_with_lines = ZERO, set()
    concepts = PayrollConcept.objects.filter(payroll__employee=employee, payroll__run__isnull=False, code='lice', type_code='3',
                                             payroll__period__gte=date(start.year, start.month, 1), payroll__period__lte=end).select_related('payroll')
    for c in concepts:
        total += c.quantity or ZERO
    from core.pos.models import Payroll

    for y, m in Payroll.objects.filter(employee=employee, run__isnull=False, period__gte=date(start.year, start.month, 1), period__lte=end).values_list('period__year', 'period__month'):
        months_with_lines.add((y, m))
    # Meses sin liquidación: se toman las ausencias registradas.
    for leave in EmployeeLeave.objects.filter(employee=employee, kind='lice:3', start_date__lte=end, end_date__gte=start):
        cursor = date(max(leave.start_date, start).year, max(leave.start_date, start).month, 1)
        while cursor <= min(leave.end_date, end):
            if (cursor.year, cursor.month) not in months_with_lines:
                total += leaves._month_window(max(leave.start_date, start), min(leave.end_date, end), cursor.year, cursor.month, 1, 30)[0]
            cursor = date(cursor.year + (cursor.month == 12), cursor.month % 12 + 1, 1)
    return total


# ----------------------------------------------------------------------------------------------------------------------
# Base de liquidación
# ----------------------------------------------------------------------------------------------------------------------
def weighted_base_salary(employee, start, end):
    """Salario base promedio ponderado por días en ``[start, end]`` según el historial (el actual si no hay historial)."""
    rows = [(h.effective_date, Decimal(h.base_salary)) for h in employee.salary_history.all()] if employee.pk and hasattr(employee, 'salary_history') else []
    if not rows:
        return Decimal(employee.base_salary or employee.salary or 0)
    s = max(start, employee.start_date) if employee.start_date else start
    e = min(end, employee.retire_date) if employee.retire_date else end
    if e < s:
        return rows[-1][1]
    total_days, weighted = 0, ZERO
    # Cada tramo va desde su fecha de vigencia hasta el día anterior al siguiente cambio.
    for index, (effective, base) in enumerate(rows):
        seg_start = max(s, effective) if index else s
        seg_end = min(e, rows[index + 1][0] - timedelta(days=1)) if index + 1 < len(rows) else e
        if seg_end < seg_start:
            continue
        days = commercial_index(seg_end) - commercial_index(seg_start) + 1
        total_days += days
        weighted += base * days
    return engine.money(weighted / total_days) if total_days else rows[-1][1]


def base_salary_on(employee, day):
    """Salario base vigente en una fecha (según el historial; el actual si no hay)."""
    rows = list(employee.salary_history.all()) if employee.pk and hasattr(employee, 'salary_history') else []
    chosen = None
    for row in rows:
        if row.effective_date <= day:
            chosen = row
    return Decimal(chosen.base_salary) if chosen else (Decimal(rows[0].base_salary) if rows else Decimal(employee.base_salary or employee.salary or 0))


def variable_total(employee, start, end):
    """Suma de los devengados salariales variables liquidados (borrador o cerrados) en el rango."""
    from core.pos.models import PayrollConcept

    total = ZERO
    qs = PayrollConcept.objects.filter(payroll__employee=employee, payroll__run__isnull=False, kind='accrual', code__in=VARIABLE_CODES,
                                       payroll__period__gte=date(start.year, start.month, 1), payroll__period__lte=end)
    for concept in qs:
        if engine._is_salary(concept):
            total += concept.amount
    return total


def compute(employee, kind, start, end):
    """Calcula una prestación (``'prima'`` o ``'cesantias'``; esta última incluye los intereses) para ``[start, end]``.

    Devuelve un diccionario con el desglose: ``eligible``, ``days``, ``base_salary``, ``variable_average``, ``transport``, ``base_total``,
    ``amount``, ``interest`` (solo cesantías), ``notes``.
    """
    notes = []
    result = {'employee': employee, 'kind': kind, 'start': start, 'end': end, 'eligible': True, 'days': ZERO, 'base_salary': ZERO,
              'variable_average': ZERO, 'transport': ZERO, 'base_total': ZERO, 'amount': ZERO, 'interest': ZERO, 'notes': notes}
    if employee.has_integral_salary:
        result.update(eligible=False)
        notes.append('Salario integral: ya incluye las prestaciones, no causa prima ni cesantías.')
        return result
    worked = worked_days(employee, start, end)
    unpaid = unpaid_days(employee, start, end)
    cap = MAX_PRIMA_DAYS if kind == 'prima' else MAX_YEAR_DAYS
    days = max(ZERO, min(Decimal(worked) - unpaid, Decimal(cap)))
    if unpaid:
        notes.append(f'Se descontaron {unpaid:.0f} día(s) de licencia no remunerada.')
    if days <= 0:
        result.update(eligible=False)
        notes.append('No trabajó días en este periodo.')
        return result

    effective_end = min(end, employee.retire_date) if employee.retire_date else end
    last_base = base_salary_on(employee, effective_end)
    variable = variable_total(employee, start, end)
    recent_change = any(h.effective_date > effective_end - timedelta(days=90) and h.effective_date <= effective_end and not h.is_baseline
                        for h in employee.salary_history.all()) if employee.pk and hasattr(employee, 'salary_history') else False
    if variable > 0 or recent_change:
        base_salary = weighted_base_salary(employee, start, effective_end)
        notes.append('Salario promediado en el periodo' + (' (hay pagos variables)' if variable > 0 else ' (cambió en los últimos 3 meses)') + '.')
    else:
        base_salary = last_base
    variable_average = engine.money(variable / (days / 30)) if variable > 0 else ZERO
    params = engine.get_parameters(effective_end.year)
    transport = Decimal(params['transport_allowance']) if last_base <= 2 * Decimal(params['minimum_wage']) else ZERO
    base_total = base_salary + variable_average + transport
    amount = engine.money(base_total * days / 360)
    result.update(days=days, base_salary=engine.money(base_salary), variable_average=variable_average, transport=transport,
                  base_total=engine.money(base_total), amount=amount)
    if kind == 'cesantias':
        result['interest'] = engine.money(amount * days * INTEREST_RATE / 360)
    return result


def vacation_pending(employee, until):
    """Días de vacaciones pendientes al ``until``: ``(días_pendientes, causados, tomados)``.

    Causados: 15 por cada 360 días trabajados. Tomados: las vacaciones disfrutadas (días hábiles de las ausencias) y las ya pagadas en dinero.
    """
    from core.pos.models import EmployeeLeave, PayrollConcept

    start = employee.start_date
    accrued = Decimal(worked_days(employee, start, until)) * 15 / 360
    taken = ZERO
    for leave in EmployeeLeave.objects.filter(employee=employee, kind='vaca:1', start_date__lte=until):
        day, end = leave.start_date, min(leave.end_date, until)
        while day <= end:
            if period.is_business_day(day):
                taken += 1
            day += timedelta(days=1)
    # Vacaciones digitadas a mano (disfrutadas o compensadas); no cuentan las que genera esta misma liquidación de contrato.
    for c in PayrollConcept.objects.filter(payroll__employee=employee, payroll__run__isnull=False, code='vaca', leave__isnull=True, benefit__isnull=True):
        taken += c.quantity or ZERO
    for c in PayrollConcept.objects.filter(payroll__employee=employee, payroll__run__isnull=False, code='vaca', type_code='2', leave__isnull=False):
        taken += c.quantity or ZERO
    pending = max(ZERO, accrued - taken)
    return pending, accrued, taken


# ----------------------------------------------------------------------------------------------------------------------
# Guardar, aplicar a la liquidación y consignar
# ----------------------------------------------------------------------------------------------------------------------
class BenefitError(ValueError):
    pass


def _save(employee, kind, year, semester, start, end, days, base, variable, transport, amount, note='', contract_end=False, user=None):
    from core.pos.models import EmployeeBenefit

    row = EmployeeBenefit.objects.filter(employee=employee, kind=kind, year=year, semester=semester).select_related('run').first()
    if row and row.run_id and row.run.status == 'closed':
        raise BenefitError(f'{row.get_kind_display()} de {employee.names}: ya se pagó en «{row.run.label}» (liquidación cerrada).')
    if row and row.consigned_on:
        raise BenefitError(f'{row.get_kind_display()} de {employee.names}: ya se consignó al fondo el {row.consigned_on:%d/%m/%Y}.')
    values = dict(start_date=start, end_date=end, days=days, base_salary=base, variable_average=variable, transport=transport, amount=amount,
                  note=note[:250], contract_end=contract_end)
    if row:
        for key, value in values.items():
            setattr(row, key, value)
        row.save()
        if row.run_id:   # estaba en un borrador: se actualiza el concepto
            apply_to_run(row, row.run)
        return row
    return EmployeeBenefit.objects.create(employee=employee, kind=kind, year=year, semester=semester, created_by=user, **values)


@transaction.atomic
def liquidate_period(employee, kind, year, semester, user=None):
    """Calcula y guarda la prima del semestre o las cesantías (y sus intereses) del año. Devuelve las filas guardadas."""
    if kind == 'prima':
        start, end = semester_bounds(year, semester)
    else:
        (start, end), semester = year_bounds(year), 0
    data = compute(employee, kind, start, end)
    if not data['eligible'] or data['amount'] <= 0:
        return [], data
    note = ' '.join(data['notes'])
    saved = [_save(employee, kind, year, semester, start, end, data['days'], data['base_salary'], data['variable_average'], data['transport'], data['amount'], note, user=user)]
    if kind == 'cesantias':
        saved.append(_save(employee, 'intereses', year, 0, start, end, data['days'], data['base_salary'], data['variable_average'], data['transport'], data['interest'], note, user=user))
    return saved, data


def concept_spec(benefit):
    """Concepto de nómina (código, tipo, porcentaje) con el que se paga la prestación."""
    return {'prima': ('prim', '1', None), 'cesantias': ('cesa', '1', None), 'intereses': ('cesa', '2', Decimal('12')),
            'vacaciones': ('vaca', '2', None)}[benefit.kind]


@transaction.atomic
def apply_to_run(benefit, run):
    """Aplica la prestación a la línea del empleado en una liquidación en borrador (reemplaza lo que hubiera antes)."""
    from core.pos.models import Payroll, PayrollConcept

    if not run.is_editable:
        raise BenefitError('La liquidación está cerrada: reábrala para aplicar prestaciones.')
    line = Payroll.objects.filter(run=run, employee=benefit.employee).first()
    if not line:
        raise BenefitError(f'{benefit.employee.names} no está en la liquidación «{run.label}».')
    if benefit.run_id and benefit.run.status == 'closed':
        raise BenefitError('Esta prestación ya se pagó en una liquidación cerrada.')
    if benefit.amount <= 0:
        raise BenefitError('El valor debe ser mayor a cero.')
    if benefit.kind == 'prima' and benefit.days > MAX_PRIMA_DAYS:
        raise BenefitError('La prima no puede pasar de 180 días por semestre.')
    PayrollConcept.objects.filter(benefit=benefit).delete()
    code, type_code, pct = concept_spec(benefit)
    quantity = benefit.days if code == 'prim' else (Decimal(int(benefit.days.to_integral_value(rounding='ROUND_HALF_UP'))) if code == 'vaca' else None)
    PayrollConcept.objects.create(payroll=line, kind='accrual', code=code, type_code=type_code, quantity=quantity, percentage=pct, amount=benefit.amount,
                                  description=f'{benefit.get_kind_display()} {benefit.year}{f"-{benefit.semester}" if benefit.semester else ""}'[:150], benefit=benefit)
    benefit.run = run
    benefit.save(update_fields=['run', 'updated_at'])
    engine.recalculate(line)


@transaction.atomic
def unapply(benefit):
    """Quita la prestación de la liquidación en borrador (queda calculada, sin aplicar)."""
    from core.pos.models import PayrollConcept

    if not benefit.run_id:
        return
    if benefit.run.status == 'closed':
        raise BenefitError('Ya se pagó en una liquidación cerrada: reábrala primero.')
    line_ids = list(PayrollConcept.objects.filter(benefit=benefit).values_list('payroll_id', flat=True))
    PayrollConcept.objects.filter(benefit=benefit).delete()
    benefit.run = None
    benefit.save(update_fields=['run', 'updated_at'])
    from core.pos.models import Payroll

    for line in Payroll.objects.filter(pk__in=line_ids).select_related('employee', 'run'):
        engine.recalculate(line)


@transaction.atomic
def mark_consigned(benefits, day):
    """Registra que las cesantías se consignaron al fondo en esa fecha."""
    for benefit in benefits:
        if benefit.kind != 'cesantias':
            raise BenefitError('Solo las cesantías se consignan al fondo.')
        if benefit.run_id:
            raise BenefitError(f'{benefit.employee.names}: las cesantías ya se aplicaron a una nómina (pago directo).')
        benefit.consigned_on = day
        benefit.save(update_fields=['consigned_on', 'updated_at'])


# ----------------------------------------------------------------------------------------------------------------------
# Liquidación de contrato (retiro)
# ----------------------------------------------------------------------------------------------------------------------
def settlement_preview(employee):
    """Lo que se le debe pagar a un empleado que se retira (prestaciones proporcionales hasta la fecha de retiro).

    Devuelve ``{'rows': [{kind, label, days, base, amount, existing}], 'notes': [...]}``. Los valores son editables antes de aplicar.
    """
    from core.pos.models import EmployeeBenefit

    if not employee.retire_date:
        raise BenefitError('El empleado no tiene fecha de retiro: regístrela en su ficha.')
    retire = employee.retire_date
    semester = 1 if retire.month <= 6 else 2
    rows, notes = [], ['Las cesantías de años anteriores debieron consignarse al fondo cada febrero: aquí solo se liquida lo del año del retiro.']
    p_start, _ = semester_bounds(retire.year, semester)
    y_start, _ = year_bounds(retire.year)

    prima = compute(employee, 'prima', p_start, retire)
    ces = compute(employee, 'cesantias', y_start, retire)
    pending, accrued, taken = vacation_pending(employee, retire)
    days = Decimal(int(pending.to_integral_value(rounding='ROUND_HALF_UP')))
    base_vac = base_salary_on(employee, retire)
    vac_amount = engine.money(base_vac / 30 * days)
    existing = {(b.kind): b for b in EmployeeBenefit.objects.filter(employee=employee, year=retire.year).select_related('run')
                if (b.kind == 'prima' and b.semester == semester) or (b.kind != 'prima' and b.semester == 0)}
    if not prima['eligible'] or not ces['eligible']:
        notes.extend(n for n in (prima['notes'] + ces['notes']) if n not in notes)
    for kind, label, data, amount, key in (('prima', f'Prima de servicios (semestre {semester} hasta el retiro)', prima, prima['amount'], 'amount'),
                                           ('cesantias', 'Cesantías del año hasta el retiro (pago directo)', ces, ces['amount'], 'amount'),
                                           ('intereses', 'Intereses a las cesantías (12 %)', ces, ces['interest'], 'interest')):
        rows.append({'kind': kind, 'label': label, 'days': data['days'], 'base': data['base_total'], 'amount': amount, 'existing': existing.get(kind),
                     'start': p_start if kind == 'prima' else y_start, 'eligible': data['eligible'],
                     'detail': (data['base_salary'], data['variable_average'], data['transport'])})
    rows.append({'kind': 'vacaciones', 'label': f'Vacaciones pendientes en dinero ({accrued:.1f} causadas − {taken:.1f} tomadas)', 'days': days, 'base': base_vac,
                 'amount': vac_amount, 'existing': existing.get('vacaciones'), 'start': employee.start_date, 'eligible': True, 'detail': (base_vac, ZERO, ZERO)})
    return {'rows': rows, 'notes': notes, 'retire': retire, 'semester': semester}


@transaction.atomic
def apply_settlement(employee, run, overrides, user=None):
    """Aplica la liquidación de contrato a la línea del empleado. ``overrides``: ``{kind: {'days', 'amount'}}`` con lo que corrigió el usuario."""
    preview = settlement_preview(employee)
    applied = []
    for row in preview['rows']:
        kind = row['kind']
        custom = overrides.get(kind, {})
        amount = engine.money(custom.get('amount', row['amount']))
        days = Decimal(str(custom.get('days', row['days'])))
        if amount <= 0:
            if row['existing'] and row['existing'].run_id and row['existing'].run.status == 'draft':
                unapply(row['existing'])
                row['existing'].delete()
            continue
        semester = preview['semester'] if kind == 'prima' else 0
        start = row['start']
        benefit = _save(employee, kind, preview['retire'].year, semester, start, preview['retire'], days, engine.money(row['detail'][0]), engine.money(row['detail'][1]),
                        engine.money(row['detail'][2]), amount, 'Liquidación de contrato', contract_end=True, user=user)
        apply_to_run(benefit, run)
        applied.append(benefit)
    return applied
