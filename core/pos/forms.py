from django import forms
from datetime import date, timedelta
from django.forms import inlineformset_factory

from .models import *
from .images import ProductImageField
import json as _json
from .units import DECIMAL_UNITS, DEFAULT_UNIT, OTHER, STANDARD_UNITS, canonical_unit, unit_choices
from . import taxes


class CategoryForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['name'].widget.attrs['autofocus'] = True

    class Meta:
        model = Category
        fields = '__all__'
        widgets = {
            'name': forms.TextInput(attrs={'placeholder': 'Ingrese un nombre'}),
            'description': forms.Textarea(attrs={
                'rows': 3,
                'cols': 3,
                'placeholder': 'Ingrese una descripción'
            }),
        }

    def save(self, commit=True):
        data = {}
        try:
            if self.is_valid():
                super().save()
            else:
                data['error'] = self.errors
        except Exception as e:
            data['error'] = str(e)
        return data


class ProductForm(forms.ModelForm):
    # Unidad de medida: se elige de una lista para evitar errores de digitación ("Otra…" permite crear una)
    unit_name = forms.CharField(
        max_length=30, required=False, label='Nombre de la unidad base',
        widget=forms.Select(attrs={'class': 'form-control select2', 'style': 'width: 100%;',
                                   'data-decimal-units': _json.dumps(DECIMAL_UNITS, ensure_ascii=False)}))
    # Impuesto: reemplaza al antiguo «¿Se cobra impuesto?» (el modelo calcula ``with_tax`` a partir de este valor)
    tax = forms.ChoiceField(
        choices=taxes.TAX_CHOICES, label='Impuesto', initial=taxes.DEFAULT_TAX,
        widget=forms.Select(attrs={'class': 'form-select'}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.initial['tax'] = self.instance.effective_tax()
        else:
            # Producto nuevo: «¿Sin inventario?» arranca activo (el modelo conserva False como valor por defecto)
            self.initial['is_service'] = True
        self._custom_units = [u for u in Product.objects.order_by().values_list('unit_name', flat=True).distinct() if u]
        self.fields['unit_name'].widget.choices = unit_choices(
            current=self.instance.unit_name if self.instance.pk else '', custom=self._custom_units)
        if not self.instance.pk:
            self.fields['unit_name'].initial = DEFAULT_UNIT
        self.fields['name'].widget.attrs['autofocus'] = True
        self.fields['presentation_mode'].required = False

    class Meta:
        model = Product
        fields = '__all__'
        exclude = ['with_tax']
        field_classes = {'image': ProductImageField}
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control','placeholder': 'Ingrese un nombre'}),
            'code': forms.TextInput(attrs={'class': 'form-control','placeholder': 'Ingrese un código'}),
            'barcode': forms.TextInput(attrs={'class': 'form-control','placeholder': 'Escanee o ingrese código de barras'}),
            'description': forms.Textarea(attrs={'class': 'form-control','rows': 1,'placeholder': 'Ingrese una descripción', 'rows': 3, 'cols': 3}),
            'category': forms.Select(attrs={'class': 'form-control select2', 'style': 'width: 100%;'}),
            'price': forms.TextInput(attrs={'name': 'price'}),
            'pvp': forms.TextInput(attrs={'name': 'pvp'}),
            'stock': forms.TextInput(attrs={'name': 'stock'}),
            'is_service': forms.CheckboxInput(attrs={'class': 'form-check-input', 'name': 'is_service'}),
            'retentions': forms.HiddenInput(),
            'is_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'presentation_mode': forms.RadioSelect(),
            'min_stock': forms.NumberInput(attrs={'class': 'form-control', 'min': '0', 'step': 'any', 'placeholder': 'Sin mínimo'}),
            'allow_decimals': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'uses_presentations': forms.CheckboxInput(attrs={'class': 'form-check-input', 'role': 'switch'}),
            'image': forms.ClearableFileInput(attrs={'class': 'form-control', 'accept': 'image/jpeg,image/png,image/webp'}),
        }

    def clean_image(self):
        """Valida la imagen y la reduce (máx. 400 px, WebP) para que las ventas carguen rápido."""
        from django.core.files.uploadedfile import UploadedFile
        from core.pos.images import shrink_image
        image = self.cleaned_data.get('image')
        if isinstance(image, UploadedFile):
            return shrink_image(image)
        return image

    def clean_unit_name(self):
        value = (self.cleaned_data.get('unit_name') or '').strip()
        if value == OTHER:
            value = (self.data.get('unit_name_other') or '').strip()
            if not value:
                raise forms.ValidationError('Escriba el nombre de la unidad.')
        value = canonical_unit(value, known=self._custom_units) or DEFAULT_UNIT
        if len(value) > 30:
            raise forms.ValidationError('El nombre de la unidad no puede superar 30 caracteres.')
        return value

    def clean_retentions(self):
        """Lista de retenciones («código:tarifa»): solo las del catálogo y sin repetir."""
        raw = self.cleaned_data.get('retentions')
        if isinstance(raw, str):
            try:
                raw = _json.loads(raw or '[]')
            except ValueError:
                raise forms.ValidationError('Las retenciones no tienen un formato válido.')
        if raw is None:
            return []
        if not isinstance(raw, list):
            raise forms.ValidationError('Las retenciones no tienen un formato válido.')
        try:
            return taxes.normalize_retentions(raw)
        except ValueError as e:
            raise forms.ValidationError(str(e))

    def clean_presentation_mode(self):
        return self.cleaned_data.get('presentation_mode') or Product.MODE_CONVERSION

    def clean_barcode(self):
        from core.pos.presentations import barcode_in_use
        barcode = (self.cleaned_data.get('barcode') or '').strip() or None
        if barcode and barcode_in_use(barcode):
            raise forms.ValidationError('Ese código de barras ya pertenece a la presentación de un producto.')
        return barcode

    def save(self, commit=True):
        data = {}
        try:
            if self.is_valid():
                super().save()
            else:
                data['error'] = self.errors
        except Exception as e:
            data['error'] = str(e)
        return data


class CompanyForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['name'].widget.attrs['autofocus'] = True

    class Meta:
        model = Company
        fields = '__all__'
        widgets = {
            'name': forms.TextInput(attrs={'placeholder': 'Ingrese un nombre de razón social'}),
            'ruc': forms.TextInput(attrs={'placeholder': 'Ingrese un ruc'}),
            'address': forms.TextInput(attrs={'placeholder': 'Ingrese una dirección'}),
            'mobile': forms.TextInput(attrs={'placeholder': 'Ingrese un teléfono celular'}),
            'phone': forms.TextInput(attrs={'placeholder': 'Ingrese un teléfono convencional'}),
            'email': forms.TextInput(attrs={'placeholder': 'Ingrese un email'}),
            'website': forms.TextInput(attrs={'placeholder': 'Ingrese una dirección web'}),
            'description': forms.TextInput(attrs={'placeholder': 'Ingrese una descripción'}),
            'iva': forms.TextInput(),
            'is_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'enable_barcode_reader': forms.CheckboxInput(attrs={'class': 'form-check-input'})
        }

    def save(self, commit=True):
        data = {}
        try:
            if self.is_valid():
                super().save()
            else:
                data['error'] = self.errors
        except Exception as e:
            data['error'] = str(e)
        return data


class ClientForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['names'].widget.attrs['autofocus'] = True

    class Meta:
        model = Client
        fields = '__all__'
        widgets = {
            'document_type': forms.Select(attrs={
                'class': 'form-control select2',
                'style': 'width: 100%'
            }),
            'dni': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'Número de identificación'
            }),
            'dv': forms.TextInput(attrs={
                'class': 'form-control text-center',
                'placeholder': 'DV'
            }),
            'person_type': forms.Select(attrs={
                'class': 'form-control select2',
                'style': 'width: 100%'
            }),
            'tax_responsibility': forms.Select(attrs={
                'class': 'form-control select2',
                'style': 'width: 100%'
            }),
            'names': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'Nombres y apellidos'
            }),
            'commercial_name': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'Nombre comercial (Opcional)'
            }),
            'gender': forms.Select(attrs={
                'class': 'form-control select2',
                'style': 'width: 100%'
            }),
            'birthdate': forms.DateInput(format='%Y-%m-%d', attrs={
                'class': 'form-control datetimepicker-input',
                'id': 'birthdate',
                'value': datetime.now().strftime('%Y-%m-%d'),
                'data-toggle': 'datetimepicker',
                'data-target': '#birthdate'
            }),
            'country': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'País'
            }),
            'municipality': forms.Select(attrs={
                'class': 'form-control select2',
                'style': 'width: 100%'
            }),
            'address': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'Dirección'
            }),
            'mobile': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'Número celular'
            }),
            'email': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'Correo electrónico'
            }),
            'is_active': forms.CheckboxInput(attrs={
                'class': 'form-check-input'
            })
        }

    def save(self, commit=True):
        data = {}
        try:
            if self.is_valid():
                data = super().save().toJSON()
            else:
                data['error'] = self.errors
        except Exception as e:
            data['error'] = str(e)
        return data

