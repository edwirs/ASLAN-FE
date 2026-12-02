from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase

from core.pos import payroll_electronic as pe
from core.tenants import estado

PARAMS = {'year': 2026, 'minimum_wage': Decimal('1750905'), 'transport_allowance': Decimal('249095'), 'monthly_hours': Decimal('220'), 'source': 'test'}


def fake_payroll(salary, integral=False, base=None):
    """``salary`` = remuneración total; ``base`` = salario base (parte salarial), igual al total si no se indica."""
    employee = SimpleNamespace(salary=Decimal(salary), base_salary=Decimal(base if base is not None else salary), has_integral_salary=integral)
    return SimpleNamespace(employee=employee, year=2026, month=10)


class PayrollCalculationTests(SimpleTestCase):
    """Reglas de cálculo de la nómina electrónica que no dependen de la base de datos."""

    def test_default_payment_dates(self):
        self.assertEqual(pe.default_payment_dates(2026, 10, '4'), ['2026-10-15', '2026-10-31'])
        self.assertEqual(pe.default_payment_dates(2026, 2, '5'), ['2026-02-28'])

    def test_worked_days_commercial_month(self):
        full = SimpleNamespace(start_date=date(2024, 1, 1), retire_date=None)
        self.assertEqual(pe.worked_days_in_month(full, 2026, 10), 30)
        self.assertEqual(pe.worked_days_in_month(full, 2026, 2), 30)   # febrero cuenta 30
        joins = SimpleNamespace(start_date=date(2026, 10, 10), retire_date=None)
        self.assertEqual(pe.worked_days_in_month(joins, 2026, 10), 21)
        leaves = SimpleNamespace(start_date=date(2024, 1, 1), retire_date=date(2026, 6, 18))
        self.assertEqual(pe.worked_days_in_month(leaves, 2026, 6), 18)
        not_yet = SimpleNamespace(start_date=date(2026, 11, 1), retire_date=None)
        self.assertEqual(pe.worked_days_in_month(not_yet, 2026, 10), 0)

    def test_solidarity_fund_rates(self):
        self.assertIsNone(pe.solidarity_rates(3.9))
        self.assertEqual(pe.solidarity_rates(4), (Decimal('0.5'), Decimal('0.5')))      # 1 % en total
        self.assertEqual(pe.solidarity_rates(10), (Decimal('0.5'), Decimal('0.5')))
        self.assertEqual(pe.solidarity_rates(16.5), (Decimal('0.5'), Decimal('0.7')))   # 1,2 %
        self.assertEqual(pe.solidarity_rates(25), (Decimal('0.5'), Decimal('1.5')))     # 2 %

    @mock.patch.object(pe, 'get_parameters', return_value=PARAMS)
    def test_hour_suggestions_use_legal_percentages(self, _):
        payroll = fake_payroll(2800000)   # valor hora = 2.800.000 / 220
        extra = pe.suggest(payroll, 'hora', '1', 5)      # extra diurna: hora completa + 25 %
        self.assertEqual(extra['amount'], Decimal('79545.45'))
        self.assertEqual(extra['percentage'], Decimal('25'))
        surcharge = pe.suggest(payroll, 'hora', '3', 3)   # recargo nocturno: solo el 35 %
        self.assertEqual(surcharge['amount'], Decimal('13363.64'))

    @mock.patch.object(pe, 'get_parameters', return_value=PARAMS)
    def test_leave_and_sickness_suggestions(self, _):
        payroll = fake_payroll(3000000)   # día = 100.000
        self.assertEqual(pe.suggest(payroll, 'vaca', '1', 15)['amount'], Decimal('1500000.00'))
        self.assertEqual(pe.suggest(payroll, 'lice', '3', 4)['amount'], Decimal('0'))
        # Incapacidad común: 2 días al 100 % y el resto al 66,67 % (nunca menos del mínimo diario).
        self.assertEqual(pe.suggest(payroll, 'inca', '1', 4)['amount'], Decimal('333340.00'))
        self.assertEqual(pe.suggest(payroll, 'inca', '3', 6)['amount'], Decimal('600000.00'))

    @mock.patch.object(pe, 'get_parameters', return_value=PARAMS)
    def test_prima_and_cesantias_include_transport_allowance_only_up_to_two_minimum_wages(self, _):
        low = fake_payroll(2000000)
        self.assertEqual(pe.suggest(low, 'prim', '1', 180)['amount'], Decimal('1124547.50'))     # (2.000.000 + 249.095) / 2
        high = fake_payroll(4000000)
        self.assertEqual(pe.suggest(high, 'prim', '1', 180)['amount'], Decimal('2000000.00'))    # sin auxilio
        interest = pe.suggest(low, 'cesa', '2', 360)
        self.assertEqual(interest['percentage'], Decimal('12'))
        self.assertEqual(interest['amount'], Decimal('269891.40'))

    @mock.patch.object(pe, 'get_parameters', return_value=PARAMS)
    def test_suggestions_use_the_salary_base_not_the_total(self, _):
        # Esquema 70/30: remuneración total 3.000.000, salario base (70 %) 2.100.000 -> el día vale 70.000.
        payroll = fake_payroll(3000000, base=2100000)
        self.assertEqual(pe.suggest(payroll, 'vaca', '1', 10)['amount'], Decimal('700000.00'))
        self.assertEqual(pe._salary(payroll), Decimal('2100000'))

    @mock.patch.object(pe, 'get_parameters', return_value=PARAMS)
    def test_ibc_adds_only_the_excess_over_forty_percent_non_salary(self, _):
        payroll = SimpleNamespace(employee=SimpleNamespace(salary=Decimal(0), base_salary=Decimal('2100000'), has_integral_salary=False), days_worked=30, year=2026, month=10)
        # 70/30: lo no salarial es 30 % (< 40 %): el IBC es solo la parte salarial.
        self.assertEqual(pe.compute_ibc(payroll, PARAMS, Decimal('2100000'), [], Decimal('900000')), Decimal('2100000.00'))
        # 50 % no salarial: el exceso sobre el 40 % de la remuneración total (4.200.000 * 0,4 = 1.680.000) se suma al IBC.
        self.assertEqual(pe.compute_ibc(payroll, PARAMS, Decimal('2100000'), [], Decimal('2100000')), Decimal('2520000.00'))

    def test_catalog_covers_every_manual_concept_with_a_label(self):
        for kind, items in pe.CATALOG.items():
            for code, spec in items.items():
                self.assertIn(spec['shape'], ('object', 'array'), f'{kind}.{code}')
                self.assertTrue(spec['label'])
        manual = pe.catalog_for_ui()
        self.assertNotIn('suel', [c['code'] for c in manual['accrual']])   # los automáticos no se agregan a mano
        self.assertIn('hora', [c['code'] for c in manual['accrual']])


