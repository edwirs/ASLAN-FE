"""Pantallas del módulo Servicio funerario.

Todas siguen el patrón del sistema: el GET pinta la página y los POST (``action``) responden JSON. Los permisos se exigen
en GET y POST (``StrictPermissionMixin``); las URL empiezan por ``funeraria_`` para que el middleware bloquee el módulo
cuando la empresa no lo tiene contratado.
"""
import json
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Count, ProtectedError, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.views.generic import TemplateView

from core.funeraria.models import (config_de, ESTADOS, GRUPOS, SITIOS, TABLA_PARTICULAR, TIPOS, ClienteFunerario, ProductoFunerario,
                                   ReservaSala, Sala, ServicioFunerario, ServicioFunerarioLinea, Tarifa)
from core.pos.models import Client, DocumentType, Municipio, Product
from core.security.mixins import StrictPermissionMixin
from core.tenants.estado import TZ_NEGOCIO

MODULE_NAME = 'Servicio funerario'


class Rechazo(Exception):
    """Error de validación que se le muestra tal cual al usuario."""


# ---------------------------------------------------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------------------------------------------------
def _texto(valor, largo):
    return str(valor or '').strip()[:largo]


def _dinero(valor):
    try:
        numero = Decimal(str(valor if valor not in (None, '') else 0)).quantize(Decimal('0.01'))
    except (InvalidOperation, ValueError):
        raise Rechazo(f'Valor no válido: {valor}')
    if numero < 0:
        raise Rechazo('Los valores no pueden ser negativos.')
    return numero


def _entero(valor, defecto=0, minimo=0, maximo=10 ** 6):
    try:
        return min(max(int(valor), minimo), maximo)
    except (TypeError, ValueError):
        return defecto


def _fecha_hora(texto):
    """'2026-12-21T14:00' (hora de Colombia) -> datetime con zona."""
    try:
        return timezone.make_aware(datetime.strptime(str(texto)[:16], '%Y-%m-%dT%H:%M'), TZ_NEGOCIO)
    except (TypeError, ValueError):
        raise Rechazo('Fecha y hora no válidas.')


def _id_o_none(valor):
    try:
        return int(valor) if valor not in (None, '', 'null') else None
    except (TypeError, ValueError):
        return None


def _js(dato):
    """JSON para incrustar en un <script> sin que un texto (p. ej. «</script>») pueda cerrarlo."""
    return json.dumps(dato).replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')


def _municipios(termino):
    qs = Municipio.objects.select_related('departamento')
    if termino:
        qs = qs.filter(Q(nombre__icontains=termino) | Q(departamento__nombre__icontains=termino))
    return [{'id': m.id, 'text': str(m)} for m in qs.order_by('nombre')[:25]]


class AccionesMixin(StrictPermissionMixin):
    """POST con ``action``: llama a ``accion_<action>`` y responde JSON. Los errores ``Rechazo`` van al usuario."""

    def post(self, request, *args, **kwargs):
        accion = request.POST.get('action', '')
        metodo = getattr(self, f'accion_{accion}', None)
        if metodo is None:
            return JsonResponse({'error': 'No ha seleccionado ninguna opción'})
        try:
            return JsonResponse(metodo(request), safe=False)
        except Rechazo as e:
            return JsonResponse({'error': str(e)})
        except ProtectedError:
            return JsonResponse({'error': 'No se puede eliminar porque está en uso. Puedes desactivarlo.'})
        except Exception as e:   # mismo comportamiento que el resto del sistema: el mensaje al usuario
            return JsonResponse({'error': str(e)})

    def contexto_base(self, titulo, **extra):
        return {'title': titulo, 'module_name': MODULE_NAME, 'list_url': reverse_lazy('funeraria_servicio_list'), **extra}

    def puede(self, permiso):
        return self.request.user.has_perm(permiso)


