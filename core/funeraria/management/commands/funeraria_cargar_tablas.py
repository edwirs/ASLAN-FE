"""Carga en una empresa las tablas iniciales del módulo Servicio funerario (tomadas de «Tabla Convenios» y
«TABLA BÁSICA PARTICULAR»): la tabla particular y los convenios con sus tarifas.

Los servicios son productos de Bodega > Productos (el único catálogo del sistema). Un ítem de las tablas se busca por
nombre entre los productos (sin importar mayúsculas, tildes ni espacios dobles); si no existe se crea como servicio
(sin inventario, IVA excluido, categoría «Servicios»). Luego se parametriza (tabla particular y sala).

Es idempotente: se puede correr varias veces. No cambia valores ya editados en el sistema salvo con --actualizar.
Los clientes se buscan por número de documento (sin dígito de verificación); si no existen se crean.

    python manage.py funeraria_cargar_tablas --schema demo [--salas 3] [--actualizar]
"""
import re
import unicodedata
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django_tenants.utils import get_tenant_model, schema_context

# (grupo, nombre, tabla particular, venta, costo, usa sala, horas de sala)
TABLA_PARTICULAR = [
    ('funerario', 'DILIGENCIAS', 'basico', 75000, 60000, False, 24),
    ('funerario', 'TRÁMITES', 'basico', 75000, 60000, False, 24),
    ('funerario', 'TRASLADO LOCAL', 'basico', 75000, 60000, False, 24),
    ('funerario', 'TRASLADO 2DO BOGOTÁ', 'adicional', 500000, 400000, False, 24),
    ('funerario', 'TRASLADO 3ER REGIONAL', 'adicional', 312500, 250000, False, 24),
    ('funerario', 'PRESERVACIÓN', 'basico', 187500, 150000, False, 24),
    ('funerario', 'COFRE PLAN', 'basico', 370000, 350000, False, 24),
    ('funerario', 'COFRE TAPA CRUZ', 'adicional', 700000, 700000, False, 24),
    ('funerario', 'COFRE SEMILUJO', 'adicional', 1200000, 1200000, False, 24),
    ('funerario', 'COFRE LUJO', 'adicional', 2300000, 2300000, False, 24),
    ('funerario', 'SALA BÁSICA 1', 'basico', 550000, 550000, True, 24),
    ('funerario', 'SALA 2 NIVEL', 'adicional', 650000, 650000, True, 24),
    ('funerario', 'SALA ESPECIAL', 'adicional', 750000, 750000, True, 24),
    ('funerario', 'SALA ADICIONAL', 'adicional', 0, 0, True, 24),
    ('funerario', 'DÍA ADICIONAL', 'adicional', 400000, 400000, False, 24),
    ('funerario', 'SALA MEDIO TIEMPO', 'adicional', 300500, 300500, True, 12),
    ('funerario', 'EXEQUIAS / USO SALA', 'adicional', 0, 0, False, 24),
    ('funerario', 'OFRENDAS', 'adicional', 0, 100000, False, 24),
    ('funerario', 'OFRENDAS RELIGIOSAS', 'adicional', 100000, 100000, False, 24),
    ('funerario', 'OFRENDAS CASCADA 2', 'adicional', 0, 0, False, 24),
    ('funerario', 'CINTA Y RAMO', 'basico', 50000, 50000, False, 24),
    ('funerario', 'CORONA', 'adicional', 0, 0, False, 24),
    ('agencia', 'AVISOS', 'basico', 35000, 35000, False, 24),
    ('agencia', 'AVISOS ELECTRÓNICOS', 'adicional', 20000, 0, False, 24),
    ('agencia', 'LIBRO OBITUARIO', 'basico', 20000, 20000, False, 24),
    ('agencia', 'CAFETERÍA', 'basico', 125000, 100000, False, 24),
    ('agencia', 'ACOMPAÑAMIENTO VEHICULAR', 'adicional', 0, 0, False, 24),
    ('agencia', 'CARROZA 1', 'basico', 150000, 100000, False, 24),
    ('agencia', 'CARROZA 2', 'adicional', 300000, 250000, False, 24),
    ('agencia', 'BUS LOCAL', 'adicional', 150000, 150000, False, 24),
    ('agencia', 'BUS REGIONAL FACATATIVÁ - CREMACIÓN JPC', 'adicional', 400000, 400000, False, 24),
    ('agencia', 'BUS REGIONAL MADRID - CREMACIÓN JPC', 'adicional', 450000, 450000, False, 24),
    ('agencia', 'ACOMPAÑAMIENTO MUSICAL', 'adicional', 0, 0, False, 24),
    ('agencia', 'CANTOR DANIEL', 'adicional', 180000, 130000, False, 24),
    ('agencia', 'CANTOR - TRANSMISIÓN', 'adicional', 280000, 280000, False, 24),
    ('agencia', 'TRANSMISIÓN EXEQUIAS', 'adicional', 100000, 100000, False, 24),
    ('agencia', 'CANTOR ORIANA SOLA', 'adicional', 250000, 200000, False, 24),
    ('agencia', 'CANTOR INDIVIDUAL DANIEL (SOPRANO, VIOLÍN)', 'adicional', 500000, 350000, False, 24),
    ('agencia', 'CANTOR INDIVIDUAL ORIANA', 'adicional', 750000, 600000, False, 24),
    ('agencia', 'ROSARIO', 'basico', 40000, 40000, False, 24),
    ('agencia', 'ROSARIO CANTOR', 'adicional', 150000, 100000, False, 24),
    ('destino', 'INHUMACIÓN', 'adicional', 2045000, 2045000, False, 24),
    ('destino', 'CREMACIÓN', 'adicional', 1100000, 1000000, False, 24),
    ('destino', 'SERVICIO FUNERARIO NEONATOS CREMACIÓN', 'adicional', 0, 0, False, 24),
]