class ModulesTests(SimpleTestCase):
    """Los módulos contratados controlan qué ve cada empresa."""

    @staticmethod
    def empresa(**modulos):
        base = {'modulo_restaurante': True, 'modulo_facturacion_electronica': True, 'modulo_nomina': True, 'modulo_nomina_electronica': False}
        return SimpleNamespace(**{**base, **modulos})

    def test_electronic_payroll_requires_the_payroll_module(self):
        self.assertIn('nomina_electronica', estado.modulos_activos(self.empresa(modulo_nomina_electronica=True)))
        self.assertNotIn('nomina_electronica', estado.modulos_activos(self.empresa(modulo_nomina=False, modulo_nomina_electronica=True)))

    def test_factus_credentials_are_shared_by_invoicing_and_electronic_payroll(self):
        only_payroll = self.empresa(modulo_facturacion_electronica=False, modulo_nomina_electronica=True)
        self.assertNotIn('factus_credentials', estado.items_ocultos(estado.modulos_activos(only_payroll)))
        self.assertTrue(estado.modulo_contratado(only_payroll, 'factus'))
        neither = self.empresa(modulo_facturacion_electronica=False)
        self.assertIn('factus_credentials', estado.items_ocultos(estado.modulos_activos(neither)))
        self.assertFalse(estado.modulo_contratado(neither, 'factus'))

    def test_electronic_payroll_has_no_menu_item_of_its_own(self):
        """La nómina electrónica vive dentro de «Nóminas»: un solo módulo en el menú."""
        from core.security import registry
        keys = [item.key for item in registry.iter_items()]
        self.assertIn('payroll', keys)
        self.assertNotIn('electronic_payroll', keys)
        self.assertEqual(registry.validate(), [])   # sus permisos siguen asignados a un módulo


