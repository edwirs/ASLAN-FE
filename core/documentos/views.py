"""Pantallas de Documentos: documentos soporte y notas de ajuste.

El GET pinta la página y los POST (``action``) responden JSON. Los permisos se exigen en GET y POST y, para cada acción,
el suyo (validar, eliminar, imprimir...). Las URL empiezan por ``documentos_`` para que el middleware bloquee el módulo
cuando la empresa no lo tiene contratado.
"""
import json
from decimal import Decimal

from django.db.models import Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.utils.decorators import method_decorator
from django.views.decorators.clickjacking import xframe_options_exempt
from django.urls import reverse
from django.views import View
from django.views.generic import TemplateView

from core.documentos import servicio
from core.documentos.models import (CONCEPTO_ANULACION, CONCEPTOS_AJUSTE, FORMAS_PAGO, IMPUESTOS, MEDIOS_PAGO,
                                    DocumentoSoporte, NotaAjuste)
from core.documentos.servicio import DocumentoError
from core.pos import taxes
from core.pos.forms import ClientForm
from core.pos.models import Client, Product
from core.security.mixins import StrictPermissionMixin
from core.services import factus

MODULE_NAME = 'Documentos'


def _js(dato):
    return json.dumps(dato).replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')


class AccionesMixin(StrictPermissionMixin):
    """POST con ``action`` → método ``accion_<action>``; ``permisos_accion`` dice qué permiso extra exige cada una."""
    permisos_accion = {}

    def post(self, request, *args, **kwargs):
        action = request.POST.get('action', '')
        metodo = getattr(self, f'accion_{action}', None)
        if metodo is None:
            return JsonResponse({'error': 'Acción no válida.'})
        permiso = self.permisos_accion.get(action)
        if permiso and not request.user.has_perm(permiso):
            return JsonResponse({'error': 'Su perfil no cuenta con el permiso para esta acción.'}, status=403)
        try:
            return JsonResponse(metodo(request), safe=False)
        except DocumentoError as exc:
            return JsonResponse({'error': str(exc)})
        except (ValueError, TypeError) as exc:
            return JsonResponse({'error': f'Los datos enviados no son válidos ({exc}).'})


def _rango(kind):
    """Rango de numeración y consecutivo que sigue en Factus, solo para mostrarlo (no reserva nada)."""
    activo = factus.get_support_numbering_range(kind)
    if 'error' in activo:
        return {'error': activo['error']}
    if not activo:
        return {'error': 'Factus no muestra un rango propio para este documento: se usará el que tenga activo.'}
    return {'prefix': activo.get('prefix') or '', 'current': activo.get('current'), 'from': activo.get('from'),
            'to': activo.get('to'), 'resolution_number': activo.get('resolution_number')}


def _buscar_proveedores(term):
    qs = Client.objects.select_related('document_type').filter(is_active=True)
    if term:
        qs = qs.filter(Q(names__icontains=term) | Q(dni__icontains=term) | Q(commercial_name__icontains=term))
    return [{'id': c.id, 'text': f'{c.dni} - {c.names}', 'dni': c.dni, 'dv': c.dv or '', 'names': c.names,
             'email': c.email or '', 'document_type': c.document_type.abbreviation if c.document_type else ''}
            for c in qs.order_by('names')[:20]]


def _buscar_productos(term, excluir=()):
    qs = Product.objects.filter(is_active=True).exclude(id__in=[i for i in excluir if str(i).isdigit()])
    if term:
        qs = qs.filter(Q(name__icontains=term) | Q(code__icontains=term))
    out = []
    for p in qs.order_by('name')[:20]:
        impuesto = p.effective_tax()
        out.append({'id': p.id, 'text': f'{p.code} - {p.name}', 'label': f'{p.code} - {p.name}', 'value': p.name, 'codigo': p.code, 'nombre': p.name, 'precio': float(p.pvp),   # precio de venta (decisión del usuario: no se maneja stock/costo por ahora)
                    
                    'impuesto': impuesto if impuesto in servicio.IMPUESTOS_VALIDOS else taxes.LEGACY_NO_TAX,
                    'retenciones': list(p.retentions or [])})
    return out


def _contexto_formulario(context):
    context['impuestos'] = IMPUESTOS
    context['retenciones_json'] = _js({code: list(rates) for code, rates in taxes.RETENTION_RATES.items()})
    context['retencion_nombres_json'] = _js(dict(taxes.RETENTION_TYPES))
    context['impuestos_json'] = _js({t.key: {'label': t.label, 'rate': float(t.rate)} for t in taxes.TAXES if t.code == '01'})
    context['formas_pago'] = FORMAS_PAGO
    context['medios_pago'] = MEDIOS_PAGO
    context['module_name'] = MODULE_NAME
    return context


