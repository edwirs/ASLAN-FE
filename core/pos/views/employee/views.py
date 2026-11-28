import json
import logging
from datetime import date
from decimal import Decimal

from django.http import HttpResponse
from django.urls import reverse_lazy
from django.shortcuts import get_object_or_404
from django.http import JsonResponse
from django.views.generic import DeleteView, CreateView, UpdateView, TemplateView

from core.pos.forms import EmployeeForm
from core.pos import payroll_concepts as concepts
from core.pos import salary_history
from core.pos.models import Employee
from core.security.mixins import GroupPermissionMixin, StrictPermissionMixin
from core.tenants.estado import modulo_activo

MODULE_NAME = 'Empleados'


class EmployeeListView(GroupPermissionMixin, TemplateView):
    template_name = 'employee/list.html'
    permission_required = 'view_employee'

    def post(self, request, *args, **kwargs):
        data = {}
        action = request.POST['action']
        try:
            if action == 'search':
                items = []
                electronic = modulo_activo(request, 'nomina_electronica')
                for i in Employee.objects.select_related('municipality'):
                    salary_history.sync_current(i)   # un cambio con fecha futura pasa a regir cuando llega su día
                    item = i.toJSON()
                    if electronic:   # ¿tiene lo que pide la DIAN para nómina electrónica?
                        item['electronic_problems'] = i.electronic_payroll_problems()
                    items.append(item)
                return HttpResponse(json.dumps(items), content_type='application/json')
            else:
                data['error'] = 'No ha seleccionado ninguna opción'
        except Exception as e:
            data['error'] = str(e)
        return HttpResponse(json.dumps(data), content_type='application/json')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['title'] = 'Listado de Empleados'
        context['electronic_payroll'] = modulo_activo(self.request, 'nomina_electronica')
        context['list_url'] = reverse_lazy('employee_list')
        context['create_url'] = reverse_lazy('employee_create')
        context['module_name'] = MODULE_NAME
        return context

class ElectronicPayrollFormMixin:
    """Si la empresa tiene la nómina electrónica, el formulario pide los datos que exige la DIAN."""

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['electronic'] = modulo_activo(self.request, 'nomina_electronica')
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['electronic_payroll'] = modulo_activo(self.request, 'nomina_electronica')
        return context


class EmployeeCreateView(ElectronicPayrollFormMixin, GroupPermissionMixin, CreateView):
    template_name = 'employee/create.html'
    model = Employee
    form_class = EmployeeForm
    success_url = reverse_lazy('employee_list')
    permission_required = 'add_employee'

    def post(self, request, *args, **kwargs):
        data = {}
        action = request.POST['action']
        try:
            if action == 'add':
                data = self.get_form().save()
            else:
                data['error'] = 'No ha seleccionado ninguna opción'
        except Exception as e:
            data['error'] = str(e)
        return HttpResponse(json.dumps(data), content_type='application/json')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['title'] = 'Nuevo registro de un empleado'
        context['list_url'] = self.success_url
        context['action'] = 'add'
        context['module_name'] = MODULE_NAME
        return context

class EmployeeUpdateView(ElectronicPayrollFormMixin, GroupPermissionMixin, UpdateView):
    template_name = 'employee/create.html'
    model = Employee
    form_class = EmployeeForm
    success_url = reverse_lazy('employee_list')
    permission_required = 'change_employee'

    def dispatch(self, request, *args, **kwargs):
        self.object = self.get_object()
        return super().dispatch(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        data = {}
        action = request.POST['action']
        try:
            if action == 'edit':
                data = self.get_form().save()
            else:
                data['error'] = 'No ha seleccionado ninguna opción'
        except Exception as e:
            data['error'] = str(e)
        return HttpResponse(json.dumps(data), content_type='application/json')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['title'] = 'Edición de un empleado'
        context['list_url'] = self.success_url
        context['action'] = 'edit'
        context['module_name'] = MODULE_NAME
        return context


class EmployeeDeleteView(GroupPermissionMixin, DeleteView):
    model = Employee
    template_name = 'delete.html'
    success_url = reverse_lazy('employee_list')
    permission_required = 'delete_employee'

    def post(self, request, *args, **kwargs):
        data = {}
        try:
            self.get_object().delete()
        except Exception as e:
            data['error'] = str(e)
        return HttpResponse(json.dumps(data), content_type='application/json')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['title'] = 'Eliminación de un empleado'
        context['list_url'] = self.success_url
        context['module_name'] = MODULE_NAME
        return context


class EmployeeSalaryView(StrictPermissionMixin, TemplateView):
    """Historial de salarios de un empleado: ver los cambios y registrar uno nuevo «vigente desde» una fecha."""
    template_name = 'employee/salary.html'
    permission_required = ('pos.view_employee',)

    def post(self, request, pk, *args, **kwargs):
        employee = get_object_or_404(Employee, pk=pk)
        action = request.POST.get('action')
        if action not in ('add', 'delete'):
            return JsonResponse({'error': 'Acción no reconocida.'})
        if not request.user.has_perm('pos.change_employee'):
            return JsonResponse({'error': 'No tiene permiso para cambiar salarios.'}, status=403)
        try:
            if action == 'add':
                try:
                    effective = date.fromisoformat(request.POST.get('effective_date', ''))
                except ValueError:
                    raise ValueError('Indique desde qué fecha rige el nuevo salario.')
                salary = concepts.to_decimal(request.POST.get('salary'))
                base = concepts.to_decimal(request.POST.get('base_salary'))
                salary_history.add_change(employee, effective, salary, base if base else salary, request.POST.get('note', ''), request.user)
            else:
                salary_history.delete_change(employee, request.POST.get('id'))
            return JsonResponse({'ok': True})
        except ValueError as exc:
            return JsonResponse({'error': str(exc)})
        except Exception as exc:
            logging.getLogger(__name__).exception('Error en el historial de salarios del empleado %s', pk)
            return JsonResponse({'error': str(exc)})

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        employee = get_object_or_404(Employee, pk=self.kwargs['pk'])
        salary_history.sync_current(employee)
        rows = list(employee.salary_history.order_by('-effective_date', '-id'))
        today = date.today()
        context.update({
            'title': f'Historial de salarios · {employee.names}', 'module_name': MODULE_NAME, 'list_url': reverse_lazy('employee_list'),
            'employee': employee, 'rows': rows, 'today': today,
            'current': next((r for r in rows if r.effective_date <= today), None),
            'can_change': self.request.user.has_perm('pos.change_employee'),
        })
        return context