# Servicios que solo se venden por convenio (no están en la tabla particular)
SERVICIOS_CONVENIO = [
    ('LABORATORIO', False, 24), ('SALA DE VELACIÓN', True, 24), ('SERVICIO COMPLETO', False, 24),
    ('SERVICIO COMPLETO LOCAL', False, 24), ('SERVICIO COMPLETO + TRASLADO', False, 24), ('SERVICIO BÁSICO', False, 24),
    ('FINAL O INICIAL', False, 24), ('FINAL', False, 24), ('TRASLADO', False, 24), ('TRASLADO 80', False, 24),
    ('TRASLADO JPC', False, 24), ('CARROZA JPC', False, 24), ('PENSIONADOS', False, 24),
]

# (prestación en, documento, tipo doc, nombre, dirección, teléfono, [(servicio, valor)])
CONVENIOS = [
    ('FACA - MADRID', '800215065-4', 'NIT', 'COOPSERPARK SAS', 'CRA 11 No 69 - 37 Bogotá', '3450188',
     [('LABORATORIO', 150187), ('SALA DE VELACIÓN', 525938), ('SALA MEDIO TIEMPO', 300500)]),
    ('FACATATIVA', '800192105-1', 'NIT', 'RECORDAR PREVISION EXEQUIAL TOTAL SAS', 'Carrera 7 No. 71-52 Torre A', '7482888',
     [('SERVICIO COMPLETO', 1732929), ('FINAL O INICIAL', 1057190), ('TRASLADO 80', 292178)]),
    ('FACATATIVA', '901668658-1', 'NIT', 'PREVENIR PREVISION FUNERARIA SAS', 'CRA 13 No. 43 A 45 BOGOTA', '3134534839',
     [('SERVICIO COMPLETO', 1188000), ('TRASLADO JPC', 250000)]),
    ('FACATATIVA', '890919160-5', 'NIT', 'PLENITUD PROTECCION S.A.', 'CRA 15 No. 31 B 06 BOGOTA', '3146842090',
     [('SERVICIO COMPLETO', 1200000), ('TRASLADO', 220000)]),
    ('FACATATIVA', '900511771-8', 'NIT', 'LA LUZ ASISTENCIA INTEGRAL SAS', 'CALLE 33 A No. 13-31 BOGOTA', '3202131',
     [('SERVICIO COMPLETO', 1550000), ('TRASLADO', 250000), ('FINAL', 800000), ('SALA DE VELACIÓN', 600000)]),
    ('FACATATIVA', '830087666-1', 'NIT', 'LA ASCENSION SA', 'CRA 21 No. 33-28 Bogotá', '3389090',
     [('SERVICIO COMPLETO', 1550000), ('FINAL', 800000)]),
    ('FACATATIVA', '810006036-0', 'NIT', 'PROMOTORA LA AURORA SA', 'CALLE 72 A No. 20-70 BOGOTA', '2554216',
     [('SERVICIO COMPLETO + TRASLADO', 2030000)]),
    ('FACATATIVA', '860516881-8', 'NIT', 'CENTRAL COOPERATIVA DE SERVICIOS FUNERARIOS', 'Carrera 15 No. 97-60 Bogotá', '6460000',
     [('SERVICIO COMPLETO LOCAL', 1342347), ('TRASLADO', 180992), ('FINAL O INICIAL', 828692)]),
    ('FACATATIVA', '901514128-9', 'NIT', 'EXEQUIALES MUNEVAR SAS', 'CL 34 N. 17-09 B TEUSAQUILLO', '3103251092',
     [('SERVICIO COMPLETO LOCAL', 2060000)]),
    ('FUNZA', '901936085-1', 'NIT', 'GRUPO EMPRESARIAL GYV SAS', 'CL 13 No. 15-19 FUNZA', '3502629520',
     [('SALA DE VELACIÓN', 550000)]),
    ('SASAIMA', '900368259-5', 'NIT', 'EXEQUIALES DE PAZ SAN REMO SAS', 'CL 7 CASA CAMPESINA - CENTRO', '3105332522',
     [('LABORATORIO', 150000), ('SALA DE VELACIÓN', 500000)]),
    ('FACATATIVA', '900434872-3', 'NIT', 'SERVI-EXEQUIALES SAS', 'Calle 11 No. 24-220 Barrio Los Álamos', '3204831328',
     [('SERVICIO COMPLETO', 1670000), ('TRASLADO', 250000)]),
    ('FACATATIVA', '901908978-4', 'NIT', 'JERUSALEN PREVISION EXEQUIAL SAS', 'Calle 2 No 3-26 Facatativá', '3142995398',
     [('SALA DE VELACIÓN', 600000), ('LABORATORIO', 250000)]),
    ('BOGOTA', '860067786-9', 'NIT', 'GRUPO GAVIRIA SAS', 'CR 13 No. 43 A-45 BOGOTA', '6018889771',
     [('SERVICIO BÁSICO', 1850000)]),
    ('BOGOTA', '830068396-5', 'NIT', 'MATRIX ASSIST', 'CRA 17 No. 141-61 BOGOTA', '3208315639',
     [('SERVICIO BÁSICO', 1500000), ('CARROZA JPC', 250000)]),
    ('BOGOTA', '860402837-3', 'NIT', 'INVERSIONES MONTESACRO', 'CL 33 A No. 15-44 BOGOTA', '3231594',
     [('FINAL', 800000)]),
    ('BOGOTA', '79267110', 'CC', 'JAIME SEGURA', 'CRA 10 D No. 31-15 SUR 2DO PISO BARRIO COUNTRY SUR', '3213747842',
     [('SERVICIO BÁSICO', 2555000)]),
    ('BOGOTA', '1033735080', 'CC', 'JAIME ANTONIO VELANDIA CARO', 'Diagonal 62 No. 19B-11 Sur', '3102601417',
     [('PENSIONADOS', 8700000)]),
]