class PayrollPeriodTests(SimpleTestCase):
    """Periodos quincenales/mensuales, días trabajados, festivos de Colombia y plazo de la DIAN."""

    def setUp(self):
        from core.pos import payroll_period
        self.period = payroll_period

    def employee(self, start=date(2024, 1, 1), retire=None):
        return SimpleNamespace(start_date=start, retire_date=retire)

    def test_period_bounds(self):
        p = self.period
        self.assertEqual(p.period_bounds(2026, 10, 'Q1'), (date(2026, 10, 1), date(2026, 10, 15)))
        self.assertEqual(p.period_bounds(2026, 2, 'Q2'), (date(2026, 2, 16), date(2026, 2, 28)))
        self.assertEqual(p.period_bounds(2026, 10, 'M'), (date(2026, 10, 1), date(2026, 10, 31)))

    def test_full_periods_are_commercial_days(self):
        p = self.period
        emp = self.employee()
        self.assertEqual([p.worked_days_in_period(emp, 2026, 10, t) for t in ('Q1', 'Q2', 'M')], [15, 15, 30])
        self.assertEqual([p.worked_days_in_period(emp, 2026, 2, t) for t in ('Q1', 'Q2', 'M')], [15, 15, 30])   # febrero también cuenta 30

    def test_joining_and_leaving_inside_a_period(self):
        p = self.period
        joins = self.employee(start=date(2026, 10, 10))
        self.assertEqual([p.worked_days_in_period(joins, 2026, 10, t) for t in ('Q1', 'Q2', 'M')], [6, 15, 21])
        leaves = self.employee(retire=date(2026, 10, 18))
        self.assertEqual([p.worked_days_in_period(leaves, 2026, 10, t) for t in ('Q1', 'Q2', 'M')], [15, 3, 18])
        leaves_on_last_day = self.employee(retire=date(2026, 10, 31))
        self.assertEqual(p.worked_days_in_period(leaves_on_last_day, 2026, 10, 'Q2'), 15)
        february = self.employee(start=date(2026, 2, 20))
        self.assertEqual(p.worked_days_in_period(february, 2026, 2, 'Q2'), 11)
        self.assertEqual(p.worked_days_in_period(self.employee(start=date(2026, 11, 1)), 2026, 10, 'M'), 0)
        self.assertEqual(p.worked_days_in_period(self.employee(retire=date(2026, 9, 30)), 2026, 10, 'M'), 0)

    def test_colombian_holidays_2026(self):
        holidays = self.period.colombian_holidays(2026)
        expected = {date(2026, 1, 1), date(2026, 1, 12), date(2026, 3, 23), date(2026, 4, 2), date(2026, 4, 3), date(2026, 5, 1), date(2026, 5, 18),
                    date(2026, 6, 8), date(2026, 6, 15), date(2026, 6, 29), date(2026, 7, 20), date(2026, 8, 7), date(2026, 8, 17),
                    date(2026, 10, 12), date(2026, 11, 2), date(2026, 11, 16), date(2026, 12, 8), date(2026, 12, 25)}
        self.assertEqual(holidays, expected)

    def test_dian_deadline_is_the_tenth_business_day_of_next_month(self):
        # Noviembre de 2026: festivos el 2 y el 16 -> los días hábiles 1 a 10 terminan el 17.
        self.assertEqual(self.period.dian_deadline(2026, 10), date(2026, 11, 17))
        # Diciembre -> enero del año siguiente (festivos: 1 de enero y Reyes trasladado al lunes 11).
        self.assertEqual(self.period.dian_deadline(2026, 12), date(2027, 1, 18))


