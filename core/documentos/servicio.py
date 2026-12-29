"""Reglas de los documentos soporte y notas de ajuste: guardar, validar ante la DIAN (Factus) y eliminar.

No se envían por correo: Factus no los envía y la DIAN no exige entregarlos al proveedor. Se imprimen o se descarga el PDF.
"""
import json
import logging
from datetime import date
from decimal import Decimal, InvalidOperation

from django.db import DatabaseError, transaction
from django.utils import timezone

from core.documentos.models import (CONCEPTO_ANULACION, CONCEPTOS_AJUSTE, FORMAS_PAGO, IMPUESTOS, MEDIOS_PAGO,
                                    DocumentoSoporte, DocumentoSoporteLinea, NotaAjuste, NotaAjusteLinea)
from core.pos import taxes
from core.pos.models import Client, Product
from core.services import factus

logger = logging.getLogger(__name__)
IMPUESTOS_VALIDOS = {k for k, _ in IMPUESTOS}


class DocumentoError(Exception):
    """Error que se muestra tal cual al usuario."""


def _decimal(valor, nombre, minimo=Decimal(0), maximo=None):
    try:
        numero = Decimal(str(valor if valor not in (None, '') else 0).replace(',', '.')).quantize(Decimal('0.01'))
    except (InvalidOperation, ValueError):
        raise DocumentoError(f'{nombre} no es un número válido.')
    if numero < minimo or (maximo is not None and numero > maximo):
        raise DocumentoError(f'{nombre} está fuera del rango permitido.')
    return numero


def _texto(valor, largo):
    return str(valor or '').strip()[:largo]


def _lineas_desde(datos):
    """Valida las líneas que manda la pantalla. El total lo calcula siempre el servidor."""
    lineas = []
    for n, d in enumerate(datos or [], start=1):
        nombre = _texto(d.get('nombre'), 250)
        codigo = _texto(d.get('codigo'), 40)
        if not nombre:
            raise DocumentoError(f'La línea {n} no tiene nombre.')
        impuesto = d.get('impuesto') or taxes.LEGACY_NO_TAX
        if impuesto not in IMPUESTOS_VALIDOS:
            raise DocumentoError(f'El impuesto de «{nombre}» no es válido: el documento soporte solo admite IVA.')
        try:
            retenciones = taxes.normalize_retentions(d.get('retenciones') or [])
        except ValueError as exc:
            raise DocumentoError(str(exc))
        producto = Product.objects.filter(pk=d.get('producto')).first() if d.get('producto') else None
        cantidad = _decimal(d.get('cantidad'), f'La cantidad de «{nombre}»', Decimal('0.01'))
        lineas.append({'producto': producto, 'codigo': codigo or (producto.code if producto else str(n)), 'nombre': nombre,
                       'cantidad': cantidad, 'precio': _decimal(d.get('precio'), f'El precio de «{nombre}»'),
                       'descuento': _decimal(d.get('descuento'), f'El descuento de «{nombre}»', maximo=Decimal(100)),
                       'impuesto': impuesto, 'retenciones': retenciones})
    if not lineas:
        raise DocumentoError('Agregue al menos un producto o servicio.')
    return lineas


def _pago_desde(datos):
    forma = datos.get('forma_pago') if datos.get('forma_pago') in dict(FORMAS_PAGO) else 'contado'
    medio = datos.get('medio_pago') if datos.get('medio_pago') in dict(MEDIOS_PAGO) else 'cash'
    vencimiento = None
    if forma == 'credito':
        try:
            vencimiento = date.fromisoformat(str(datos.get('vencimiento') or ''))
        except ValueError:
            raise DocumentoError('El pago a crédito requiere la fecha de vencimiento.')
        if vencimiento <= timezone.localdate():
            raise DocumentoError('La fecha de vencimiento debe ser posterior a hoy.')
    return {'forma_pago': forma, 'medio_pago': medio, 'vencimiento': vencimiento,
            'observaciones': _texto(datos.get('observaciones'), 250)}


def _guardar_lineas(doc, modelo, campo, lineas):
    doc.lineas.all().delete()
    for d in lineas:
        linea = modelo(**{campo: doc}, **d)
        linea.calcular()
        linea.save()
    doc.recalcular()


# ---------------------------------------------------------------------------------------------------------------------
# Documento soporte
# ---------------------------------------------------------------------------------------------------------------------
def guardar_documento(datos, usuario, documento=None):
    """Crea o edita (mientras no esté validado) un documento soporte. Solo lo guarda en el sistema: no va a la DIAN."""
    proveedor = Client.objects.filter(pk=datos.get('proveedor')).first()
    if proveedor is None:
        raise DocumentoError('Busque y seleccione el proveedor.')
    lineas = _lineas_desde(datos.get('lineas'))
    pago = _pago_desde(datos)
    with transaction.atomic():
        if documento is not None:
            documento = DocumentoSoporte.objects.select_for_update().get(pk=documento.pk)
            if documento.validado:
                raise DocumentoError(f'El documento soporte {documento.numero} ya fue validado por la DIAN: no se puede editar.')
        else:
            documento = DocumentoSoporte(usuario=usuario)
        documento.proveedor = proveedor
        for campo, valor in pago.items():
            setattr(documento, campo, valor)
        documento.estado_dian = 'pendiente' if documento.estado_dian != 'error' else 'error'
        documento.save()
        _guardar_lineas(documento, DocumentoSoporteLinea, 'documento', lineas)
    return documento


