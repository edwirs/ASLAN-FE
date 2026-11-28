import csv
import json
import logging
from datetime import date
from decimal import Decimal

from django.db.models import Count, Sum
from django.http import HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.views.generic import TemplateView

from core.pos import payroll_benefits as benefits
from core.pos import payroll_concepts as concepts
from core.pos import payroll_grid as grid
from core.pos import payroll_guide as guide
from core.pos import payroll_leaves as leaves
from core.pos import payroll_electronic as engine
from core.pos import payroll_period as period
from core.pos.choices import ARL_RISK_CLASSES, PAYROLL_FREQUENCY, PAYROLL_SS_MODE
from core.pos.models import ElectronicPayroll, Employee, EmployeeBenefit, EmployeeLeave, Payroll, PayrollConcept, PayrollParameter, PayrollRun, PayrollSetting
from core.pos.views.electronic_payroll.views import electronic_panel_context
from core.security.mixins import GroupPermissionMixin, StrictPermissionMixin
from core.tenants.estado import modulo_activo

MODULE_NAME = 'Nóminas'
logger = logging.getLogger(__name__)

PERIOD_LABEL = PayrollRun.PERIOD_NAMES


def _error(message, status=200, **extra):
    return JsonResponse({'error': message, **extra}, status=status)


def _int(value, name):
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValueError(f'{name} no es válido.')


def suggest_period(today, setting):
    """Periodo que toca liquidar: el siguiente al más reciente que ya existe (si ya empezó) o, sin liquidaciones, el último terminado."""
    types = setting.period_types
    found = [k for k in period.existing_periods() if k[2] in types]
    if found:
        year, month, ptype = period.neighbor_period(*max(found), +1, types)
        if period.period_bounds(year, month, ptype)[0] <= today:
            return year, month, ptype
        return max(found)   # al día: no hay nada nuevo que liquidar
    year, month = today.year, today.month
    for _ in range(3):
        for ptype in reversed(types):
            if period.period_bounds(year, month, ptype)[1] <= today:
                return year, month, ptype
        year, month = (year - 1, 12) if month == 1 else (year, month - 1)
    return today.year, today.month, types[0]


def _dian_counts():
    """Documentos electrónicos por mes: ``{(año, mes): {'total', 'validated', 'pending'}}``."""
    out = {}
    rows = ElectronicPayroll.objects.exclude(status='deleted').values('year', 'month', 'status').annotate(n=Count('id'))
    for row in rows:
        info = out.setdefault((row['year'], row['month']), {'total': 0, 'validated': 0, 'pending': 0})
        info['total'] += row['n']
        info['validated' if row['status'] == 'validated' else 'pending'] += row['n']
    return out


