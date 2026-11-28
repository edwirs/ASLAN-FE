"""Ausencias con rango de fechas (vacaciones, licencias, incapacidades) y su reparto entre los periodos de nómina.

Una ausencia se registra una sola vez (``EmployeeLeave``). Al crear una liquidación (o al cambiar la ausencia) el sistema calcula,
para cada periodo, cuántos días comerciales caen en él y crea el concepto correspondiente (``PayrollConcept.leave``). Esos conceptos
no se editan a mano: se corrigen en la ausencia y se sincronizan solos mientras la liquidación esté en borrador.
"""
from datetime import date, timedelta
from decimal import Decimal

from django.db import transaction

from core.pos import payroll_electronic as engine
from core.pos import payroll_period as period

ZERO = Decimal('0')
MAX_LEAVE_DAYS = 366


# ----------------------------------------------------------------------------------------------------------------------
# Días de una ausencia dentro de un periodo
# ----------------------------------------------------------------------------------------------------------------------
def _month_window(start, end, year, month, low, high):
    """Días comerciales de ``[start, end]`` que caen en ese mes dentro del rango ``low..high``: ``(días, primera_fecha, última_fecha)``."""
    first, last = engine.month_bounds(year, month)
    s, e = max(start, first), min(end, last)
    if s > e:
        return 0, None, None
    c_start = max(engine.commercial_day(s, last.day), low)
    c_end = min(engine.commercial_day(e, last.day), high)
    if c_end < c_start:
        return 0, None, None
    return c_end - c_start + 1, s, e


def days_in_period(leave, year, month, period_type):
    """Días comerciales de la ausencia en el periodo y las fechas reales que cubre: ``(días, desde, hasta)``."""
    low, high = engine.COMMERCIAL_RANGE[period_type]
    days, s, e = _month_window(leave.start_date, leave.end_date, year, month, low, high)
    if not days:
        return 0, None, None
    p_start, p_end = period.period_bounds(year, month, period_type)
    return days, max(s, p_start), min(e, p_end)


def days_before_period(leave, year, month, period_type):
    """Días comerciales de la ausencia ANTES de ese periodo (sirve para saber si ya pasaron los 2 primeros días de una incapacidad)."""
    low, _ = engine.COMMERCIAL_RANGE[period_type]
    total = 0
    cursor = date(leave.start_date.year, leave.start_date.month, 1)
    while (cursor.year, cursor.month) < (year, month):
        total += _month_window(leave.start_date, leave.end_date, cursor.year, cursor.month, 1, 30)[0]
        cursor = date(cursor.year + (cursor.month == 12), cursor.month % 12 + 1, 1)
    if low > 1:
        total += _month_window(leave.start_date, leave.end_date, year, month, 1, low - 1)[0]
    return total


def leave_amount(line, code, type_code, days, before):
    """Valor de los días de la ausencia en esta liquidación (salario base ÷ 30 por día).

    Incapacidad común: los 2 primeros días los paga la empresa al 100 %; del tercero en adelante 66,67 % (sin bajar del mínimo diario).
    Licencia no remunerada: sin valor.
    """
    params = engine.get_parameters(line.year)
    daily = engine._salary(line) / 30
    if code == 'lice' and type_code == '3':
        return ZERO
    if code == 'inca' and type_code == '1':
        full_days = min(days, max(0, 2 - before))
        floor = Decimal(params['minimum_wage']) / 30
        return engine.money(daily * full_days + max(daily * Decimal('0.6667'), floor) * (days - full_days))
    return engine.money(daily * days)


# ----------------------------------------------------------------------------------------------------------------------
# Sincronización con las liquidaciones
# ----------------------------------------------------------------------------------------------------------------------
@transaction.atomic
def sync_line(line):
    """Rehace los conceptos de ausencia de una línea de liquidación según las ausencias del empleado (no recalcula la línea)."""
    from core.pos.models import EmployeeLeave, PayrollConcept

    line.concepts.filter(leave__isnull=False).delete()
    p_start, p_end = period.period_bounds(line.year, line.month, line.period_type)
    remaining = int(line.days_worked or 0)
    for leave in EmployeeLeave.objects.filter(employee=line.employee, start_date__lte=p_end, end_date__gte=p_start).order_by('start_date', 'id'):
        days, s, e = days_in_period(leave, line.year, line.month, line.period_type)
        days = min(days, remaining)   # no pueden sumar más días que los trabajados en el periodo
        if days <= 0:
            continue
        remaining -= days
        code, type_code = leave.kind.split(':')
        PayrollConcept.objects.create(
            payroll=line, kind='accrual', code=code, type_code=type_code, quantity=Decimal(days), description=(leave.note or '')[:150],
            amount=leave_amount(line, code, type_code, days, days_before_period(leave, line.year, line.month, line.period_type)),
            start_date=engine.parse_local(s.isoformat()), end_date=engine.parse_local(e.isoformat()), leave=leave)


