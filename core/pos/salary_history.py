"""Historial de salarios de los empleados: registrar cambios «vigentes desde» una fecha, sin perder lo ya liquidado.

* La primera vez que se registra un cambio se crea sola la línea base (con la fecha de ingreso y el salario de entonces).
* ``Employee.salary`` y ``Employee.base_salary`` guardan el valor vigente HOY (``sync_current``).
* Un cambio no se puede registrar ni quitar si afecta periodos ya liquidados (cerrados) o nóminas validadas por la DIAN: primero hay
  que reabrirlos. Los borradores se recalculan solos.
"""
from datetime import date
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from core.pos import payroll_electronic as engine
from core.pos import payroll_period as period

ZERO = Decimal('0')


def sync_current(employee, today=None):
    """Deja en el empleado el salario vigente hoy según su historial (si no tiene historial, no toca nada)."""
    from core.pos.models import Employee

    rows = list(employee.salary_history.all())
    if not rows:
        return employee
    today = today or timezone.localdate()
    current = rows[0]
    for row in rows:
        if row.effective_date <= today:
            current = row
    if (employee.salary, employee.base_salary) != (current.salary, current.base_salary):
        Employee.objects.filter(pk=employee.pk).update(salary=current.salary, base_salary=current.base_salary)
        employee.salary, employee.base_salary = current.salary, current.base_salary
    return employee


def closed_conflict(employee, effective_date):
    """Texto del primer periodo ya liquidado (o validado ante la DIAN) que un cambio con esa fecha afectaría; None si no hay."""
    from core.pos.models import ElectronicPayroll, Payroll

    for line in Payroll.objects.filter(employee=employee, run__status='closed').select_related('run').order_by('run__year', 'run__month', 'run__period_type'):
        if period.period_bounds(line.run.year, line.run.month, line.run.period_type)[1] >= effective_date:
            return f'la liquidación «{line.run.label}» está cerrada'
    for doc in ElectronicPayroll.objects.filter(employee=employee, status='validated').order_by('year', 'month'):
        if date(doc.year, doc.month, engine.month_bounds(doc.year, doc.month)[1].day) >= effective_date:
            return f'la nómina electrónica de {doc.period_label} ya fue validada por la DIAN'
    return None


def recalc_drafts(employee):
    """Recalcula lo que está en borrador (liquidaciones y nóminas electrónicas) del empleado con el historial nuevo."""
    from core.pos.models import ElectronicPayroll, Payroll

    for line in Payroll.objects.filter(employee=employee, run__status='draft').select_related('run', 'employee'):
        engine.recalculate(line)
    for doc in ElectronicPayroll.objects.filter(employee=employee, status__in=('draft', 'rejected')).select_related('employee'):
        engine.recalculate(doc)


def _check_values(salary, base):
    if not salary or salary <= 0:
        raise ValueError('Indique la remuneración total mensual.')
    if not base or base <= 0:
        raise ValueError('Indique el salario base (parte salarial).')
    if base > salary:
        raise ValueError('El salario base (parte salarial) no puede ser mayor que la remuneración total.')


@transaction.atomic
def add_change(employee, effective_date, salary, base_salary, note='', user=None):
    """Registra un cambio de salario vigente desde ``effective_date``. Lanza ``ValueError`` con el motivo si no se puede."""
    from core.pos.models import EmployeeSalaryHistory

    salary, base_salary = engine.money(salary), engine.money(base_salary)
    _check_values(salary, base_salary)
    if employee.start_date and effective_date <= employee.start_date:
        raise ValueError(f'La fecha debe ser posterior a la fecha de ingreso ({employee.start_date:%d/%m/%Y}).')
    if employee.salary_history.filter(effective_date=effective_date).exists():
        raise ValueError('Ya hay un cambio de salario con esa fecha: elimínelo primero si quiere reemplazarlo.')
    conflict = closed_conflict(employee, effective_date)
    if conflict:
        raise ValueError(f'No se puede registrar con esa fecha: {conflict}. Reabra las liquidaciones desde ese periodo (y elimine con nota de ajuste lo validado) o use una fecha posterior.')

    if not employee.salary_history.exists():   # línea base: lo que tenía hasta ahora
        EmployeeSalaryHistory.objects.create(employee=employee, effective_date=employee.start_date, salary=employee.salary,
                                             base_salary=employee.base_salary, is_baseline=True, note='Valor inicial', created_by=user)
    previous = [h for h in employee.salary_history.order_by('effective_date') if h.effective_date < effective_date][-1]
    if (previous.salary, previous.base_salary) == (salary, base_salary):
        raise ValueError('Ese salario es igual al que ya regía en esa fecha: no hay nada que cambiar.')
    row = EmployeeSalaryHistory.objects.create(employee=employee, effective_date=effective_date, salary=salary, base_salary=base_salary,
                                               note=(note or '').strip()[:200], created_by=user)
    sync_current(employee)
    recalc_drafts(employee)
    return row


@transaction.atomic
def delete_change(employee, row_id):
    """Quita un cambio de salario (no la línea base)."""
    row = employee.salary_history.filter(pk=row_id).first()
    if not row:
        raise ValueError('El cambio no existe.')
    if row.is_baseline:
        raise ValueError('La línea base (valor inicial) no se elimina: es el salario con el que ingresó.')
    conflict = closed_conflict(employee, row.effective_date)
    if conflict:
        raise ValueError(f'No se puede quitar: {conflict}. Reabra primero esas liquidaciones.')
    row.delete()
    sync_current(employee)
    recalc_drafts(employee)