# ======================================================================================================================
# LISTADO DE LIQUIDACIONES
# ======================================================================================================================
class PayrollListView(StrictPermissionMixin, TemplateView):
    template_name = 'payroll/list.html'
    permission_required = ('pos.view_payroll',)

    def post(self, request, *args, **kwargs):
        action = request.POST.get('action')
        try:
            if action == 'search':
                return JsonResponse(self.search(request), safe=False)

            if action == 'create_run':
                if not request.user.has_perm('pos.add_payroll'):
                    return _error('No tiene permiso para liquidar nómina.', 403)
                year, month = _int(request.POST.get('year'), 'El año'), _int(request.POST.get('month'), 'El mes')
                payment = request.POST.get('payment_date') or None
                run, skipped = period.create_run(year, month, request.POST.get('period_type'),
                                                 date.fromisoformat(payment) if payment else None, request.user)
                return JsonResponse({'id': run.id, 'url': reverse('payroll_run', args=[run.id]), 'skipped': skipped})

            if action == 'delete_run':
                run = get_object_or_404(PayrollRun, pk=request.POST.get('id'))
                if not request.user.has_perm('pos.delete_payroll') or (run.status == 'closed' and not request.user.has_perm('pos.close_payroll')):
                    return _error('No tiene permiso para eliminar esta liquidación' + (' (una liquidación cerrada exige además el permiso de liquidar/reabrir).' if run.status == 'closed' else '.'), 403)
                period.delete_run(run)
                return JsonResponse({'ok': True})

            if action == 'delete_legacy':
                # Nómina hecha con el módulo anterior (sin liquidación por periodos).
                if not request.user.has_perm('pos.delete_payroll'):
                    return _error('No tiene permiso para eliminar nóminas.', 403)
                key, ptype = request.POST.get('period', ''), request.POST.get('period_type')
                try:
                    year, month = (int(x) for x in key.split('-'))
                except ValueError:
                    return _error('El periodo no es válido.')
                deleted, _ = Payroll.objects.filter(run__isnull=True, period__year=year, period__month=month, period_type=ptype).delete()
                if not deleted:
                    return _error('Esa nómina ya no existe.')
                return JsonResponse({'ok': True})

            if action in ('get_settings', 'save_settings', 'get_params', 'save_params'):
                if not request.user.has_perm('pos.settings_payroll'):
                    return _error('No tiene permiso para configurar la nómina.', 403)
                return getattr(self, action)(request)

            return _error('Acción no reconocida.')
        except ValueError as exc:
            return _error(str(exc))
        except Exception as exc:
            logger.exception('Error en el listado de liquidaciones')
            return _error(str(exc))

    @staticmethod
    def search(request):
        dian = _dian_counts() if modulo_activo(request, 'nomina_electronica') else None
        rows = []
        runs = PayrollRun.objects.annotate(n=Count('lines'), earned=Sum('lines__total_earned'), payable=Sum('lines__total_payable'))
        for run in runs:
            row = {'kind': 'run', 'id': run.id, 'label': run.label, 'period': run.period_key, 'period_type': run.period_type,
                   'status': {'id': run.status, 'name': run.get_status_display()}, 'employees': run.n,
                   'total_earned': float(run.earned or 0), 'total_payable': float(run.payable or 0),
                   'payment_date': run.payment_date.strftime('%d/%m/%Y') if run.payment_date else '',
                   'url': reverse('payroll_run', args=[run.id])}
            if dian is not None:
                row['dian'] = dian.get((run.year, run.month), {'total': 0, 'validated': 0, 'pending': 0})
            rows.append(row)
        # Nóminas anteriores a la liquidación por periodos: se siguen mostrando como históricas.
        legacy = (Payroll.objects.filter(run__isnull=True).values('period', 'period_type')
                  .annotate(n=Count('employee', distinct=True), earned=Sum('total_earned'), payable=Sum('total_payable')))
        for item in legacy:
            key = item['period'].strftime('%Y-%m')
            rows.append({'kind': 'legacy', 'id': None, 'label': f"{PERIOD_LABEL.get(item['period_type'], item['period_type'])} de {PayrollRun.MONTHS[item['period'].month - 1]} {item['period'].year}", 'period': key,
                         'period_type': item['period_type'], 'status': {'id': 'legacy', 'name': 'Histórica'}, 'employees': item['n'],
                         'total_earned': float(item['earned'] or 0), 'total_payable': float(item['payable'] or 0), 'payment_date': '',
                         'url': reverse('payroll_view', args=[key, item['period_type']])})
        rows.sort(key=lambda r: (r['period'], r['period_type']), reverse=True)
        return rows

    @staticmethod
    def get_settings(request):
        s = PayrollSetting.get()
        return JsonResponse({'frequency': s.frequency, 'social_security_mode': s.social_security_mode, 'arl_risk_class': s.arl_risk_class,
                             'exonerated': s.exonerated})

    @staticmethod
    def save_settings(request):
        s = PayrollSetting.get()
        frequency, mode = request.POST.get('frequency'), request.POST.get('social_security_mode')
        if frequency not in dict(PAYROLL_FREQUENCY) or mode not in dict(PAYROLL_SS_MODE):
            raise ValueError('Seleccione la periodicidad y la forma de descontar la seguridad social.')
        risk = _int(request.POST.get('arl_risk_class'), 'La clase de riesgo')
        if risk not in dict(ARL_RISK_CLASSES):
            raise ValueError('La clase de riesgo no es válida.')
        if frequency != s.frequency and PayrollRun.objects.filter(status='draft').exists():
            raise ValueError('Hay liquidaciones en borrador: ciérrelas o elimínelas antes de cambiar la periodicidad.')
        s.frequency, s.social_security_mode, s.arl_risk_class = frequency, mode, risk
        s.exonerated = request.POST.get('exonerated') == 'true'
        s.save()
        return JsonResponse({'ok': True})

    @staticmethod
    def get_params(request):
        params = engine.get_parameters(_int(request.POST.get('year'), 'El año'))
        return JsonResponse({k: (float(v) if isinstance(v, Decimal) else v) for k, v in params.items()})

    @staticmethod
    def save_params(request):
        year = _int(request.POST.get('year'), 'El año')
        wage, transport, hours = (concepts.to_decimal(request.POST.get(k)) for k in ('minimum_wage', 'transport_allowance', 'monthly_hours'))
        if not wage or wage <= 0 or transport is None or transport < 0 or not hours or hours <= 0:
            raise ValueError('Complete el salario mínimo, el auxilio de transporte y las horas del mes con valores válidos.')
        PayrollParameter.objects.update_or_create(year=year, defaults={'minimum_wage': wage, 'transport_allowance': transport, 'monthly_hours': hours})
        # Lo que está en borrador (liquidaciones y nóminas electrónicas) se recalcula con los nuevos valores.
        for line in Payroll.objects.filter(run__year=year, run__status='draft').select_related('employee', 'run'):
            engine.recalculate(line)
        for doc in ElectronicPayroll.objects.filter(year=year, status__in=('draft', 'rejected')).select_related('employee'):
            engine.recalculate(doc)
        return JsonResponse({'ok': True})

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        setting = PayrollSetting.get()
        today = timezone.localdate()
        year, month, ptype = suggest_period(today, setting)
        user = self.request.user
        context.update({
            'title': 'Nóminas', 'list_url': reverse_lazy('payroll_list'), 'module_name': MODULE_NAME, 'setting': setting,
            'can_add': user.has_perm('pos.add_payroll'), 'can_settings': user.has_perm('pos.settings_payroll'),
            'can_delete': user.has_perm('pos.delete_payroll'), 'can_reopen': user.has_perm('pos.close_payroll'),
            'run_year': year, 'run_month': month, 'run_type': ptype, 'run_years': range(today.year - 2, today.year + 1),
            'run_months': list(enumerate(PayrollRun.MONTHS, start=1)),
            'period_options': [(t, PERIOD_LABEL[t]) for t in setting.period_types],
            'frequencies': PAYROLL_FREQUENCY, 'ss_modes': PAYROLL_SS_MODE, 'arl_classes': ARL_RISK_CLASSES,
        })
        # Fin de cada periodo por mes (para proponer la fecha de pago en el diálogo de liquidar).
        ends = {f'{y}-{m}-{t}': period.period_bounds(y, m, t)[1].isoformat() for y in context['run_years'] for m in range(1, 13) for t in ('Q1', 'Q2', 'M')}
        context['period_ends_json'] = json.dumps(ends)
        context['existing_periods_json'] = json.dumps([f'{y}-{m}-{t}' for (y, m, t) in period.existing_periods()])
        context.update(electronic_panel_context(self.request))
        # Guía del flujo: qué falta antes de liquidar y qué avisos hay por temporada o plazo.
        context['readiness'] = guide.readiness(context['electronic_payroll'], today)
        context['reminders'] = guide.reminders(today, context['electronic_payroll'])
        return context