def normalizar(texto):
    sin_tildes = unicodedata.normalize('NFKD', texto).encode('ascii', 'ignore').decode()
    return re.sub(r'\s+', ' ', sin_tildes).strip().upper()


SALAS = [('Sala 1', '#2563eb'), ('Sala 2', '#16a34a'), ('Sala 3', '#dc2626'), ('Sala 4', '#9333ea'), ('Sala 5', '#ea580c')]


class Command(BaseCommand):
    help = 'Carga la tabla particular y los convenios con sus tarifas del módulo Servicio funerario (como productos).'

    def add_arguments(self, parser):
        parser.add_argument('--schema', required=True, help='Esquema de la empresa (p. ej. demo).')
        parser.add_argument('--salas', type=int, default=0, help='Crea esta cantidad de salas de ejemplo si la empresa no tiene salas (máx. 5).')
        parser.add_argument('--actualizar', action='store_true', help='Sobrescribe valores, grupos y tarifas que ya existan.')

    def handle(self, *args, **o):
        if not get_tenant_model().objects.filter(schema_name=o['schema']).exclude(schema_name='public').exists():
            raise CommandError(f'No existe la empresa «{o["schema"]}».')
        with schema_context(o['schema']), transaction.atomic():
            self.cargar(o['actualizar'], min(max(o['salas'], 0), len(SALAS)))

    def cargar(self, actualizar, num_salas):
        from core.funeraria.models import ClienteFunerario, ProductoFunerario, Sala, Tarifa
        from core.pos.models import Category, Client, DocumentType, Product

        categoria = Category.objects.filter(name__iexact='Servicios').first() or Category.objects.create(name='Servicios')
        por_nombre = {}
        for prod in Product.objects.order_by('id'):
            por_nombre.setdefault(normalizar(prod.name), prod)
        codigos = [int(c) for c in Product.objects.values_list('code', flat=True) if str(c).isdigit()]
        siguiente = [max(codigos, default=0) + 1]
        creados = [0]

        def producto(nombre, venta=0, costo=0):
            """El producto con ese nombre; si no existe, se crea como servicio. Devuelve (producto, nuevo)."""
            prod = por_nombre.get(normalizar(nombre))
            if prod is not None:
                return prod, False
            while Product.objects.filter(code=str(siguiente[0])).exists():
                siguiente[0] += 1
            prod = Product.objects.create(name=nombre, code=str(siguiente[0]), category=categoria, price=Decimal(costo),
                                          pvp=Decimal(venta), is_service=True, with_tax=False, tax='iva_excluido')
            siguiente[0] += 1
            por_nombre[normalizar(nombre)] = prod
            creados[0] += 1
            return prod, True

        parametrizados = 0
        for orden, (grupo, nombre, tabla, venta, costo, sala, horas) in enumerate(TABLA_PARTICULAR, start=1):
            prod, nuevo = producto(nombre, venta, costo)
            if not nuevo and actualizar:
                Product.objects.filter(pk=prod.pk).update(pvp=Decimal(venta), price=Decimal(costo))
            valores = {'grupo': grupo, 'tabla_particular': tabla, 'usa_sala': sala, 'horas_sala': horas, 'orden': orden}
            cfg, nueva = ProductoFunerario.objects.get_or_create(producto=prod, defaults=valores)
            parametrizados += nueva
            if not nueva and actualizar:
                ProductoFunerario.objects.filter(pk=cfg.pk).update(**valores)
        for nombre, sala, horas in SERVICIOS_CONVENIO:
            prod, _ = producto(nombre)
            if sala:
                parametrizados += ProductoFunerario.objects.get_or_create(producto=prod, defaults={
                    'grupo': 'funerario', 'tabla_particular': '', 'usa_sala': True, 'horas_sala': horas, 'orden': 900})[1]
        self.stdout.write(f'Productos: {creados[0]} creados en «{categoria.name}», {parametrizados} parametrizados.')

        tipos = {d.abbreviation: d for d in DocumentType.objects.all()}
        clientes_nuevos = tarifas_nuevas = 0
        for zona, documento, tipo_doc, nombre, direccion, telefono, tarifas in CONVENIOS:
            dni, _, dv = documento.partition('-')
            cliente = Client.objects.filter(dni=dni).first()
            if cliente is None:
                if tipo_doc not in tipos:
                    raise CommandError(f'No existe el tipo de documento {tipo_doc}.')
                cliente = Client.objects.create(
                    document_type=tipos[tipo_doc], dni=dni, dv=dv or None, names=nombre, address=direccion, mobile=telefono[:10],
                    person_type='juridica' if tipo_doc == 'NIT' else 'natural')
                clientes_nuevos += 1
            perfil, _ = ClienteFunerario.objects.get_or_create(cliente=cliente, defaults={'tipo': 'convenio', 'zona': zona})
            if actualizar:
                perfil.tipo, perfil.zona = 'convenio', zona
                perfil.save(update_fields=['tipo', 'zona'])
            for servicio, valor in tarifas:
                t, nueva = Tarifa.objects.get_or_create(cliente=perfil, producto=producto(servicio)[0], defaults={'valor': Decimal(valor)})
                tarifas_nuevas += nueva
                if not nueva and actualizar and t.valor != Decimal(valor):
                    t.valor = Decimal(valor)
                    t.save(update_fields=['valor'])
        self.stdout.write(f'Convenios: {len(CONVENIOS)} clasificados ({clientes_nuevos} clientes nuevos), {tarifas_nuevas} tarifa(s) creadas.')

        if num_salas and not Sala.objects.exists():
            for orden, (nombre, color) in enumerate(SALAS[:num_salas], start=1):
                Sala.objects.create(nombre=nombre, color=color, orden=orden)
            self.stdout.write(f'Salas: {num_salas} salas de ejemplo creadas.')
        self.stdout.write(self.style.SUCCESS('Listo.'))