class ListaBase(AccionesMixin, TemplateView):
    modelo = None
    kind = 'support'

    def accion_search(self, request):
        qs = self.modelo.objects.select_related('proveedor__document_type')
        if self.modelo is DocumentoSoporte:
            qs = qs.prefetch_related('notas_ajuste')
        inicio, fin = request.POST.get('start_date', ''), request.POST.get('end_date', '')
        if inicio and fin:
            qs = qs.filter(fecha__range=[inicio, fin])
        return [d.toJSON() for d in qs.order_by('-id')[:2000]]

    def accion_detail(self, request):
        return get_object_or_404(self.modelo, pk=request.POST.get('id')).toJSON(detalle=True)

    def accion_validate(self, request):
        r = servicio.validar(self.modelo, request.POST.get('id'), request=request)
        return {'success': True, 'numero': r['numero'], 'warnings': r['avisos'], 'message': f'Validado por la DIAN: N° {r["numero"]}'}

    def accion_delete(self, request):
        servicio.eliminar(self.modelo, request.POST.get('id'))
        return {'success': True}


class DocumentoSoporteListView(ListaBase):
    template_name = 'documentos/soporte_list.html'
    permission_required = 'documentos.view_documentosoporte'
    modelo = DocumentoSoporte
    permisos_accion = {'validate': 'documentos.validate_documentosoporte', 'delete': 'documentos.delete_documentosoporte'}

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        u = self.request.user
        context.update({
            'title': 'Documentos soporte', 'module_name': MODULE_NAME, 'list_url': reverse('documentos_soporte_list'),
            'create_url': reverse('documentos_soporte_create') if u.has_perm('documentos.add_documentosoporte') else '',
            'can': {'edit': u.has_perm('documentos.change_documentosoporte'), 'validate': u.has_perm('documentos.validate_documentosoporte'),
                    'delete': u.has_perm('documentos.delete_documentosoporte'), 'download': u.has_perm('documentos.download_documentosoporte'),
                    'print': u.has_perm('documentos.print_documentosoporte'), 'note': u.has_perm('documentos.add_notaajuste')},
            'nota_url': reverse('documentos_nota_create'), 'notas_url': reverse('documentos_nota_list'),
            'nota_ver_url': reverse('documentos_nota_detail', args=[0]),
        })
        return context


class DocumentoSoporteFormView(AccionesMixin, TemplateView):
    template_name = 'documentos/soporte_form.html'
    permission_required = 'documentos.add_documentosoporte'
    permisos_accion = {'create_client': 'pos.add_client'}

    def dispatch(self, request, *args, **kwargs):
        self.documento = None
        if kwargs.get('pk'):
            self.permission_required = 'documentos.change_documentosoporte'
            self.documento = get_object_or_404(DocumentoSoporte, pk=kwargs['pk'])
        return super().dispatch(request, *args, **kwargs)

    def get(self, request, *args, **kwargs):
        if self.documento is not None and self.documento.validado:
            return HttpResponse(f'<html><body style="font-family:sans-serif;max-width:560px;margin:60px auto"><h3>No se puede editar</h3>'
                                f'<p>El documento soporte {self.documento.numero} ya fue validado por la DIAN. Corríjalo con una nota de ajuste.</p>'
                                f'<p><a href="{reverse("documentos_soporte_list")}">Volver al listado</a></p></body></html>', status=409)
        return super().get(request, *args, **kwargs)

    def accion_search_client(self, request):
        return _buscar_proveedores(request.POST.get('term', '').strip())

    def accion_search_products(self, request):
        return _buscar_productos(request.POST.get('term', '').strip(), json.loads(request.POST.get('ids', '[]') or '[]'))

    def accion_create_client(self, request):
        form = ClientForm(request.POST)
        if not form.is_valid():
            return {'error': {k: [str(e) for e in v] for k, v in form.errors.items()}}
        resultado = form.save()   # ClientForm.save devuelve {} o {'error': ...}
        if resultado.get('error'):
            return {'error': str(resultado['error'])}
        c = form.instance
        return {'id': c.id, 'text': f'{c.dni} - {c.names}', 'dni': c.dni, 'dv': c.dv or '', 'names': c.names, 'email': c.email or ''}

    def accion_numbering(self, request):
        return _rango('support')

    def accion_save(self, request):
        doc = servicio.guardar_documento(json.loads(request.POST.get('datos', '{}')), request.user, self.documento)
        return {'id': doc.id, 'url': reverse('documentos_soporte_list')}

    def get_context_data(self, **kwargs):
        context = _contexto_formulario(super().get_context_data(**kwargs))
        context.update({'title': f'Edición del documento soporte #{self.documento.id}' if self.documento else 'Nuevo documento soporte',
                        'action': 'edit' if self.documento else 'add',
                        'list_url': reverse('documentos_soporte_list'), 'frmClient': ClientForm(),
                        'can_add_client': self.request.user.has_perm('pos.add_client'),
                        'documento_json': _js(self.documento.toJSON(detalle=True) if self.documento else None)})
        return context


