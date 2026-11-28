"""Liquidación de nómina por periodos (quincenal o mensual) y su consolidación para la nómina electrónica.

* **Periodos**: la empresa elige quincenal (Q1 = días 1-15, Q2 = 16-30) o mensual (M = 1-30), en base comercial de 30 días al mes.
* **Liquidación** (``PayrollRun``): una por periodo, con una línea (``Payroll``) por empleado. Las líneas llevan conceptos
  (``PayrollConcept``): los automáticos los calcula ``payroll_electronic.recalculate`` y los demás los digita el usuario.
* **Cierre**: al liquidar se descuentan los préstamos/adelantos pendientes del empleado; al reabrir se restituyen.
* **Nómina electrónica**: el documento mensual de cada empleado (``ElectronicPayroll``) se arma desde las liquidaciones cerradas
  del mes (una sola captura) y se concilia contra lo pagado.
"""
import calendar
from datetime import date, timedelta
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from core.pos import payroll_electronic as engine
from core.pos.choices import CONTRACT_TO_FACTUS

ZERO = Decimal('0')
LOANS_DESCRIPTION = 'Préstamos, adelantos y consumos pendientes'

# Días comerciales que cubre cada periodo (el mes se cuenta siempre de 30 días).
COMMERCIAL_RANGE = engine.COMMERCIAL_RANGE
ARL_RATES = {1: Decimal('0.522'), 2: Decimal('1.044'), 3: Decimal('2.436'), 4: Decimal('4.350'), 5: Decimal('6.960')}


# ----------------------------------------------------------------------------------------------------------------------
# Periodos y días trabajados
# ----------------------------------------------------------------------------------------------------------------------
def period_bounds(year, month, period_type):
    """Fechas reales (inicio, fin) del periodo."""
    last = calendar.monthrange(year, month)[1]
    if period_type == 'Q1':
        return date(year, month, 1), date(year, month, 15)
    if period_type == 'Q2':
        return date(year, month, 16), date(year, month, last)
    return date(year, month, 1), date(year, month, last)


def worked_days_in_period(employee, year, month, period_type):
    """Días comerciales del periodo en que el empleado estuvo vinculado (según fecha de ingreso y de retiro)."""
    low, high = COMMERCIAL_RANGE[period_type]
    rng = engine.employee_worked_range(employee, year, month, low, high)
    return rng[1] - rng[0] + 1 if rng else 0


# ----------------------------------------------------------------------------------------------------------------------
# Festivos de Colombia y plazo de la DIAN
# ----------------------------------------------------------------------------------------------------------------------
def _easter(year):
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = (h + l - 7 * m + 114) % 31 + 1
    return date(year, month, day)


def _next_monday(day):
    return day if day.weekday() == 0 else day + timedelta(days=7 - day.weekday())


def colombian_holidays(year):
    """Festivos de Colombia del año (fijos, «trasladados al lunes» por la Ley Emiliani, y los de Semana Santa)."""
    easter = _easter(year)
    fixed = [date(year, 1, 1), date(year, 5, 1), date(year, 7, 20), date(year, 8, 7), date(year, 12, 8), date(year, 12, 25)]
    moved = [_next_monday(d) for d in (date(year, 1, 6), date(year, 3, 19), date(year, 6, 29), date(year, 8, 15),
                                       date(year, 10, 12), date(year, 11, 1), date(year, 11, 11))]
    holy = [easter - timedelta(days=3), easter - timedelta(days=2)]
    moved_easter = [easter + timedelta(days=43), easter + timedelta(days=64), easter + timedelta(days=71)]   # Ascensión, Corpus Christi, Sagrado Corazón
    return set(fixed + moved + holy + moved_easter)


def is_business_day(day):
    return day.weekday() < 5 and day not in colombian_holidays(day.year)


def dian_deadline(year, month):
    """Último día para transmitir la nómina electrónica del mes: el décimo día hábil del mes siguiente."""
    year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    day, count = date(year, month, 1), 0
    while True:
        if is_business_day(day):
            count += 1
            if count == 10:
                return day
        day += timedelta(days=1)


