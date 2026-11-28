"""Lote de pruebas de nómina electrónica que exige Factus para habilitar producción (mínimo 20, con datos distintos).

Cubre: salarios distintos, varios colaboradores, prima, cesantías, vacaciones, licencias, incapacidades, horas extra y
recargos, deducciones especiales, ingreso y retiro en el mes, y meses diferentes.

Por defecto NO envía nada: arma cada nómina, la valida y muestra el resultado (y el JSON con ``--json``).
Con ``--enviar`` las manda al SANDBOX de Factus (se niega a correr si la credencial activa no es de sandbox).
Con ``--ajustes N`` elimina N de las nóminas validadas con nota de ajuste (fase 2 del sandbox).

Todo se hace en una transacción que se revierte al final (no quedan empleados ni nóminas de prueba en la empresa),
salvo que se use ``--conservar``.

    python manage.py probar_nomina_sandbox --schema demo
    python manage.py probar_nomina_sandbox --schema demo --enviar
    python manage.py probar_nomina_sandbox --schema demo --enviar --ajustes 3
"""
import json
from datetime import date

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django_tenants.utils import schema_context

from core.pos import payroll_electronic as engine
from core.pos import payroll_service as service
from core.pos.models import Employee, ElectronicPayroll, ElectronicPayrollConcept, FactusCredential, Municipio


class Rollback(Exception):
    pass


YEAR = 2026