# ---------------------------------------------------------------------------------------------------------------------
# Servicios recepcionados
# ---------------------------------------------------------------------------------------------------------------------
class ServicioListView(AccionesMixin, TemplateView):
    template_name = 'funeraria/servicio_list.html'
    permission_required = 'funeraria.view_servicio_funerario'

    def accion_search(self, request):
        qs = ServicioFunerario.objects.select_related('cliente', 'cliente__document_type') \
            .prefetch_related('lineas', 'reservas__sala')
        tipo = request.POST.get('tipo')
        if tipo in dict(TIPOS):
            qs = qs.filter(tipo=tipo)
        estado = request.POST.get('estado')
        if estado in dict(ESTADOS):
            qs = qs.filter(estado=estado)
        # Por ahora el listado no muestra valores: el total no se envía al navegador
        return [{k: v for k, v in s.toJSON().items() if k != 'total'} for s in qs[:1000]]

    def accion_delete(self, request):
        if not self.puede('funeraria.delete_servicio_funerario'):
            raise Rechazo('Su perfil no cuenta con el permiso para eliminar servicios.')
        servicio = get_object_or_404(ServicioFunerario, pk=request.POST.get('id'))
        servicio.delete()
        return {}

    def get_context_data(self, **kwargs):
        return {**super().get_context_data(**kwargs), **self.contexto_base(
            'Servicios funerarios', create_url=reverse('funeraria_servicio_create'), tipos=TIPOS, estados=ESTADOS,
            can_add=self.puede('funeraria.add_servicio_funerario'), can_change=self.puede('funeraria.change_servicio_funerario'),
            can_delete=self.puede('funeraria.delete_servicio_funerario'))}


class ServicioFormView(AccionesMixin, TemplateView):
    """Recepción por pasos: tipo, cliente, fallecido y servicios. La misma pantalla crea y edita."""
    template_name = 'funeraria/servicio_form.html'
    permission_required = 'funeraria.add_servicio_funerario'
    objeto = None

    def dispatch(self, request, *args, **kwargs):
        if 'pk' in kwargs:
            self.objeto = get_object_or_404(ServicioFunerario, pk=kwargs['pk'])
            self.permission_required = 'funeraria.change_servicio_funerario'
        return super().dispatch(request, *args, **kwargs)

    # --- datos para los pasos ----------------------------------------------------------------------------------------
    def accion_clientes(self, request):
        tipo = request.POST.get('tipo')
        qs = ClienteFunerario.objects.filter(tipo=tipo, activo=True).select_related('cliente', 'cliente__document_type') \
            .annotate(n=Count('tarifas')).order_by('cliente__names')
        return [{'id': cf.cliente_id, 'text': cf.cliente.get_full_name(), 'zona': cf.zona, 'tarifas': cf.n} for cf in qs]

    def accion_tarifas(self, request):
        cf = ClienteFunerario.objects.filter(cliente_id=_id_o_none(request.POST.get('cliente')), tipo='convenio').first()
        if cf is None:
            raise Rechazo('Ese cliente no está parametrizado como convenio.')
        return [t.toJSON() for t in cf.tarifas.select_related('producto', 'producto__funeraria').filter(producto__is_active=True)
                .order_by('producto__name')]

    def accion_municipios(self, request):
        return _municipios(request.POST.get('term', '').strip())

    def accion_agenda(self, request):
        return datos_agenda(request.POST.get('desde'), request.POST.get('dias'))

    def accion_crear_cliente(self, request):
        """Cliente particular rápido (desde el paso 2): se crea en Personas > Clientes y queda clasificado como particular."""
        if not self.puede('pos.add_client'):
            raise Rechazo('Su perfil no cuenta con el permiso para crear clientes.')
        nombre = _texto(request.POST.get('names'), 150).upper()
        dni = _texto(request.POST.get('dni'), 20)
        tipo_doc = DocumentType.objects.filter(pk=_id_o_none(request.POST.get('document_type'))).first()
        if not nombre or not dni or tipo_doc is None:
            raise Rechazo('Escribe el nombre, el tipo y el número de documento del cliente.')
        if Client.objects.filter(dni=dni).exists():
            raise Rechazo('Ya existe un cliente con ese número de documento. Búscalo en Convenios y tarifas para clasificarlo.')
        with transaction.atomic():
            cliente = Client.objects.create(document_type=tipo_doc, dni=dni, names=nombre,
                                            mobile=_texto(request.POST.get('mobile'), 10) or None,
                                            email=_texto(request.POST.get('email'), 50) or None)
            ClienteFunerario.objects.create(cliente=cliente, tipo='particular')
        return {'id': cliente.id, 'text': cliente.get_full_name()}

    # --- guardar -------------------------------------------------------------------------------------------------------
    def accion_save(self, request):
        try:
            datos = json.loads(request.POST.get('datos') or '{}')
        except ValueError:
            raise Rechazo('Datos no válidos.')
        with transaction.atomic():
            servicio = guardar_servicio(self.objeto, datos, request.user)
        return {'id': servicio.id, 'numero': servicio.numero, 'estado': servicio.estado,
                'url': reverse('funeraria_servicio_update', args=[servicio.id])}

    def get_context_data(self, **kwargs):
        particulares = tabla_particular()
        return {**super().get_context_data(**kwargs), **self.contexto_base(
            f'Servicio {self.objeto.numero}' if self.objeto else 'Recepción de servicio',
            action='edit' if self.objeto else 'add',
            servicio_json=_js(self.objeto.toJSON(detalle=True)) if self.objeto else 'null',
            tabla_particular_json=_js([c.toJSON() for c in particulares]),
            salas_json=_js([s.toJSON() for s in Sala.objects.filter(activa=True)]),
            tipos_documento=DocumentType.objects.filter(is_active=True).order_by('id'),
            sitios=SITIOS, grupos_json=_js(dict(GRUPOS)),
            can_add_client=self.puede('pos.add_client'))}