ClientContactFormSet = inlineformset_factory(
    Client,
    ClientContact,
    fields=('names', 'email', 'position', 'phone'),
    extra=0, 
    can_delete=True,
    widgets={
        'names': forms.TextInput(attrs={
            'class': 'form-control', 
            'placeholder': 'Nombre del contacto'
        }),
        'email': forms.EmailInput(attrs={
            'class': 'form-control', 
            'placeholder': 'Correo electrónico'
        }),
        'position': forms.TextInput(attrs={
            'class': 'form-control', 
            'placeholder': 'Cargo (Opcional)'
        }),
        'phone': forms.TextInput(attrs={
            'class': 'form-control', 
            'placeholder': 'Teléfono (Opcional)'
        }),
    }
)
    
class ProviderForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['names'].widget.attrs['autofocus'] = True

    class Meta:
        model = Provider
        fields = '__all__'
        widgets = {
            'names': forms.TextInput(attrs={'placeholder': 'Ingrese un nombre'}),
            'dni': forms.TextInput(attrs={'placeholder': 'Ingrese un número de identificación'}),
            'gender': forms.Select(attrs={
                'class': 'select2',
                'style': 'width: 100%'
            }),
            'mobile': forms.TextInput(attrs={'placeholder': 'Ingrese un teléfono celular'}),
            'email': forms.TextInput(attrs={'placeholder': 'Ingrese un email'}),
            'address': forms.TextInput(attrs={
                'placeholder': 'Ingrese una dirección'
            }),
            'is_active': forms.CheckboxInput(attrs={'class': 'form-check-input'})
        }

    def save(self, commit=True):
        data = {}
        try:
            if self.is_valid():
                data = super().save().toJSON()
            else:
                data['error'] = self.errors
        except Exception as e:
            data['error'] = str(e)
        return data


class SaleForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['client'].queryset = Client.objects.none()
        if not self.instance.pk:  # solo en formularios nuevos
            self.fields['expiration_date'].initial = next_month_day_10()

    class Meta:
        model = Sale
        fields = '__all__'
        widgets = {
            'client': forms.Select(attrs={'class': 'form-select select2'}),
            'date_joined': forms.DateInput(format='%Y-%m-%d', attrs={
                'class': 'form-control datetimepicker-input',
                'id': 'date_joined',
                'value': datetime.now().strftime('%Y-%m-%d'),
                'data-toggle': 'datetimepicker',
                'data-target': '#date_joined',
                'disabled': True
            }),
            'id': forms.TextInput(attrs={
                'class': 'form-control',
                'disabled': True,
            }),
            'subtotal_0': forms.TextInput(attrs={
                'class': 'form-control',
                'disabled': True,
            }),
            'subtotal_12': forms.TextInput(attrs={
                'class': 'form-control',
                'disabled': True
            }),
            'subtotal_12_sin_iva': forms.TextInput(attrs={
                'class': 'form-control',
                'disabled': True
            }),
            'iva': forms.TextInput(attrs={
                'class': 'form-control',
                'disabled': True
            }),
            'total_iva': forms.TextInput(attrs={
                'class': 'form-control',
                'disabled': True
            }),
            'dscto': forms.TextInput(attrs={
                'class': 'form-control',
                'autocomplete': 'off'
            }),
            'total_dscto': forms.TextInput(attrs={
                'class': 'form-control',
                'disabled': True
            }),
            'total': forms.TextInput(attrs={
                'class': 'form-control',
                'disabled': True
            }),
            'cash': forms.TextInput(attrs={
                'class': 'form-control',
                'autocomplete': 'off'
            }),
            'change': forms.TextInput(attrs={
                'class': 'form-control',
                'readonly': True
            }),
            'paymentmethod': forms.Select(attrs={
                'class': 'select2',
                'style': 'width: 100%'
            }),
            'transfermethods': forms.Select(attrs={
                'class': 'select2',
                'style': 'width: 100%'
            }),
            'service_type': forms.Select(attrs={
                'class': 'select2',
                'style': 'width: 100%'
            }),
            'typemethods': forms.Select(attrs={
                'class': 'select2',
                'style': 'width: 100%'
            }),
            'expiration_date': forms.DateInput(format='%Y-%m-%d', attrs={
                'class': 'form-control datetimepicker-input',
                'id': 'expiration_date',
                'data-toggle': 'datetimepicker',
                'data-target': '#expiration_date'
            }),
            'propina': forms.TextInput(attrs={
                'class': 'form-control',
                'autocomplete': 'off'
            }),
            'nequi_value': forms.TextInput(attrs={
                'class': 'form-control',
                'autocomplete': 'off'
            }),
            'daviplata_value': forms.TextInput(attrs={
                'class': 'form-control',
                'autocomplete': 'off'
            }),
            'description': forms.Textarea(attrs={
                'class': 'form-control',
                'id': 'sale_observations',
                'rows': 3,
                'placeholder': 'Observaciones de la venta...',
                'style': 'resize:none;'
            }),
        }
        
def next_month_day_10():
    today = date.today()
    future_date = today + timedelta(days=15)
    return future_date.strftime('%Y-%m-%d')


class CreditNoteForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['client'].queryset = Client.objects.none()

    class Meta:
        model = CreditNote
        fields = '__all__'
        widgets = {
            'client': forms.Select(attrs={'class': 'form-select select2'}),
            'operation_type': forms.Select(attrs={
                'class': 'select2',
                'style': 'width: 100%'
            }),
            'correction_concept': forms.Select(attrs={
                'class': 'select2',
                'style': 'width: 100%'
            }),
            'date_joined': forms.DateInput(format='%Y-%m-%d', attrs={
                'class': 'form-control datetimepicker-input',
                'id': 'date_joined',
                'value': datetime.now().strftime('%Y-%m-%d'),
                'data-toggle': 'datetimepicker',
                'data-target': '#date_joined',
                'disabled': True
            }),
            'billing_period_start_date': forms.DateInput(format='%Y-%m-%d', attrs={
                'class': 'form-control datetimepicker-input',
                'id': 'billing_period_start_date',
                'data-toggle': 'datetimepicker',
                'data-target': '#billing_period_start_date',
                'autocomplete': 'off'
            }),
            'billing_period_end_date': forms.DateInput(format='%Y-%m-%d', attrs={
                'class': 'form-control datetimepicker-input',
                'id': 'billing_period_end_date',
                'data-toggle': 'datetimepicker',
                'data-target': '#billing_period_end_date',
                'autocomplete': 'off'
            }),
            'reference_bill_number': forms.TextInput(attrs={
                'class': 'form-control',
                'autocomplete': 'off',
                'placeholder': 'Ingrese el número de la factura...'
            }),
            'reference_cufe': forms.TextInput(attrs={
                'class': 'form-control',
                'readonly': True,
                'placeholder': 'CUFE de la factura...'
            }),
            'subtotal_0': forms.TextInput(attrs={
                'class': 'form-control',
                'disabled': True,
            }),
            'subtotal_12': forms.TextInput(attrs={
                'class': 'form-control',
                'disabled': True
            }),
            'subtotal_12_sin_iva': forms.TextInput(attrs={
                'class': 'form-control',
                'disabled': True
            }),
            'iva': forms.TextInput(attrs={
                'class': 'form-control',
                'disabled': True
            }),
            'total_iva': forms.TextInput(attrs={
                'class': 'form-control',
                'disabled': True
            }),
            'dscto': forms.TextInput(attrs={
                'class': 'form-control',
                'autocomplete': 'off'
            }),
            'total_dscto': forms.TextInput(attrs={
                'class': 'form-control',
                'disabled': True
            }),
            'total': forms.TextInput(attrs={
                'class': 'form-control',
                'disabled': True
            }),
            'paymentmethod': forms.Select(attrs={
                'class': 'select2',
                'style': 'width: 100%'
            }),
            'transfermethods': forms.Select(attrs={
                'class': 'select2',
                'style': 'width: 100%'
            }),
            'typemethods': forms.Select(attrs={
                'class': 'select2',
                'style': 'width: 100%'
            }),
            'expiration_date': forms.DateInput(format='%Y-%m-%d', attrs={
                'class': 'form-control datetimepicker-input',
                'id': 'expiration_date',
                'data-toggle': 'datetimepicker',
                'data-target': '#expiration_date'
            }),
            'nequi_value': forms.TextInput(attrs={
                'class': 'form-control',
                'autocomplete': 'off'
            }),
            'daviplata_value': forms.TextInput(attrs={
                'class': 'form-control',
                'autocomplete': 'off'
            }),
            'description': forms.Textarea(attrs={
                'class': 'form-control',
                'rows': 8,
                'placeholder': 'Observaciones de la nota crédito...',
                'style': 'resize:none;'
            }),
        }

class PriceForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['client'].queryset = Client.objects.none()

    class Meta:
        model = Sale
        fields = '__all__'
        widgets = {
            'client': forms.Select(attrs={'class': 'form-select select2'}),
            'date_joined': forms.DateInput(format='%Y-%m-%d', attrs={
                'class': 'form-control datetimepicker-input',
                'id': 'date_joined',
                'value': datetime.now().strftime('%Y-%m-%d'),
                'data-toggle': 'datetimepicker',
                'data-target': '#date_joined'
            }),
            'subtotal_0': forms.TextInput(attrs={
                'class': 'form-control',
                'disabled': True
            }),
            'subtotal_12': forms.TextInput(attrs={
                'class': 'form-control',
                'disabled': True
            }),
            'iva': forms.TextInput(attrs={
                'class': 'form-control',
                'disabled': True
            }),
            'total_iva': forms.TextInput(attrs={
                'class': 'form-control',
                'disabled': True
            }),
            'dscto': forms.TextInput(attrs={
                'class': 'form-control',
                'autocomplete': 'off'
            }),
            'total_dscto': forms.TextInput(attrs={
                'class': 'form-control',
                'disabled': True
            }),
            'total': forms.TextInput(attrs={
                'class': 'form-control',
                'disabled': True
            }),
            'cash': forms.TextInput(attrs={
                'class': 'form-control',
                'autocomplete': 'off'
            }),
            'change': forms.TextInput(attrs={
                'class': 'form-control',
                'readonly': True
            }),
            'paymentmethod': forms.Select(attrs={
                'class': 'select2',
                'style': 'width: 100%'
            }),
        }

class BuyForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['provider'].queryset = Provider.objects.none()

    class Meta:
        model = Buy
        fields = '__all__'
        widgets = {
            'provider': forms.Select(attrs={'class': 'form-select select2'}),
            'date_joined': forms.DateInput(format='%Y-%m-%d', attrs={
                'class': 'form-control datetimepicker-input',
                'id': 'date_joined',
                'value': datetime.now().strftime('%Y-%m-%d'),
                'data-toggle': 'datetimepicker',
                'data-target': '#date_joined'
            }),
            'subtotal_0': forms.TextInput(attrs={
                'class': 'form-control',
                'disabled': True
            }),
            'subtotal_12': forms.TextInput(attrs={
                'class': 'form-control',
                'disabled': True
            }),
            'iva': forms.TextInput(attrs={
                'class': 'form-control',
                'disabled': True
            }),
            'total_iva': forms.TextInput(attrs={
                'class': 'form-control',
                'disabled': True
            }),
            'dscto': forms.TextInput(attrs={
                'class': 'form-control',
                'autocomplete': 'off'
            }),
            'total_dscto': forms.TextInput(attrs={
                'class': 'form-control',
                'disabled': True
            }),
            'total': forms.TextInput(attrs={
                'class': 'form-control',
                'disabled': True
            }),
            'cash': forms.TextInput(attrs={
                'class': 'form-control',
                'autocomplete': 'off'
            }),
            'change': forms.TextInput(attrs={
                'class': 'form-control',
                'readonly': True
            }),
            'paymentmethod': forms.Select(attrs={
                'class': 'select2',
                'style': 'width: 100%'
            }),
            'description': forms.Textarea(attrs={
                'id': 'buy_observations',
                'rows': 3,
                'class': 'form-control w-100',
                'placeholder': 'Observaciones de la compra...',
                'style': 'resize:none;'
            }),
        }

class ProductAutoAddForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

    class Meta:
        model = ProductAutoAdd
        fields = '__all__'
        widgets = {
            'trigger_product': forms.Select(
                attrs={'class': 'form-control select2', 'style': 'width: 100%;'}
            ),
            'auto_product': forms.Select(
                attrs={'class': 'form-control select2', 'style': 'width: 100%;'}
            ),
            'quantity': forms.TextInput(
                attrs={
                    'class': 'form-control touchspin',
                    'autocomplete': 'off',
                    'step': '0.01',   # permite 2 decimales
                    'min': '0'
                }
            ),
        }

    def save(self, commit=True):
        data = {}
        try:
            if self.is_valid():
                super().save()
            else:
                data['error'] = self.errors
        except Exception as e:
            data['error'] = str(e)
        return data
    
class ExpensesForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

    class Meta:
        model = Expenses
        fields = '__all__'
        exclude = ['user'] 
        widgets = {
            'source': forms.Select(
                attrs={'class': 'form-control select2', 'style': 'width: 100%;'}
            ),
            'created_at': forms.DateInput(format='%Y-%m-%d', attrs={
                'class': 'form-control datetimepicker-input',
                'id': 'created_at',
                'value': datetime.now().strftime('%Y-%m-%d'),
                'data-toggle': 'datetimepicker',
                'data-target': '#created_at'
            }),
            'amount': forms.TextInput(
                attrs={
                    'class': 'form-control touchspin',
                    'autocomplete': 'off',
                    'step': '0.01',   # permite 2 decimales
                    'min': '0'
                }
            ),
            'description': forms.Textarea(attrs={
                'rows': 4,
                'class': 'form-control w-100',
                'placeholder': 'Ingrese una descripción'
            }),
            'reason': forms.TextInput(attrs={
                'class': 'form-control',
            }),
        }

class EmployeeForm(forms.ModelForm):
    """Un solo formulario para nómina local y electrónica: los datos son los mismos.

    Solo los datos que únicamente pide la DIAN (país, tipo y subtipo de trabajador, salario integral, alto riesgo, código
    interno) se muestran cuando la empresa tiene contratada la nómina electrónica; también es entonces cuando se vuelven
    obligatorios el municipio, la dirección y los datos de la cuenta bancaria.
    """
    ELECTRONIC_ONLY_FIELDS = ('country_code', 'has_integral_salary', 'has_high_risk', 'worker_type_code', 'worker_subtype', 'employee_code', 'non_salary_concept')

    def __init__(self, *args, **kwargs):
        self.electronic = kwargs.pop('electronic', False)
        super().__init__(*args, **kwargs)
        if not self.electronic:
            for name in self.ELECTRONIC_ONLY_FIELDS:
                self.fields.pop(name, None)
        self.fields['municipality'].queryset = Municipio.objects.select_related('departamento').order_by('departamento__nombre', 'nombre')
        self.fields['municipality'].required = False
        self.fields['first_name'].required = True
        self.fields['first_surname'].required = True
        # Si no maneja 70/30 el salario base es igual a la remuneración total: se deja vacío y se completa solo.
        self.fields['base_salary'].required = False
        if self.instance.pk:   # el salario de un empleado existente solo cambia desde su historial (con fecha de vigencia)
            for name in ('salary', 'base_salary'):
                self.fields[name].widget.attrs['readonly'] = True
        if not self.instance.pk:
            self.initial['base_salary'] = ''
        # Empleados anteriores (solo tenían el nombre completo): se propone partirlo y el usuario lo confirma.
        if self.instance.pk and not self.instance.first_name:
            for key, value in self.instance.suggested_name_parts().items():
                if not self.initial.get(key):
                    self.initial[key] = value

    def clean(self):
        cleaned = super().clean()
        if self.instance.pk:   # no se acepta un salario distinto por esta vía: se usa el historial
            cleaned['salary'], cleaned['base_salary'] = self.instance.salary, self.instance.base_salary
            self.errors.pop('salary', None)
            self.errors.pop('base_salary', None)
        salary, base = cleaned.get('salary'), cleaned.get('base_salary')
        if salary is not None:
            if base in (None, ''):
                cleaned['base_salary'] = salary
            elif base > salary:
                self.add_error('base_salary', 'El salario base (parte salarial) no puede ser mayor que la remuneración total.')
        if cleaned.get('first_name') or cleaned.get('first_surname'):
            parts = [cleaned.get(k) for k in ('first_name', 'other_names', 'first_surname', 'second_surname')]
            self.instance.names = ' '.join(p for p in parts if p)
        if not self.electronic:
            return cleaned
        if cleaned.get('contract_type') == 'P':
            self.add_error('contract_type', 'La prestación de servicios no se reporta en nómina electrónica (use documento soporte).')
        if (cleaned.get('country_code') or 'CO').upper() == 'CO' and not cleaned.get('municipality'):
            self.add_error('municipality', 'Seleccione el municipio de residencia.')
        if cleaned.get('payment_method_code') in ('42', '47', '98'):
            for name in ('bank_name', 'account_type', 'account_number'):
                if not cleaned.get(name):
                    self.add_error(name, 'Obligatorio con esta forma de pago.')
        if not cleaned.get('address'):
            self.add_error('address', 'La DIAN exige la dirección del trabajador.')
        cleaned['country_code'] = (cleaned.get('country_code') or 'CO').upper()
        return cleaned

    class Meta:
        model = Employee
        exclude = ('names',)
        widgets = {
            'dni': forms.TextInput(attrs={'class': 'form-control','placeholder': 'Número de documento'}),
            'email': forms.TextInput(attrs={'class': 'form-control','placeholder': 'Ingrese un correo'}),
            'phone': forms.TextInput(attrs={'class': 'form-control','placeholder': 'Ingrese telefono'}),
            'address': forms.TextInput(attrs={'class': 'form-control','placeholder': 'Ingrese una dirección'}),
            'birth_date': forms.DateInput(format='%Y-%m-%d', attrs={
                'class': 'form-control datetimepicker-input',
                'id': 'birth_date',
                'value': datetime.now().strftime('%Y-%m-%d'),
                'data-toggle': 'datetimepicker',
                'data-target': '#birth_date'
            }),
            'contract_type': forms.Select(attrs={
                'class': 'select2',
                'style': 'width: 100%'
            }),
            'start_date': forms.DateInput(format='%Y-%m-%d', attrs={
                'class': 'form-control datetimepicker-input',
                'id': 'start_date',
                'value': datetime.now().strftime('%Y-%m-%d'),
                'data-toggle': 'datetimepicker',
                'data-target': '#start_date'
            }),
            'retire_date': forms.DateInput(format='%Y-%m-%d', attrs={
                'class': 'form-control datetimepicker-input',
                'id': 'retire_date',
                #'value': datetime.now().strftime('%Y-%m-%d'),
                'data-toggle': 'datetimepicker',
                'data-target': '#retire_date'
            }),
            'salary': forms.TextInput(attrs={'name': 'salary'}),
            'base_salary': forms.TextInput(attrs={'name': 'base_salary'}),
            'eps': forms.TextInput(attrs={'class': 'form-control','placeholder': 'Ingrese una EPS'}),
            'afp': forms.TextInput(attrs={'class': 'form-control','placeholder': 'Ingrese un fondo de pensiones'}),
            'arl': forms.TextInput(attrs={'class': 'form-control','placeholder': 'Ingrese una ARL'}),
            'caja_compensacion': forms.TextInput(attrs={'class': 'form-control','placeholder': 'Ingrese CCF'}),
            'cesantias_fund': forms.TextInput(attrs={'class': 'form-control','placeholder': 'Ej: Porvenir, Protección'}),
            'social_security': forms.CheckboxInput(attrs={'class': 'form-check-input', 'name': 'social_security'}),
            'is_active': forms.CheckboxInput(attrs={'class': 'form-check-input', 'name': 'is_active'}),
            # Nómina electrónica
            'first_name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Primer nombre'}),
            'other_names': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Segundo nombre (opcional)'}),
            'first_surname': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Primer apellido'}),
            'second_surname': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Segundo apellido (opcional)'}),
            'identification_document_code': forms.Select(attrs={'class': 'select2', 'style': 'width: 100%'}),
            'country_code': forms.TextInput(attrs={'class': 'form-control', 'maxlength': 2, 'placeholder': 'CO'}),
            'municipality': forms.Select(attrs={'class': 'select2', 'style': 'width: 100%'}),
            'has_integral_salary': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'has_high_risk': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'worker_type_code': forms.Select(attrs={'class': 'select2', 'style': 'width: 100%'}),
            'worker_subtype': forms.Select(attrs={'class': 'select2', 'style': 'width: 100%'}),
            'employee_code': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Opcional'}),
            'non_salary_concept': forms.Select(attrs={'class': 'select2', 'style': 'width: 100%'}),
            'payment_method_code': forms.Select(attrs={'class': 'select2', 'style': 'width: 100%'}),
            'bank_name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Ej: Bancolombia'}),
            'account_type': forms.Select(attrs={'class': 'select2', 'style': 'width: 100%'}),
            'account_number': forms.TextInput(attrs={'class': 'form-control'}),
        }

    def save(self, commit=True):
        data = {}
        try:
            if self.is_valid():
                super().save()
            else:
                data['error'] = self.errors
        except Exception as e:
            data['error'] = str(e)
        return data
    