class Lote:
    """Arma los empleados y escenarios de prueba."""

    def __init__(self, municipality):
        self.municipality = municipality
        self.employees = {}

    def employee(self, key, salary, name, **extra):
        if key not in self.employees:
            first, surname = name.split()
            self.employees[key] = Employee.objects.create(
                dni=f'99{len(self.employees) + 1:08d}', names=name, first_name=first, first_surname=surname, second_surname='Prueba',
                salary=salary, base_salary=extra.pop('base_salary', salary), birth_date=date(1990, 5, 20), start_date=extra.pop('start_date', date(2023, 3, 15)),
                address='Carrera 27 # 36-14', municipality=self.municipality, contract_type=extra.pop('contract_type', 'I'),
                payment_method_code='47', bank_name='Bancolombia', account_type='2', account_number=f'0123456{len(self.employees)}',
                eps='Sura', afp='Porvenir', arl='Sura', **extra)
        return self.employees[key]

    @staticmethod
    def doc(emp, month, period='4', days=None):
        payroll = ElectronicPayroll.objects.create(
            employee=emp, year=YEAR, month=month, period_code=period, payment_dates=engine.default_payment_dates(YEAR, month, period),
            days_worked=days if days is not None else engine.worked_days_in_month(emp, YEAR, month))
        return payroll

    @staticmethod
    def add(payroll, kind, code, type_code='', qty=None, pct=None, amount=None, start=None, end=None, desc=''):
        suggestion = engine.suggest(payroll, code, type_code, qty)
        ElectronicPayrollConcept.objects.create(
            payroll=payroll, kind=kind, code=code, type_code=type_code, quantity=qty, percentage=pct if pct is not None else suggestion['percentage'],
            amount=amount if amount is not None else suggestion['amount'], description=desc,
            start_date=engine.parse_local(start), end_date=engine.parse_local(end))

    def scenarios(self):
        """[(descripción, documento)] — 29 pruebas."""
        add, doc, emp = self.add, self.doc, self.employee
        out = []

        def case(text, payroll):
            engine.recalculate(payroll)
            out.append((text, payroll))

        # --- Salarios y colaboradores distintos
        case('Salario mínimo, mensual', doc(emp('min', 1750905, 'Ana Torres'), 1, '5'))
        case('Salario 2.500.000, quincenal', doc(emp('mid', 2500000, 'Luis Rojas'), 1))
        case('Salario 3.800.000 (sin auxilio de transporte), quincenal', doc(emp('alt', 3800000, 'Marta Diaz'), 2))
        case('Salario 8.500.000 (fondo de solidaridad), mensual', doc(emp('top', 8500000, 'Pedro Gomez'), 2, '5'))
        case('Salario integral, mensual', doc(emp('int', 25000000, 'Sofia Cano', has_integral_salary=True), 3, '5'))
        case('Pensionado activo (no cotiza pensión), quincenal', doc(emp('pen', 1900000, 'Jorge Vega', worker_subtype='01'), 3))

        # --- Esquema 70/30 (parte salarial + parte no salarial)
        case('70/30 con bono de alimentación (3.000.000 = 2.100.000 + 900.000)', doc(emp('s73', 3000000, 'Elena Mora', base_salary=2100000), 4))
        case('70/30 con auxilio no salarial, quincenal (4.000.000 = 2.800.000 + 1.200.000)',
             doc(emp('s73b', 4000000, 'Raul Pinto', base_salary=2800000, non_salary_concept='auxi:2'), 4))
        p = doc(emp('s73', 3000000, 'Elena Mora', base_salary=2100000), 6)
        add(p, 'accrual', 'prim', '1', qty=180)
        case('70/30 con prima (la prima se liquida sobre la parte salarial)', p)

        # --- Prestaciones
        p = doc(emp('mid', 2500000, 'Luis Rojas'), 6)
        add(p, 'accrual', 'prim', '1', qty=180)
        case('Prima de servicios (junio)', p)
        p = doc(emp('min', 1750905, 'Ana Torres'), 11)
        add(p, 'accrual', 'prim', '1', qty=150)
        case('Prima de servicios (noviembre, 150 días)', p)
        p = doc(emp('alt', 3800000, 'Marta Diaz'), 4)
        add(p, 'accrual', 'cesa', '1', qty=360)
        add(p, 'accrual', 'cesa', '2', qty=360)
        case('Cesantías e intereses de cesantías', p)

        # --- Vacaciones, licencias, incapacidades
        p = doc(emp('mid', 2500000, 'Luis Rojas'), 7)
        add(p, 'accrual', 'vaca', '1', qty=15, start='2026-07-06', end='2026-07-24')
        case('Vacaciones disfrutadas (15 días)', p)
        p = doc(emp('top', 8500000, 'Pedro Gomez'), 8, '5')
        add(p, 'accrual', 'vaca', '2', qty=5)
        case('Vacaciones compensadas en dinero', p)
        p = doc(emp('min', 1750905, 'Ana Torres'), 5)
        add(p, 'accrual', 'lice', '2', qty=3, start='2026-05-12', end='2026-05-14')
        case('Licencia remunerada', p)
        p = doc(emp('alt', 3800000, 'Marta Diaz'), 9, '5')
        add(p, 'accrual', 'lice', '1', qty=18, start='2026-09-01', end='2026-09-18')
        case('Licencia de maternidad (18 días)', p)
        p = doc(emp('mid', 2500000, 'Luis Rojas'), 10)
        add(p, 'accrual', 'lice', '3', qty=4, start='2026-10-05', end='2026-10-08', amount=0)
        case('Licencia no remunerada', p)
        p = doc(emp('min', 1750905, 'Ana Torres'), 4)
        add(p, 'accrual', 'inca', '1', qty=4, start='2026-04-14', end='2026-04-17')
        case('Incapacidad común', p)
        p = doc(emp('top', 8500000, 'Pedro Gomez'), 5, '5')
        add(p, 'accrual', 'inca', '3', qty=6, start='2026-05-04', end='2026-05-09')
        case('Incapacidad laboral', p)

        # --- Horas extra y recargos
        p = doc(emp('min', 1750905, 'Ana Torres'), 3)
        add(p, 'accrual', 'hora', '1', qty=5, start='2026-03-06T18:00', end='2026-03-06T23:00')
        case('Horas extra diurnas', p)
        p = doc(emp('mid', 2500000, 'Luis Rojas'), 4)
        add(p, 'accrual', 'hora', '2', qty=3, start='2026-04-11T22:00', end='2026-04-12T01:00')
        add(p, 'accrual', 'hora', '3', qty=4, start='2026-04-18T22:00', end='2026-04-19T02:00')
        case('Horas extra nocturnas y recargo nocturno', p)
        p = doc(emp('alt', 3800000, 'Marta Diaz'), 6)
        add(p, 'accrual', 'hora', '4', qty=2, start='2026-06-07T08:00', end='2026-06-07T10:00')
        add(p, 'accrual', 'hora', '5', qty=6, start='2026-06-14T08:00', end='2026-06-14T14:00')
        add(p, 'accrual', 'hora', '6', qty=2, start='2026-06-21T20:00', end='2026-06-21T22:00')
        add(p, 'accrual', 'hora', '7', qty=3, start='2026-06-28T22:00', end='2026-06-29T01:00')
        case('Horas extra y recargos dominicales y festivos', p)

        # --- Otros devengados y deducciones
        p = doc(emp('mid', 2500000, 'Luis Rojas'), 8)
        add(p, 'accrual', 'comi', amount=300000)
        add(p, 'accrual', 'boni', '1', amount=150000)
        add(p, 'accrual', 'boni', '2', amount=100000)
        case('Comisiones y bonificaciones', p)
        p = doc(emp('min', 1750905, 'Ana Torres'), 9)
        add(p, 'accrual', 'auxi', '2', amount=80000)
        add(p, 'accrual', 'bono', '4', amount=120000)
        add(p, 'accrual', 'otro', '1', amount=50000, desc='Reconocimiento por antigüedad')
        case('Auxilio, bono de alimentación y otro concepto', p)
        p = doc(emp('top', 8500000, 'Pedro Gomez'), 7, '5')
        add(p, 'deduction', 'rete', amount=180000)
        add(p, 'deduction', 'libr', amount=250000, desc='Libranza Banco Popular')
        add(p, 'deduction', 'sind', pct=1, amount=85000)
        case('Retención en la fuente, libranza y sindicato', p)
        p = doc(emp('alt', 3800000, 'Marta Diaz'), 10)
        add(p, 'accrual', 'anti', amount=500000)
        add(p, 'deduction', 'anti', amount=500000)
        add(p, 'deduction', 'otra', amount=40000)
        case('Anticipo, descuento del anticipo y otra deducción', p)

        # --- Ingreso y retiro en el mes
        case('Ingreso en el mes (días parciales)', doc(emp('new', 2200000, 'Camilo Ruiz', start_date=date(YEAR, 5, 12)), 5))
        retiring = emp('out', 2000000, 'Diana Mora', start_date=date(2025, 2, 3), retire_date=date(YEAR, 6, 18))
        case('Retiro en el mes (días parciales)', doc(retiring, 6))

        # --- Meses diferentes
        case('Mes de febrero, salario mínimo, mensual', doc(emp('min', 1750905, 'Ana Torres'), 2, '5'))
        return out