# ----------------------------------------------------------------------------------------------------------------------
# Costo para la empresa (aportes patronales y provisiones)
# ----------------------------------------------------------------------------------------------------------------------
def employer_costs(line, params, setting):
    """Costo adicional que la empresa asume por el empleado en esta liquidación.

    Devuelve ``{'contributions': [(texto, valor)], 'provisions': [(texto, valor)], 'total_contributions', 'total_provisions'}``.
    Aportes: pensión 12 %, ARL según la clase de riesgo, caja de compensación 4 %, y —si no está exonerada— salud 8,5 %, SENA 2 % e ICBF 3 %.
    Provisiones: prima 8,33 %, cesantías 8,33 %, intereses 1 % y vacaciones 4,17 % (sobre lo salarial; prima y cesantías incluyen el auxilio de transporte).
    """
    emp = line.employee
    ibc = Decimal(line.ibc or 0)
    concepts = list(line.concepts.all())
    smmlv = Decimal(params['minimum_wage'])
    monthly_salary = Decimal(emp.salary or 0)
    exonerated = setting.exonerated and monthly_salary < 10 * smmlv and not emp.has_integral_salary

    pct = lambda value, rate: engine.money(value * Decimal(rate) / 100)
    contributions = []
    if emp.social_security:
        contributions.append(('Pensión (12 %)', pct(ibc, 12) if emp.worker_subtype != '01' else ZERO))
        contributions.append((f'ARL (clase {setting.arl_risk_class}, {ARL_RATES[setting.arl_risk_class]} %)', pct(ibc, ARL_RATES[setting.arl_risk_class])))
        contributions.append(('Caja de compensación (4 %)', pct(ibc, 4)))
        if not exonerated:
            contributions.append(('Salud empleador (8,5 %)', pct(ibc, Decimal('8.5'))))
            contributions.append(('SENA (2 %)', pct(ibc, 2)))
            contributions.append(('ICBF (3 %)', pct(ibc, 3)))

    salarial = sum((c.amount for c in concepts if c.kind == 'accrual' and engine._is_salary(c)), ZERO)
    transport = sum((c.amount for c in concepts if c.kind == 'accrual' and c.code == 'tra' and c.type_code == '1'), ZERO)
    benefit_base = salarial + transport
    provisions = [
        ('Prima de servicios (8,33 %)', pct(benefit_base, Decimal('8.33'))),
        ('Cesantías (8,33 %)', pct(benefit_base, Decimal('8.33'))),
        ('Intereses a las cesantías (1 %)', pct(benefit_base, 1)),
        ('Vacaciones (4,17 %)', pct(salarial, Decimal('4.17'))),
    ]
    return {'contributions': contributions, 'provisions': provisions,
            'total_contributions': sum((v for _, v in contributions), ZERO), 'total_provisions': sum((v for _, v in provisions), ZERO)}


# ----------------------------------------------------------------------------------------------------------------------
# Liquidación: crear, recalcular, cerrar, reabrir
# ----------------------------------------------------------------------------------------------------------------------
def loans_cutoff(year, month, period_type):
    """Fecha hasta la que entran los movimientos pendientes: el fin del periodo.

    Un préstamo o adelanto hecho después de terminado el periodo se descuenta en el siguiente (p. ej. el de hoy, en la segunda quincena).
    """
    return period_bounds(year, month, period_type)[1]


def pending_transactions(employee, until):
    """Movimientos del empleado (préstamos, adelantos, consumos) aún sin descontar, hasta la fecha, del más antiguo al más nuevo."""
    from django.db.models import Q

    from core.pos.models import EmployeeTransaction

    return list(EmployeeTransaction.objects.filter(employee=employee, is_paid=False, created_at__date__lte=until)
                .filter(Q(first_deduction_date__isnull=True) | Q(first_deduction_date__lte=until)).order_by('created_at', 'id'))


def _pending_amount(transaction_row):
    return Decimal(transaction_row.balance or transaction_row.amount or 0)


def due_amount(transaction_row):
    """Lo que toca descontar de ese movimiento en un periodo: su cuota (sin pasar del saldo) o, sin cuotas, todo el saldo."""
    balance = _pending_amount(transaction_row)
    quota = transaction_row.installment_amount
    return min(balance, Decimal(quota)) if quota else balance