class SalarySegmentsTests(SimpleTestCase):
    """Reparto de los días de un periodo entre el salario anterior y el nuevo cuando hubo un cambio dentro del periodo."""

    BASE = (date(2024, 1, 1), Decimal('2000000'), Decimal('2000000'))

    def split(self, history, low, high, days, worked=None, month=10):
        return pe.split_salary_segments(history, 2026, month, low, high, worked or (low, high), days, (Decimal('2000000'), Decimal('2000000')))

    def test_without_history_everything_uses_the_current_salary(self):
        self.assertEqual(self.split([], 1, 15, 15), [(15, Decimal('2000000'), Decimal('2000000'))])

    def test_a_change_before_the_period_applies_to_all_days(self):
        history = [self.BASE, (date(2026, 9, 1), Decimal('2400000'), Decimal('2400000'))]
        self.assertEqual(self.split(history, 1, 15, 15), [(15, Decimal('2400000'), Decimal('2400000'))])

    def test_a_change_inside_the_period_splits_the_days(self):
        history = [self.BASE, (date(2026, 10, 10), Decimal('2400000'), Decimal('2400000'))]
        # Q1 (1-15): del 1 al 9 con el salario viejo (9 días) y del 10 al 15 con el nuevo (6 días).
        self.assertEqual(self.split(history, 1, 15, 15), [(9, Decimal('2000000'), Decimal('2000000')), (6, Decimal('2400000'), Decimal('2400000'))])
        # Q2 (16-30): todo con el nuevo.
        self.assertEqual(self.split(history, 16, 30, 15), [(15, Decimal('2400000'), Decimal('2400000'))])
        # Mes completo: 9 días con el viejo y 21 con el nuevo.
        self.assertEqual(self.split(history, 1, 30, 30), [(9, Decimal('2000000'), Decimal('2000000')), (21, Decimal('2400000'), Decimal('2400000'))])

    def test_a_change_on_the_first_day_of_the_period_is_not_split(self):
        history = [self.BASE, (date(2026, 10, 16), Decimal('2400000'), Decimal('2400000'))]
        self.assertEqual(self.split(history, 16, 30, 15), [(15, Decimal('2400000'), Decimal('2400000'))])
        self.assertEqual(self.split(history, 1, 15, 15), [(15, Decimal('2000000'), Decimal('2000000'))])

    def test_split_respects_days_edited_by_hand_and_hire_dates(self):
        history = [self.BASE, (date(2026, 10, 10), Decimal('2400000'), Decimal('2400000'))]
        # El documento tiene 12 días (se editó a mano): la diferencia se carga al último tramo.
        self.assertEqual(self.split(history, 1, 15, 12), [(9, Decimal('2000000'), Decimal('2000000')), (3, Decimal('2400000'), Decimal('2400000'))])
        # Ingresó el día 12: solo hay días con el salario nuevo.
        self.assertEqual(self.split(history, 1, 15, 4, worked=(12, 15)), [(4, Decimal('2400000'), Decimal('2400000'))])

    def test_the_30_70_split_changes_with_the_salary(self):
        history = [(date(2024, 1, 1), Decimal('3000000'), Decimal('2100000')), (date(2026, 10, 10), Decimal('3500000'), Decimal('2450000'))]
        self.assertEqual(self.split(history, 1, 15, 15), [(9, Decimal('3000000'), Decimal('2100000')), (6, Decimal('3500000'), Decimal('2450000'))])