class Command(BaseCommand):
    help = 'Lote de 20+ pruebas de nómina electrónica para el sandbox de Factus (por defecto solo arma y valida, no envía).'

    def add_arguments(self, parser):
        parser.add_argument('--schema', default='demo', help='Esquema (empresa) donde se arman las pruebas.')
        parser.add_argument('--enviar', action='store_true', help='Envía las nóminas al SANDBOX de Factus.')
        parser.add_argument('--ajustes', type=int, default=0, help='Con --enviar: elimina N nóminas validadas con nota de ajuste.')
        parser.add_argument('--json', action='store_true', help='Muestra el JSON de cada nómina.')
        parser.add_argument('--conservar', action='store_true', help='No revertir: deja los empleados y nóminas de prueba en la empresa.')

    def handle(self, *args, **opts):
        with schema_context(opts['schema']):
            if opts['enviar']:
                config = FactusCredential.objects.filter(is_active=True, purpose='payroll').first()
                if not config:
                    raise CommandError('No hay una credencial de Factus activa para nómina electrónica (Configuraciones > Credenciales Factus).')
                if config.environment != 'sandbox':
                    raise CommandError(f'La credencial activa («{config}») no es de sandbox: no se envían pruebas a producción.')
                self.stdout.write(f'Credencial: {config} → {config.api_url}')
            try:
                with transaction.atomic():
                    self.run_batch(opts)
                    if not opts['conservar']:
                        raise Rollback()
            except Rollback:
                self.stdout.write(self.style.WARNING('\nPruebas revertidas: no quedó ningún empleado ni nómina de prueba en la empresa.'))

    def run_batch(self, opts):
        municipality = Municipio.objects.filter(codigo='68001').first() or Municipio.objects.first()
        if not municipality:
            raise CommandError('No hay municipios cargados.')
        scenarios = Lote(municipality).scenarios()
        self.stdout.write(f'{len(scenarios)} pruebas armadas\n')
        validated, failed = [], 0
        for number, (text, payroll) in enumerate(scenarios, start=1):
            problems = engine.validate_for_send(payroll)
            status = 'OK' if not problems else 'CON PROBLEMAS'
            line = f'{number:>2}. {text:<62} devengado ${payroll.total_accruals:>13,.2f}  neto ${payroll.net_balance:>13,.2f}  [{status}]'
            if problems:
                failed += 1
                self.stdout.write(self.style.ERROR(line))
                for problem in problems:
                    self.stdout.write(f'      - {problem}')
                continue
            if opts['json']:
                self.stdout.write(json.dumps(engine.build_payload(payroll), ensure_ascii=False, indent=2))
            if opts['enviar']:
                result = service.send(payroll)
                if 'error' in result:
                    failed += 1
                    self.stdout.write(self.style.ERROR(line + '  → RECHAZADA'))
                    self.stdout.write('      ' + result['error'].replace('\n', '\n      '))
                else:
                    validated.append(payroll)
                    self.stdout.write(self.style.SUCCESS(line + f'  → VALIDADA Nº {result["number"]}'))
            else:
                self.stdout.write(line)

        if opts['enviar'] and opts['ajustes']:
            self.stdout.write('\nNotas de ajuste (eliminación):')
            for payroll in validated[:opts['ajustes']]:
                result = service.adjust(payroll)
                if 'error' in result:
                    failed += 1
                    self.stdout.write(self.style.ERROR(f'  Nómina {payroll.number}: {result["error"]}'))
                else:
                    self.stdout.write(self.style.SUCCESS(f'  Nómina {payroll.number} eliminada con la nota de ajuste {result["number"]}'))

        resumen = f'\nTotal: {len(scenarios)} · con problemas/rechazadas: {failed}'
        self.stdout.write(self.style.SUCCESS(resumen) if not failed else self.style.ERROR(resumen))
        if not opts['enviar']:
            self.stdout.write('Modo local: no se envió nada a Factus. Use --enviar para mandarlas al sandbox.')