class PayrollCreateRedirectView(StrictPermissionMixin, TemplateView):
    """Dirección anterior para liquidar: ahora se hace desde el listado."""
    permission_required = ('pos.add_payroll',)

    def get(self, request, *args, **kwargs):
        return HttpResponseRedirect(reverse('payroll_list') + '?new=1')


# ======================================================================================================================
# UNA LIQUIDACIÓN (un periodo, todos los empleados)
# ======================================================================================================================
class PayrollRunView(StrictPermissionMixin, TemplateView):
    template_name = 'payroll/run.html'
    permission_required = ('pos.view_payroll',)

    def post(self, request, pk, *args, **kwargs):
        run = get_object_or_404(PayrollRun, pk=pk)
        action = request.POST.get('action')
        needed = {'recalculate': 'change_payroll', 'update': 'change_payroll', 'set_loans': 'change_payroll', 'add_employee': 'change_payroll', 'remove_line': 'change_payroll',
                  'close': 'close_payroll', 'reopen': 'close_payroll', 'delete': 'delete_payroll'}.get(action)
        if not needed:
            return _error('Acción no reconocida.')
        if not request.user.has_perm(f'pos.{needed}'):
            return _error('No tiene permiso para realizar esta acción.', 403)
        try:
            if action in ('recalculate', 'update', 'add_employee', 'remove_line') and not run.is_editable:
                raise ValueError('La liquidación está cerrada: reábrala para modificarla.')
            if action == 'recalculate':
                period.recalculate_run(run, reset_loans=request.POST.get('reset_loans') == 'true')
            elif action == 'set_loans':
                line = get_object_or_404(Payroll, pk=request.POST.get('line_id'), run=run)
                period.set_loans_amount(line, concepts.to_decimal(request.POST.get('amount'), Decimal('0')))
                line.refresh_from_db()
                summary = period.run_summary(run)
                loans = sum((c.amount for c in line.concepts.filter(description=period.LOANS_DESCRIPTION)), Decimal('0'))
                return JsonResponse({'ok': True, 'line': {'earned': float(line.total_earned), 'deductions': float(line.total_earned - line.total_payable),
                                                          'net': float(line.total_payable), 'loans': float(loans)},
                                     'summary': {'accruals': float(summary['accruals']), 'deductions': float(summary['deductions']), 'net': float(summary['net'])}})
            elif action == 'update':
                payment = request.POST.get('payment_date')
                run.payment_date = date.fromisoformat(payment) if payment else None
                run.notes = request.POST.get('notes', '').strip()[:250]
                run.save(update_fields=['payment_date', 'notes'])
            elif action == 'add_employee':
                employee = Employee.objects.get(pk=request.POST.get('employee_id'))
                if run.lines.filter(employee=employee).exists():
                    raise ValueError('Ese empleado ya está en la liquidación.')
                days = period.worked_days_in_period(employee, run.year, run.month, run.period_type)
                if days <= 0:
                    raise ValueError('Ese empleado no estuvo vinculado en este periodo.')
                period.add_line(run, employee, days)
            elif action == 'remove_line':
                run.lines.filter(pk=request.POST.get('id')).delete()
            elif action == 'close':
                period.close_run(run, request.user)
            elif action == 'reopen':
                period.reopen_run(run)
            elif action == 'delete':
                if run.status == 'closed' and not request.user.has_perm('pos.close_payroll'):
                    raise ValueError('Eliminar una liquidación cerrada exige además el permiso de liquidar/reabrir.')
                period.delete_run(run)
                return JsonResponse({'ok': True, 'redirect': reverse('payroll_list')})
            return JsonResponse({'ok': True})
        except Employee.DoesNotExist:
            return _error('El empleado no existe.')
        except ValueError as exc:
            return _error(str(exc))
        except Exception as exc:
            logger.exception('Error en la liquidación %s (%s)', pk, action)
            return _error(str(exc))

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        run = get_object_or_404(PayrollRun, pk=self.kwargs['pk'])
        lines = list(run.lines.select_related('employee').prefetch_related('concepts').order_by('employee__names'))
        rows = []
        for line in lines:
            novelties = [c for c in line.concepts.all() if not c.is_auto and c.description != period.LOANS_DESCRIPTION]
            loans = sum((c.amount for c in line.concepts.all() if c.description == period.LOANS_DESCRIPTION), Decimal('0'))
            deductions_total = line.total_earned - line.total_payable
            pending_rows, pending_total = period.line_pending(line) if run.is_editable else ([], Decimal('0'))
            rows.append({'line': line, 'deductions_total': deductions_total, 'loans': loans,
                         'other_deductions': deductions_total - line.social_security - loans,
                         'novelties': [engine.CATALOG[c.kind].get(c.code, {}).get('label', c.code) for c in novelties],
                         'pending_total': pending_total, 'pending_html': period.pending_description(pending_rows),
                         'due_total': sum((period.due_amount(t) for t in pending_rows), Decimal('0'))})
        present = {line.employee_id for line in lines}
        available = [e for e in Employee.objects.filter(is_active=True).order_by('names')
                     if e.pk not in present and period.worked_days_in_period(e, run.year, run.month, run.period_type) > 0
                     and e.contract_type in period.CONTRACT_TO_FACTUS]
        user = self.request.user
        electronic = modulo_activo(self.request, 'nomina_electronica') and user.has_perm('pos.view_electronicpayroll')
        context.update({
            'title': run.label, 'module_name': MODULE_NAME, 'list_url': reverse('payroll_list'), 'run': run, 'rows': rows,
            'retiring': [r['line'].employee for r in rows if r['line'].employee.retire_date and period.period_bounds(run.year, run.month, run.period_type)[0] <= r['line'].employee.retire_date <= period.period_bounds(run.year, run.month, run.period_type)[1]],
            'summary': period.run_summary(run), 'available_employees': available, 'problems': period.run_problems(run) if run.is_editable else [],
            'setting': PayrollSetting.get(), 'electronic_payroll': electronic,
            'month_status': period.month_status(run.year, run.month) if electronic else None,
            'dian_deadline': period.dian_deadline(run.year, run.month) if electronic else None,
            'can_change': user.has_perm('pos.change_payroll') and run.is_editable, 'can_close': user.has_perm('pos.close_payroll'),
            'can_delete': user.has_perm('pos.delete_payroll') and (run.is_editable or user.has_perm('pos.close_payroll')),
            'can_print': user.has_perm('pos.print_payroll'),
        })
        if run.is_editable:
            context['steps'] = guide.run_steps(run, context['problems'], rows)
        return context


