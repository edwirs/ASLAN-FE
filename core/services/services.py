
import os
import logging
import requests
import qrcode
import base64
import zipfile
from mimetypes import guess_type
from io import BytesIO
from django.conf import settings
from django.core.mail import EmailMessage
from django.template.loader import render_to_string
from core.services.factus import download_invoice_attached_document, download_credit_note_attached_document
from core.pos.attachments import RETENTION_DAYS
from core.pos.models import Company

logger = logging.getLogger(__name__)


def image_to_data_uri(image_field):
    """Convierte una imagen local a data URI para el PDF de Chromium."""
    if not image_field:
        return None

    try:
        image_field.open('rb')
        try:
            content = image_field.read()
        finally:
            image_field.close()

        if not content:
            return None

        mime_type = guess_type(image_field.name)[0] or 'application/octet-stream'
        encoded_content = base64.b64encode(content).decode('ascii')
        return f'data:{mime_type};base64,{encoded_content}'
    except Exception:
        logger.exception('No se pudo preparar la imagen para el PDF')
        return None

# ---- Entrega por correo al adquiriente según la DIAN (Anexo técnico de factura electrónica, numeral 9.1) ----
# Asunto: NIT;Nombre del facturador;Número del documento;Código del tipo de documento;Nombre comercial
# Adjunto: un único .zip con el XML AttachedDocument (no el de la factura sola) y, dentro del mismo zip, el PDF; los documentos
# complementarios van dentro de otro .zip incluido en él. Peso máximo por envío: 2 MB.
DIAN_MAX_BYTES = 2 * 1024 * 1024
DIAN_CODIGO_FACTURA = '01'
DIAN_CODIGO_NOTA_CREDITO = '91'


def _company_of(document):
    company = Company.objects.filter(id=document.company_id).first() if getattr(document, 'company_id', None) else None
    return company or Company.objects.filter(is_active=True).first() or Company.objects.first()


def _dian_dv(number):
    """Dígito de verificación de un NIT (algoritmo de la DIAN)."""
    pesos = (3, 7, 13, 17, 19, 23, 29, 37, 41, 43, 47, 53, 59, 67, 71)
    total = sum(int(d) * pesos[i] for i, d in enumerate(reversed(number)))
    resto = total % 11
    return str(11 - resto) if resto > 1 else str(resto)


def _nit_sin_dv(ruc):
    """NIT sin el dígito de verificación (el asunto lleva el NIT, no el DV). Acepta «900123456-7», «900.123.456-7» y,
    si el DV quedó pegado sin guion («9001234567»), lo quita cuando el último dígito es el DV del resto."""
    texto = str(ruc or '').replace('.', '').replace(' ', '')
    if '-' in texto:
        return texto.split('-')[0]
    if texto.isdigit() and len(texto) == 10 and _dian_dv(texto[:-1]) == texto[-1]:
        return texto[:-1]
    return texto


def dian_email_subject(company, number, document_code):
    """Asunto del correo en el formato de la DIAN (el «;» es el separador, por eso se quita de los nombres)."""
    limpio = lambda t: ' '.join(str(t or '').replace(';', ' ').split())
    nit = _nit_sin_dv(limpio(company.ruc if company else ''))
    nombre = limpio(company.name if company else '')
    return ';'.join([nit, nombre, limpio(number), document_code, nombre])


def build_dian_zip(xml_name, xml_content, pdf_name, pdf_content, extra_files=()):
    """Un único .zip con el XML y el PDF; los documentos complementarios, en un .zip dentro del mismo."""
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(xml_name, xml_content)
        zf.writestr(pdf_name, pdf_content)
        if extra_files:
            anexos = BytesIO()
            with zipfile.ZipFile(anexos, 'w', zipfile.ZIP_DEFLATED) as za:
                usados = set()
                for name, content in extra_files:
                    base, n = name, 1
                    while name in usados:   # dos anexos con el mismo nombre no se pisan
                        n += 1
                        name = f'{os.path.splitext(base)[0]} ({n}){os.path.splitext(base)[1]}'
                    usados.add(name)
                    za.writestr(name, content)
            zf.writestr('documentos_complementarios.zip', anexos.getvalue())
    return buffer.getvalue()


