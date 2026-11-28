// Utilidades compartidas por la liquidación de nómina y la nómina electrónica.

// Los mensajes de Factus/DIAN son largos (varias líneas): se muestran sin cerrarse solos.
function showMessage(icon, title, message) {
    var html = $('<div>').text(message || '').html().replace(/\n/g, '<br>');
    return Swal.fire({icon: icon, title: title, html: '<div style="text-align:left;max-height:55vh;overflow:auto">' + html + '</div>', confirmButtonText: 'Entendido'});
}

// POST al URL de la página (o a otro) esperando JSON; muestra el error si lo hay.
function post(data, done, url, onError) {
    $.ajax({
        url: url || pathname, type: 'POST', headers: {'X-CSRFToken': csrftoken}, data: data, dataType: 'json',
        success: function (response) {
            if (response.error) {
                if (onError) { onError(response.error); }
                return showMessage('error', 'No se pudo completar', response.error);
            }
            done(response);
        },
        error: function (xhr) {
            var message = 'Ocurrió un error en la solicitud';
            try { message = JSON.parse(xhr.responseText).error || message; } catch (e) {}
            if (onError) { onError(message); }
            showMessage('error', 'No se pudo completar', message);
        }
    });
}

function confirmAction(text, onYes, danger) {
    Swal.fire({
        icon: danger ? 'warning' : 'question', title: 'Confirmación', html: text.replace(/\n/g, '<br>'),
        showCancelButton: true, confirmButtonText: 'Sí, continuar', cancelButtonText: 'Cancelar',
        confirmButtonColor: danger ? '#dc3545' : '#0d6efd'
    }).then(function (result) { if (result.isConfirmed) { onYes(); } });
}

// Botón de acción de una tabla: solo icono, tamaño fijo y tooltip, para que todos se vean homogéneos.
// opts: {title, icon, color (info|success|danger|secondary|warning), href | attrs: {rel, 'data-id': ...}, target}
function actionButton(opts) {
    var attrs = '';
    $.each(opts.attrs || {}, function (key, value) { attrs += ' ' + key + '="' + $('<div>').text(value == null ? '' : value).html() + '"'; });
    var title = $('<div>').text(opts.title).html();
    var common = ' class="btn btn-sm btn-' + (opts.color || 'secondary') + ' btn-action" data-bs-toggle="tooltip" data-bs-placement="top" title="' + title + '" aria-label="' + title + '"' + attrs;
    var icon = '<i class="fas fa-' + opts.icon + '"></i>';
    if (opts.href) {
        return '<a href="' + opts.href + '"' + common + (opts.target ? ' target="' + opts.target + '"' : '') + '>' + icon + '</a>';
    }
    return '<button type="button"' + common + '>' + icon + '</button>';
}

// Contenedor que alinea los botones de acción de una fila.
function actionGroup(buttons) {
    return '<div class="d-flex gap-1 justify-content-start">' + buttons.join('') + '</div>';
}

// Los tooltips de los botones se vuelven a crear en cada dibujo de la tabla.
function refreshTooltips() {
    $('.tooltip').remove();
    enable_tooltip();
}

function formatMoney(value) {
    return '$' + (parseFloat(value) || 0).toLocaleString('es-CO', {minimumFractionDigits: 0, maximumFractionDigits: 0});
}

// ---------------------------------------------------------------------------------------------------------------------
// Editor de conceptos (devengados y deducciones). Requiere en la página: CATALOG, CONCEPTS, HOUR_PERCENT y el modal
// «_concept_modal.html». Las acciones (save_concept, delete_concept, suggest) las atiende la propia página.
// ---------------------------------------------------------------------------------------------------------------------
var QTY_LABEL = {hora: 'Horas', vaca: 'Días', lice: 'Días', inca: 'Días', prim: 'Días de prima (máx. 180)', cesa: 'Días a liquidar'};
var HOUR_DATES = {hora: 'datetime-local'};   // el resto usa solo fecha
var conceptModal;