class LeaveSplitTests(SimpleTestCase):
    """Reparto de una ausencia con fechas entre los periodos de nómina."""

    def setUp(self):
        from core.pos import payroll_leaves
        self.leaves = payroll_leaves

    def leave(self, start, end):
        return SimpleNamespace(start_date=start, end_date=end)

    def test_leave_inside_one_fortnight(self):
        lv = self.leave(date(2026, 10, 5), date(2026, 10, 9))
        self.assertEqual(self.leaves.days_in_period(lv, 2026, 10, 'Q1'), (5, date(2026, 10, 5), date(2026, 10, 9)))
        self.assertEqual(self.leaves.days_in_period(lv, 2026, 10, 'Q2')[0], 0)

    def test_leave_crossing_the_fifteenth_is_split_between_fortnights(self):
        lv = self.leave(date(2026, 10, 12), date(2026, 10, 20))   # 9 días: 4 en Q1 (12-15) y 5 en Q2 (16-20)
        self.assertEqual(self.leaves.days_in_period(lv, 2026, 10, 'Q1'), (4, date(2026, 10, 12), date(2026, 10, 15)))
        self.assertEqual(self.leaves.days_in_period(lv, 2026, 10, 'Q2'), (5, date(2026, 10, 16), date(2026, 10, 20)))
        self.assertEqual(self.leaves.days_in_period(lv, 2026, 10, 'M')[0], 9)
        self.assertEqual(self.leaves.total_days(lv), 9)

    def test_leave_crossing_months(self):
        lv = self.leave(date(2026, 10, 28), date(2026, 11, 3))   # 28,29,30(31),1,2,3 → octubre: 3 días comerciales (28, 29, 30); noviembre: 3
        self.assertEqual(self.leaves.days_in_period(lv, 2026, 10, 'Q2')[0], 3)
        self.assertEqual(self.leaves.days_in_period(lv, 2026, 11, 'Q1')[0], 3)
        self.assertEqual(self.leaves.total_days(lv), 6)

    def test_days_before_a_period_count_for_the_first_two_sickness_days(self):
        lv = self.leave(date(2026, 10, 14), date(2026, 10, 18))   # 14, 15 en Q1 y 16, 17, 18 en Q2
        self.assertEqual(self.leaves.days_before_period(lv, 2026, 10, 'Q1'), 0)
        self.assertEqual(self.leaves.days_before_period(lv, 2026, 10, 'Q2'), 2)   # ya pasaron los 2 primeros días
        later = self.leave(date(2026, 9, 25), date(2026, 10, 3))
        self.assertEqual(self.leaves.days_before_period(later, 2026, 10, 'Q1'), 6)   # 25..30 de septiembre


class InstallmentTests(SimpleTestCase):
    """Descuento de préstamos y adelantos en cuotas dentro de la nómina."""

    def setUp(self):
        from core.pos import payroll_period
        self.period = payroll_period

    @staticmethod
    def tx(pk, balance, quota=None):
        return SimpleNamespace(id=pk, balance=Decimal(balance), amount=Decimal(balance), installment_amount=Decimal(quota) if quota else None)

    def test_due_amount_is_the_quota_or_the_whole_balance(self):
        self.assertEqual(self.period.due_amount(self.tx(1, 300000, 100000)), Decimal('100000'))
        self.assertEqual(self.period.due_amount(self.tx(2, 60000, 100000)), Decimal('60000'))   # última cuota: lo que quede
        self.assertEqual(self.period.due_amount(self.tx(3, 50000)), Decimal('50000'))            # sin cuotas: todo

    def test_allocation_pays_each_quota_first_oldest_first(self):
        loan, advance = self.tx(1, 300000, 100000), self.tx(2, 50000)
        applied = {tx.id: amount for tx, amount in self.period.allocate_deduction([loan, advance], Decimal('150000'))}
        self.assertEqual(applied, {1: Decimal('100000'), 2: Decimal('50000')})
        # Si se descuenta menos que la suma de las cuotas, se paga primero lo más antiguo.
        applied = {tx.id: amount for tx, amount in self.period.allocate_deduction([loan, advance], Decimal('120000'))}
        self.assertEqual(applied, {1: Decimal('100000'), 2: Decimal('20000')})
        # Si se descuenta más, el excedente abona al saldo (sin pasar de lo que se debe).
        applied = {tx.id: amount for tx, amount in self.period.allocate_deduction([loan, advance], Decimal('400000'))}
        self.assertEqual(applied, {1: Decimal('300000'), 2: Decimal('50000')})