def tabla_particular():
    """Productos activos que están en la tabla particular (básicos, adicionales y destinos finales)."""
    return ProductoFunerario.objects.select_related('producto').filter(producto__is_active=True) \
        .exclude(tabla_particular='', grupo__in=('funerario', 'agencia'))


def guardar_servicio(servicio, datos, usuario):
    """Valida y guarda un servicio (nuevo si ``servicio`` es None). Los valores salen siempre del servidor: la tarifa del
    convenio o el valor de la tabla particular, nunca del navegador."""
    tipo = datos.get('tipo')
    if tipo == 'plan_exequial':
        raise Rechazo('La recepción de servicios de plan exequial todavía no está disponible.')
    if tipo not in ('convenio', 'particular'):
        raise Rechazo('Elige el tipo de servicio: convenio o particular.')
    sin_cliente = tipo == 'particular' and bool(datos.get('sin_cliente'))
    cliente = None
    perfil = None
    if not sin_cliente:
        perfil = ClienteFunerario.objects.filter(cliente_id=_id_o_none(datos.get('cliente')), tipo=tipo).select_related('cliente').first()
        if perfil is None:
            raise Rechazo('Elige el cliente.' if not datos.get('cliente') else f'Ese cliente no está parametrizado como {dict(TIPOS)[tipo].lower()}.')
        cliente = perfil.cliente
    f = datos.get('fallecido') or {}
    nombre = _texto(f.get('nombre'), 150).upper()
    if not nombre and not sin_cliente:
        raise Rechazo('Escribe el nombre del fallecido.')
    sitio = f.get('sitio') if f.get('sitio') in dict(SITIOS) else ''

    def municipio(clave):
        return Municipio.objects.filter(pk=_id_o_none(f.get(clave))).first()

    # Líneas: el valor lo pone el servidor (tarifa del convenio o precio de venta del producto en la tabla particular)
    lineas = []
    vistos = set()
    destinos = 0
    tarifas = {t.producto_id: t for t in perfil.tarifas.select_related('producto', 'producto__funeraria')} if tipo == 'convenio' and perfil else {}
    particulares = {c.producto_id: c for c in tabla_particular()} if tipo == 'particular' else {}
    for linea in datos.get('lineas') or []:
        producto_id = _id_o_none(linea.get('concepto'))
        if producto_id in vistos:
            continue
        vistos.add(producto_id)
        cantidad = _entero(linea.get('cantidad'), 1, 1, 999)
        if tipo == 'convenio':
            tarifa = tarifas.get(producto_id)
            if tarifa is None:
                raise Rechazo('Uno de los servicios elegidos no está en las tarifas de ese convenio.')
            producto, valor = tarifa.producto, tarifa.valor
            cfg = config_de(producto)
        else:
            cfg = particulares.get(producto_id)
            if cfg is None:
                raise Rechazo('Uno de los servicios elegidos no está en la tabla particular.')
            producto, valor = cfg.producto, cfg.producto.pvp
            if cfg.grupo == 'destino':
                destinos += 1
        lineas.append(ServicioFunerarioLinea(producto=producto, nombre=producto.name, cantidad=cantidad, valor=valor,
                                             costo=producto.price, usa_sala=bool(cfg and cfg.usa_sala)))
    if destinos > 1:
        raise Rechazo('Elige un solo destino final (inhumación o cremación).')

    # Salas: solo para servicios elegidos que ocupan sala, sin cruzarse con otras reservas
    con_sala = {l.producto_id: l for l in lineas if l.usa_sala}
    reservas = []
    for r in datos.get('reservas') or []:
        producto_id = _id_o_none(r.get('concepto'))
        if producto_id not in con_sala:
            continue
        sala = Sala.objects.filter(pk=_id_o_none(r.get('sala')), activa=True).first()
        if sala is None:
            raise Rechazo('Una de las salas elegidas no existe o está inactiva.')
        inicio, fin = _fecha_hora(r.get('inicio')), _fecha_hora(r.get('fin'))
        if fin <= inicio:
            raise Rechazo(f'La salida de la {sala.nombre} debe ser después de la entrada.')
        for otra in reservas:
            if otra.sala_id == sala.id and otra.inicio < fin and inicio < otra.fin:
                raise Rechazo(f'Las dos reservas de la {sala.nombre} se cruzan.')
        choque = ReservaSala.objects.filter(sala=sala, inicio__lt=fin, fin__gt=inicio).select_related('servicio')
        if servicio is not None:
            choque = choque.exclude(servicio=servicio)
        choque = choque.first()
        if choque:
            desde = timezone.localtime(choque.inicio, TZ_NEGOCIO)
            hasta = timezone.localtime(choque.fin, TZ_NEGOCIO)
            raise Rechazo(f'La {sala.nombre} ya está ocupada del {desde:%d/%m %H:%M} al {hasta:%d/%m %H:%M} '
                          f'({choque.servicio.numero} {choque.servicio.fallecido_nombre}).')
        reservas.append(ReservaSala(producto_id=producto_id, sala=sala, inicio=inicio, fin=fin))

    nuevo = servicio is None
    if nuevo:
        servicio = ServicioFunerario(tipo=tipo, usuario=usuario)
    elif servicio.tipo != tipo:
        raise Rechazo('No se puede cambiar el tipo de un servicio ya registrado.')
    servicio.estado = 'cotizacion' if sin_cliente else 'registrado'
    servicio.cliente = cliente
    servicio.solicitante = _texto(datos.get('solicitante'), 150) if tipo == 'convenio' else ''
    servicio.fallecido_nombre = nombre
    servicio.fallecido_tipo_documento = DocumentType.objects.filter(pk=_id_o_none(f.get('tipo_documento'))).first()
    servicio.fallecido_documento = _texto(f.get('documento'), 20)
    servicio.ciudad_fallecimiento = municipio('ciudad_fallecimiento')
    servicio.sitio_fallecimiento = sitio
    servicio.ciudad_velacion = municipio('ciudad_velacion')
    servicio.ciudad_destino = municipio('ciudad_destino')
    servicio.observaciones = _texto(datos.get('observaciones'), 2000)
    servicio.save()
    servicio.lineas.all().delete()
    servicio.reservas.all().delete()
    for l in lineas:
        l.servicio = servicio
    ServicioFunerarioLinea.objects.bulk_create(lineas)
    for r in reservas:
        r.servicio = servicio
    ReservaSala.objects.bulk_create(reservas)
    servicio.recalcular_total()
    return servicio


