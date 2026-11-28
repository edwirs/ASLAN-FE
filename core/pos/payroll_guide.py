"""Guía del flujo de nómina: qué falta antes de liquidar, qué recordar por temporada o plazo y en qué paso va cada liquidación.

Solo lee datos (no modifica nada). Las pantallas lo muestran para que quien liquida no tenga que saber el orden de memoria:

* ``readiness``   lista de «listo para liquidar» (valores legales, empleados con datos completos, credenciales de Factus);
* ``reminders``   avisos con fecha: prima (junio y diciembre), intereses y cesantías (enero y febrero) y plazo de la DIAN;
* ``run_steps``   los cuatro pasos de una liquidación en borrador: novedades, prestaciones, revisar y cerrar.
"""
from datetime import date, timedelta
from decimal import Decimal

from django.urls import reverse

from core.pos import payroll_electronic as engine
from core.pos import payroll_period as period
from core.pos.choices import CONTRACT_TO_FACTUS

# Estados que entiende la plantilla: ok (listo), warn (falta algo), todo (pendiente), info (revisar), na (no aplica ahora).
OK, WARN, TODO, INFO, NA = 'ok', 'warn', 'todo', 'info', 'na'

LEAD_DAYS = 30      # cuántos días antes del plazo empieza a avisar
GRACE_DAYS = 15     # cuántos días después del plazo sigue avisando (en rojo) si no se hizo
MONTHS = ['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre']


def _money(value):
    return '$' + f'{value:,.0f}'.replace(',', '.')


def _date(day):
    return f'{day.day} de {MONTHS[day.month - 1]} de {day.year}'


def _names(names, limit=3):
    shown = ', '.join(names[:limit])
    return shown + (f' y {len(names) - limit} más' if len(names) > limit else '')


# ======================================================================================================================
# Lista de «listo para liquidar»
# ======================================================================================================================
def readiness(electronic, today):
    """Lo que debe estar en orden antes de liquidar: ``{'items': [...], 'done', 'total', 'ready'}``."""
    from core.pos.models import Employee, FactusCredential, PayrollSetting

    setting = PayrollSetting.get()
    items = []

    # 1. Forma de liquidar (siempre existe; se muestra para que se pueda revisar y cambiar).
    ss = ''
    if setting.frequency == 'Q':
        ss = ' · aportes del empleado ' + ('en cada quincena' if setting.social_security_mode == 'each' else 'en la segunda quincena')
    items.append({'key': 'setting', 'title': 'Forma de liquidar', 'status': OK,
                  'detail': f'Nómina {setting.get_frequency_display().lower()}{ss} · ARL clase {setting.arl_risk_class}.',
                  'action': {'label': 'Revisar', 'kind': 'settings'}})

    # 2. Valores legales del año (salario mínimo, auxilio de transporte, horas).
    params = engine.get_parameters(today.year)
    if params['source'] == 'configurado':
        items.append({'key': 'params', 'title': f'Valores legales de {today.year}', 'status': OK,
                      'detail': f'Salario mínimo {_money(params["minimum_wage"])} · auxilio de transporte {_money(params["transport_allowance"])} · {format(Decimal(params["monthly_hours"]).normalize(), "f")} horas al mes.',
                      'action': {'label': 'Ver', 'kind': 'settings'}})
    else:
        items.append({'key': 'params', 'title': f'Valores legales de {today.year}', 'status': WARN,
                      'detail': f'Se están usando los que trae el sistema (salario mínimo {_money(params["minimum_wage"])}, auxilio de transporte {_money(params["transport_allowance"])}). '
                                'Verifíquelos con el decreto vigente y guárdelos.',
                      'action': {'label': 'Verificar y guardar', 'kind': 'settings'}})

    # 3. Empleados con los datos que la nómina necesita.
    employees = [e for e in Employee.objects.filter(is_active=True).select_related('municipality').order_by('names') if e.contract_type in CONTRACT_TO_FACTUS]
    if not employees:
        items.append({'key': 'employees', 'title': 'Empleados', 'status': TODO, 'detail': 'Aún no hay empleados activos con contrato de nómina.',
                      'action': {'label': 'Crear empleado', 'url': reverse('employee_create')}})
    else:
        problems = {}
        for e in employees:
            found = e.electronic_payroll_problems() if electronic else _basic_problems(e)
            if found:
                problems[e.names] = found
        if problems:
            shown = [f'{name} ({found[0].rstrip(".")[:1].lower() + found[0].rstrip(".")[1:]}{"…" if len(found) > 1 else ""})' for name, found in list(problems.items())[:3]]
            more = f' y {len(problems) - 3} más' if len(problems) > 3 else ''
            items.append({'key': 'employees', 'title': 'Empleados', 'status': WARN,
                          'detail': f'{len(problems)} de {len(employees)} con datos incompletos: ' + '; '.join(shown) + more + '.',
                          'action': {'label': 'Completar datos', 'url': reverse('employee_list')}})
        else:
            items.append({'key': 'employees', 'title': 'Empleados', 'status': OK, 'detail': f'{len(employees)} activo(s) con los datos completos.',
                          'action': {'label': 'Ver', 'url': reverse('employee_list')}})

    # 4. Credenciales de Factus (solo si la empresa tiene nómina electrónica).
    if electronic:
        credential = FactusCredential.objects.filter(purpose='payroll', is_active=True).first()
        if credential:
            items.append({'key': 'credential', 'title': 'Credenciales de nómina electrónica', 'status': OK,
                          'detail': f'En uso: {credential.get_environment_display()}.', 'action': {'label': 'Ver', 'url': reverse('factus_credential_list')}})
        else:
            items.append({'key': 'credential', 'title': 'Credenciales de nómina electrónica', 'status': TODO,
                          'detail': 'No hay un ambiente activo. Sin él no se puede enviar a la DIAN (la liquidación local sí funciona).',
                          'action': {'label': 'Configurar', 'url': reverse('factus_credential_list')}})

    done = sum(1 for i in items if i['status'] == OK)
    return {'items': items, 'done': done, 'total': len(items), 'ready': done == len(items)}