def resync_employee(employee):
    """Aplica las ausencias del empleado a todas sus liquidaciones en borrador y las recalcula. Devuelve cuántas líneas tocó."""
    from core.pos.models import Payroll

    count = 0
    for line in Payroll.objects.filter(employee=employee, run__status='draft').select_related('run', 'employee'):
        sync_line(line)
        engine.recalculate(line)
        count += 1
    return count


def closed_periods_touched(leave):
    """Nombres de las liquidaciones ya cerradas que se cruzan con la ausencia (no se modifican)."""
    from core.pos.models import Payroll

    names = []
    for line in Payroll.objects.filter(employee=leave.employee, run__status='closed').select_related('run'):
        p_start, p_end = period.period_bounds(line.run.year, line.run.month, line.run.period_type)
        if leave.start_date <= p_end and leave.end_date >= p_start:
            names.append(line.run.label)
    return names


def split_preview(start, end):
    """Cómo se repartirían los días entre los periodos de la empresa: ``[{'label', 'days', 'status'}]`` (status: borrador, cerrada o sin liquidar)."""
    from types import SimpleNamespace

    from core.pos.models import PayrollRun, PayrollSetting

    types = PayrollSetting.get().period_types
    leave = SimpleNamespace(start_date=start, end_date=end)
    runs = {(r.year, r.month, r.period_type): r.status for r in PayrollRun.objects.filter(year__gte=start.year, year__lte=end.year)}
    rows, cursor = [], date(start.year, start.month, 1)
    while cursor <= end:
        for ptype in types:
            days, _, _ = days_in_period(leave, cursor.year, cursor.month, ptype)
            if days:
                status = runs.get((cursor.year, cursor.month, ptype))
                rows.append({'label': period.period_label(cursor.year, cursor.month, ptype).capitalize(), 'days': days,
                             'status': {'draft': 'en borrador', 'closed': 'cerrada (no se modifica)'}.get(status, 'se aplicará al liquidarla')})
        cursor = date(cursor.year + (cursor.month == 12), cursor.month % 12 + 1, 1)
    return rows


def total_days(leave):
    """Días comerciales totales de la ausencia (sumando todos sus meses)."""
    total, cursor = 0, date(leave.start_date.year, leave.start_date.month, 1)
    while cursor <= leave.end_date:
        total += _month_window(leave.start_date, leave.end_date, cursor.year, cursor.month, 1, 30)[0]
        cursor = date(cursor.year + (cursor.month == 12), cursor.month % 12 + 1, 1)
    return total


# ----------------------------------------------------------------------------------------------------------------------
# Alta y baja
# ----------------------------------------------------------------------------------------------------------------------
@transaction.atomic
def add_leave(employee, kind, start, end, note='', user=None):
    """Registra una ausencia y la aplica a las liquidaciones en borrador. Devuelve ``(ausencia, [periodos cerrados no modificados])``."""
    from core.pos.models import EmployeeLeave

    if kind not in dict(EmployeeLeave.KINDS):
        raise ValueError('Seleccione el tipo de ausencia.')
    if end < start:
        raise ValueError('La fecha final no puede ser anterior a la inicial.')
    if (end - start).days + 1 > MAX_LEAVE_DAYS:
        raise ValueError('La ausencia no puede durar más de un año.')
    if employee.start_date and start < employee.start_date:
        raise ValueError(f'La ausencia no puede empezar antes del ingreso del empleado ({employee.start_date:%d/%m/%Y}).')
    clash = EmployeeLeave.objects.filter(employee=employee, start_date__lte=end, end_date__gte=start).first()
    if clash:
        raise ValueError(f'Esas fechas se cruzan con otra ausencia del empleado: {clash.get_kind_display()} del {clash.start_date:%d/%m/%Y} al {clash.end_date:%d/%m/%Y}.')
    leave = EmployeeLeave.objects.create(employee=employee, kind=kind, start_date=start, end_date=end, note=(note or '').strip()[:150], created_by=user)
    resync_employee(employee)
    return leave, closed_periods_touched(leave)


@transaction.atomic
def delete_leave(leave):
    """Elimina la ausencia y quita sus conceptos de las liquidaciones en borrador. Las cerradas no se tocan: se avisa."""
    closed = closed_periods_touched(leave)
    if closed:
        raise ValueError('No se puede eliminar: ya hay liquidaciones cerradas que la incluyen (' + ', '.join(closed) + '). Reábralas primero.')
    employee = leave.employee
    leave.delete()
    resync_employee(employee)