# ======================================================================================================================
# UN EMPLEADO DENTRO DE LA LIQUIDACIÓN (días y novedades)
# ======================================================================================================================
class PayrollLineView(StrictPermissionMixin, TemplateView):
    template_name = 'payroll/line.html'
    permission_required = ('pos.view_payroll',)

    def get_line(self):
        return get_object_or_404(Payroll.objects.select_related('employee', 'run'), pk=self.kwargs['pk'], run__isnull=False)

    def post(self, request, pk, *args, **kwargs):
        line = self.get_line()
        action = request.POST.get('action')
        if action not in ('save_header', 'save_concept', 'delete_concept', 'suggest', 'recalculate'):
            return _error('Acción no reconocida.')
        if not request.user.has_perm('pos.change_payroll'):
            return _error('No tiene permiso para modificar la nómina.', 403)
        try:
            if not line.is_editable:
                raise ValueError('La liquidación está cerrada: reábrala para modificarla.')
            if action == 'save_header':
                days = _int(request.POST.get('days_worked') or 0, 'Los días')
                max_days = 15 if line.period_type in ('Q1', 'Q2') else 30
                if not 1 <= days <= max_days:
                    raise ValueError(f'Los días del periodo deben estar entre 1 y {max_days}.')
                line.days_worked = days
                line.save(update_fields=['days_worked'])
                engine.recalculate(line)
            elif action == 'save_concept':
                concepts.save_concept(line, request.POST)
            elif action == 'delete_concept':
                concepts.delete_concept(line, request.POST.get('id'))
            elif action == 'suggest':
                return JsonResponse(concepts.suggestion(line, request.POST))
            else:
                engine.recalculate(line)
            return JsonResponse({'ok': True})
        except ValueError as exc:
            return _error(str(exc))
        except Exception as exc:
            logger.exception('Error en la línea de nómina %s (%s)', pk, action)
            return _error(str(exc))

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        line = self.get_line()
        setting = PayrollSetting.get()
        params = engine.get_parameters(line.year)
        user = self.request.user
        context.update({
            'title': f'{line.employee.names} · {line.run.label}', 'module_name': MODULE_NAME, 'list_url': reverse('payroll_run', args=[line.run_id]),
            'line': line, 'run': line.run, 'setting': setting, 'deductions_total': line.total_earned - line.total_payable, 'params': params, 'costs': period.employer_costs(line, params, setting),
            'catalog_json': json.dumps(engine.catalog_for_ui(), ensure_ascii=False),
            'hour_percent_json': json.dumps({k: float(v) for k, v in engine.HOUR_PERCENT.items()}),
            'notices': engine.warnings(line), 'max_days': 15 if line.period_type in ('Q1', 'Q2') else 30,
            'can_change': user.has_perm('pos.change_payroll') and line.is_editable, 'can_print': user.has_perm('pos.print_payroll'),
        })
        rows = concepts.concept_rows(line)
        context['accruals'], context['deductions'] = rows['accrual'], rows['deduction']
        context['concepts_json'] = json.dumps(rows['accrual'] + rows['deduction'], default=float, ensure_ascii=False)
        context['is_last_ss'] = setting.social_security_mode == 'last' and line.period_type in ('Q1', 'Q2')
        return context