def allocate_deduction(rows, amount):
    """Reparte lo descontado entre los movimientos: primero la cuota de cada uno (del más antiguo al más nuevo) y, si sobra, más saldo.

    Devuelve ``[(movimiento, valor aplicado)]``.
    """
    remaining = Decimal(amount)
    applied = {tx.id: ZERO for tx in rows}
    for tx in rows:   # 1) las cuotas
        take = min(due_amount(tx), remaining)
        applied[tx.id] += take
        remaining -= take
    for tx in rows:   # 2) abono extra al saldo
        take = min(_pending_amount(tx) - applied[tx.id], remaining)
        applied[tx.id] += take
        remaining -= take
    return [(tx, applied[tx.id]) for tx in rows if applied[tx.id] > 0]


def _set_loans_concept(line, until):
    """Crea (o actualiza) el descuento de movimientos pendientes del empleado. Es un concepto manual: el usuario puede bajarlo o quitarlo."""
    from core.pos.models import PayrollConcept

    total = sum((due_amount(t) for t in pending_transactions(line.employee, until)), ZERO)   # lo que toca este periodo (cuotas)
    line.concepts.filter(description=LOANS_DESCRIPTION).delete()
    if total > 0:
        PayrollConcept.objects.create(payroll=line, kind='deduction', code='otra', description=LOANS_DESCRIPTION, amount=engine.money(total))


def line_pending(line):
    """Movimientos pendientes del empleado a la fecha de fin del periodo y su total: ``(lista, total)``."""
    rows = pending_transactions(line.employee, loans_cutoff(line.year, line.month, line.period_type))
    return rows, sum((_pending_amount(t) for t in rows), ZERO)


def pending_description(rows):
    """Texto (HTML escapado) con el detalle de los movimientos pendientes, para mostrar en un tooltip."""
    from django.utils.html import escape

    if not rows:
        return 'Sin movimientos pendientes'
    parts = []
    for tx in rows:
        note = f' · {escape(tx.description.strip()[:40])}' if tx.description and tx.description.strip() else ''
        quota = f' · cuota ${due_amount(tx):,.0f} ({tx.remaining_installments} cuota(s) restante(s))' if tx.installment_amount else ''
        parts.append(f'{escape(tx.get_transaction_type_display())} del {tx.created_at:%d/%m/%Y}: saldo ${_pending_amount(tx):,.0f}{quota}{note}')
    return '<br>'.join(parts)


@transaction.atomic
def set_loans_amount(line, amount):
    """Fija cuánto se descuenta hoy de los movimientos pendientes del empleado (0 = no descontar nada este periodo)."""
    from core.pos.models import PayrollConcept

    if not line.is_editable:
        raise ValueError('La liquidación está cerrada: reábrala para modificarla.')
    amount = engine.money(amount)
    if amount < 0:
        raise ValueError('El descuento no puede ser negativo.')
    _, total = line_pending(line)
    if amount > total:
        raise ValueError(f'El descuento (${amount:,.0f}) no puede superar lo pendiente del empleado (${total:,.0f}).')
    line.concepts.filter(description=LOANS_DESCRIPTION).delete()
    if amount > 0:
        PayrollConcept.objects.create(payroll=line, kind='deduction', code='otra', description=LOANS_DESCRIPTION, amount=amount)
    engine.recalculate(line)


def eligible_employees(year, month, period_type):
    """Empleados que se liquidan en el periodo: activos (o retirados dentro de él) con días trabajados y contrato de nómina."""
    from core.pos.models import Employee

    start, end = period_bounds(year, month, period_type)
    rows, skipped = [], []
    for emp in Employee.objects.filter(start_date__lte=end).order_by('names'):
        if emp.retire_date and emp.retire_date < start:
            continue
        if not emp.is_active and not (emp.retire_date and emp.retire_date >= start):
            continue
        if emp.contract_type not in CONTRACT_TO_FACTUS:
            skipped.append(f'{emp.names}: {emp.get_contract_type_display()} no se liquida en nómina.')
            continue
        days = worked_days_in_period(emp, year, month, period_type)
        if days <= 0:
            continue
        rows.append((emp, days))
    return rows, skipped