class PayrollForm(forms.ModelForm):
    class Meta:
        model = Payroll
        fields = [
            'employee',
            'period',
            'period_type',
            'days_worked',
            'overtime_hours_value',
            'other_earnings',
            'deductions'
        ]
        widgets = {
            'employee': forms.Select(attrs={'class': 'form-control select2', 'style': 'width: 100%;'}),
            'period_type': forms.Select(attrs={'class': 'form-control select2', 'style': 'width: 100%;'}),
            'period': forms.DateInput(format='%Y-%m-%d', attrs={
                'class': 'form-control datetimepicker-input',
                'id': 'period',
                #'value': datetime.now().strftime('%Y-%m-%d'),
                'data-toggle': 'datetimepicker',
                'data-target': '#period'
            }),
        }

class BarForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None) 
        super().__init__(*args, **kwargs)

        self.fields['client'].queryset = Client.objects.none()

    class Meta:
        model = Sale
        fields = '__all__'
        # La venta rápida es siempre de contado y del usuario que inició sesión
        exclude = ('employee', 'typemethods', 'expiration_date')
        widgets = {
            'client': forms.Select(attrs={'class': 'form-select select2'}),
            'date_joined': forms.DateInput(format='%Y-%m-%d', attrs={
                'class': 'form-control datetimepicker-input',
                'id': 'date_joined',
                'value': datetime.now().strftime('%Y-%m-%d'),
                'data-toggle': 'datetimepicker',
                'data-target': '#date_joined',
                'disabled': True
            }),
            'subtotal_0': forms.TextInput(attrs={
                'class': 'form-control',
                'disabled': True,
            }),
            'subtotal_12': forms.TextInput(attrs={
                'class': 'form-control',
                'disabled': True
            }),
            'iva': forms.TextInput(attrs={
                'class': 'form-control',
                'disabled': True
            }),
            'total_iva': forms.TextInput(attrs={
                'class': 'form-control',
                'disabled': True
            }),
            'dscto': forms.TextInput(attrs={
                'class': 'form-control',
                'autocomplete': 'off'
            }),
            'total_dscto': forms.TextInput(attrs={
                'class': 'form-control',
                'disabled': True
            }),
            'total': forms.TextInput(attrs={
                'class': 'form-control fw-bold',
                'disabled': True,
                'style': 'font-size: 30px;'
            }),
            'cash': forms.TextInput(attrs={
                'class': 'form-control',
                'autocomplete': 'off'
            }),
            'change': forms.TextInput(attrs={
                'class': 'form-control',
                'readonly': True
            }),
            'paymentmethod': forms.Select(attrs={
                'class': 'select2',
                'style': 'width: 100%'
            }),
            'transfermethods': forms.Select(attrs={
                'class': 'select2',
                'style': 'width: 100%'
            }),
            'propina': forms.TextInput(attrs={
                'class': 'form-control',
                'autocomplete': 'off'
            }),
            'nequi_value': forms.TextInput(attrs={
                'class': 'form-control',
                'autocomplete': 'off'
            }),
            'daviplata_value': forms.TextInput(attrs={
                'class': 'form-control',
                'autocomplete': 'off'
            }),
            'autorization_discount': forms.Select(attrs={
                'class': 'select2',
                'style': 'width: 100%'
            }),
            'discount_value': forms.TextInput(attrs={
                'class': 'form-control'
            }),
            'description': forms.Textarea(attrs={
                'class': 'form-control',
                'placeholder': 
                'Ingrese una descripción', 
                'rows': 2, 
                'cols': 3
            }),
        }