# ======================================================================================================================
# GRILLA DE NOVEDADES (empleados × conceptos)
# ======================================================================================================================
class PayrollGridView(StrictPermissionMixin, TemplateView):
    template_name = 'payroll/grid.html'
    permission_required = ('pos.view_payroll',)

    def post(self, request, pk, *args, **kwargs):
        run = get_object_or_404(PayrollRun, pk=pk)
        action = request.POST.get('action')
        if action not in ('save_cell', 'previous_summary', 'copy_previous'):
            return _error('Acción no reconocida.')
        if action != 'previous_summary' and not request.user.has_perm('pos.change_payroll'):
            return _error('No tiene permiso para modificar la nómina.', 403)
        try:
            if action == 'previous_summary':
                return JsonResponse(grid.previous_summary(run))
            if action == 'copy_previous':
                copied, skipped = grid.copy_previous(run, request.POST.getlist('keys[]') or request.POST.getlist('keys'))
                return JsonResponse({'ok': True, 'copied': copied, 'skipped': skipped})
            line = get_object_or_404(Payroll, pk=request.POST.get('line_id'), run=run)
            grid.set_cell(line, request.POST.get('key'), request.POST.get('value'))
            line.refresh_from_db()
            info = grid.cell(line, grid.COLUMN_BY_KEY[request.POST.get('key')])
            summary = period.run_summary(run)
            return JsonResponse({'ok': True, 'cell': {'value': float(info['value']), 'editable': info['editable']},
                                 'line': {'earned': float(line.total_earned), 'deductions': float(line.total_earned - line.total_payable), 'net': float(line.total_payable)},
                                 'summary': {'accruals': float(summary['accruals']), 'deductions': float(summary['deductions']), 'net': float(summary['net'])}})
        except ValueError as exc:
            return _error(str(exc))
        except Exception as exc:
            logger.exception('Error en la grilla de novedades %s (%s)', pk, action)
            return _error(str(exc))

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        run = get_object_or_404(PayrollRun, pk=self.kwargs['pk'])
        groups = {}
        for col in grid.COLUMNS:
            groups.setdefault(col['group'], []).append(col)
        user = self.request.user
        context.update({
            'title': f'Grilla de novedades · {run.label}', 'module_name': MODULE_NAME, 'list_url': reverse('payroll_run', args=[run.pk]), 'run': run,
            'columns': grid.COLUMNS, 'groups': groups, 'rows': grid.grid_rows(run), 'summary': period.run_summary(run),
            'default_keys_json': json.dumps([c['key'] for c in grid.COLUMNS if c['default']]),
            'can_change': user.has_perm('pos.change_payroll') and run.is_editable,
        })
        return context