def period_label(year, month, period_type):
    from core.pos.models import PayrollRun

    return f'{PayrollRun.PERIOD_NAMES[period_type].lower()} de {PayrollRun.MONTHS[month - 1].lower()} {year}'


def neighbor_period(year, month, period_type, step, types):
    """Periodo anterior (step=-1) o siguiente (step=+1) dentro de la secuencia de la empresa (``['Q1','Q2']`` o ``['M']``)."""
    index = types.index(period_type) + step
    while index >= len(types):
        index -= len(types)
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    while index < 0:
        index += len(types)
        year, month = (year - 1, 12) if month == 1 else (year, month - 1)
    return year, month, types[index]


def existing_periods():
    """Periodos ya liquidados: ``{(año, mes, tipo): 'run' | 'legacy'}`` (las nóminas históricas también cuentan)."""
    from core.pos.models import Payroll, PayrollRun

    found = {(r.year, r.month, r.period_type): 'run' for r in PayrollRun.objects.all()}
    for year, month, ptype in Payroll.objects.filter(run__isnull=True).values_list('period__year', 'period__month', 'period_type').distinct():
        found.setdefault((year, month, ptype), 'legacy')
    return found


def validate_new_period(year, month, period_type, setting, today=None):
    """Revisa si se puede crear la liquidación de ese periodo. Lanza ``ValueError`` con el motivo.

    Reglas: el periodo debe corresponder a la periodicidad de la empresa; debe haber empezado; no puede existir ya (ni como nómina
    histórica); no puede cruzarse con otra periodicidad del mismo mes; con aportes «solo en la segunda quincena» la segunda exige la
    primera; y las liquidaciones deben llevar continuidad (sin dejar un periodo sin liquidar en medio).
    """
    today = today or timezone.localdate()
    types = setting.period_types
    if period_type not in types:
        raise ValueError(f'La nómina de esta empresa es {setting.get_frequency_display().lower()}: el periodo debe ser {" o ".join(types)}.')
    if not 1 <= month <= 12 or not 2000 <= year <= 2100:
        raise ValueError('El mes o el año no son válidos.')
    start, _ = period_bounds(year, month, period_type)
    if start > today:
        raise ValueError(f'No se puede liquidar la {period_label(year, month, period_type)}: todavía no ha empezado.')

    found = existing_periods()
    label = period_label(year, month, period_type)
    kind = found.get((year, month, period_type))
    if kind == 'run':
        raise ValueError(f'Ya existe la liquidación de la {label}.')
    if kind == 'legacy':
        raise ValueError(f'Ya existe una nómina histórica de la {label} (hecha con el módulo anterior). Si quiere liquidarla de nuevo, elimine primero la histórica.')
    month_types = {t for (y, m, t) in found if (y, m) == (year, month)}
    if month_types and ((period_type == 'M') != (month_types == {'M'})):
        raise ValueError(f'Ese mes ya tiene liquidaciones con otra periodicidad ({", ".join(sorted(month_types))}): no se pueden mezclar quincenas y mes completo.')
    if period_type == 'Q2' and setting.social_security_mode == 'last' and (year, month, 'Q1') not in found:
        raise ValueError('Esta empresa descuenta la seguridad social en la segunda quincena (sobre todo el mes): primero liquide la primera quincena de ese mes.')

    if found:   # continuidad: debe quedar pegada a una liquidación existente (anterior o siguiente)
        previous = neighbor_period(year, month, period_type, -1, types)
        following = neighbor_period(year, month, period_type, +1, types)
        if previous not in found and following not in found:
            ordered = sorted(k for k in found if k[2] in types)
            earliest = ordered[0]
            if (year, month, period_type) < earliest:
                expected = neighbor_period(*earliest, -1, types)
            else:   # primer periodo sin liquidar a partir del más antiguo
                expected = earliest
                while expected in found:
                    expected = neighbor_period(*expected, +1, types)
            raise ValueError(f'Las liquidaciones deben llevar continuidad (no se puede dejar un periodo sin liquidar en medio). '
                             f'Liquide primero la {period_label(*expected)}.')


