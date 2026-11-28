// Pestaña «Liquidaciones» de la pantalla de Nóminas.
var tblRuns;

var STATUS_CLASS = {draft: 'bg-warning text-dark', closed: 'bg-success', legacy: 'bg-secondary'};

var payrollList = {
    list: function () {
        var dianColumn = (typeof ELECTRONIC_PAYROLL !== 'undefined' && ELECTRONIC_PAYROLL);
        var columns = [
            {data: 'label'}, {data: 'status'}, {data: 'employees'}, {data: 'total_earned'}, {data: 'total_payable'}, {data: 'payment_date'}
        ];
        if (dianColumn) { columns.push({data: 'dian'}); }
        columns.push({data: 'url'});
        var defs = [
            {targets: [3, 4], class: 'text-end', render: function (data) { return formatMoney(data); }},
            {targets: [2], class: 'text-center'},
            {targets: [1], class: 'text-center', render: function (data) { return '<span class="badge ' + (STATUS_CLASS[data.id] || 'bg-secondary') + '">' + data.name + '</span>'; }},
        ];
        if (dianColumn) {
            defs.push({
                targets: [6], class: 'text-center',
                render: function (data, type, row) {
                    if (row.kind !== 'run' || !data || !data.total) { return '<span class="text-muted">—</span>'; }
                    var cls = data.pending ? 'bg-warning text-dark' : 'bg-success';
                    return '<span class="badge ' + cls + '">' + data.validated + ' de ' + data.total + ' validadas</span>';
                }
            });
        }
        defs.push({
            targets: [-1], class: 'text-start', orderable: false,
            render: function (url, type, row) {
                var buttons = [actionButton({href: url, icon: row.status.id === 'draft' ? 'edit' : 'eye', color: 'info', title: row.status.id === 'draft' ? 'Abrir y editar la liquidación' : 'Ver la liquidación'})];
                if (dianColumn && row.kind === 'run' && row.status.id === 'closed') {
                    buttons.push(actionButton({href: '?dian=' + row.period + '#dian', icon: 'paper-plane', color: 'success', title: 'Generar y enviar la nómina electrónica de este mes'}));
                }
                // Eliminar: un borrador, o una cerrada si el usuario también puede reabrir (el sistema revisa que el mes no tenga nómina electrónica).
                if (row.kind === 'run' && CAN_DELETE && (row.status.id === 'draft' || CAN_REOPEN)) {
                    buttons.push(actionButton({icon: 'trash', color: 'danger', title: 'Eliminar la liquidación', attrs: {rel: 'delete-run', 'data-id': row.id, 'data-closed': row.status.id === 'closed', 'data-label': row.label}}));
                }
                if (row.kind === 'legacy' && CAN_DELETE) {
                    buttons.push(actionButton({icon: 'trash', color: 'danger', title: 'Eliminar esta nómina histórica', attrs: {rel: 'delete-legacy', 'data-period': row.period, 'data-type': row.period_type, 'data-label': row.label}}));
                }
                return actionGroup(buttons);
            }
        });
        tblRuns = $('#data').DataTable({
            autoWidth: false, destroy: true, deferRender: true, order: [],
            ajax: {url: pathname, type: 'POST', headers: {'X-CSRFToken': csrftoken}, data: {action: 'search'}, dataSrc: ''},
            columns: columns, columnDefs: defs,
            language: {emptyTable: 'Aún no hay liquidaciones. Pulse «Liquidar nómina» para crear la primera.'},
            drawCallback: refreshTooltips
        });
        $('#data thead th').css('background-color', '#ffffff');
    },

    // La fecha de pago propuesta es el fin del periodo.
    suggestPaymentDate: function () {
        var key = $('#runYear').val() + '-' + parseInt($('#runMonth').val(), 10) + '-' + $('#runType').val();
        if (PERIOD_END[key]) { $('#runPayment').val(PERIOD_END[key]); }
        payrollList.checkPeriod();
    },

    // Avisa en el momento si ese periodo ya existe, y marca en la lista cuáles están ya liquidados.
    checkPeriod: function () {
        var year = $('#runYear').val(), month = parseInt($('#runMonth').val(), 10);
        $('#runType option').each(function () {
            var exists = EXISTING_PERIODS.indexOf(year + '-' + month + '-' + this.value) >= 0;
            var base = $(this).data('label') || $(this).text().replace(/ \(ya liquidada\)$/, '');
            $(this).data('label', base).text(exists ? base + ' (ya liquidada)' : base);
        });
        var key = year + '-' + month + '-' + $('#runType').val();
        var exists = EXISTING_PERIODS.indexOf(key) >= 0;
        $('#runWarning').toggleClass('d-none', !exists).html('<i class="fas fa-ban"></i> Ese periodo ya está liquidado. Elija otro o elimine primero la liquidación existente.');
        $('#btnCreateRun').prop('disabled', exists);
    },

    openRun: function () {
        $('#runYear').val(SUGGESTED.year);
        $('#runMonth').val(SUGGESTED.month);
        $('#runType').val(SUGGESTED.type);
        payrollList.suggestPaymentDate();
        bootstrap.Modal.getOrCreateInstance(document.getElementById('modalRun')).show();
    },

    loadSettings: function () {
        post({action: 'get_settings'}, function (s) {
            $('#setFrequency').val(s.frequency);
            $('#setSsMode').val(s.social_security_mode);
            $('#setArl').val(s.arl_risk_class);
            $('#setExonerated').prop('checked', s.exonerated);
            $('#boxSsMode').toggle(s.frequency === 'Q');
            $('#paramYear').val(String(new Date().getFullYear()));   // por defecto, los valores legales del año en curso
            payrollList.loadParams();
            bootstrap.Modal.getOrCreateInstance(document.getElementById('modalSettings')).show();
        });
    },
    loadParams: function () {
        post({action: 'get_params', year: $('#paramYear').val()}, function (p) {
            $('#paramWage').val(p.minimum_wage);
            $('#paramTransport').val(p.transport_allowance);
            $('#paramHours').val(p.monthly_hours);
            $('#paramsSource').text(p.source === 'configurado'
                ? 'Valores configurados para este año.'
                : 'Valores por defecto' + (p.source.indexOf('sin configurar') >= 0 ? ' (este año no tiene valores conocidos)' : '') + '. Verifíquelos con el decreto del año y guárdelos para fijarlos.');
        });
    }
};