def _too_big_message(size, with_extras):
    mb = size / (1024 * 1024)
    if with_extras:
        return (f'El correo pesa {mb:.1f} MB con los documentos anexos y la DIAN permite máximo 2 MB por envío. '
                f'Quite o reduzca los anexos y vuelva a enviarlo.')
    return f'El correo pesa {mb:.1f} MB y la DIAN permite máximo 2 MB por envío.'


def send_sale_electronic_invoice_email(sale, request=None, target_email=None, extra_files=None):
    """Envía la factura como lo pide la DIAN: un único .zip con el XML y el PDF, y los documentos anexos en un .zip
    dentro del mismo. ``extra_files``: archivos subidos en este reenvío; van solo en este correo y no se guardan."""
    if sale.email_sent_count >= 4:
        return {
            "success": False,
            "message": "Esta factura ya alcanzó el límite máximo de 4 envíos de correo."
        }

    client = sale.client
    client_email = (target_email or (client.email if client else None) or "").strip() or None

    if not client_email:
        return {
            "success": False, 
            "message": "El cliente no tiene un correo electrónico registrado."
        }

    try:
        number = sale.factus_invoice_id or str(sale.id)
        subject = dian_email_subject(_company_of(sale), number, DIAN_CODIGO_FACTURA)
        message = (
            f"Estimado/a {client.names},\n\n"
            f"Adjunto encontrará un archivo .zip con su factura electrónica #{number}: el XML "
            f"y la representación gráfica (PDF), y los documentos adicionales de su compra si los hay.\n\n"
            f"Gracias por su compra."
        )

        # 1. AttachedDocument de Factus (factura + validación DIAN): es obligatorio en la entrega (sin él no se envía)
        xml_content = download_invoice_attached_document(sale.factus_invoice_id) if sale.factus_invoice_id else None
        if not xml_content or isinstance(xml_content, dict):
            return {
                "success": False,
                "message": "No fue posible obtener de Factus el XML (AttachedDocument) de la factura: no se envió el correo.",
            }

        # 2. Generar el PDF de la factura con Chromium. No se envía un correo
        # incompleto si el motor de PDF no está disponible.
        pdf_content = generate_internal_sale_pdf(sale, request=request)
        if not pdf_content:
            return {
                "success": False,
                "message": "No fue posible generar el PDF de la factura para el correo.",
            }

        # 3. Documentos anexos de la factura (los guardados al registrarla): van en cada envío, también en los reenvíos
        extras = []
        for stored in sale.get_attachments():
            field = getattr(stored, 'file', stored)
            name = stored.get_name() if hasattr(stored, 'get_name') else os.path.basename(field.name)
            try:
                field.open('rb')
                try:
                    content = field.read()
                finally:
                    field.close()
            except Exception:
                logger.exception('No se pudo leer el anexo %s de la factura %s', name, sale.id)
                return {
                    "success": False,
                    "message": f'No se pudo leer el documento anexo «{name}»: no se envió el correo. '
                               f'Edite la factura y vuelva a cargarlo.',
                }
            if content:
                extras.append((name, content))

        # 4. Archivos que se adjuntan al reenviar (no se guardan)
        for uploaded in extra_files or []:
            uploaded.seek(0)
            content = uploaded.read()
            if content:
                extras.append((os.path.basename(uploaded.name), content))

        # 5. Un único .zip (XML + PDF + anexos en su propio .zip), como lo pide la DIAN
        zip_content = build_dian_zip(f"factura_{number}.xml", xml_content, f"factura_{number}.pdf", pdf_content, extras)
        if len(zip_content) > DIAN_MAX_BYTES:
            return {"success": False, "message": _too_big_message(len(zip_content), bool(extras))}

        email = EmailMessage(subject, message, settings.DEFAULT_FROM_EMAIL, [client_email])
        email.attach(f"factura_{number}.zip", zip_content, "application/zip")

        # Enviar correo
        email.send(fail_silently=False)

        # Actualizar contador
        sale.email_sent_count += 1
        sale.save(update_fields=['email_sent_count'])

        message = f"Correo enviado exitosamente (Envío {sale.email_sent_count} de 4)."
        purged = sale.get_purged_attachment_names()
        if purged:
            message += (f" Los documentos anexos ({', '.join(purged)}) ya no están guardados y no se incluyeron "
                        f"(se eliminan a los {RETENTION_DAYS} días).")
        return {
            "success": True,
            "message": message
        }

    except Exception as e:
        logger.exception("Error al enviar el correo de la factura %s", sale.id)
        return {
            "success": False, 
            "message": f"Hubo un error al enviar el correo: {str(e)}"
        }