class NotaAjusteListView(ListaBase):
    template_name = 'documentos/nota_list.html'
    permission_required = 'documentos.view_notaajuste'
    modelo = NotaAjuste
    kind = 'adjustment'
    permisos_accion = {'validate': 'documentos.validate_notaajuste', 'delete': 'documentos.delete_notaajuste'}

    def accion_search(self, request):
        qs = NotaAjuste.objects.select_related('proveedor__document_type', 'documento')
        inicio, fin = request.POST.get('start_date', ''), request.POST.get('end_date', '')
        if inicio and fin:
            qs = qs.filter(fecha__range=[inicio, fin])
        return [d.toJSON() for d in qs.order_by('-id')[:2000]]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        u = self.request.user
        context.update({
            'title': 'Notas de ajuste', 'module_name': MODULE_NAME, 'list_url': reverse('documentos_nota_list'),
            'create_url': reverse('documentos_nota_create') if u.has_perm('documentos.add_notaajuste') else '',
            'can': {'edit': False, 'validate': u.has_perm('documentos.validate_notaajuste'),
                    'delete': u.has_perm('documentos.delete_notaajuste'), 'download': u.has_perm('documentos.download_notaajuste'),
                    'print': u.has_perm('documentos.print_notaajuste'), 'note': False},
        })
        return context


class NotaAjusteFormView(AccionesMixin, TemplateView):
    template_name = 'documentos/nota_form.html'
    permission_required = 'documentos.add_notaajuste'

    def accion_search_documents(self, request):
        """Documentos soporte validados, por número o por proveedor (nombre o identificación)."""
        term = request.POST.get('term', '').strip()
        qs = DocumentoSoporte.objects.filter(estado_dian='validado').select_related('proveedor')
        if term:
            qs = qs.filter(Q(numero__icontains=term) | Q(proveedor__names__icontains=term) | Q(proveedor__dni__icontains=term))
        return [{'id': d.id, 'value': d.numero, 'label': f'{d.numero} — {d.proveedor.names} — ${float(d.total):,.2f}',
                 'fecha': d.fecha.strftime('%Y-%m-%d')} for d in qs.order_by('-id')[:15]]

    def accion_document(self, request):
        doc = get_object_or_404(DocumentoSoporte.objects.select_related('proveedor'), pk=request.POST.get('id'),
                                estado_dian='validado')
        item = doc.toJSON(detalle=True)
        item['anulado'] = doc.notas_ajuste.filter(concepto=CONCEPTO_ANULACION).exists()
        return item

    def accion_search_products(self, request):
        return _buscar_productos(request.POST.get('term', '').strip(), json.loads(request.POST.get('ids', '[]') or '[]'))

    def accion_numbering(self, request):
        return _rango('adjustment')

    def accion_save(self, request):
        nota = servicio.guardar_nota(json.loads(request.POST.get('datos', '{}')), request.user)
        return {'id': nota.id, 'url': reverse('documentos_nota_list')}

    def get_context_data(self, **kwargs):
        context = _contexto_formulario(super().get_context_data(**kwargs))
        inicial = None
        pk = self.request.GET.get('documento')
        if pk and str(pk).isdigit():
            doc = DocumentoSoporte.objects.filter(pk=pk, estado_dian='validado').first()
            inicial = {'id': doc.id, 'value': doc.numero} if doc else None
        context.update({'title': 'Nueva nota de ajuste', 'action': 'add', 'list_url': reverse('documentos_nota_list'),
                        'conceptos': CONCEPTOS_AJUSTE, 'concepto_anulacion': CONCEPTO_ANULACION, 'inicial_json': _js(inicial)})
        return context


