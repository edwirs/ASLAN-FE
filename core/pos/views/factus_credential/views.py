import json

from django.db import transaction
from django.http import HttpResponse
from django.urls import reverse_lazy
from django.views.generic import DeleteView, CreateView, UpdateView, TemplateView

from core.pos.choices import FACTUS_ENVIRONMENT, FACTUS_PURPOSE
from core.pos.forms import FactusCredentialForm
from core.pos.models import FactusCredential
from core.security.mixins import GroupPermissionMixin
from core.tenants.estado import modulo_activo

MODULE_NAME = 'Credenciales Factus'

# Cada uso de Factus pertenece a un módulo contratado. Una empresa puede tener uno, otro o los dos, y solo ve y
# administra las credenciales de lo que tiene.
PURPOSE_MODULE = {'invoice': 'facturacion_electronica', 'payroll': 'nomina_electronica'}
PURPOSE_INFO = {
    'invoice': {'title': 'Facturación electrónica', 'icon': 'fas fa-file-invoice',
                'help': 'Con esta credencial se validan las facturas electrónicas y las notas crédito.'},
    'payroll': {'title': 'Nómina electrónica', 'icon': 'fas fa-users',
                'help': 'Con esta credencial se envían las nóminas electrónicas y sus notas de ajuste.'},
}


def allowed_purposes(request):
    """Usos de Factus que la empresa de esta petición tiene contratados (en el orden de la pantalla)."""
    return [purpose for purpose, _ in FACTUS_PURPOSE if modulo_activo(request, PURPOSE_MODULE[purpose])]


class AllowedPurposesMixin:
    """Limita las credenciales visibles/editables a los usos contratados por la empresa."""

    def get_queryset(self):
        return FactusCredential.objects.filter(purpose__in=allowed_purposes(self.request))

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['allowed_purposes'] = allowed_purposes(self.request)
        return kwargs


class FactusCredentialListView(GroupPermissionMixin, TemplateView):
    template_name = 'factus_credential/list.html'
    permission_required = 'pos.view_factuscredential'

    def post(self, request, *args, **kwargs):
        data = {}
        action = request.POST.get('action')
        allowed = allowed_purposes(request)
        try:
            if action == 'search':
                purpose = request.POST.get('purpose')
                if purpose not in allowed:
                    return HttpResponse(json.dumps([]), content_type='application/json')
                data = [i.toJSON() for i in FactusCredential.objects.filter(purpose=purpose).order_by('-is_active', 'name')]
            elif action == 'activate':
                with transaction.atomic():
                    credential = FactusCredential.objects.get(pk=request.POST.get('id'), purpose__in=allowed)
                    credential.is_active = True
                    credential.save()  # el save() del modelo desactiva las demás DEL MISMO USO
            elif action == 'copy_from_invoice':
                if not request.user.has_perm('pos.add_factuscredential'):
                    return HttpResponse(json.dumps({'error': 'No tiene permiso para crear credenciales.'}), content_type='application/json')
                data = self.copy_from_invoice(request.POST.get('environment'), allowed)
            else:
                data['error'] = 'No ha seleccionado ninguna opción'
        except FactusCredential.DoesNotExist:
            data['error'] = 'La credencial no existe o su uso no está contratado por esta empresa.'
        except Exception as e:
            data['error'] = str(e)
        return HttpResponse(json.dumps(data), content_type='application/json')

    @staticmethod
    @transaction.atomic
    def copy_from_invoice(environment, allowed):
        """Crea la credencial de NÓMINA de un ambiente copiando los datos de la de facturación (queda independiente).

        Sirve mientras Factus no entregue credenciales propias de nómina: después se editan sin tocar las de facturación.
        """
        if 'payroll' not in allowed or 'invoice' not in allowed:
            return {'error': 'Solo se pueden copiar datos de facturación si la empresa tiene los dos servicios contratados.'}
        if environment not in dict(FACTUS_ENVIRONMENT):
            return {'error': 'El ambiente no es válido.'}
        if FactusCredential.objects.filter(purpose='payroll', environment=environment).exists():
            return {'error': 'Ya hay una credencial de nómina para ese ambiente.'}
        source = FactusCredential.objects.filter(purpose='invoice', environment=environment).order_by('-is_active', 'id').first()
        if not source:
            return {'error': 'No hay una credencial de facturación de ese ambiente para copiar.'}
        copy = FactusCredential(
            name=f'Nómina electrónica · {dict(FACTUS_ENVIRONMENT)[environment]}', purpose='payroll', environment=environment,
            api_url=source.api_url, client_id=source.client_id, client_secret=source.client_secret,
            username=source.username, password=source.password,
            is_active=not FactusCredential.objects.filter(purpose='payroll', is_active=True).exists())
        copy.save()
        return {}

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        allowed = allowed_purposes(self.request)
        context['can_copy_invoice'] = 'payroll' in allowed and 'invoice' in allowed
        context['environments_json'] = json.dumps([{'key': k, 'title': t} for k, t in FACTUS_ENVIRONMENT])
        context['title'] = 'Credenciales de Factus'
        context['list_url'] = reverse_lazy('factus_credential_list')
        context['create_url'] = reverse_lazy('factus_credential_create')
        context['module_name'] = MODULE_NAME
        context['sections'] = [{'purpose': p, **PURPOSE_INFO[p]} for p in allowed]
        return context