class BenefitDaysTests(SimpleTestCase):
    """Días comerciales para prima, cesantías y vacaciones."""

    def setUp(self):
        from core.pos import payroll_benefits
        self.pb = payroll_benefits

    def employee(self, start=date(2020, 1, 1), retire=None):
        return SimpleNamespace(start_date=start, retire_date=retire, pk=None)

    def test_semester_and_year_bounds(self):
        self.assertEqual(self.pb.semester_bounds(2026, 1), (date(2026, 1, 1), date(2026, 6, 30)))
        self.assertEqual(self.pb.semester_bounds(2026, 2), (date(2026, 7, 1), date(2026, 12, 31)))
        self.assertEqual(self.pb.year_bounds(2026), (date(2026, 1, 1), date(2026, 12, 31)))

    def test_a_full_semester_and_year_are_180_and_360_commercial_days(self):
        emp = self.employee()
        self.assertEqual(self.pb.worked_days(emp, *self.pb.semester_bounds(2026, 1)), 180)
        self.assertEqual(self.pb.worked_days(emp, *self.pb.semester_bounds(2026, 2)), 180)
        self.assertEqual(self.pb.worked_days(emp, *self.pb.year_bounds(2026)), 360)

    def test_hire_and_retire_dates_shorten_the_days(self):
        self.assertEqual(self.pb.worked_days(self.employee(start=date(2026, 3, 15)), *self.pb.semester_bounds(2026, 1)), 106)
        self.assertEqual(self.pb.worked_days(self.employee(retire=date(2026, 10, 20)), *self.pb.semester_bounds(2026, 2)), 110)
        self.assertEqual(self.pb.worked_days(self.employee(retire=date(2026, 10, 20)), *self.pb.year_bounds(2026)), 290)
        self.assertEqual(self.pb.worked_days(self.employee(start=date(2026, 8, 1)), *self.pb.semester_bounds(2026, 1)), 0)

    def test_february_counts_as_thirty_days(self):
        # Retiro el 28 de febrero: enero y febrero completos = 60 días.
        self.assertEqual(self.pb.worked_days(self.employee(retire=date(2026, 2, 28)), *self.pb.year_bounds(2026)), 60)


class PayrollGuideTests(SimpleTestCase):
    """Reglas de fechas de la guía del flujo: cuándo empieza a avisar y en qué color."""

    def test_window_starts_30_days_before_and_lasts_15_days_after(self):
        from core.pos import payroll_guide as guide
        deadline = date(2026, 12, 20)
        self.assertFalse(guide._in_window(date(2026, 11, 19), deadline))   # todavía falta mucho
        self.assertTrue(guide._in_window(date(2026, 11, 20), deadline))    # empieza 30 días antes
        self.assertTrue(guide._in_window(date(2026, 12, 20), deadline))
        self.assertTrue(guide._in_window(date(2027, 1, 4), deadline))      # 15 días después sigue avisando
        self.assertFalse(guide._in_window(date(2027, 1, 5), deadline))

    def test_reminder_turns_red_when_close_or_overdue(self):
        from core.pos import payroll_guide as guide
        deadline = date(2026, 6, 30)
        self.assertEqual(guide._reminder(date(2026, 6, 1), deadline, 'x', 'y', '/', 'z')['level'], 'warning')
        self.assertEqual(guide._reminder(date(2026, 6, 25), deadline, 'x', 'y', '/', 'z')['level'], 'danger')
        self.assertEqual(guide._reminder(date(2026, 7, 3), deadline, 'x', 'y', '/', 'z')['level'], 'danger')
        self.assertIn('venció hace 3 día(s)', guide._reminder(date(2026, 7, 3), deadline, 'x', 'y', '/', 'z')['text'])

    def test_season_of_a_run(self):
        from core.pos import payroll_guide as guide
        run = lambda year, month: SimpleNamespace(year=year, month=month)
        self.assertEqual([(k, y, s) for _, k, y, s in guide._season(run(2026, 6))], [('prima', 2026, 1)])
        self.assertEqual([(k, y, s) for _, k, y, s in guide._season(run(2026, 12))], [('prima', 2026, 2)])
        self.assertEqual([(k, y, s) for _, k, y, s in guide._season(run(2027, 1))], [('intereses', 2026, 0)])
        self.assertEqual(guide._season(run(2026, 9)), [])

    def test_basic_problems_of_an_employee(self):
        from core.pos import payroll_guide as guide
        ok = SimpleNamespace(salary=Decimal('2000000'), base_salary=Decimal('1400000'), start_date=date(2025, 1, 1))
        self.assertEqual(guide._basic_problems(ok), [])
        bad = SimpleNamespace(salary=Decimal('0'), base_salary=Decimal('0'), start_date=None)
        self.assertEqual(len(guide._basic_problems(bad)), 3)
        over = SimpleNamespace(salary=Decimal('1000000'), base_salary=Decimal('1200000'), start_date=date(2025, 1, 1))
        self.assertEqual(len(guide._basic_problems(over)), 1)