@transaction.atomic
def add_line(run, employee, days=None):
    from core.pos.models import Payroll

    if run.lines.filter(employee=employee).exists():
        raise ValueError(f'{employee.names} ya está en esta liquidación.')
    days = worked_days_in_period(employee, run.year, run.month, run.period_type) if days is None else days
    line = Payroll.objects.create(employee=employee, run=run, period=date(run.year, run.month, 1), period_type=run.period_type, days_worked=days)
    from core.pos import payroll_leaves

    _set_loans_concept(line, loans_cutoff(run.year, run.month, run.period_type))
    payroll_leaves.sync_line(line)   # ausencias del empleado (vacaciones, licencias, incapacidades) que caen en este periodo
    engine.recalculate(line)
    return line


@transaction.atomic
def create_run(year, month, period_type, payment_date=None, user=None):
    """Crea la liquidación del periodo con una línea por empleado. Devuelve ``(run, skipped)`` o lanza ``ValueError``."""
    from core.pos.models import PayrollRun, PayrollSetting

    setting = PayrollSetting.get()
    validate_new_period(year, month, period_type, setting)
    rows, skipped = eligible_employees(year, month, period_type)
    if not rows:
        raise ValueError('No hay empleados para liquidar en ese periodo (revise las fechas de ingreso y retiro).')
    run = PayrollRun.objects.create(year=year, month=month, period_type=period_type, created_by=user,
                                    payment_date=payment_date or period_bounds(year, month, period_type)[1])
    for emp, days in rows:
        add_line(run, emp, days)
    return run, skipped


@transaction.atomic
def recalculate_run(run, reset_loans=False):
    """Recalcula todas las líneas. Con ``reset_loans`` vuelve a proponer el descuento completo de los movimientos pendientes
    (útil si se registró un préstamo o adelanto después de crear la liquidación; descarta lo que se haya editado a mano)."""
    from core.pos import payroll_leaves

    until = loans_cutoff(run.year, run.month, run.period_type)
    for line in run.lines.select_related('employee'):
        if reset_loans:
            _set_loans_concept(line, until)
        payroll_leaves.sync_line(line)
        engine.recalculate(line)


def run_problems(run):
    """Lo que impide cerrar la liquidación."""
    problems = []
    lines = list(run.lines.select_related('employee'))
    if not lines:
        problems.append('La liquidación no tiene empleados.')
    for line in lines:
        if line.total_payable < 0:
            problems.append(f'{line.employee.names}: el neto a pagar es negativo (revise las deducciones).')
        if not 0 < line.days_worked <= 30:
            problems.append(f'{line.employee.names}: los días del periodo no son válidos.')
    return problems


@transaction.atomic
def close_run(run, user=None):
    """Liquida el periodo: descuenta los movimientos pendientes (del más antiguo al más nuevo) y bloquea la edición."""
    if run.status == 'closed':
        raise ValueError('La liquidación ya está cerrada.')
    from core.pos.models import PayrollRun, PayrollSetting

    previous = neighbor_period(run.year, run.month, run.period_type, -1, PayrollSetting.get().period_types)
    earlier = PayrollRun.objects.filter(year=previous[0], month=previous[1], period_type=previous[2], status='draft').first()
    if earlier:
        raise ValueError(f'Cierre primero la {earlier.label.lower()}: las liquidaciones se cierran en orden.')
    recalculate_run(run)
    problems = run_problems(run)
    if problems:
        raise ValueError('No se puede liquidar:\n- ' + '\n- '.join(problems))
    until = loans_cutoff(run.year, run.month, run.period_type)
    for line in run.lines.select_related('employee'):
        deducted = sum((c.amount for c in line.concepts.filter(description=LOANS_DESCRIPTION)), ZERO)
        applied = []
        for tx, used in allocate_deduction(pending_transactions(line.employee, until), deducted):
            left = _pending_amount(tx) - used
            # update() y no save(): el save() del movimiento vuelve a poner el saldo en su valor original cuando queda en cero.
            type(tx).objects.filter(pk=tx.pk).update(balance=left, is_paid=left <= 0)
            applied.append({'id': tx.id, 'amount': float(used)})
        line.loans_applied = applied
        line.save(update_fields=['loans_applied'])
    run.status, run.closed_at, run.closed_by = 'closed', timezone.now(), user
    run.save(update_fields=['status', 'closed_at', 'closed_by'])


