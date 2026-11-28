import json
import logging
from datetime import date
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.http import HttpResponse, HttpResponseRedirect, JsonResponse
from django.urls import reverse
from django.utils import timezone
from django.views import View
from django.views.generic import TemplateView

from core.pos import payroll_concepts as concepts
from core.pos import payroll_electronic as engine
from core.pos import payroll_period as period
from core.pos.choices import PAYROLL_PERIOD_CODES
from core.pos import payroll_service as service
from core.pos.models import ElectronicPayroll
from core.security.mixins import StrictPermissionMixin
from core.tenants.estado import modulo_activo
from core.services import factus

__all__ = ['ElectronicPayrollListView', 'ElectronicPayrollDetailView', 'ElectronicPayrollDownloadView', 'electronic_panel_context']

MODULE_NAME = 'Nóminas'
logger = logging.getLogger(__name__)

MONTHS = ['Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio', 'Julio', 'Agosto', 'Septiembre', 'Octubre', 'Noviembre', 'Diciembre']


def _error(message, status=200, **extra):
    return JsonResponse({'error': message, **extra}, status=status)


def _decimal(value, default=None):
    text = str(value if value is not None else '').strip().replace(',', '.')
    if text == '':
        return default
    try:
        return Decimal(text)
    except InvalidOperation:
        raise ValueError(f'«{value}» no es un número válido.')


def _period(request):
    try:
        year, month = int(request.POST.get('year')), int(request.POST.get('month'))
    except (TypeError, ValueError):
        raise ValueError('Indique el año y el mes.')
    if not (2020 <= year <= 2100 and 1 <= month <= 12):
        raise ValueError('El año o el mes no son válidos.')
    return year, month


def electronic_panel_context(request):
    """Datos de la pestaña «Envío a la DIAN» que se muestra dentro de la pantalla de Nóminas (vacío si no aplica)."""
    if not (modulo_activo(request, 'nomina_electronica') and request.user.has_perm('pos.view_electronicpayroll')):
        return {'electronic_payroll': False}
    today = timezone.localdate()
    # Por defecto, el mes anterior (la nómina se envía una vez cerrado el mes).
    year, month = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
    return {
        'electronic_payroll': True, 'epayroll_url': reverse('epayroll_list'), 'epayroll_year': year, 'epayroll_month': month,
        'epayroll_years': range(today.year - 2, today.year + 1), 'epayroll_months': list(enumerate(MONTHS, start=1)),
        'epayroll_can_add': request.user.has_perm('pos.add_electronicpayroll'),
        'epayroll_can_send': request.user.has_perm('pos.send_electronicpayroll'),
    }


# ----------------------------------------------------------------------------------------------------------------------
# Listado y generación del mes
# ----------------------------------------------------------------------------------------------------------------------
class ElectronicPayrollListView(StrictPermissionMixin, TemplateView):
    template_name = 'electronic_payroll/list.html'
    permission_required = ('pos.view_electronicpayroll',)

    def post(self, request, *args, **kwargs):
        action = request.POST.get('action')
        try:
            if action == 'search':
                year, month = _period(request)
                rows = ElectronicPayroll.objects.filter(year=year, month=month).select_related('employee').order_by('employee__names', '-id')
                return JsonResponse([r.toJSON() for r in rows], safe=False)

            if action == 'generate':
                if not request.user.has_perm('pos.add_electronicpayroll'):
                    return _error('No tiene permiso para generar nóminas electrónicas.', 403)
                return self.generate(request)

            if action == 'month_info':
                year, month = _period(request)
                return JsonResponse(self.month_info(year, month))

            if action == 'preflight':
                year, month = _period(request)
                return JsonResponse(self.preflight(year, month), safe=False)

            return _error('Acción no reconocida.')
        except ValueError as exc:
            return _error(str(exc))
        except Exception as exc:
            logger.exception('Error en el listado de nómina electrónica')
            return _error(str(exc))

    @staticmethod
    def generate(request):
        """Crea los documentos del mes desde las liquidaciones cerradas (una sola captura de los datos)."""
        year, month = _period(request)
        created, existing, skipped = period.generate_electronic(year, month)
        return JsonResponse({'created': created, 'existing': existing, 'skipped': skipped})

    @staticmethod
    def month_info(year, month):
        """Estado del mes para la pestaña: liquidaciones cerradas, plazo de la DIAN y ambiente al que se enviará."""
        status = period.month_status(year, month)
        deadline = period.dian_deadline(year, month)
        today = timezone.localdate()
        return {
            'complete': status['complete'], 'missing': status['missing'],
            'deadline': deadline.strftime('%d/%m/%Y'), 'days_left': (deadline - today).days,
            'environment': factus.payroll_environment(),
        }

    @staticmethod
    def preflight(year, month):
        """Revisión previa al envío de todo el mes: por documento, qué impide enviarlo y si concilia con la liquidación."""
        out = []
        for doc in ElectronicPayroll.objects.filter(year=year, month=month).exclude(status='deleted').select_related('employee').order_by('employee__names'):
            if not doc.is_editable:
                continue
            engine.recalculate(doc)
            problems = engine.validate_for_send(doc)
            rec = period.reconcile(doc)
            warnings = [] if rec is None or abs(rec['diff']) <= 5 else [f"El neto (${doc.net_balance:,.0f}) difiere de lo liquidado (${rec['local']:,.0f}) en ${rec['diff']:,.0f}."]
            out.append({'id': doc.id, 'employee': doc.employee.names, 'ok': not problems, 'problems': problems, 'warnings': warnings,
                        'net': float(doc.net_balance)})
        return out

    def get(self, request, *args, **kwargs):
        # La pantalla vive dentro de «Nóminas» (pestaña «Envío a la DIAN»); esta dirección solo atiende las acciones.
        return HttpResponseRedirect(reverse('payroll_list') + '#dian')