def _basic_problems(employee):
    """Lo mínimo que necesita la liquidación local (la electrónica pide más datos)."""
    problems = []
    if not employee.salary or employee.salary <= 0:
        problems.append('Falta la remuneración total.')
    if not employee.base_salary or employee.base_salary <= 0:
        problems.append('Falta el salario base.')
    elif employee.salary and employee.base_salary > employee.salary:
        problems.append('El salario base no puede ser mayor que la remuneración total.')
    if not employee.start_date:
        problems.append('Falta la fecha de ingreso.')
    return problems


# ======================================================================================================================
# Recordatorios por temporada y por plazo
# ======================================================================================================================
def _days_text(days):
    if days < 0:
        return f'venció hace {-days} día(s)'
    if days == 0:
        return 'vence hoy'
    return f'vence en {days} día(s)'


def _reminder(today, deadline, title, detail, url, label):
    days = (deadline - today).days
    return {'level': 'danger' if days <= 5 else 'warning', 'title': title, 'text': f'{_days_text(days)} ({_date(deadline)}). {detail}', 'url': url, 'label': label}


def _in_window(today, deadline, lead=LEAD_DAYS):
    return deadline - timedelta(days=lead) <= today <= deadline + timedelta(days=GRACE_DAYS)


def _benefit_state(kind, year, semester=None):
    """Qué falta de una prestación: texto vacío si ya está al día."""
    from core.pos.models import EmployeeBenefit

    rows = EmployeeBenefit.objects.filter(kind=kind, year=year, **({'semester': semester} if semester is not None else {}))
    if not rows.exists():
        return 'Aún no se ha calculado.'
    if kind == 'cesantias':
        pending = rows.filter(run__isnull=True, consigned_on__isnull=True).count()
        return f'{pending} sin consignar al fondo.' if pending else ''
    pending = rows.filter(run__isnull=True).count()
    return f'{pending} sin aplicar a una liquidación.' if pending else ''


def reminders(today, electronic):
    """Avisos con fecha. Solo aparecen dentro de su temporada y mientras haya algo pendiente."""
    from core.pos.models import Employee, ElectronicPayroll, PayrollRun

    out = []
    if not Employee.objects.filter(is_active=True).exists():
        return out

    # Prima de servicios: 30 de junio (semestre 1) y 20 de diciembre (semestre 2).
    for semester, deadline in ((1, date(today.year, 6, 30)), (2, date(today.year, 12, 20))):
        if _in_window(today, deadline):
            missing = _benefit_state('prima', today.year, semester)
            if missing:
                out.append(_reminder(today, deadline, f'Prima del {"primer" if semester == 1 else "segundo"} semestre', missing,
                                     f'{reverse("payroll_benefits")}?year={today.year}&semester={semester}', 'Ir a Prestaciones'))

    # Intereses de cesantías (31 de enero) y consignación de cesantías al fondo (14 de febrero) del año anterior.
    year = today.year - 1
    for kind, deadline, title in (('intereses', date(today.year, 1, 31), f'Intereses de cesantías de {year}'),
                                  ('cesantias', date(today.year, 2, 14), f'Cesantías de {year} (consignar al fondo)')):
        if _in_window(today, deadline, lead=30 if kind == 'intereses' else 45):
            missing = _benefit_state(kind, year, 0 if kind == 'intereses' else None)
            if missing:
                out.append(_reminder(today, deadline, title, missing, f'{reverse("payroll_benefits")}?year={year}', 'Ir a Prestaciones'))

    # Nómina electrónica: meses ya liquidados por completo que faltan por generar o validar ante la DIAN.
    if electronic:
        months = sorted({(r.year, r.month) for r in PayrollRun.objects.filter(status='closed')}, reverse=True)[:4]
        for y, m in months:
            if not period.month_status(y, m)['complete']:
                continue
            docs = ElectronicPayroll.objects.filter(year=y, month=m).exclude(status='deleted')
            total, validated = docs.count(), docs.filter(status='validated').count()
            if total and validated == total:
                continue
            deadline = period.dian_deadline(y, m)
            if (deadline - today).days > 20:
                continue
            detail = 'Falta generar los documentos.' if not total else f'{total - validated} de {total} sin validar por la DIAN.'
            out.append(_reminder(today, deadline, f'Nómina electrónica de {MONTHS[m - 1]} {y}', detail, f'{reverse("payroll_list")}?dian={y}-{m:02d}#dian', 'Ir al envío a la DIAN'))
    return out