def generate_internal_sale_pdf(sale, request=None):
    """
    Renderiza la factura con Chromium y devuelve el PDF en memoria.
    """
    try:
        from playwright.sync_api import sync_playwright

        # 1. BÚSQUEDA BLINDADA DE LA COMPAÑÍA
        company = None
        
        # Intentar obtener la compañía a través de la relación de la venta
        if sale.company_id:
            company = Company.objects.filter(id=sale.company_id).first()
            
        # Si por alguna razón aún es nula, tomar la primera compañía activa del sistema
        if not company:
            company = Company.objects.filter(is_active=True).first() or Company.objects.first()

        # Extraer las propiedades del objeto de forma segura para pasarlas planas
        c_name = company.name if company else "Compañía sin nombre"
        c_ruc = company.ruc if company else "N/A"
        c_email = company.email if company else ""
        c_address = company.address if company else ""
        c_image = image_to_data_uri(company.image) if company and company.image else None

        # Generar la imagen QR en Base64 usando la URL que guardaste de Factus
        qr_data_to_encode = sale.factus_qr_url if sale.factus_qr_url else sale.factus_cufe
        qr_base64 = generate_qr_base64_from_url(qr_data_to_encode)

        # Contexto que necesite tu plantilla HTML de factura
        context = {
            'sale': sale,
            'details': sale.saledetail_set.select_related('product'),
            'company': company,
            'company_name': c_name,
            'company_ruc': c_ruc,
            'company_email': c_email,
            'company_address': c_address,
            'company_image_path': c_image,
            'qr_base64': qr_base64,
        }
        
        html_string = render_to_string('salefe/format/invoice.html', context, request=request)

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                page.emulate_media(media='print')
                page.set_content(html_string, wait_until='load')
                return page.pdf(
                    print_background=True,
                    prefer_css_page_size=True,
                )
            finally:
                browser.close()
    except Exception:
        logger.exception("Error generando el PDF interno para la venta %s", sale.id)
        return None