# ======================================================================================================================
# AUSENCIAS CON RANGO DE FECHAS (vacaciones, licencias, incapacidades)
# ======================================================================================================================
class PayrollLeavesView(StrictPermissionMixin, TemplateView):
    template_name = 'payroll/leaves.html'
    permission_required = ('pos.view_payroll',)

    def post(self, request, *args, **kwargs):
        action = request.POST.get('action')
        if action not in ('preview', 'add', 'delete'):
            return _error('Acción no reconocida.')
        if action != 'preview' and not request.user.has_perm('pos.change_payroll'):
            return _error('No tiene permiso para modificar la nómina.', 403)
        try:
            if action == 'delete':
                leaves.delete_leave(get_object_or_404(EmployeeLeave, pk=request.POST.get('id')))
                return JsonResponse({'ok': True})
            try:
                start, end = date.fromisoformat(request.POST.get('start_date', '')), date.fromisoformat(request.POST.get('end_date', ''))
            except ValueError:
                raise ValueError('Indique las fechas desde y hasta.')
            if end < start:
                raise ValueError('La fecha final no puede ser anterior a la inicial.')
            if action == 'preview':
                return JsonResponse({'rows': leaves.split_preview(start, end)})
            employee = get_object_or_404(Employee, pk=request.POST.get('employee_id'))
            leave, closed = leaves.add_leave(employee, request.POST.get('kind'), start, end, request.POST.get('note', ''), request.user)
            return JsonResponse({'ok': True, 'closed': closed})
        except ValueError as exc:
            return _error(str(exc))
        except Exception as exc:
            logger.exception('Error en las ausencias (%s)', action)
            return _error(str(exc))

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        rows = []
        for leave in EmployeeLeave.objects.select_related('employee')[:300]:
            rows.append({'leave': leave, 'days': leaves.total_days(leave), 'closed': leaves.closed_periods_touched(leave)})
        context.update({
            'title': 'Ausencias', 'module_name': MODULE_NAME, 'list_url': reverse('payroll_list'), 'rows': rows,
            'employees': Employee.objects.filter(is_active=True).order_by('names'), 'kinds': EmployeeLeave.KINDS,
            'can_change': self.request.user.has_perm('pos.change_payroll'),
        })
        return context


# ======================================================================================================================
# PRESTACIONES SOCIALES: prima, cesantías e intereses
# ======================================================================================================================
BENEFIT_STATE = {'pending': 'Sin aplicar', 'draft': 'En la liquidación (borrador)', 'paid': 'Pagada', 'consigned': 'Consignada al fondo'}


def _benefit_row(b):
    return {'id': b.id, 'employee': b.employee.names, 'dni': b.employee.dni, 'fund': b.employee.cesantias_fund, 'kind': b.kind, 'kind_name': b.get_kind_display(),
            'start': b.start_date.strftime('%d/%m/%Y'), 'end': b.end_date.strftime('%d/%m/%Y'), 'days': float(b.days), 'base_salary': float(b.base_salary),
            'variable': float(b.variable_average), 'transport': float(b.transport), 'base_total': float(b.base_total), 'amount': float(b.amount),
            'state': b.state, 'state_name': BENEFIT_STATE[b.state], 'run': b.run.label if b.run_id else '', 'run_id': b.run_id,
            'consigned_on': b.consigned_on.strftime('%d/%m/%Y') if b.consigned_on else '', 'note': b.note, 'contract_end': b.contract_end,
            'editable': b.state in ('pending', 'draft')}


def _benefit_queryset(kind, year, semester):
    kinds = ['prima'] if kind == 'prima' else ['cesantias', 'intereses']
    return EmployeeBenefit.objects.filter(kind__in=kinds, year=year, semester=semester if kind == 'prima' else 0).select_related('employee', 'run')