class InventoryGroupForm(forms.ModelForm):
    class Meta:
        model = InventoryGroup
        fields = ['name']

class UserInventoryGroupForm(forms.ModelForm):
    class Meta:
        model = UserInventoryGroup
        fields = ['user', 'group']

class ProductInventoryGroupStockForm(forms.ModelForm):
    class Meta:
        model = ProductInventoryGroupStock
        fields = ['product', 'group', 'stock']

class ProductAutoAddForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

    class Meta:
        model = ProductAutoAdd
        fields = '__all__'
        widgets = {
            'trigger_product': forms.Select(
                attrs={'class': 'form-control select2', 'style': 'width: 100%;'}
            ),
            'auto_product': forms.Select(
                attrs={'class': 'form-control select2', 'style': 'width: 100%;'}
            ),
            'quantity': forms.TextInput(
                attrs={
                    'class': 'form-control touchspin',
                    'autocomplete': 'off',
                    'step': '0.01',   # permite 2 decimales
                    'min': '0'
                }
            ),
        }

    def save(self, commit=True):
        data = {}
        try:
            if self.is_valid():
                super().save()
            else:
                data['error'] = self.errors
        except Exception as e:
            data['error'] = str(e)
        return data

class TableForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['name'].widget.attrs['autofocus'] = True

    class Meta:
        model = Table
        fields = '__all__'
        widgets = {
            'name': forms.TextInput(attrs={'placeholder': 'Ingrese un nombre'}),
        }

    def save(self, commit=True):
        data = {}
        try:
            if self.is_valid():
                super().save()
            else:
                data['error'] = self.errors
        except Exception as e:
            data['error'] = str(e)
        return data

class OrderBarraForm(forms.ModelForm):
    class Meta:
        model = Order
        fields = ['total', 'observations']
        widgets = {
            'total': forms.TextInput(attrs={
                'class': 'form-control fw-bold',
                'disabled': True,
                'style': 'font-size: 30px;'
            }),
            'observations': forms.Textarea(attrs={
                'class': 'form-control',
                'rows': 2,
                'placeholder': 'Ej: Sin cebolla, término medio, cumpleaños, etc.'
            }),
        }

class EmployeeTransactionForm(forms.ModelForm):

    def __init__(self, *args, **kwargs):
        self.request = kwargs.pop('request', None)
        super().__init__(*args, **kwargs)

        self.fields['employee'].widget.attrs['autofocus'] = True
        self.fields['employee'].queryset = Employee.objects.filter(is_active=True)

    class Meta:
        model = EmployeeTransaction
        fields = [
            'employee',
            'transaction_type',
            'source',
            'amount',
            'description',
            'is_paid',
            'installments',
            'installment_amount',
            'first_deduction_date',
        ]

        widgets = {

            'installments': forms.NumberInput(attrs={'class': 'form-control', 'min': 2, 'max': 120, 'placeholder': 'Ej: 4'}),
            'installment_amount': forms.NumberInput(attrs={'class': 'form-control', 'min': 1, 'placeholder': 'Valor por periodo'}),
            'first_deduction_date': forms.DateInput(format='%Y-%m-%d', attrs={'class': 'form-control', 'type': 'date'}),

            'employee': forms.Select(attrs={
                'class': 'select2',
                'style': 'width:100%'
            }),

            'transaction_type': forms.Select(attrs={
                'class': 'select2',
                'style': 'width:100%'
            }),

            'source': forms.Select(attrs={
                'class': 'select2',
                'style': 'width:100%'
            }),

            'amount': forms.NumberInput(attrs={
                'class': 'form-control',
                'placeholder': 'Ingrese valor'
            }),

            'description': forms.Textarea(attrs={
                'class': 'form-control',
                'rows': 3,
                'placeholder': 'Observación (opcional)'
            }),

            'is_paid': forms.CheckboxInput(attrs={
                'class': 'form-check-input'
            }),
        }

    def clean(self):
        cleaned = super().clean()
        amount = cleaned.get("amount")

        if amount is not None and amount <= 0:
            raise forms.ValidationError("El monto debe ser mayor a 0.")

        # Un movimiento que ya tuvo descuentos en nómina no cambia de valor (se perdería la cuenta de lo abonado).
        if self.instance.pk and amount is not None and self.instance.balance != self.instance.amount and amount != self.instance.amount:
            self.add_error('amount', 'Este movimiento ya tiene descuentos aplicados en nómina: no se puede cambiar su valor.')

        # Cuotas: se puede indicar el número o el valor de la cuota; el otro se calcula (la última cuota es la que sobre).
        count, quota = cleaned.get('installments'), cleaned.get('installment_amount')
        if amount is not None and (count or quota):
            if count and not 2 <= count <= 120:
                self.add_error('installments', 'Indique entre 2 y 120 cuotas.')
            elif quota is not None and quota <= 0:
                self.add_error('installment_amount', 'La cuota debe ser mayor a 0.')
            elif quota is not None and quota > amount:
                self.add_error('installment_amount', 'La cuota no puede ser mayor que el valor total.')
            elif quota:
                cleaned['installments'] = int((amount / quota).to_integral_value(rounding='ROUND_CEILING'))
            elif count:
                cleaned['installment_amount'] = (amount / count).quantize(Decimal('1'), rounding='ROUND_CEILING')
        else:
            cleaned['installments'] = cleaned['installment_amount'] = None

        return cleaned

    def save(self, commit=True):
        instance = super().save(commit=False)

        # usuario que registra
        if self.request:
            instance.created_by = self.request.user

        # saldo inicial
        if not instance.balance:
            instance.balance = instance.amount

        if commit:
            instance.save()

        return instance

