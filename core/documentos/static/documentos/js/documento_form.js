/* Documento soporte y nota de ajuste: proveedor, líneas (producto o servicio con IVA y retenciones), totales y pago.
   DOC (en la plantilla): {tipo: 'soporte'|'nota', documento?, inicial?, anulacion?, impuestos, retenciones, retencionNombres} */
$(function () {
    var esc = function (t) { return $('<div>').text(t == null ? '' : t).html(); };
    var pesos = function (v) { return '$' + (Math.round((v || 0) * 100) / 100).toLocaleString('es-CO', {minimumFractionDigits: 2, maximumFractionDigits: 2}); };
    var num = function (v) { var n = parseFloat(String(v).replace(',', '.')); return isNaN(n) ? 0 : n; };
    var post = function (datos) {
        return $.ajax({url: pathname, type: 'POST', dataType: 'json', headers: {'X-CSRFToken': csrftoken}, data: datos});
    };

    var estado = {proveedor: null, documento: null, lineas: [], editando: -1, retenciones: [], producto: null, bloqueado: false};

    // ---------------------------------------------------------------- cálculo (el mismo del servidor)
    function calcular(l) {
        var bruto = num(l.precio) * num(l.cantidad);
        var base = Math.round((bruto - bruto * num(l.descuento) / 100) * 100) / 100;
        var imp = DOC.impuestos[l.impuesto] || {rate: 0};
        var vImp = Math.round(base * imp.rate) / 100;
        var vRet = 0;
        (l.retenciones || []).forEach(function (r) { vRet += base * num(String(r).split(':')[1]) / 100; });
        return {base: base, impuesto: vImp, retenciones: Math.round(vRet * 100) / 100, total: base + vImp};
    }

    function pintarTotales() {
        var bruto = 0, imp = 0, ret = 0;
        estado.lineas.forEach(function (l) { var c = calcular(l); bruto += c.base; imp += c.impuesto; ret += c.retenciones; });
        $('#totBruto').text(pesos(bruto));
        $('#totTotal').text(pesos(bruto + imp));
        $('#totRetenciones').text(pesos(ret));
    }

    function textoImpuesto(l) {
        var imp = DOC.impuestos[l.impuesto] || {label: l.impuesto};
        var ret = (l.retenciones || []).map(function (r) { var p = String(r).split(':'); return (DOC.retencionNombres[p[0]] || p[0]) + ' ' + p[1] + '%'; });
        return imp.label + (ret.length ? ' · ' + ret.join(', ') : '');
    }

    // Igual que la factura electrónica: cada producto es una fila con cantidad, descuento y precio editables
    // Igual que la factura electrónica (salefe/admin/js/form.js): DataTable con cantidad, descuento y precio editables
    var tblProducts;
    function pintarTabla() {
        pintarTotales();
        var dis = estado.bloqueado ? ' disabled' : '';
        tblProducts = $('#tblProducts').DataTable({
            autoWidth: false,
            destroy: true,
            data: estado.lineas,
            ordering: false,
            lengthChange: false,
            searching: false,
            paginate: false,
            columns: [
                {data: 'producto'},
                {data: 'nombre'},
                {data: 'cantidad'},
                {data: 'descuento'},
                {data: 'precio'},
                {data: 'cantidad'}
            ],
            columnDefs: [
                {targets: [0], class: 'text-center', render: function () {
                    return estado.bloqueado ? '' : '<a rel="remove" class="btn btn-danger btn-sm"><i class="fas fa-trash"></i></a>';
                }},
                {targets: [1], class: 'text-left', render: function (d, t, row) {
                    return esc(row.nombre) + '<br><small class="text-muted">' + esc(row.codigo) + ' · ' + esc(textoImpuesto(row)) + '</small>';
                }},
                {targets: [2], class: 'text-center', render: function (d, t, row) {
                    return '<input type="number" step="0.01" min="0.01" class="form-control text-center" autocomplete="off" name="cantidad" value="' + num(row.cantidad) + '"' + dis + '>';
                }},
                {targets: [3], class: 'text-center', render: function (d, t, row) {
                    return '<input type="number" step="0.01" min="0" max="100" class="form-control text-center" autocomplete="off" name="descuento" value="' + num(row.descuento) + '"' + dis + '>';
                }},
                {targets: [4], class: 'text-center', render: function (d, t, row) {
                    return '<input type="number" step="0.01" min="0" class="form-control text-center" autocomplete="off" name="precio" value="' + num(row.precio) + '"' + dis + '>';
                }},
                {targets: [5], class: 'text-center', render: function (d, t, row) { return pesos(calcular(row).total); }}
            ],
            rowCallback: function (row) {
                $(row).find('input').on('keypress', function (e) { return validate_text_box({'event': e, 'type': 'decimals'}); });
            }
        });
    }

    $('#tblProducts tbody').on('change keyup', 'input', function () {
        var tr = tblProducts.cell($(this).closest('td')).index();
        var l = estado.lineas[tr.row], v = num($(this).val());
        if (this.name === 'descuento') { v = Math.min(Math.max(v, 0), 100); }
        l[this.name] = v;
        $('td:last', tblProducts.row(tr.row).node()).html(pesos(calcular(l).total));
        pintarTotales();
    }).on('click', 'a[rel="remove"]', function () {
        var tr = tblProducts.cell($(this).closest('td')).index();
        estado.lineas.splice(tr.row, 1);
        pintarTabla();
    });

    // Búsqueda de productos o servicios: al elegir uno se agrega a la tabla (si ya está, se le suma 1 a la cantidad)
    $('#buscarProducto').autocomplete({
        minLength: 1, delay: 300,
        source: function (req, resp) {
            post({action: 'search_products', term: req.term, ids: JSON.stringify([])}).done(function (d) { resp(Array.isArray(d) ? d : []); });
        },
        select: function (e, ui) {
            e.preventDefault();
            var p = ui.item;
            var ya = estado.lineas.filter(function (l) { return l.producto === p.id; })[0];
            if (ya) { ya.cantidad = num(ya.cantidad) + 1; } else {
                estado.lineas.push({producto: p.id, codigo: p.codigo, nombre: p.nombre, impuesto: p.impuesto, retenciones: p.retenciones || [],
                                    precio: p.precio, cantidad: 1, descuento: 0});
            }
            pintarTabla();
            $(this).val('').focus();
        }
    });

    // ---------------------------------------------------------------- proveedor
    function ponerProveedor(p) {
        estado.proveedor = p ? p.id : null;
        $('#provDni').val(p ? (p.document_type ? p.document_type + ' ' : '') + p.dni + (p.dv ? '-' + p.dv : '') : '');
        $('#provNombre').val(p ? p.names : '');
        $('#provCorreo').val(p ? p.email : '');
    }

    var $prov = $('#buscarProveedor');
    if ($prov.length) {
        $prov.select2({
            theme: 'bootstrap4', language: 'es', placeholder: 'Buscar cliente', allowClear: true,
            ajax: {url: pathname, type: 'POST', delay: 250, headers: {'X-CSRFToken': csrftoken},
                data: function (p) { return {action: 'search_client', term: p.term || ''}; },
                processResults: function (d) { return {results: Array.isArray(d) ? d : []}; }}
        }).on('select2:select', function (e) { ponerProveedor(e.params.data); })
          .on('select2:clear', function () { ponerProveedor(null); });
    }

    var $modalCliente = $('#modalCliente');
    if ($modalCliente.length) {
        $modalCliente.find('select').addClass('form-select').removeClass('form-control');
        $('#btnNuevoProveedor').on('click', function () { $('#frmCliente')[0].reset(); bootstrap.Modal.getOrCreateInstance($modalCliente[0]).show(); });
        $('#frmCliente').on('submit', function (e) {
            e.preventDefault();
            var datos = $(this).serializeArray();
            datos.push({name: 'action', value: 'create_client'});
            post($.param(datos)).done(function (r) {
                if (r.error) { return message_error(r.error); }
                bootstrap.Modal.getInstance($modalCliente[0]).hide();
                $prov.append(new Option(r.text, r.id, true, true)).trigger('change');
                ponerProveedor(r);
                toastr.success('Cliente creado');
            });
        });
    }

    // ---------------------------------------------------------------- pago y observaciones
    // Como en la factura electrónica: el vencimiento solo aparece a crédito, es obligatorio y propone 15 días
    $('#docFormaPago, #docMedioPago').select2({language: 'es', theme: 'bootstrap4'});
    var $vence = $('#docVencimiento');
    $vence.datetimepicker({useCurrent: false, format: 'YYYY-MM-DD', locale: 'es', keepOpen: false});
    function fechaFutura() {
        var d = new Date();
        d.setDate(d.getDate() + 15);
        return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
    }
    $('#docFormaPago').on('change', function () {
        if ($(this).val() === 'credito') {
            $vence.parent().show();
            $vence.attr('required', true);
            if (!$vence.val()) { $vence.val(fechaFutura()); }
        } else {
            $vence.parent().hide();
            $vence.prop('required', false).val('');
        }
    }).trigger('change');
    $('#docObservaciones').on('input', function () { $('#obsContador').text('(' + $(this).val().length + '/250)'); });

    function ponerPago(d) {
        $('#docVencimiento').val(d.vencimiento || '');
        $('#docFormaPago').val(d.forma_pago || 'contado').trigger('change');
        $('#docMedioPago').val(d.medio_pago || 'cash').trigger('change');
        $('#docObservaciones').val(d.observaciones || '').trigger('input');
    }

    function aLineas(lineas) {
        return (lineas || []).map(function (l) {
            return {producto: l.producto, codigo: l.codigo, nombre: l.nombre, impuesto: l.impuesto, retenciones: l.retenciones || [],
                    precio: l.precio, cantidad: l.cantidad, descuento: l.descuento};
        });
    }

    // Rango y consecutivo que sigue en Factus (solo informativo)
    post({action: 'numbering'}).done(function (r) {
        if (r.error) {
            $('#docRango').val('Sin rango propio en Factus');
            $('#docConsecutivo').val('—');
            $('#docRangoAyuda').text(r.error);
            return;
        }
        $('#docRango').val((r.prefix || '') + ' ' + r.from + ' - ' + r.to);
        $('#docConsecutivo').val((r.prefix || '') + r.current);
    }).fail(function () { $('#docRango').val('No fue posible consultar a Factus'); $('#docConsecutivo').val('—'); });

    // ---------------------------------------------------------------- nota de ajuste: motivo y documento soporte
    function bloquear(si) {
        estado.bloqueado = si;
        $('#lineaBloqueada').toggleClass('d-none', !si);
        $('#buscarProducto').prop('disabled', si);
        pintarTabla();
    }

    function cargarDocumento(id) {
        post({action: 'document', id: id}).done(function (d) {
            if (d.error) { return message_error(d.error); }
            estado.documento = d;
            $('#buscarDocumento').val(d.numero);
            $('#docCuds').val(d.cuds || '');
            ponerProveedor(d.proveedor);
            estado.lineas = aLineas(d.lineas);
            ponerPago(d);
            $('#docObservaciones').val('').trigger('input');
            bloquear($('#notaConcepto').val() === DOC.anulacion);
            if (d.anulado) { toastr.warning('Este documento soporte ya tiene una nota de anulación.'); }
        });
    }

    if (DOC.tipo === 'nota') {
        $('#buscarDocumento').autocomplete({
            minLength: 0, delay: 250,
            source: function (req, resp) { post({action: 'search_documents', term: req.term}).done(function (d) { resp(Array.isArray(d) ? d : []); }); },
            select: function (e, ui) { e.preventDefault(); cargarDocumento(ui.item.id); }
        }).on('focus', function () { $(this).autocomplete('search', $(this).val()); });
        $('#notaConcepto').on('change', function () {
            var anula = $(this).val() === DOC.anulacion;
            if (anula && estado.documento) { estado.lineas = aLineas(estado.documento.lineas); }
            bloquear(anula && !!estado.documento);
        });
        if (DOC.inicial) { cargarDocumento(DOC.inicial.id); }
    }

    // ---------------------------------------------------------------- edición de un documento soporte guardado
    if (DOC.tipo === 'soporte' && DOC.documento) {
        var d = DOC.documento;
        $prov.append(new Option(d.proveedor.dni + ' - ' + d.proveedor.names, d.proveedor.id, true, true)).trigger('change');
        ponerProveedor(d.proveedor);
        estado.lineas = aLineas(d.lineas);
        ponerPago(d);
        if (d.estado_dian === 'error' && d.error_dian) {
            $('#docErrorDian').removeClass('d-none');
            $('#docErrorDianTxt').text('El último envío a la DIAN falló: ' + d.error_dian);
        }
    }

    // ---------------------------------------------------------------- registrar
    $('#frmForm').on('submit', function (e) {
        e.preventDefault();
        if (DOC.tipo === 'nota' && !estado.documento) { return message_error('Busque y seleccione el documento soporte.'); }
        if (DOC.tipo === 'soporte' && !estado.proveedor) { return message_error('Busque y seleccione el proveedor.'); }
        if (!estado.lineas.length) { return message_error('Agregue al menos un producto o servicio.'); }
        if ($('#docFormaPago').val() === 'credito') {
            var hoy = new Date();
            hoy.setHours(0, 0, 0, 0);
            if (!$vence.val() || new Date($vence.val() + 'T00:00:00') <= hoy) {
                return message_error('Para pagos a crédito, la fecha de vencimiento debe ser posterior a hoy');
            }
        }
        var datos = {proveedor: estado.proveedor, lineas: estado.lineas, forma_pago: $('#docFormaPago').val(),
                     vencimiento: $('#docVencimiento').val(), medio_pago: $('#docMedioPago').val(), observaciones: $('#docObservaciones').val()};
        if (DOC.tipo === 'nota') { datos.documento = estado.documento.id; datos.concepto = $('#notaConcepto').val(); }
        var $b = $('#btnRegistrar').prop('disabled', true);
        post({action: 'save', datos: JSON.stringify(datos)}).done(function (r) {
            if (r.error) { $b.prop('disabled', false); return message_error(r.error); }
            Swal.fire({icon: 'success', title: 'Registrado', text: 'Quedó guardado en el sistema. Envíelo a la DIAN con «Validar» en el listado.',
                       confirmButtonText: 'Ir al listado'}).then(function () { location.href = r.url; });
        }).fail(function () { $b.prop('disabled', false); message_error('No hubo respuesta del servidor.'); });
    });

    pintarTabla();
});