class PayrollBenefitsView(StrictPermissionMixin, TemplateView):
    template_name = 'payroll/benefits.html'
    permission_required = ('pos.view_payroll',)

    def post(self, request, *args, **kwargs):
        action = request.POST.get('action')
        if action not in ('list', 'calculate', 'update_amount', 'apply', 'unapply', 'consign'):
            return _error('Acción no reconocida.')
        if action != 'list' and not request.user.has_perm('pos.benefits_payroll'):
            return _error('No tiene permiso para liquidar prestaciones.', 403)
        try:
            kind = request.POST.get('kind', 'prima')
            if action in ('list', 'calculate'):
                year = _int(request.POST.get('year'), 'El año')
                semester = _int(request.POST.get('semester') or 0, 'El semestre')
                if action == 'list':
                    return JsonResponse({'rows': [_benefit_row(b) for b in _benefit_queryset(kind, year, semester)]})
                return self.calculate(request, kind, year, semester)
            ids = request.POST.getlist('ids[]') or request.POST.getlist('ids')
            rows = list(EmployeeBenefit.objects.filter(pk__in=ids).select_related('employee', 'run'))
            if action == 'update_amount':
                b = get_object_or_404(EmployeeBenefit, pk=request.POST.get('id'))
                if b.state not in ('pending', 'draft'):
                    raise ValueError('Esta prestación ya se pagó o consignó: no se puede modificar.')
                amount = concepts.to_decimal(request.POST.get('amount'))
                if amount is None or amount < 0:
                    raise ValueError('Indique un valor válido.')
                b.amount = engine.money(amount)
                b.save(update_fields=['amount', 'updated_at'])
                if b.run_id:
                    benefits.apply_to_run(b, b.run)
                return JsonResponse({'ok': True})
            if action == 'apply':
                run = get_object_or_404(PayrollRun, pk=request.POST.get('run_id'))
                done, errors = 0, []
                for b in rows:
                    if b.kind == 'cesantias' and request.POST.get('direct') != 'true':
                        errors.append(f'{b.employee.names}: las cesantías se consignan al fondo; para pagarlas directamente confirme «pago directo».')
                        continue
                    try:
                        benefits.apply_to_run(b, run)
                        done += 1
                    except ValueError as exc:
                        errors.append(f'{b.employee.names}: {exc}')
                return JsonResponse({'ok': True, 'applied': done, 'errors': errors})
            if action == 'unapply':
                errors = []
                for b in rows:
                    try:
                        benefits.unapply(b)
                    except ValueError as exc:
                        errors.append(f'{b.employee.names}: {exc}')
                return JsonResponse({'ok': True, 'errors': errors})
            if action == 'consign':
                day = date.fromisoformat(request.POST.get('date', ''))
                benefits.mark_consigned(rows, day)
                return JsonResponse({'ok': True})
        except ValueError as exc:
            return _error(str(exc))
        except Exception as exc:
            logger.exception('Error en prestaciones (%s)', action)
            return _error(str(exc))

    @staticmethod
    def calculate(request, kind, year, semester):
        if kind not in ('prima', 'cesantias') or (kind == 'prima' and semester not in (1, 2)):
            raise ValueError('Seleccione la prestación y el semestre.')
        start, end = benefits.semester_bounds(year, semester) if kind == 'prima' else benefits.year_bounds(year)
        notes, saved = [], 0
        employees = Employee.objects.filter(start_date__lte=end).exclude(retire_date__lt=start).order_by('names')
        for employee in employees:
            if employee.contract_type not in period.CONTRACT_TO_FACTUS:
                continue
            if not employee.is_active and not (employee.retire_date and employee.retire_date >= start):
                continue
            try:
                rows, data = benefits.liquidate_period(employee, kind, year, semester, request.user)
                saved += len(rows)
                if not rows and data['notes']:
                    notes.append(f'{employee.names}: ' + ' '.join(data['notes']))
            except benefits.BenefitError as exc:
                notes.append(str(exc))
        return JsonResponse({'rows': [_benefit_row(b) for b in _benefit_queryset(kind, year, semester)], 'notes': notes, 'saved': saved})

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        today = timezone.localdate()
        user = self.request.user
        # Por defecto: la prestación que toca según la fecha.
        semester = 1 if today.month <= 6 else 2
        context.update({
            'title': 'Prestaciones sociales', 'module_name': MODULE_NAME, 'list_url': reverse('payroll_list'),
            'year': today.year, 'years': range(today.year - 2, today.year + 1), 'semester': semester,
            'draft_runs': PayrollRun.objects.filter(status='draft').order_by('-year', '-month', 'period_type'),
            'can_change': user.has_perm('pos.benefits_payroll'),
        })
        return context