# ----------------------------------------------------------------------------------------------------------------------
# Detalle de un documento
# ----------------------------------------------------------------------------------------------------------------------
class ElectronicPayrollDetailView(StrictPermissionMixin, TemplateView):
    template_name = 'electronic_payroll/detail.html'
    permission_required = ('pos.view_electronicpayroll',)

    def get_payroll(self):
        return ElectronicPayroll.objects.select_related('employee', 'employee__municipality').get(pk=self.kwargs['pk'])

    # -- acciones ------------------------------------------------------------------------------------------------
    def post(self, request, *args, **kwargs):
        action = request.POST.get('action')
        try:
            payroll = self.get_payroll()
        except ElectronicPayroll.DoesNotExist:
            return _error('La nómina no existe.', 404)
        handler = {
            'save_header': ('pos.change_electronicpayroll', self.save_header),
            'save_concept': ('pos.change_electronicpayroll', self.save_concept),
            'delete_concept': ('pos.change_electronicpayroll', self.delete_concept),
            'suggest': ('pos.change_electronicpayroll', self.suggest),
            'recalculate': ('pos.change_electronicpayroll', self.recalculate),
            'rebuild': ('pos.change_electronicpayroll', self.rebuild),
            'send': ('pos.send_electronicpayroll', self.send),
            'delete_draft': ('pos.delete_electronicpayroll', self.delete_draft),
            'adjust': ('pos.adjust_electronicpayroll', self.adjust),
        }.get(action)
        if not handler:
            return _error('Acción no reconocida.')
        permission, func = handler
        if not request.user.has_perm(permission):
            return _error('No tiene permiso para realizar esta acción.', 403)
        try:
            return func(request, payroll)
        except ValueError as exc:
            return _error(str(exc))
        except Exception as exc:
            logger.exception('Error en la nómina electrónica %s (%s)', payroll.pk, action)
            return _error(str(exc))

    @staticmethod
    def _require_editable(payroll):
        if not payroll.is_editable:
            raise ValueError('Esta nómina ya fue validada o eliminada: no se puede modificar.')

    def save_header(self, request, payroll):
        self._require_editable(payroll)
        days = int(request.POST.get('days_worked') or 0)
        period_code = request.POST.get('period_code', payroll.period_code)
        if period_code not in dict(PAYROLL_PERIOD_CODES):
            raise ValueError('La periodicidad no es válida.')
        dates = []
        for raw in request.POST.get('payment_dates', '').replace(';', ',').replace('\n', ',').split(','):
            raw = raw.strip()
            if raw:
                try:
                    dates.append(date.fromisoformat(raw).isoformat())
                except ValueError:
                    raise ValueError(f'La fecha de pago «{raw}» no es válida (use AAAA-MM-DD).')
        payroll.days_worked, payroll.period_code = days, period_code
        payroll.payment_dates = sorted(dict.fromkeys(dates))
        payroll.observation = request.POST.get('observation', '').strip()[:250]
        payroll.save()
        engine.recalculate(payroll)
        return JsonResponse({'ok': True})

    def save_concept(self, request, payroll):
        self._require_editable(payroll)
        concepts.save_concept(payroll, request.POST)
        return JsonResponse({'ok': True})

    def delete_concept(self, request, payroll):
        self._require_editable(payroll)
        concepts.delete_concept(payroll, request.POST.get('id'))
        return JsonResponse({'ok': True})

    def suggest(self, request, payroll):
        return JsonResponse(concepts.suggestion(payroll, request.POST))

    def recalculate(self, request, payroll):
        self._require_editable(payroll)
        engine.recalculate(payroll)
        return JsonResponse({'ok': True})

    def rebuild(self, request, payroll):
        """Rehace el documento desde las liquidaciones cerradas del mes (descarta lo digitado a mano aquí)."""
        self._require_editable(payroll)
        period.rebuild_electronic(payroll)
        return JsonResponse({'ok': True})

    # -- envío a la DIAN (la lógica vive en core/pos/payroll_service.py) ---------------------------------------------
    def send(self, request, payroll):
        self._require_editable(payroll)
        result = service.send(payroll)
        return _error(result['error'], problems=result.get('problems', [])) if 'error' in result else JsonResponse(result)

    def delete_draft(self, request, payroll):
        result = service.discard_draft(payroll)
        return _error(result['error']) if 'error' in result else JsonResponse({'ok': True, 'redirect': reverse('payroll_list') + '#dian'})

    def adjust(self, request, payroll):
        result = service.adjust(payroll)
        return _error(result['error']) if 'error' in result else JsonResponse(result)

    # -- pantalla ------------------------------------------------------------------------------------------------
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        payroll = self.get_payroll()
        concepts = list(payroll.concepts.all())
        problems = engine.validate_for_send(payroll) if payroll.is_editable else []
        preview = ''
        if payroll.is_editable and not payroll.employee.electronic_payroll_problems():
            try:
                preview = json.dumps(engine.build_payload(payroll), ensure_ascii=False, indent=2)
            except Exception:   # la vista previa nunca debe impedir abrir la pantalla
                logger.debug('No se pudo armar la vista previa de la nómina %s', payroll.pk, exc_info=True)
        else:
            preview = json.dumps(payroll.request_payload, ensure_ascii=False, indent=2) if payroll.request_payload else ''

        def rows(kind):
            catalog = engine.CATALOG[kind]
            out = []
            for c in concepts:
                if c.kind != kind:
                    continue
                spec = catalog.get(c.code, {})
                out.append({'id': c.id, 'kind': kind, 'code': c.code, 'label': spec.get('label', c.code),
                            'type': (spec.get('types') or {}).get(c.type_code, ''), 'type_code': c.type_code, 'description': c.description,
                            'quantity': c.quantity, 'percentage': c.percentage, 'amount': c.amount, 'is_auto': c.is_auto,
                            'start': engine.local(c.start_date).strftime('%Y-%m-%dT%H:%M') if c.start_date else '',
                            'end': engine.local(c.end_date).strftime('%Y-%m-%dT%H:%M') if c.end_date else ''})
            return out

        params = engine.get_parameters(payroll.year)
        context.update({
            'title': f'Nómina electrónica · {payroll.employee.names}', 'module_name': MODULE_NAME, 'list_url': reverse('payroll_list') + '#dian',
            'reconcile': period.reconcile(payroll) if payroll.is_editable else None,
            'payroll': payroll, 'accruals': rows('accrual'), 'deductions': rows('deduction'), 'problems': problems,
            'notices': engine.warnings(payroll) if payroll.is_editable else [],
            'preview': preview, 'params': params, 'period_label': f'{MONTHS[payroll.month - 1]} {payroll.year}',
            'period_codes': PAYROLL_PERIOD_CODES[:2], 'payment_dates_text': ', '.join(payroll.payment_dates),
            'catalog_json': json.dumps(engine.catalog_for_ui(), ensure_ascii=False),
            'concepts_json': json.dumps(rows('accrual') + rows('deduction'), default=float, ensure_ascii=False),
            'hour_percent_json': json.dumps({k: float(v) for k, v in engine.HOUR_PERCENT.items()}),
            'can_change': self.request.user.has_perm('pos.change_electronicpayroll') and payroll.is_editable,
            'can_send': self.request.user.has_perm('pos.send_electronicpayroll') and payroll.is_editable,
            'can_delete': self.request.user.has_perm('pos.delete_electronicpayroll') and payroll.is_editable,
            'can_adjust': self.request.user.has_perm('pos.adjust_electronicpayroll') and payroll.status == 'validated',
            'can_download': self.request.user.has_perm('pos.download_electronicpayroll') and payroll.status in ('validated', 'deleted') and bool(payroll.number),
        })
        return context


# ----------------------------------------------------------------------------------------------------------------------
# Descarga del PDF / XML
# ----------------------------------------------------------------------------------------------------------------------
class ElectronicPayrollDownloadView(StrictPermissionMixin, View):
    permission_required = ('pos.download_electronicpayroll',)

    def get(self, request, pk, kind):
        if kind not in ('pdf', 'xml'):
            return HttpResponse('Formato no válido', status=400)
        try:
            payroll = ElectronicPayroll.objects.select_related('employee').get(pk=pk)
        except ElectronicPayroll.DoesNotExist:
            return HttpResponse('La nómina no existe', status=404)
        if not payroll.number:
            return HttpResponse('Esta nómina aún no fue validada por la DIAN', status=400)
        content = factus.download_payroll_file(payroll.number, kind)
        if isinstance(content, dict):
            return HttpResponse(content.get('error', 'No fue posible descargar el archivo'), status=502)
        response = HttpResponse(content, content_type='application/pdf' if kind == 'pdf' else 'application/xml')
        response['Content-Disposition'] = f'inline; filename="nomina_{payroll.number}.{kind}"' if kind == 'pdf' else f'attachment; filename="nomina_{payroll.number}.{kind}"'
        return response