def datos_agenda(desde, dias):
    """Salas activas y reservas entre ``desde`` (AAAA-MM-DD) y ``dias`` días después."""
    try:
        inicio = timezone.make_aware(datetime.strptime(str(desde)[:10], '%Y-%m-%d'), TZ_NEGOCIO)
    except (TypeError, ValueError):
        inicio = timezone.localtime(timezone.now(), TZ_NEGOCIO).replace(hour=0, minute=0, second=0, microsecond=0)
    fin = inicio + timedelta(days=_entero(dias, 3, 1, 31))
    reservas = ReservaSala.objects.filter(inicio__lt=fin, fin__gt=inicio, sala__activa=True) \
        .select_related('sala', 'servicio', 'servicio__cliente', 'producto')
    return {
        'salas': [s.toJSON() for s in Sala.objects.filter(activa=True)],
        'reservas': [{**r.toJSON(), 'servicio': r.servicio_id, 'numero': r.servicio.numero,
                      'fallecido': r.servicio.fallecido_nombre or '(sin nombre)', 'servicio_nombre': r.producto.name,
                      'cliente': r.servicio.cliente.names if r.servicio.cliente else 'Cotización',
                      'url': reverse('funeraria_servicio_update', args=[r.servicio_id])} for r in reservas],
    }