# ======================================================================================================================
# Pasos de una liquidación en borrador
# ======================================================================================================================
def _season(run):
    """Prestaciones que tocan en el mes de esta liquidación: lista de ``(texto, tipo, año, semestre)``."""
    if run.month == 6:
        return [(f'la prima del primer semestre de {run.year}', 'prima', run.year, 1)]
    if run.month == 12:
        return [(f'la prima del segundo semestre de {run.year}', 'prima', run.year, 2)]
    if run.month == 1:
        return [(f'los intereses de cesantías de {run.year - 1}', 'intereses', run.year - 1, 0)]
    return []


def run_steps(run, problems, rows):
    """Los cuatro pasos de una liquidación en borrador, cada uno con su estado y un acceso directo."""
    from core.pos.models import EmployeeBenefit, EmployeeLeave

    start, end = period.period_bounds(run.year, run.month, run.period_type)
    total = len(rows)
    with_novelties = sum(1 for r in rows if r['novelties'])
    loans = sum((r['loans'] for r in rows), 0)
    leaves = EmployeeLeave.objects.filter(start_date__lte=end, end_date__gte=start).count()
    detail = f'{with_novelties} de {total} empleado(s) con novedades'
    detail += f' · {leaves} ausencia(s) en el periodo' if leaves else ''
    detail += f' · se descontarán {_money(loans)} de préstamos y adelantos' if loans else ''
    steps = [{'number': 1, 'title': 'Novedades', 'status': INFO, 'detail': detail + '. Registre horas, comisiones, ausencias o descuentos que falten.',
              'links': [{'label': 'Grilla de novedades', 'url': reverse('payroll_grid', args=[run.pk])}, {'label': 'Ausencias', 'url': reverse('payroll_leaves')},
                        {'label': 'Transacciones', 'url': reverse('employee_transaction_list')}]}]

    # 2. Prestaciones (solo en su temporada).
    retiring = [r['line'].employee for r in rows if r['line'].employee.retire_date and start <= r['line'].employee.retire_date <= end]
    season = _season(run)
    links = [{'label': 'Prestaciones', 'url': reverse('payroll_benefits')}]
    if season:
        pending = []
        for text, kind, year, semester in season:
            state = _benefit_state(kind, year, semester if kind == 'prima' else 0)
            if state:
                pending.append(f'{text}: {state[0].lower() + state[1:]}')
        extra = f' Hay {len(retiring)} retiro(s): liquide el contrato.' if retiring else ''
        first = season[0]
        links = [{'label': 'Prestaciones', 'url': f'{reverse("payroll_benefits")}?year={first[2]}' + (f'&semester={first[3]}' if first[1] == 'prima' else '')}]
        steps.append({'number': 2, 'title': 'Prestaciones', 'status': WARN if pending else OK,
                      'detail': ('Falta aplicar ' + '; '.join(pending) if pending else 'Las prestaciones de esta temporada ya están aplicadas.') + extra, 'links': links})
    elif retiring:
        steps.append({'number': 2, 'title': 'Prestaciones', 'status': WARN, 'detail': f'Hay {len(retiring)} retiro(s) en el periodo: liquide el contrato de {_names([e.names for e in retiring])}.',
                      'links': [{'label': 'Liquidar contrato', 'url': reverse('payroll_settlement', args=[retiring[0].pk])}]})
    else:
        steps.append({'number': 2, 'title': 'Prestaciones', 'status': NA, 'detail': 'No toca en este periodo (prima en junio y diciembre; intereses y cesantías en enero y febrero).', 'links': links})

    # 3. Revisar.
    if problems:
        steps.append({'number': 3, 'title': 'Revisar', 'status': WARN, 'detail': f'{len(problems)} cosa(s) por corregir antes de cerrar (están en el aviso de abajo).', 'links': []})
    else:
        steps.append({'number': 3, 'title': 'Revisar', 'status': OK, 'detail': 'Sin problemas. Revise los totales y los desprendibles.', 'links': []})

    # 4. Cerrar.
    steps.append({'number': 4, 'title': 'Cerrar', 'status': TODO if problems else OK,
                  'detail': 'Al cerrar se descuentan los préstamos y se bloquea la edición.' if not problems else 'Disponible cuando no queden problemas por corregir.', 'links': []})
    return steps