@transaction.atomic
def reopen_run(run):
    """Reabre una liquidación cerrada y devuelve a los empleados lo que se les había descontado de sus movimientos."""
    from core.pos.models import ElectronicPayroll, EmployeeTransaction

    if run.status != 'closed':
        raise ValueError('La liquidación no está cerrada.')
    from core.pos.models import PayrollRun, PayrollSetting

    following = neighbor_period(run.year, run.month, run.period_type, +1, PayrollSetting.get().period_types)
    later = PayrollRun.objects.filter(year=following[0], month=following[1], period_type=following[2], status='closed').first()
    if later:
        raise ValueError(f'Reabra primero la {later.label.lower()}: está cerrada y depende de esta (las liquidaciones se reabren en orden inverso).')
    if ElectronicPayroll.objects.filter(year=run.year, month=run.month, status='validated').exists():
        raise ValueError('Ese mes ya tiene nóminas electrónicas validadas por la DIAN: elimínelas con nota de ajuste antes de reabrir la liquidación.')
    for line in run.lines.all():
        for item in line.loans_applied:
            tx = EmployeeTransaction.objects.filter(pk=item['id']).first()
            if tx:
                current = ZERO if tx.is_paid else Decimal(tx.balance or 0)
                restored = min(Decimal(tx.amount), current + Decimal(str(item['amount'])))
                EmployeeTransaction.objects.filter(pk=tx.pk).update(balance=restored, is_paid=False)
        line.loans_applied = []
        line.save(update_fields=['loans_applied'])
    run.status, run.closed_at, run.closed_by = 'draft', None, None
    run.save(update_fields=['status', 'closed_at', 'closed_by'])


@transaction.atomic
def delete_run(run):
    """Elimina una liquidación (borrador o cerrada) por si algo quedó mal antes de generar la nómina electrónica.

    Una liquidación cerrada se reabre primero (así los préstamos y adelantos descontados vuelven a quedar pendientes). No se puede
    eliminar si el mes ya tiene nóminas electrónicas generadas: primero hay que eliminarlas (o, si están validadas, usar la nota de ajuste).
    """
    from core.pos.models import ElectronicPayroll

    if ElectronicPayroll.objects.filter(year=run.year, month=run.month).exclude(status='deleted').exists():
        raise ValueError('Ese mes ya tiene nóminas electrónicas generadas: elimínelas primero en la pestaña «Envío a la DIAN» '
                         '(si ya están validadas, con la nota de ajuste) y luego podrá eliminar la liquidación.')
    if run.status == 'closed':
        reopen_run(run)   # ya revisa que no haya una posterior cerrada
    run.delete()


def run_summary(run):
    """Totales de la liquidación y costo para la empresa."""
    from core.pos.models import PayrollSetting

    setting = PayrollSetting.get()
    params = engine.get_parameters(run.year)
    lines = list(run.lines.select_related('employee').prefetch_related('concepts'))
    contributions, provisions = {}, {}
    for line in lines:
        costs = employer_costs(line, params, setting)
        for label, value in costs['contributions']:
            contributions[label] = contributions.get(label, ZERO) + value
        for label, value in costs['provisions']:
            provisions[label] = provisions.get(label, ZERO) + value
    return {
        'employees': len(lines),
        'accruals': sum((l.total_earned for l in lines), ZERO),
        'deductions': sum((l.total_earned - l.total_payable for l in lines), ZERO),
        'net': sum((l.total_payable for l in lines), ZERO),
        'contributions': sorted(contributions.items()), 'total_contributions': sum(contributions.values(), ZERO),
        'provisions': sorted(provisions.items()), 'total_provisions': sum(provisions.values(), ZERO),
    }