class AgendaView(AccionesMixin, TemplateView):
    template_name = 'funeraria/agenda.html'
    permission_required = 'funeraria.view_agenda_sala'

    def accion_agenda(self, request):
        return datos_agenda(request.POST.get('desde'), request.POST.get('dias'))

    def get_context_data(self, **kwargs):
        return {**super().get_context_data(**kwargs), **self.contexto_base(
            'Agenda de salas de velación', list_url=reverse_lazy('funeraria_agenda'),
            can_open=self.puede('funeraria.change_servicio_funerario'))}


# ---------------------------------------------------------------------------------------------------------------------
# Convenios y tarifas (clasificación de clientes)
# ---------------------------------------------------------------------------------------------------------------------
class ClienteListView(AccionesMixin, TemplateView):
    template_name = 'funeraria/cliente_list.html'
    permission_required = 'funeraria.view_clientefunerario'

    def accion_search(self, request):
        qs = ClienteFunerario.objects.select_related('cliente', 'cliente__document_type').annotate(n=Count('tarifas'))
        tipo = request.POST.get('tipo')
        if tipo in dict(TIPOS):
            qs = qs.filter(tipo=tipo)
        filas = []
        for cf in qs.order_by('cliente__names'):
            item = cf.toJSON()
            item.pop('num_tarifas', None)
            item['num_tarifas'] = cf.n
            filas.append(item)
        return filas

    def accion_delete(self, request):
        if not self.puede('funeraria.delete_clientefunerario'):
            raise Rechazo('Su perfil no cuenta con el permiso para eliminar.')
        cf = get_object_or_404(ClienteFunerario, pk=request.POST.get('id'))
        if ServicioFunerario.objects.filter(cliente=cf.cliente).exists():
            raise Rechazo('Ese cliente ya tiene servicios registrados. Puedes desactivarlo.')
        cf.delete()   # el cliente sigue en Personas > Clientes; solo se quita su clasificación y sus tarifas
        return {}

    def get_context_data(self, **kwargs):
        return {**super().get_context_data(**kwargs), **self.contexto_base(
            'Convenios y tarifas', list_url=reverse_lazy('funeraria_cliente_list'), tipos=TIPOS,
            create_url=reverse('funeraria_cliente_create') if self.puede('funeraria.add_clientefunerario') else None,
            can_change=self.puede('funeraria.change_clientefunerario'), can_delete=self.puede('funeraria.delete_clientefunerario'))}