class SaleFeImportTests(SimpleTestCase):
    """Validación del formulario «Importar factura de otro proveedor» (no toca la base ni Factus)."""

    CUFE = 'a1' * 48

    def form(self, **changes):
        data = {'number': 'fe 2680', 'cufe': self.CUFE, 'issue_date': '2026-06-16', 'expected_total': '1.550.000'.replace('.', ''),
                'customer': {'document_code': '31', 'identification': '830.087.666-1', 'names': 'LA ASCENSION SA'},
                'items': [{'name': 'Servicio funerario', 'quantity': '1', 'price': '1550000', 'tax': 'iva_excluido'}],
                'payment': {'type': 'credit', 'due_date': '2026-07-16', 'method': 'cash'}}
        data.update(changes)
        return data

    def parse(self, **changes):
        from core.pos import salefe_import
        return salefe_import.parse_form(self.form(**changes), today=date(2026, 12, 1))

    def test_normalizes_number_and_nit(self):
        data = self.parse()
        self.assertEqual(data['number'], 'FE2680')
        self.assertEqual(data['customer']['identification'], '830087666')   # sin puntos ni dígito de verificación
        self.assertEqual(data['customer']['person_type'], 'juridica')
        self.assertEqual(data['total'], Decimal('1550000.00'))
        self.assertTrue(data['payment']['credit'])

    def test_total_includes_tax_and_must_match(self):
        data = self.parse(items=[{'name': 'x', 'quantity': '2', 'price': '100', 'tax': 'iva_19'}], expected_total='238')
        self.assertEqual(data['total'], Decimal('238.00'))
        with self.assertRaises(Exception) as ctx:
            self.parse(expected_total='1549000')
        self.assertIn('Los ítems suman', str(ctx.exception))
        self.parse(expected_total='1550000.60')   # 1 peso de tolerancia, igual que Factus

    def test_rejects_bad_cufe_number_and_dates(self):
        for changes in ({'cufe': 'abc'}, {'cufe': 'z' * 96}, {'number': ''}, {'number': '2680-FE'}, {'issue_date': '2027-01-01'},
                        {'issue_date': ''}, {'items': []}, {'payment': {'type': 'credit', 'due_date': '2026-05-01'}},
                        {'payment': {'type': 'credit', 'due_date': ''}}):
            with self.assertRaises(Exception, msg=str(changes)):
                self.parse(**changes)

    def test_cash_invoice_needs_no_due_date(self):
        data = self.parse(payment={'type': 'fullpayment', 'method': 'transfer'})
        self.assertFalse(data['payment']['credit'])
        self.assertEqual(data['payment']['method'], 'transfer')