class CashClosingForm(forms.ModelForm):

    real_cash = forms.DecimalField(
        max_digits=10,
        decimal_places=2,
        label='Efectivo real en caja',
        widget=forms.TextInput(
            attrs={
                'class': 'form-control',
                'placeholder': 'Ingrese el efectivo contado',
                'step': '0.01',
                'autocomplete': 'off'
            }
        )
    )

    observations = forms.CharField(
        required=False,
        label='Observaciones',
        widget=forms.Textarea(
            attrs={
                'class': 'form-control',
                'rows': 3,
                'placeholder': 'Observaciones del cierre'
            }
        )
    )

    class Meta:
        model = CashClosing
        fields = [
            'real_cash',
            'observations'
        ]

    def save(self, commit=True):
        data = {}

        try:
            if self.is_valid():
                data = super().save(commit=False)

                # calcular diferencia
                data.difference = data.real_cash - data.expected_cash

                if commit:
                    data.save()
            else:
                data['error'] = self.errors

        except Exception as e:
            data['error'] = str(e)

        return data


class FactusCredentialForm(forms.ModelForm):
    """Credencial de Factus de UN servicio (facturación o nómina) y UN ambiente (sandbox o producción)."""
    DEFAULT_URLS = {'sandbox': 'https://api-sandbox.factus.com.co', 'production': 'https://api.factus.com.co'}

    def __init__(self, *args, **kwargs):
        # Usos (facturación / nómina) que la empresa tiene contratados: solo esos se pueden elegir.
        allowed = kwargs.pop('allowed_purposes', None)
        super().__init__(*args, **kwargs)
        if allowed is not None:
            self.fields['purpose'].choices = [(k, v) for k, v in self.fields['purpose'].choices if k in allowed]
        # El nombre y la URL se proponen solos según el servicio y el ambiente.
        self.fields['name'].required = False
        self.fields['api_url'].required = False
        # Al editar, no se re-piden ni se muestran los secretos en texto plano;
        # si se dejan vacíos se conservan los valores ya guardados.
        if self.instance.pk:
            self.fields['client_secret'].required = False
            self.fields['password'].required = False

    class Meta:
        model = FactusCredential
        fields = ('name', 'purpose', 'environment', 'api_url', 'client_id', 'client_secret', 'username', 'password')
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Opcional: se propone según el servicio y el ambiente'}),
            'purpose': forms.Select(attrs={'class': 'form-control', 'style': 'width: 100%'}),
            'environment': forms.Select(attrs={'class': 'form-control', 'style': 'width: 100%'}),
            'api_url': forms.URLInput(attrs={'class': 'form-control', 'placeholder': 'https://api.factus.com.co'}),
            'client_id': forms.TextInput(attrs={'class': 'form-control', 'autocomplete': 'off'}),
            'client_secret': forms.PasswordInput(attrs={'class': 'form-control', 'autocomplete': 'new-password'}, render_value=False),
            'username': forms.TextInput(attrs={'class': 'form-control', 'autocomplete': 'off'}),
            'password': forms.PasswordInput(attrs={'class': 'form-control', 'autocomplete': 'new-password'}, render_value=False),
        }

    def clean(self):
        cleaned = super().clean()
        purpose, environment = cleaned.get('purpose'), cleaned.get('environment')
        if purpose and environment:
            changed = not self.instance.pk or (self.instance.purpose, self.instance.environment) != (purpose, environment)
            if changed and FactusCredential.objects.filter(purpose=purpose, environment=environment).exclude(pk=self.instance.pk).exists():
                self.add_error('environment', 'Ya hay una credencial de este servicio para ese ambiente: edítela en lugar de crear otra.')
            labels = {'purpose': dict(self.fields['purpose'].choices), 'environment': dict(self.fields['environment'].choices)}
            if not cleaned.get('name'):
                cleaned['name'] = f"{labels['purpose'].get(purpose, purpose)} · {labels['environment'].get(environment, environment)}"
            if not cleaned.get('api_url'):
                cleaned['api_url'] = self.DEFAULT_URLS.get(environment, '')
        return cleaned

    def save(self, commit=True):
        data = {}
        try:
            if self.is_valid():
                instance = super().save(commit=False)
                # Si se dejaron en blanco al editar, se conserva lo guardado.
                if self.instance.pk:
                    saved = FactusCredential.objects.get(pk=self.instance.pk)
                    if not self.cleaned_data.get('client_secret'):
                        instance.client_secret = saved.client_secret
                    if not self.cleaned_data.get('password'):
                        instance.password = saved.password
                # La primera credencial de un servicio queda en uso sola (así no hay que acordarse de activarla).
                if not instance.pk and not FactusCredential.objects.filter(purpose=instance.purpose, is_active=True).exists():
                    instance.is_active = True
                if commit:
                    instance.save()
            else:
                data['error'] = self.errors
        except Exception as e:
            data['error'] = str(e)
        return data