class ClienteFormView(AccionesMixin, TemplateView):
    template_name = 'funeraria/cliente_form.html'
    permission_required = 'funeraria.add_clientefunerario'
    objeto = None

    def dispatch(self, request, *args, **kwargs):
        if 'pk' in kwargs:
            self.objeto = get_object_or_404(ClienteFunerario, pk=kwargs['pk'])
            self.permission_required = 'funeraria.change_clientefunerario'
        return super().dispatch(request, *args, **kwargs)

    def accion_buscar_clientes(self, request):
        termino = request.POST.get('term', '').strip()
        qs = Client.objects.select_related('document_type').filter(is_active=True)
        clasificados = ClienteFunerario.objects.all()
        if self.objeto:
            clasificados = clasificados.exclude(pk=self.objeto.pk)
        qs = qs.exclude(pk__in=clasificados.values('cliente_id'))
        if termino:
            qs = qs.filter(Q(names__icontains=termino) | Q(dni__icontains=termino) | Q(commercial_name__icontains=termino))
        return [{'id': c.id, 'text': c.get_full_name()} for c in qs.order_by('names')[:25]]

    def accion_save(self, request):
        try:
            datos = json.loads(request.POST.get('datos') or '{}')
        except ValueError:
            raise Rechazo('Datos no válidos.')
        tipo = datos.get('tipo')
        if tipo not in dict(TIPOS):
            raise Rechazo('Elige el tipo de cliente.')
        cliente = Client.objects.filter(pk=_id_o_none(datos.get('cliente'))).first()
        if cliente is None:
            raise Rechazo('Elige el cliente.')
        otro = ClienteFunerario.objects.filter(cliente=cliente)
        if self.objeto:
            otro = otro.exclude(pk=self.objeto.pk)
        if otro.exists():
            raise Rechazo('Ese cliente ya está clasificado.')
        tarifas = {}
        for t in datos.get('tarifas') or []:
            producto = Product.objects.filter(pk=_id_o_none(t.get('servicio'))).first()
            if producto is None:
                continue
            if producto.id in tarifas:
                raise Rechazo(f'El producto «{producto.name}» está dos veces.')
            tarifas[producto.id] = (producto, _dinero(t.get('valor')))
        with transaction.atomic():
            cf = self.objeto or ClienteFunerario()
            if cf.pk and cf.cliente_id != cliente.id and ServicioFunerario.objects.filter(cliente_id=cf.cliente_id).exists():
                raise Rechazo('No se puede cambiar el cliente: el anterior ya tiene servicios registrados.')
            cf.cliente = cliente
            cf.tipo = tipo
            cf.zona = _texto(datos.get('zona'), 80)
            cf.nota = _texto(datos.get('nota'), 300)
            cf.activo = bool(datos.get('activo', True))
            cf.save()
            cf.tarifas.exclude(producto_id__in=tarifas.keys()).delete()
            for producto, valor in tarifas.values():
                Tarifa.objects.update_or_create(cliente=cf, producto=producto, defaults={'valor': valor})
        return {'id': cf.id}

    def get_context_data(self, **kwargs):
        return {**super().get_context_data(**kwargs), **self.contexto_base(
            'Editar convenio o cliente' if self.objeto else 'Clasificar cliente', list_url=reverse_lazy('funeraria_cliente_list'),
            action='edit' if self.objeto else 'add', tipos=TIPOS,
            objeto_json=_js(self.objeto.toJSON(con_tarifas=True)) if self.objeto else 'null',
            productos_url=reverse('product_list'), parametrizar_url=reverse('funeraria_producto_list'))}

    def accion_productos(self, request):
        return buscar_productos(request.POST.get('term', ''))


# ---------------------------------------------------------------------------------------------------------------------
# Catálogo de servicios y salas (listado con ventana de edición)
# ---------------------------------------------------------------------------------------------------------------------
def buscar_productos(termino, excluir=None):
    """Productos activos de Bodega > Productos (el único catálogo del sistema), para los buscadores."""
    termino = (termino or '').strip()
    qs = Product.objects.filter(is_active=True)
    if excluir is not None:
        qs = qs.exclude(pk__in=excluir)
    if termino:
        qs = qs.filter(Q(name__icontains=termino) | Q(code__icontains=termino))
    return [{'id': p.id, 'text': f'{p.name} · {p.code}', 'pvp': float(p.pvp), 'price': float(p.price)} for p in qs.order_by('name')[:30]]