$(function () {
    toastr.options = {closeButton: true, progressBar: true, positionClass: 'toast-top-right', timeOut: '4000'};
    $('.modal').appendTo('body');
    payrollList.list();

    $('#data tbody').on('click', 'button[rel="delete-run"]', function () {
        var id = $(this).data('id'), closed = String($(this).data('closed')) === 'true', label = $(this).data('label');
        confirmAction('Se eliminará la liquidación <b>' + label + '</b> con todas sus novedades.' +
            (closed ? '\nEstá <b>cerrada</b>: los préstamos y adelantos que se descontaron a los empleados volverán a quedar pendientes.' : '') +
            '\nEsta acción no se puede deshacer.', function () {
            post({action: 'delete_run', id: id}, function () {
                toastr.success('Liquidación eliminada');
                tblRuns.ajax.reload();
            });
        }, true);
    });

    $('#data tbody').on('click', 'button[rel="delete-legacy"]', function () {
        var period = $(this).data('period'), type = $(this).data('type'), label = $(this).data('label');
        confirmAction('Se eliminará la nómina histórica <b>' + label + '</b> (hecha con el módulo anterior) con todos sus empleados.' +
            '\nLos préstamos o adelantos que se marcaron como pagados con ella <b>no</b> se restituyen.\nEsta acción no se puede deshacer.', function () {
            post({action: 'delete_legacy', period: period, period_type: type}, function () {
                toastr.success('Nómina eliminada');
                tblRuns.ajax.reload();
            });
        }, true);
    });

    $('#btnNewRun').on('click', payrollList.openRun);
    $('#runYear, #runMonth, #runType').on('change', payrollList.suggestPaymentDate);
    if (new URLSearchParams(location.search).get('new') === '1') { payrollList.openRun(); }

    $('#btnCreateRun').on('click', function () {
        var button = $(this).prop('disabled', true);   // evita crear dos veces con un doble clic
        post({action: 'create_run', year: $('#runYear').val(), month: $('#runMonth').val(), period_type: $('#runType').val(), payment_date: $('#runPayment').val()}, function (r) {
            window.location.href = r.url;
        }, undefined, function () { payrollList.checkPeriod(); });
    });

    $(document).on('click', '#btnSettings, #lnkSettings, .js-open-settings', function (e) { e.preventDefault(); payrollList.loadSettings(); });
    $('#setFrequency').on('change', function () { $('#boxSsMode').toggle($(this).val() === 'Q'); });
    $('#paramYear').on('change', payrollList.loadParams);
    $('#btnSaveSettings').on('click', function () {
        post({action: 'save_settings', frequency: $('#setFrequency').val(), social_security_mode: $('#setSsMode').val(), arl_risk_class: $('#setArl').val(),
              exonerated: $('#setExonerated').is(':checked')}, function () {
            post({action: 'save_params', year: $('#paramYear').val(), minimum_wage: $('#paramWage').val(), transport_allowance: $('#paramTransport').val(),
                  monthly_hours: $('#paramHours').val()}, function () {
                bootstrap.Modal.getOrCreateInstance(document.getElementById('modalSettings')).hide();
                toastr.success('Configuración guardada. Las liquidaciones en borrador se recalcularon.');
                setTimeout(function () { window.location.reload(); }, 900);
            });
        });
    });
});