class FactusCredentialCreateView(AllowedPurposesMixin, GroupPermissionMixin, CreateView):
    template_name = 'factus_credential/create.html'
    model = FactusCredential
    form_class = FactusCredentialForm
    success_url = reverse_lazy('factus_credential_list')
    permission_required = 'pos.add_factuscredential'

    def get_initial(self):
        initial = super().get_initial()
        purpose = self.request.GET.get('purpose')
        if purpose in allowed_purposes(self.request):
            initial['purpose'] = purpose
        environment = self.request.GET.get('environment')
        if environment in dict(FACTUS_ENVIRONMENT):
            initial['environment'] = environment
        return initial

    def post(self, request, *args, **kwargs):
        data = {}
        action = request.POST.get('action')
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
        context['title'] = 'Nueva Credencial de Factus'
        purpose = self.request.GET.get('purpose')
        # Al terminar se vuelve a la pestaña del servicio.
        context['list_url'] = f'{self.success_url}#{purpose}' if purpose in dict(FACTUS_PURPOSE) else self.success_url
        context['action'] = 'add'
        context['module_name'] = MODULE_NAME
        return context


class FactusCredentialUpdateView(AllowedPurposesMixin, GroupPermissionMixin, UpdateView):
    template_name = 'factus_credential/create.html'
    model = FactusCredential
    form_class = FactusCredentialForm
    success_url = reverse_lazy('factus_credential_list')
    permission_required = 'pos.change_factuscredential'

    def dispatch(self, request, *args, **kwargs):
        self.object = self.get_object()
        return super().dispatch(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        data = {}
        action = request.POST.get('action')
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
        context['title'] = 'Edición de una Credencial de Factus'
        context['list_url'] = f'{self.success_url}#{self.object.purpose}'
        context['action'] = 'edit'
        context['module_name'] = MODULE_NAME
        return context


class FactusCredentialDeleteView(AllowedPurposesMixin, GroupPermissionMixin, DeleteView):
    model = FactusCredential
    template_name = 'delete.html'
    success_url = reverse_lazy('factus_credential_list')
    permission_required = 'pos.delete_factuscredential'

    def post(self, request, *args, **kwargs):
        data = {}
        try:
            self.get_object().delete()
        except Exception as e:
            data['error'] = str(e)
        return HttpResponse(json.dumps(data), content_type='application/json')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['title'] = 'Eliminación de una Credencial de Factus'
        context['list_url'] = self.success_url
        context['module_name'] = MODULE_NAME
        return context