def send_credit_note_electronic_email(credit_note, request=None, target_email=None):
    if credit_note.email_sent_count >= 4:
        return {
            "success": False,
            "message": "Esta nota crédito ya alcanzó el límite máximo de 4 envíos de correo."
        }

    client = credit_note.client
    client_email = (target_email or (client.email if client else None) or "").strip() or None

    if not client_email:
        return {
            "success": False,
            "message": "El cliente no tiene un correo electrónico registrado."
        }

    try:
        number = credit_note.factus_credit_note_number or str(credit_note.id)
        subject = dian_email_subject(_company_of(credit_note), number, DIAN_CODIGO_NOTA_CREDITO)
        message = (
            f"Estimado/a {client.names},\n\n"
            f"Adjunto encontrará un archivo .zip con su nota crédito electrónica #{number}: el XML "
            f"y la representación gráfica (PDF).\n\n"
            f"Gracias por su preferencia."
        )

        # 1. AttachedDocument de Factus (nota + validación DIAN): es obligatorio en la entrega (sin él no se envía)
        xml_content = (download_credit_note_attached_document(credit_note.factus_credit_note_number)
                       if credit_note.factus_credit_note_number else None)
        if not xml_content or isinstance(xml_content, dict):
            return {
                "success": False,
                "message": "No fue posible obtener de Factus el XML (AttachedDocument) de la nota crédito: no se envió el correo.",
            }

        # 2. Generar el PDF de la nota crédito con Chromium. No se envía un
        # correo incompleto si el motor de PDF no está disponible.
        pdf_content = generate_internal_credit_note_pdf(credit_note, request=request)
        if not pdf_content:
            return {
                "success": False,
                "message": "No fue posible generar el PDF de la nota crédito para el correo.",
            }

        # 3. Un único .zip con el XML y el PDF, como lo pide la DIAN
        zip_content = build_dian_zip(f"nota_credito_{number}.xml", xml_content, f"nota_credito_{number}.pdf", pdf_content)
        if len(zip_content) > DIAN_MAX_BYTES:
            return {"success": False, "message": _too_big_message(len(zip_content), False)}

        email = EmailMessage(subject, message, settings.DEFAULT_FROM_EMAIL, [client_email])
        email.attach(f"nota_credito_{number}.zip", zip_content, "application/zip")

        email.send(fail_silently=False)

        credit_note.email_sent_count += 1
        credit_note.save(update_fields=['email_sent_count'])

        return {
            "success": True,
            "message": f"Correo enviado exitosamente (Envío {credit_note.email_sent_count} de 4)."
        }

    except Exception as e:
        logger.exception("Error al enviar el correo de la nota crédito %s", credit_note.id)
        return {
            "success": False,
            "message": f"Hubo un error al enviar el correo: {str(e)}"
        }


def generate_internal_credit_note_pdf(credit_note, request=None):
    """
    Renderiza la nota crédito con Chromium y devuelve el PDF en memoria.
    """
    try:
        from playwright.sync_api import sync_playwright

        company = None
        if credit_note.company_id:
            company = Company.objects.filter(id=credit_note.company_id).first()
        if not company:
            company = Company.objects.filter(is_active=True).first() or Company.objects.first()

        c_name = company.name if company else "Compañía sin nombre"
        c_ruc = company.ruc if company else "N/A"
        c_email = company.email if company else ""
        c_address = company.address if company else ""
        c_image = image_to_data_uri(company.image) if company and company.image else None

        qr_data_to_encode = credit_note.factus_qr_url if credit_note.factus_qr_url else credit_note.factus_cufe
        qr_base64 = generate_qr_base64_from_url(qr_data_to_encode)

        context = {
            'credit_note': credit_note,
            'details': credit_note.creditnotedetail_set.select_related('product'),
            'company': company,
            'company_name': c_name,
            'company_ruc': c_ruc,
            'company_email': c_email,
            'company_address': c_address,
            'company_image_path': c_image,
            'qr_base64': qr_base64,
        }

        html_string = render_to_string('creditnotefe/format/invoice.html', context, request=request)

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                page.emulate_media(media='print')
                page.set_content(html_string, wait_until='load')
                return page.pdf(
                    print_background=True,
                    prefer_css_page_size=True,
                )
            finally:
                browser.close()
    except Exception:
        logger.exception("Error generando el PDF interno para la nota crédito %s", credit_note.id)
        return None

def generate_qr_base64_from_url(url):
    """Convierte una URL o texto en una imagen QR codificada en Base64"""
    try:
        if not url:
            return None
        qr = qrcode.QRCode(box_size=3, border=1)
        qr.add_data(url)
        qr.make(fit=True)
        img = qr.make_image(fill_color="black", back_color="white")
        
        buffer = BytesIO()
        img.save(buffer, format="PNG")
        img_str = base64.b64encode(buffer.getvalue()).decode("utf-8")
        return f"data:image/png;base64,{img_str}"
    except Exception:
        return None
