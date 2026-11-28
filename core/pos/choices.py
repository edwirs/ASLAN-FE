GENDER = (
    ('male','Masculino'),
    ('female','Femenino'),
)

PAYMENTMETHODS = (
    ('cash', 'Efectivo'),
    ('creditCard', 'Tarjeta Crédito'),
    ('debitCard', 'Tarjeta Débito'),
    ('transfer', 'Transferencia'),
    ('mixto', 'Mixto'),
)

TYPETMETHODS = (
    ('fullpayment', 'Contado'),
    ('credit', 'Crédito'),
)

TRANSFERMETHODS = (
    ('nequi', 'Nequi'),
    ('daviplata', 'Daviplata'),
    ('mixto1', 'Nequi + Efectivo'),
    ('mixto2', 'Daviplata + Efectivo'),
    ('mixto3', 'Nequi + daviplata'),
)

EXPENSES = (
    ('caja', 'Caja'),
    ('general', 'General'),
    ('inventory', 'Inventario'),
)

SERVICE_TYPE = (
    ('in_site', 'En Sitio'),
    ('delivery', 'Domicilio'),
)

TIPO_CONTRATO = [
        ('F', 'Término Fijo'),
        ('I', 'Término Indefinido'),
        ('O', 'Obra o labor'),
        ('P', 'Prestación de servicios'),
        ('A', 'Aprendizaje'),
        ('T', 'Prácticas o pasantías'),
    ]

PERIODO_NOMINA = [
        ('Q1', 'Primera quincena'),
        ('Q2', 'Segunda quincena'),
        ('M', 'Mensual'),
    ]

STATUS_CHOICES = (
        ('open', 'Abierto'),
        ('sent', 'En preparación'),
        ('ready', 'Listo'),
        ('closed', 'Cerrado'),
        ('cancelled', 'Cancelado'),
    )

EMPLOYEE_TRANSACTION_CHOICES = (
        ('loan', 'Préstamo'),
        ('advance', 'Adelanto'),
        ('product', 'Producto'),
        ('other', 'Otro'),
    )

AUTORIZATION_DISCOUNT = (
    ('cristian', 'Cristian Barragan'),
    ('randol', 'Randol Barragan'),
    ('diego', 'Diego Barragan'),
    ('steven', 'Steven Monroy'),
)

PERSON_TYPE = (
    ('natural', 'Persona Natural'),
    ('juridica', 'Persona Jurídica'),
)

# Códigos oficiales DIAN / Factus para notas crédito (tabla "Códigos de tipos
# de operación (notas crédito)" y "Códigos de corrección (notas crédito)").
# Ver: https://developers.factus.com.co/tablas-de-referencia/tablas/
CREDIT_NOTE_OPERATION_TYPE = (
    ('20', 'Nota crédito que referencia una factura electrónica'),
    ('22', 'Nota crédito sin referencia a una factura electrónica'),
)

CREDIT_NOTE_CORRECTION_CONCEPT = (
    ('1', 'Devolución parcial de los bienes y/o no aceptación parcial del servicio'),
    ('2', 'Anulación de factura electrónica'),
    ('3', 'Rebaja o descuento parcial o total'),
    ('4', 'Ajuste de precio'),
    ('5', 'Descuento comercial por pronto pago'),
    ('6', 'Descuento comercial por volumen de ventas'),
)

TAX_RESPONSIBILITY = (
    ('no_responsable', 'No responsable de IVA'),
    ('responsable', 'Responsable de IVA'),
)

FACTUS_ENVIRONMENT = (
    ('sandbox', 'Sandbox (pruebas)'),
    ('production', 'Producción'),
)

FACTUS_PURPOSE = (
    ('invoice', 'Facturación electrónica'),
    ('payroll', 'Nómina electrónica'),
)

# --- Nómina electrónica (catálogos de Factus: tablas de referencia de nómina) ---
PAYROLL_DOCUMENT_TYPES = (
    ('13', 'Cédula de ciudadanía'),
    ('22', 'Cédula de extranjería'),
    ('41', 'Pasaporte'),
    ('47', 'PEP'),
    ('21', 'Tarjeta de extranjería'),
    ('12', 'Tarjeta de identidad'),
    ('11', 'Registro civil'),
    ('42', 'Documento de identificación extranjero'),
    ('31', 'NIT'),
    ('50', 'NIT de otro país'),
    ('91', 'NUIP'),
)

PAYROLL_WORKER_TYPES = (
    ('01', 'Dependiente'),
    ('02', 'Servicio doméstico'),
    ('04', 'Madre comunitaria'),
    ('12', 'Aprendiz SENA en etapa lectiva'),
    ('19', 'Aprendiz SENA en etapa productiva'),
    ('22', 'Profesor de establecimiento particular'),
    ('51', 'Trabajador de tiempo parcial'),
    ('58', 'Estudiante de prácticas laborales (sector público)'),
)

PAYROLL_WORKER_SUBTYPES = (
    ('00', 'No aplica'),
    ('01', 'Dependiente pensionado por vejez activo'),
)

PAYROLL_PAYMENT_METHODS = (
    ('10', 'Efectivo'),
    ('47', 'Transferencia bancaria'),
    ('42', 'Consignación'),
    ('20', 'Cheque'),
    ('ZZZ', 'Otro'),
)

PAYROLL_ACCOUNT_TYPES = (
    ('1', 'Nómina'),
    ('2', 'Ahorros'),
    ('3', 'Corriente'),
)

PAYROLL_PERIOD_CODES = (
    ('4', 'Quincenal'),
    ('5', 'Mensual'),
    ('1', 'Semanal'),
    ('3', 'Catorcenal'),
    ('2', 'Decenal'),
    ('6', 'Otro'),
)

# Tipo de contrato local -> código de Factus. «Prestación de servicios» no existe en nómina electrónica
# (esos contratistas se reportan con documento soporte).
CONTRACT_TO_FACTUS = {'F': '1', 'I': '2', 'O': '3', 'A': '4', 'T': '5'}

ELECTRONIC_PAYROLL_STATUS = (
    ('draft', 'Borrador'),
    ('validated', 'Validada por la DIAN'),
    ('rejected', 'Rechazada'),
    ('deleted', 'Eliminada ante la DIAN'),
)

# Cómo se reporta a la DIAN la parte NO salarial de la remuneración (esquema 70/30): «concepto:tipo».
NON_SALARY_CONCEPTS = (
    ('bono:4', 'Bono de alimentación (no salarial)'),
    ('bono:2', 'Bono electrónico o vales (no salarial)'),
    ('auxi:2', 'Auxilio no salarial (transporte u otros)'),
    ('otro:2', 'Otro concepto no salarial'),
)

# --- Liquidación de nómina ---
PAYROLL_FREQUENCY = (
    ('Q', 'Quincenal'),
    ('M', 'Mensual'),
)

# Cómo se descuenta la seguridad social del empleado cuando la nómina es quincenal.
PAYROLL_SS_MODE = (
    ('each', 'En cada quincena (sobre lo devengado en ella)'),
    ('last', 'Solo en la segunda quincena (sobre todo el mes)'),
)

# Clases de riesgo de la ARL y su tarifa (Decreto 1295 de 1994).
ARL_RISK_CLASSES = (
    (1, 'Clase I · 0,522 %'),
    (2, 'Clase II · 1,044 %'),
    (3, 'Clase III · 2,436 %'),
    (4, 'Clase IV · 4,350 %'),
    (5, 'Clase V · 6,960 %'),
)

PAYROLL_RUN_STATUS = (
    ('draft', 'Borrador'),
    ('closed', 'Liquidada'),
)