var concept = {
    spec: function () {
        var kind = $('#cKind').val(), code = $('#cCode').val();
        return (CATALOG[kind] || []).filter(function (c) { return c.code === code; })[0];
    },
    fillCodes: function (kind, code) {
        $('#cKind').val(kind);
        var options = (CATALOG[kind] || []).map(function (c) { return '<option value="' + c.code + '">' + c.label + '</option>'; });
        $('#cCode').html(options.join('')).val(code || (CATALOG[kind][0] || {}).code);
        concept.refresh();
    },
    // Muestra solo los campos que ese concepto necesita.
    refresh: function (keepType) {
        var spec = concept.spec();
        if (!spec) { return; }
        var code = spec.code, fields = spec.fields || [], types = spec.types || [];
        $('#boxType').toggle(types.length > 0);
        if (!keepType) {
            $('#cType').html(types.map(function (t) { return '<option value="' + t.id + '">' + t.name + '</option>'; }).join(''));
        }
        $('#boxQuantity').toggle(!!QTY_LABEL[code]);
        $('#lblQuantity').text(QTY_LABEL[code] || 'Cantidad');
        $('#boxPercentage').toggle(fields.indexOf('percentage') >= 0 && code !== 'salu' && code !== 'pens');
        $('#boxDescription').toggle(fields.indexOf('description') >= 0);
        $('#boxDates').toggle(fields.indexOf('dates') >= 0 || fields.indexOf('datetimes') >= 0);
        $('#cStart, #cEnd').attr('type', HOUR_DATES[code] || 'date');
        $('#btnSuggest').toggle(!!QTY_LABEL[code]);
        $('#suggestHelp').text(QTY_LABEL[code] ? 'Use «Sugerir» para calcular el valor con el salario del empleado; puede corregirlo.' : 'Digite el valor.');
        if (code === 'hora') { concept.applyHourPercent(); }
        if (code === 'cesa' && $('#cType').val() === '2' && !$('#cPercentage').val()) { $('#cPercentage').val(12); }
    },
    applyHourPercent: function () {
        var pct = HOUR_PERCENT[$('#cType').val()];
        if (pct !== undefined) { $('#cPercentage').val(pct); }
    },
    open: function (kind, item) {
        $('#cId').val(item ? item.id : '');
        $('#conceptTitle').text(item ? 'Editar concepto' : (kind === 'accrual' ? 'Agregar devengado' : 'Agregar deducción'));
        $('#cQuantity, #cPercentage, #cDescription, #cAmount, #cStart, #cEnd').val('');
        concept.fillCodes(kind, item && item.code);
        if (item) {
            $('#cType').val(item.type_code);
            $('#cQuantity').val(item.quantity);
            $('#cPercentage').val(item.percentage);
            $('#cDescription').val(item.description);
            $('#cAmount').val(item.amount);
            var dateOnly = ['hora'].indexOf(item.code) < 0;
            $('#cStart').val(dateOnly ? (item.start || '').substr(0, 10) : item.start);
            $('#cEnd').val(dateOnly ? (item.end || '').substr(0, 10) : item.end);
            $('#cCode').prop('disabled', true);   // al editar no se cambia el tipo de concepto, solo sus datos
        } else {
            $('#cCode').prop('disabled', false);
        }
        conceptModal.show();
    },
    data: function () {
        return {
            action: 'save_concept', id: $('#cId').val(), kind: $('#cKind').val(), code: $('#cCode').val(),
            type_code: $('#boxType').is(':visible') ? $('#cType').val() : '',
            quantity: $('#boxQuantity').is(':visible') ? $('#cQuantity').val() : '',
            percentage: $('#boxPercentage').is(':visible') ? $('#cPercentage').val() : '',
            description: $('#boxDescription').is(':visible') ? $('#cDescription').val() : '',
            start_date: $('#boxDates').is(':visible') ? $('#cStart').val() : '',
            end_date: $('#boxDates').is(':visible') ? $('#cEnd').val() : '',
            amount: $('#cAmount').val()
        };
    }
};

// Conecta los botones de la página con el editor. ``reload`` se llama al guardar o quitar un concepto.
function bindConceptEditor(reload) {
    $('.modal').appendTo('body');   // dentro del contenedor principal quedarían debajo del fondo oscuro
    var modalEl = document.getElementById('modalConcept');
    if (modalEl) { conceptModal = bootstrap.Modal.getOrCreateInstance(modalEl); }

    $('[data-add]').on('click', function () { concept.open($(this).data('add'), null); });
    $('[data-edit]').on('click', function () {
        var id = parseInt($(this).data('edit'), 10);
        var item = CONCEPTS.filter(function (c) { return c.id === id; })[0];
        if (item) { concept.open(item.kind, item); }
    });
    $('[data-delete]').on('click', function () {
        var id = $(this).data('delete');
        confirmAction('¿Quitar este concepto?', function () { post({action: 'delete_concept', id: id}, reload); }, true);
    });
    $('#cCode').on('change', function () { $('#cAmount').val(''); concept.refresh(); });
    $('#cType').on('change', function () {
        if ($('#cCode').val() === 'hora') { concept.applyHourPercent(); }
        if ($('#cCode').val() === 'cesa' && $(this).val() === '2' && !$('#cPercentage').val()) { $('#cPercentage').val(12); }
    });
    $('#btnSuggest').on('click', function () {
        var data = {action: 'suggest', code: $('#cCode').val(), type_code: $('#cType').val() || '', quantity: $('#cQuantity').val()};
        if (!data.quantity) { return showMessage('info', 'Falta la cantidad', 'Digite primero ' + ($('#lblQuantity').text() || 'la cantidad').toLowerCase() + '.'); }
        post(data, function (r) {
            if (r.amount === null) { return showMessage('info', 'Sin sugerencia', 'Para este concepto digite el valor manualmente.'); }
            $('#cAmount').val(r.amount);
            if (r.percentage) { $('#cPercentage').val(r.percentage); }
            if (window.toastr) { toastr.info('Valor sugerido: ' + formatMoney(r.amount)); }
        });
    });
    $('#btnSaveConcept').on('click', function () {
        post(concept.data(), function () { conceptModal.hide(); reload(); });
    });
}

// Tamaño único de los botones de acción.
(function () {
    var style = document.createElement('style');
    style.textContent = '.btn-action{width:34px;height:31px;padding:0;display:inline-flex;align-items:center;justify-content:center}';
    document.head.appendChild(style);
})();