# ----------------------------------------------------------------------------------------------------------------------
# Consolidación para la nómina electrónica
# ----------------------------------------------------------------------------------------------------------------------
def month_status(year, month):
    """Estado de las liquidaciones del mes: ``{'closed': {tipos}, 'complete': bool, 'missing': [textos], 'runs': [...]}``."""
    from core.pos.models import PayrollRun, PayrollSetting

    setting = PayrollSetting.get()
    runs = list(PayrollRun.objects.filter(year=year, month=month))
    closed = {r.period_type for r in runs if r.status == 'closed'}
    complete = 'M' in closed or {'Q1', 'Q2'} <= closed
    missing = []
    if not complete:
        names = PayrollRun.PERIOD_NAMES
        for ptype in setting.period_types:
            if ptype not in closed:
                state = 'sin cerrar' if any(r.period_type == ptype for r in runs) else 'sin liquidar'
                missing.append(f'{names[ptype]} ({state})')
    return {'closed': closed, 'complete': complete, 'missing': missing, 'runs': runs}


def _closed_lines(employee, year, month):
    from core.pos.models import Payroll

    return list(Payroll.objects.filter(employee=employee, run__year=year, run__month=month, run__status='closed').select_related('run').order_by('run__period_type'))


@transaction.atomic
def fill_electronic_from_lines(doc, lines):
    """Rellena un documento electrónico con los días y conceptos digitados en las liquidaciones del mes y lo recalcula."""
    from core.pos.models import ElectronicPayrollConcept

    doc.concepts.all().delete()
    doc.days_worked = max(1, min(30, sum(l.days_worked for l in lines)))
    doc.period_code = '5' if all(l.period_type == 'M' for l in lines) else '4'
    dates = sorted({min(l.run.payment_date, engine.month_bounds(doc.year, doc.month)[1]).isoformat() for l in lines if l.run.payment_date})
    doc.payment_dates = dates if len(dates) == (2 if doc.period_code == '4' else 1) else engine.default_payment_dates(doc.year, doc.month, doc.period_code)
    doc.save()
    for line in lines:
        for c in line.concepts.filter(is_auto=False):
            ElectronicPayrollConcept.objects.create(payroll=doc, kind=c.kind, code=c.code, type_code=c.type_code, description=c.description,
                                                    quantity=c.quantity, percentage=c.percentage, amount=c.amount,
                                                    start_date=c.start_date, end_date=c.end_date)
    engine.recalculate(doc)
    return doc


@transaction.atomic
def generate_electronic(year, month):
    """Crea los documentos electrónicos del mes desde las liquidaciones cerradas. Devuelve ``(creados, existentes, omitidos)``."""
    from core.pos.models import ElectronicPayroll, Employee

    status = month_status(year, month)
    if not status['complete']:
        raise ValueError('Primero cierre la liquidación del mes: falta ' + ' y '.join(status['missing']) + '.')
    created, existing, skipped = 0, 0, []
    for emp in Employee.objects.filter(payrolls__run__year=year, payrolls__run__month=month, payrolls__run__status='closed').distinct().order_by('names'):
        if ElectronicPayroll.objects.filter(employee=emp, year=year, month=month).exclude(status='deleted').exists():
            existing += 1
            continue
        lines = _closed_lines(emp, year, month)
        if not lines:
            continue
        doc = ElectronicPayroll.objects.create(employee=emp, year=year, month=month, period_code='4')
        fill_electronic_from_lines(doc, lines)
        created += 1
    return created, existing, skipped


def rebuild_electronic(doc):
    """Rehace el documento desde las liquidaciones (descarta lo digitado a mano en el documento)."""
    lines = _closed_lines(doc.employee, doc.year, doc.month)
    if not lines:
        raise ValueError('No hay liquidaciones cerradas de este empleado en el mes.')
    return fill_electronic_from_lines(doc, lines)


def reconcile(doc):
    """Compara el neto del documento electrónico con lo liquidado localmente: ``None`` si no hay liquidación, o ``{'local', 'diff'}``."""
    lines = _closed_lines(doc.employee, doc.year, doc.month)
    if not lines:
        return None
    local = sum((l.total_payable for l in lines), ZERO)
    return {'local': local, 'diff': engine.money(doc.net_balance - local), 'lines': lines}