class ProductoView(AccionesMixin, TemplateView):
    """Qué productos ocupan sala y cuáles forman la tabla particular (básicos, adicionales y destino final)."""
    template_name = 'funeraria/producto_list.html'
    permission_required = 'funeraria.view_productofunerario'

    def accion_search(self, request):
        return [c.toJSON() for c in ProductoFunerario.objects.select_related('producto')]

    def accion_productos(self, request):
        pk = _id_o_none(request.POST.get('actual'))
        ya = ProductoFunerario.objects.exclude(producto_id=pk).values('producto_id')
        return buscar_productos(request.POST.get('term', ''), excluir=ya)

    def accion_save(self, request):
        p = request.POST
        pk = _id_o_none(p.get('id'))
        if not self.puede('funeraria.change_productofunerario' if pk else 'funeraria.add_productofunerario'):
            raise Rechazo('Su perfil no cuenta con el permiso para esta acción.')
        c = get_object_or_404(ProductoFunerario, pk=pk) if pk else ProductoFunerario()
        producto = Product.objects.filter(pk=_id_o_none(p.get('producto'))).first()
        if producto is None:
            raise Rechazo('Elige el producto.')
        if ProductoFunerario.objects.filter(producto=producto).exclude(pk=c.pk).exists():
            raise Rechazo('Ese producto ya está parametrizado.')
        c.producto = producto
        c.grupo = p.get('grupo') if p.get('grupo') in dict(GRUPOS) else 'funerario'
        c.tabla_particular = p.get('tabla_particular') if p.get('tabla_particular') in dict(TABLA_PARTICULAR) else ''
        if c.grupo == 'destino':
            c.tabla_particular = 'adicional'   # el destino final siempre se elige aparte (inhumación o cremación)
        c.usa_sala = p.get('usa_sala') == 'true'
        c.horas_sala = _entero(p.get('horas_sala'), 24, 1, 720)
        c.orden = _entero(p.get('orden'))
        with transaction.atomic():
            c.save()
            # Los valores son los del producto: se cambian aquí mismo si el usuario puede editar productos
            if p.get('pvp') not in (None, '') and self.puede('pos.change_product'):
                producto.pvp = _dinero(p.get('pvp'))
                producto.price = _dinero(p.get('price'))
                producto.save(update_fields=['pvp', 'price'])
        return c.toJSON()

    def accion_delete(self, request):
        if not self.puede('funeraria.delete_productofunerario'):
            raise Rechazo('Su perfil no cuenta con el permiso para eliminar.')
        get_object_or_404(ProductoFunerario, pk=request.POST.get('id')).delete()   # el producto no se toca
        return {}

    def get_context_data(self, **kwargs):
        return {**super().get_context_data(**kwargs), **self.contexto_base(
            'Parametrizar productos', list_url=reverse_lazy('funeraria_producto_list'), grupos=GRUPOS,
            tabla=TABLA_PARTICULAR, can_add=self.puede('funeraria.add_productofunerario'),
            can_change=self.puede('funeraria.change_productofunerario'), can_delete=self.puede('funeraria.delete_productofunerario'),
            can_prices=self.puede('pos.change_product'), productos_url=reverse('product_list'))}


class SalaView(AccionesMixin, TemplateView):
    template_name = 'funeraria/sala_list.html'
    permission_required = 'funeraria.view_sala'

    def accion_search(self, request):
        return [s.toJSON() for s in Sala.objects.all()]

    def accion_save(self, request):
        p = request.POST
        pk = _id_o_none(p.get('id'))
        if not self.puede('funeraria.change_sala' if pk else 'funeraria.add_sala'):
            raise Rechazo('Su perfil no cuenta con el permiso para esta acción.')
        s = get_object_or_404(Sala, pk=pk) if pk else Sala()
        s.nombre = _texto(p.get('nombre'), 60)
        if not s.nombre:
            raise Rechazo('Escribe el nombre de la sala.')
        if Sala.objects.filter(nombre__iexact=s.nombre).exclude(pk=s.pk).exists():
            raise Rechazo('Ya existe una sala con ese nombre.')
        color = _texto(p.get('color'), 7)
        s.color = color if len(color) == 7 and color.startswith('#') else s.color
        s.descripcion = _texto(p.get('descripcion'), 200)
        s.orden = _entero(p.get('orden'))
        s.activa = p.get('activa') == 'true'
        s.save()
        return s.toJSON()

    def accion_delete(self, request):
        if not self.puede('funeraria.delete_sala'):
            raise Rechazo('Su perfil no cuenta con el permiso para eliminar.')
        get_object_or_404(Sala, pk=request.POST.get('id')).delete()
        return {}

    def get_context_data(self, **kwargs):
        return {**super().get_context_data(**kwargs), **self.contexto_base(
            'Salas de velación', list_url=reverse_lazy('funeraria_sala_list'), can_add=self.puede('funeraria.add_sala'),
            can_change=self.puede('funeraria.change_sala'), can_delete=self.puede('funeraria.delete_sala'),
            agenda_url=reverse('funeraria_agenda'))}