# ---------------------------------------------------------------------------------------------------------------------
# Nota de ajuste
# ---------------------------------------------------------------------------------------------------------------------
def guardar_nota(datos, usuario):
    """Crea una nota de ajuste a un documento soporte ya validado. La anulación copia exactamente sus líneas."""
    documento = DocumentoSoporte.objects.select_related('proveedor').filter(pk=datos.get('documento')).first()
    if documento is None:
        raise DocumentoError('Busque y seleccione el documento soporte.')
    if not documento.validado:
        raise DocumentoError('El documento soporte aún no está validado por la DIAN: corríjalo o elimínelo en vez de hacerle una nota.')
    concepto = str(datos.get('concepto') or CONCEPTO_ANULACION)
    if concepto not in dict(CONCEPTOS_AJUSTE):
        raise DocumentoError('Seleccione el motivo de la nota de ajuste.')
    if concepto == CONCEPTO_ANULACION:
        if documento.notas_ajuste.filter(concepto=CONCEPTO_ANULACION).exists():
            raise DocumentoError('Ese documento soporte ya tiene una nota de anulación.')
        lineas = [{'producto': l.producto, 'codigo': l.codigo, 'nombre': l.nombre, 'cantidad': l.cantidad, 'precio': l.precio,
                   'descuento': l.descuento, 'impuesto': l.impuesto, 'retenciones': list(l.retenciones or [])}
                  for l in documento.lineas.select_related('producto').order_by('id')]
    else:
        lineas = _lineas_desde(datos.get('lineas'))
    pago = _pago_desde(datos)
    with transaction.atomic():
        nota = NotaAjuste(usuario=usuario, documento=documento, proveedor=documento.proveedor, concepto=concepto, **pago)
        nota.save()
        _guardar_lineas(nota, NotaAjusteLinea, 'nota', lineas)
    if concepto != CONCEPTO_ANULACION and nota.total > documento.total:
        logger.info('La nota de ajuste %s supera el total del documento soporte %s', nota.id, documento.id)
    return nota


# ---------------------------------------------------------------------------------------------------------------------
# Validar, eliminar, archivos
# ---------------------------------------------------------------------------------------------------------------------
def _mensaje_factus(respuesta):
    mensaje = str(respuesta.get('error'))
    detalle = respuesta.get('detail')
    if detalle:
        mensaje += ': ' + (detalle if isinstance(detalle, str) else json.dumps(detalle, ensure_ascii=False))
    return mensaje


def validar(modelo, pk, request=None):
    """Envía el documento (o la nota) a la DIAN por Factus y guarda lo que responde. Devuelve {'numero', 'avisos'}."""
    kind = 'adjustment' if modelo is NotaAjuste else 'support'
    with transaction.atomic():
        try:
            doc = modelo.objects.select_for_update(nowait=True).get(pk=pk)
        except modelo.DoesNotExist:
            raise DocumentoError('El documento no existe.')
        except DatabaseError:
            raise DocumentoError('Este documento ya se está validando. Espere unos segundos y actualice la lista.')
        if doc.validado:
            raise DocumentoError(f'Ya fue validado (N° {doc.numero}).')
        if not doc.lineas.exists():
            raise DocumentoError('No tiene productos ni servicios.')
        numero_ds = None
        if kind == 'adjustment':
            numero_ds = doc.documento.numero
            if not numero_ds:
                raise DocumentoError('El documento soporte de esta nota no tiene número DIAN.')
        rango = factus.get_support_numbering_range(kind)
        fallo = rango.get('error') if 'error' in rango else None
        if fallo is None:
            respuesta = factus.create_support(kind, doc, doc.referencia, numbering_range_id=rango.get('id'),
                                              support_document_number=numero_ds)
            if 'error' in respuesta:
                fallo = _mensaje_factus(respuesta)
            else:
                datos = factus.parse_support_response(respuesta, kind)
                if not datos['number']:
                    fallo = 'Factus no devolvió el número del documento validado.'
        if fallo is None:
            doc.numero = datos['number']
            doc.cuds = datos['cuds'][:200]
            doc.qr_url = datos['qr'][:500]
            doc.pdf_url = datos['public_url'][:500]
            doc.prefijo = str(datos['prefix'])[:20]
            doc.resolucion = str(datos['resolution'])[:40]
            doc.estado_dian = 'validado'
            doc.error_dian = ''
            doc.validado_en = timezone.now()
            doc.save()
    if fallo is not None:
        modelo.objects.filter(pk=pk).update(estado_dian='error', error_dian=fallo[:4000])
        raise DocumentoError(fallo)

    return {'numero': doc.numero, 'avisos': []}


def eliminar(modelo, pk):
    """Elimina un documento que la DIAN no ha validado (también en Factus, por si quedó pendiente allá)."""
    kind = 'adjustment' if modelo is NotaAjuste else 'support'
    doc = modelo.objects.filter(pk=pk).first()
    if doc is None:
        raise DocumentoError('El documento no existe.')
    if doc.validado:
        raise DocumentoError('Ya fue validado por la DIAN: no se puede eliminar. '
                             + ('Corríjalo con una nota de ajuste.' if kind == 'support' else ''))
    if kind == 'support' and doc.notas_ajuste.exists():
        raise DocumentoError('Tiene notas de ajuste: no se puede eliminar.')
    if doc.estado_dian == 'error':
        respuesta = factus.delete_support(kind, doc.referencia)
        if 'error' in respuesta and 'configur' not in str(respuesta.get('error')).lower():
            raise DocumentoError(_mensaje_factus(respuesta))
    doc.delete()


def archivo(doc, tipo='pdf'):
    kind = 'adjustment' if isinstance(doc, NotaAjuste) else 'support'
    if not doc.numero:
        raise DocumentoError('Aún no ha sido validado por la DIAN.')
    contenido = factus.download_support_file(kind, doc.numero, tipo)
    if isinstance(contenido, dict):
        raise DocumentoError(contenido.get('error') or 'No fue posible descargar el archivo.')
    return contenido