class ArchivoView(StrictPermissionMixin, View):
    """PDF (o XML con ?xml=1) de Factus de un documento validado."""
    modelo = None

    def get(self, request, pk):
        doc = get_object_or_404(self.modelo, pk=pk)
        tipo = 'xml' if request.GET.get('xml') else 'pdf'
        try:
            contenido = servicio.archivo(doc, tipo)
        except DocumentoError as exc:
            return HttpResponse(str(exc), status=502)
        prefijo = 'nota_ajuste' if self.modelo is NotaAjuste else 'documento_soporte'
        respuesta = HttpResponse(contenido, content_type='application/pdf' if tipo == 'pdf' else 'application/xml')
        disposicion = 'inline' if tipo == 'pdf' and request.GET.get('ver') else 'attachment'
        respuesta['Content-Disposition'] = f'{disposicion}; filename="{prefijo}_{doc.numero}.{tipo}"'
        return respuesta


class DocumentoSoporteArchivoView(ArchivoView):
    permission_required = 'documentos.download_documentosoporte'
    modelo = DocumentoSoporte


class NotaAjusteArchivoView(ArchivoView):
    permission_required = 'documentos.download_notaajuste'
    modelo = NotaAjuste


@method_decorator(xframe_options_exempt, name='dispatch')
class ImprimirView(StrictPermissionMixin, View):
    """Formato de impresión (el mismo estándar de la factura electrónica). Se abre en un iframe para imprimir."""
    modelo = None

    def get(self, request, pk):
        from core.pos.models import Company
        from core.services.services import generate_qr_base64_from_url

        doc = get_object_or_404(self.modelo.objects.select_related('proveedor__document_type', 'proveedor__municipality'), pk=pk)
        company = Company.objects.filter(is_active=True).first() or Company.objects.first()
        es_nota = self.modelo is NotaAjuste
        lineas = list(doc.lineas.order_by('id'))
        impuestos = {}
        for l in lineas:
            info = taxes.TAX_BY_KEY.get(l.impuesto)
            nombre = info.label if info else l.impuesto
            impuestos[nombre] = impuestos.get(nombre, 0) + l.valor_impuesto
        retenciones = {}
        for l in lineas:
            for r in l.retenciones or []:
                code, _, rate = str(r).partition(':')
                nombre = f'{taxes.RETENTION_NAME.get(code, code)} {rate}%'
                retenciones[nombre] = retenciones.get(nombre, 0) + l.base * Decimal(rate or 0) / 100
        return render(request, 'documentos/format/documento.html', {
            'doc': doc, 'es_nota': es_nota, 'lineas': lineas, 'company': company,
            'titulo': 'NOTA DE AJUSTE AL DOCUMENTO SOPORTE' if es_nota else
                      'DOCUMENTO SOPORTE EN ADQUISICIONES EFECTUADAS A NO OBLIGADOS A FACTURAR',
            'company_image_path': company.image.url if company and company.image else None,
            'qr_base64': generate_qr_base64_from_url(doc.qr_url or doc.cuds) if doc.validado else None,
            'impuestos': [(k, v) for k, v in impuestos.items() if v], 'retenciones': list(retenciones.items()),
            'descuentos': sum((l.precio * l.cantidad - l.base for l in lineas), 0),
            'valor_bruto': sum((l.precio * l.cantidad for l in lineas), 0),
        })


class DocumentoSoporteImprimirView(ImprimirView):
    permission_required = 'documentos.print_documentosoporte'
    modelo = DocumentoSoporte


class NotaAjusteImprimirView(ImprimirView):
    permission_required = 'documentos.print_notaajuste'
    modelo = NotaAjuste


class NotaAjusteVerView(StrictPermissionMixin, TemplateView):
    """La nota de ajuste dentro del sistema (con el menú): sus datos y el formato de impresión."""
    template_name = 'documento_ver.html'
    permission_required = 'documentos.view_notaajuste'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        nota = get_object_or_404(NotaAjuste.objects.select_related('proveedor', 'documento'), pk=self.kwargs['pk'])
        u = self.request.user
        context.update({
            'title': f'Nota de ajuste {nota.numero or nota.referencia}',
            'list_url': reverse('documentos_nota_list'), 'module_name': 'Notas de ajuste',
            'back_url': self.request.META.get('HTTP_REFERER') or reverse('documentos_nota_list'),
            'print_url': reverse('documentos_nota_print', args=[nota.id]) if u.has_perm('documentos.print_notaajuste') else '',
            'factus_url': nota.pdf_url if nota.validado else '',
            'validado': nota.validado, 'con_error': nota.estado_dian == 'error',
            'datos': [('N° nota', nota.numero or nota.referencia), ('Fecha', nota.fecha.strftime('%Y-%m-%d')),
                      ('Documento soporte', nota.documento.numero or nota.documento.referencia),
                      ('Motivo', nota.get_concepto_display()),
                      ('Proveedor', f'{nota.proveedor.dni} - {nota.proveedor.names}'),
                      ('Total', f'${nota.total:,.2f}')],
        })
        return context