class PayrollBenefitsExportView(StrictPermissionMixin, TemplateView):
    """Descarga (CSV, abre en Excel) de la prima o de las cesantías con sus intereses: sirve para consignar al fondo."""
    permission_required = ('pos.view_payroll',)

    def get(self, request, *args, **kwargs):
        kind = request.GET.get('kind', 'cesantias')
        year, semester = int(request.GET.get('year', timezone.localdate().year)), int(request.GET.get('semester', 0) or 0)
        response = HttpResponse(content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = f'attachment; filename="{kind}_{year}{f"_s{semester}" if kind == "prima" else ""}.csv"'
        response.write('\ufeff')   # para que Excel reconozca los acentos
        writer = csv.writer(response, delimiter=';')
        writer.writerow(['Documento', 'Empleado', 'Fondo de cesantías', 'Desde', 'Hasta', 'Días', 'Salario base', 'Promedio variable', 'Auxilio de transporte',
                         'Base total', 'Valor', 'Estado'] if kind == 'prima' else
                        ['Documento', 'Empleado', 'Fondo de cesantías', 'Desde', 'Hasta', 'Días', 'Base total', 'Cesantías', 'Intereses (12 %)', 'Estado'])
        rows = list(_benefit_queryset(kind, year, semester))
        if kind == 'prima':
            for b in rows:
                writer.writerow([b.employee.dni, b.employee.names, b.employee.cesantias_fund, b.start_date, b.end_date, b.days, b.base_salary, b.variable_average,
                                 b.transport, b.base_total, b.amount, BENEFIT_STATE[b.state]])
        else:
            by_employee = {}
            for b in rows:
                by_employee.setdefault(b.employee_id, {})[b.kind] = b
            for data in by_employee.values():
                c = data.get('cesantias') or data.get('intereses')
                writer.writerow([c.employee.dni, c.employee.names, c.employee.cesantias_fund, c.start_date, c.end_date, c.days, c.base_total,
                                 data['cesantias'].amount if 'cesantias' in data else 0, data['intereses'].amount if 'intereses' in data else 0, BENEFIT_STATE[c.state]])
        return response


# ======================================================================================================================
# LIQUIDACIÓN DE CONTRATO (retiro de un empleado)
# ======================================================================================================================
class PayrollSettlementView(StrictPermissionMixin, TemplateView):
    template_name = 'payroll/settlement.html'
    permission_required = ('pos.view_payroll',)

    def post(self, request, pk, *args, **kwargs):
        employee = get_object_or_404(Employee, pk=pk)
        if request.POST.get('action') != 'apply':
            return _error('Acción no reconocida.')
        if not request.user.has_perm('pos.benefits_payroll'):
            return _error('No tiene permiso para liquidar contratos.', 403)
        try:
            run = get_object_or_404(PayrollRun, pk=request.POST.get('run_id'))
            overrides = json.loads(request.POST.get('overrides', '{}'))
            applied = benefits.apply_settlement(employee, run, {k: {'days': v.get('days'), 'amount': v.get('amount')} for k, v in overrides.items()}, request.user)
            return JsonResponse({'ok': True, 'applied': len(applied), 'url': reverse('payroll_line', args=[Payroll.objects.get(run=run, employee=employee).pk])})
        except (ValueError, Payroll.DoesNotExist) as exc:
            return _error(str(exc) if not isinstance(exc, Payroll.DoesNotExist) else 'El empleado no está en esa liquidación.')
        except Exception as exc:
            logger.exception('Error en la liquidación de contrato del empleado %s', pk)
            return _error(str(exc))

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        employee = get_object_or_404(Employee, pk=self.kwargs['pk'])
        error, preview = '', None
        try:
            preview = benefits.settlement_preview(employee)
        except ValueError as exc:
            error = str(exc)
        runs = []
        if preview:
            for run in PayrollRun.objects.filter(status='draft', lines__employee=employee).distinct().order_by('-year', '-month', 'period_type'):
                start, end = period.period_bounds(run.year, run.month, run.period_type)
                runs.append({'run': run, 'contains_retire': start <= preview['retire'] <= end})
        context.update({
            'title': f'Liquidación de contrato · {employee.names}', 'module_name': MODULE_NAME, 'list_url': reverse('payroll_list'),
            'employee': employee, 'preview': preview, 'error': error, 'runs': runs,
            'can_change': self.request.user.has_perm('pos.benefits_payroll'),
        })
        return context


# ======================================================================================================================
# DESPRENDIBLES DE PAGO (para imprimir)
# ======================================================================================================================
class PayrollSlipView(StrictPermissionMixin, TemplateView):
    template_name = 'payroll/slip.html'
    permission_required = ('pos.print_payroll',)

    def get_context_data(self, **kwargs):
        from core.pos.models import Company

        context = super().get_context_data(**kwargs)
        if self.kwargs['scope'] == 'run':
            run = get_object_or_404(PayrollRun, pk=self.kwargs['pk'])
            lines = list(run.lines.select_related('employee').order_by('employee__names'))
        else:
            line = get_object_or_404(Payroll.objects.select_related('employee', 'run'), pk=self.kwargs['pk'], run__isnull=False)
            run, lines = line.run, [line]
        slips = []
        for line in lines:
            rows = concepts.concept_rows(line)
            slips.append({'line': line, 'accruals': rows['accrual'], 'deductions': rows['deduction'], 'deductions_total': line.total_earned - line.total_payable})
        context.update({'run': run, 'slips': slips, 'company': Company.objects.first(), 'title': f'Desprendibles · {run.label}', 'module_name': MODULE_NAME})
        return context


# ======================================================================================================================
# NÓMINAS ANTERIORES (histórico)
# ======================================================================================================================
class PayrollDetailView(GroupPermissionMixin, TemplateView):
    template_name = 'payroll/detail.html'
    permission_required = 'view_payroll'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        key, period_type = self.kwargs['period'], self.kwargs['period_type']
        context['title'] = 'Detalle de Nómina (histórica)'
        context['period'] = key
        context['period_type'] = period_type
        context['payrolls'] = Payroll.objects.filter(run__isnull=True, period__startswith=key, period_type=period_type).select_related('employee')
        context['module_name'] = MODULE_NAME
        context['list_url'] = reverse('payroll_list')
        return context
