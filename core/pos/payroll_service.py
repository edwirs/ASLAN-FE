"""Envío de la nómina electrónica a la DIAN (por Factus) y su eliminación con nota de ajuste.

Lo usan la pantalla de la nómina y el comando de pruebas del sandbox, para que ambos hagan exactamente lo mismo.
Cada función devuelve ``{'ok': True, ...}`` o ``{'error': 'texto para el usuario'}``.
"""
from datetime import datetime

from django.utils import timezone

from core.pos import payroll_electronic as engine
from core.services import factus


def error_text(result):
    """Mensaje completo (error + detalle) de una respuesta de Factus con error."""
    detail = factus.format_factus_detail(result.get('detail'))
    return f"{result.get('error', 'Error de Factus')}" + (f'\n{detail}' if detail else '')


def _data(body):
    data = body.get('data', body) if isinstance(body, dict) else {}
    return data if isinstance(data, dict) else {}


def parse_factus_datetime(text):
    for fmt in ('%d-%m-%Y %I:%M:%S %p', '%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M:%S'):
        try:
            return timezone.make_aware(datetime.strptime(str(text).strip(), fmt), engine.BOGOTA)
        except ValueError:
            continue
    return timezone.now()


def send(payroll):
    """Recalcula, valida y envía la nómina. Deja el resultado guardado en el documento."""
    if not payroll.is_editable:
        return {'error': 'Esta nómina ya fue validada o eliminada.'}
    engine.recalculate(payroll)
    problems = engine.validate_for_send(payroll)
    if problems:
        return {'error': 'Corrija esto antes de enviar:\n- ' + '\n- '.join(problems), 'problems': problems}

    # Un envío anterior rechazado puede seguir existiendo en Factus: se elimina para reenviar con una referencia nueva.
    if payroll.reference_code:
        cleanup = factus.delete_payroll(payroll.reference_code)
        if 'error' in cleanup:
            return {'error': 'No se pudo limpiar el envío anterior en Factus:\n' + error_text(cleanup)}

    numbering = factus.get_payroll_numbering_range(adjustment=False)
    range_id = numbering.get('id') if 'error' not in numbering else None
    payroll.send_attempts += 1
    payroll.reference_code = engine.make_reference_code(payroll)
    payload = engine.build_payload(payroll, range_id)
    payroll.request_payload = payload
    result = factus.create_payroll(payload)

    if 'error' in result:
        payroll.status = 'rejected'
        payroll.last_error = error_text(result)
        detail = result.get('detail')
        payroll.response_body = detail if isinstance(detail, (dict, list)) else {'detail': str(detail or '')}
        payroll.save()
        return {'error': payroll.last_error}

    data = _data(result)
    payroll.response_body = result
    payroll.number = str(data.get('number') or '')
    payroll.cune = str(data.get('cune') or '')
    payroll.qr = str(data.get('qr') or '')
    payroll.dian_errors = data.get('errors') or {}
    if data.get('is_validated'):
        payroll.status = 'validated'
        payroll.validated_at = parse_factus_datetime(data['validated_at']) if data.get('validated_at') else timezone.now()
        payroll.last_error = ''
        payroll.save()
        return {'ok': True, 'number': payroll.number}
    payroll.status = 'rejected'
    payroll.last_error = 'La DIAN no validó la nómina.' + ('\n' + factus.format_factus_detail(payroll.dian_errors) if payroll.dian_errors else '')
    payroll.save()
    return {'error': payroll.last_error}


def adjust(payroll):
    """Elimina ante la DIAN una nómina validada (nota de ajuste de eliminación)."""
    if payroll.status != 'validated':
        return {'error': 'Solo una nómina validada por la DIAN se elimina con nota de ajuste.'}
    numbering = factus.get_payroll_numbering_range(adjustment=True)
    range_id = numbering.get('id') if 'error' not in numbering else None
    reference = f'NAJ{payroll.pk}-{datetime.now():%y%m%d%H%M%S}'
    result = factus.create_adjustment_payroll(payroll.number, reference, range_id)
    if 'error' in result:
        return {'error': error_text(result)}
    data = _data(result)
    if not data.get('is_validated'):
        return {'error': 'La DIAN no validó la nota de ajuste.' + ('\n' + factus.format_factus_detail(data.get('errors')) if data.get('errors') else '')}
    payroll.adjustment_reference = reference
    payroll.adjustment_number = str(data.get('number') or '')
    payroll.adjustment_cune = str(data.get('cune') or '')
    payroll.adjustment_at = timezone.now()
    payroll.status = 'deleted'
    payroll.save()
    return {'ok': True, 'number': payroll.adjustment_number}


def discard_draft(payroll):
    """Borra un documento sin validar (y, si ya se había enviado, también en Factus)."""
    if payroll.status not in ('draft', 'rejected'):
        return {'error': 'Solo se pueden eliminar nóminas sin validar. Una validada se elimina con la nota de ajuste.'}
    if payroll.reference_code:
        result = factus.delete_payroll(payroll.reference_code)
        if 'error' in result:
            return {'error': 'No se pudo eliminar la nómina en Factus:\n' + error_text(result)}
    payroll.delete()
    return {'ok': True}
