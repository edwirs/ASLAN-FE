// Pestaña «Envío a la DIAN» de la pantalla de Nóminas.
var tblEPayroll;

function ajaxPost(data, done) {
    $.ajax({
        url: EPAYROLL_URL, type: 'POST', headers: {'X-CSRFToken': csrftoken}, data: data, dataType: 'json',
        success: function (response) {
            if (response.error) {
                return showMessage('error', 'No se pudo completar', response.error);
            }
            done(response);
        },
        error: function (xhr) {
            var message = 'Ocurrió un error en la solicitud';
            try { message = JSON.parse(xhr.responseText).error || message; } catch (e) {}
            showMessage('error', 'No se pudo completar', message);
        }
    });
}

var STATUS_BADGE = {draft: 'bg-secondary', validated: 'bg-success', rejected: 'bg-danger', deleted: 'bg-dark'};
var currentEnv = null;

var ePayroll = {
    period: function () { return {year: $('#epYear').val(), month: $('#epMonth').val()}; },
    periodText: function () { return $('#epMonth option:selected').text() + ' ' + $('#epYear').val(); },

    list: function () {
        tblEPayroll = $('#dataDian').DataTable({
            autoWidth: false, destroy: true, deferRender: true,
            ajax: {
                url: EPAYROLL_URL, type: 'POST', headers: {'X-CSRFToken': csrftoken},
                data: function (d) { d.action = 'search'; d.year = $('#epYear').val(); d.month = $('#epMonth').val(); },
                dataSrc: ''
            },
            columns: [{data: 'employee'}, {data: 'dni'}, {data: 'period_code'}, {data: 'total_accruals'}, {data: 'total_deductions'},
                      {data: 'net_balance'}, {data: 'status'}, {data: 'number'}, {data: 'id'}],
            columnDefs: [
                {targets: [3, 4, 5], class: 'text-end', render: function (data) { return formatMoney(data); }},
                {
                    targets: [6], class: 'text-center',
                    render: function (data, type, row) {
                        var badge = '<span class="badge ' + (STATUS_BADGE[data.id] || 'bg-secondary') + '">' + data.name + '</span>';
                        if (data.id === 'rejected' && row.last_error) {
                            badge = '<span title="' + $('<div>').text(row.last_error).html() + '">' + badge + '</span>';
                        }
                        return badge;
                    }
                },
                {targets: [7], render: function (data) { return data || '—'; }},
                {
                    targets: [-1], class: 'text-start', orderable: false,
                    render: function (data, type, row) {
                        var base = EPAYROLL_URL + row.id + '/';
                        var buttons = [actionButton({href: base, icon: 'eye', color: 'info', title: row.status.id === 'draft' || row.status.id === 'rejected' ? 'Abrir y revisar la nómina' : 'Ver la nómina'})];
                        if (row.number && row.status.id !== 'draft') {
                            buttons.push(actionButton({href: base + 'download/pdf/', target: '_blank', icon: 'file-pdf', color: 'danger', title: 'Ver el PDF'}));
                            buttons.push(actionButton({href: base + 'download/xml/', icon: 'file-code', color: 'secondary', title: 'Descargar el XML'}));
                        }
                        return actionGroup(buttons);
                    }
                },
            ],
            drawCallback: refreshTooltips
        });
        $('#dataDian thead th').css('background-color', '#ffffff');
    },

    // Estado del mes: liquidaciones cerradas, plazo de la DIAN y ambiente al que se enviará.
    loadInfo: function () {
        ajaxPost($.extend({action: 'month_info'}, ePayroll.period()), function (info) {
            var html = '';
            if (!info.complete) {
                html += '<div class="alert alert-warning py-2 mb-2"><i class="fas fa-exclamation-triangle"></i> Para generar los documentos falta <b>cerrar</b> la liquidación del mes: ' + info.missing.join(' y ') + '.</div>';
            }
            var late = info.days_left < 0;
            var soon = !late && info.days_left <= 5;
            html += '<div class="alert alert-' + (late ? 'danger' : (soon ? 'warning' : 'light border')) + ' py-2 mb-2 small"><i class="fas fa-calendar-check"></i> Plazo de la DIAN para transmitir esta nómina: <b>' + info.deadline + '</b> (décimo día hábil del mes siguiente) ' +
                (late ? '— <b>venció hace ' + (-info.days_left) + ' día(s)</b>.' : (info.days_left === 0 ? '— <b>vence hoy</b>.' : '— faltan ' + info.days_left + ' día(s).')) + '</div>';
            currentEnv = info.environment;
            if (info.environment && info.environment.error) {
                html += '<div class="alert alert-danger py-2 mb-2"><i class="fas fa-plug"></i> ' + $('<div>').text(info.environment.error).html() + '</div>';
            } else if (info.environment) {
                html += '<div class="mb-2"><span class="badge ' + (info.environment.is_production ? 'bg-danger' : 'bg-primary') + '"><i class="fas fa-server"></i> Se enviará a: ' +
                    $('<div>').text(info.environment.name).html() + '</span></div>';
            }
            $('#dianInfo').html(html);
        });
    },

    // Revisión previa y envío masivo, uno por uno con avance (sin riesgo de que se corte por tiempo).
    sendAll: function () {
        ajaxPost($.extend({action: 'preflight'}, ePayroll.period()), function (rows) {
            if (!rows.length) {
                return showMessage('info', 'Nada que enviar', 'No hay nóminas pendientes de ese mes (genérelas primero, o ya están validadas).');
            }
            $('#sendAllPeriod').text(ePayroll.periodText());
            var env = currentEnv && !currentEnv.error ? currentEnv : null;
            $('#sendAllEnv').html(env ? '<div class="alert alert-' + (env.is_production ? 'danger' : 'info') + ' py-2 mb-0"><i class="fas fa-server"></i> Ambiente: <b>' + $('<div>').text(env.name).html() +
                '</b>' + (env.is_production ? ' — los documentos serán <b>reales</b> y quedan registrados ante la DIAN.' : ' (pruebas: no tienen validez legal).') + '</div>' : '');
            var ready = rows.filter(function (r) { return r.ok; });
            var html = '<table class="table table-sm align-middle"><thead><tr><th>Empleado</th><th class="text-end">Neto</th><th>Revisión</th></tr></thead><tbody>';
            rows.forEach(function (r) {
                var state = r.ok ? '<span class="text-success"><i class="fas fa-check-circle"></i> Lista</span>' : '<span class="text-danger"><i class="fas fa-times-circle"></i> Con problemas</span>';
                var notes = r.problems.concat(r.warnings.map(function (w) { return '⚠ ' + w; }));
                html += '<tr data-id="' + r.id + '"><td>' + $('<div>').text(r.employee).html() + '</td><td class="text-end">' + formatMoney(r.net) + '</td><td class="result">' + state +
                    (notes.length ? '<ul class="small mb-0 ps-3">' + notes.map(function (n) { return '<li>' + $('<div>').text(n).html() + '</li>'; }).join('') + '</ul>' : '') + '</td></tr>';
            });
            $('#sendAllList').html(html + '</tbody></table>');
            $('#lblRunSendAll').text('Enviar ' + ready.length + ' nómina(s)');
            $('#btnRunSendAll').prop('disabled', !ready.length).data('ids', ready.map(function (r) { return r.id; })).show();
            $('#btnCancelSendAll').text('Cancelar');
            bootstrap.Modal.getOrCreateInstance(document.getElementById('modalSendAll')).show();
        });
    },
    runSend: function (ids) {
        var okCount = 0, failCount = 0, index = 0;
        $('#btnRunSendAll').prop('disabled', true);
        $('#btnCancelSendAll, #btnCloseSendAll').prop('disabled', true);
        function next() {
            if (index >= ids.length) {
                $('#btnCancelSendAll, #btnCloseSendAll').prop('disabled', false);
                $('#btnCancelSendAll').text('Cerrar');
                $('#btnRunSendAll').hide();
                tblEPayroll.ajax.reload();
                return showMessage(failCount ? 'warning' : 'success', 'Envío terminado', okCount + ' validada(s) por la DIAN' + (failCount ? ' · ' + failCount + ' con error (revise el detalle en la lista).' : '.'));
            }
            var id = ids[index++];
            var cell = $('#sendAllList tr[data-id="' + id + '"] .result');
            cell.html('<span class="text-primary"><i class="fas fa-spinner fa-spin"></i> Enviando...</span>');
            $.ajax({
                url: EPAYROLL_URL + id + '/', type: 'POST', headers: {'X-CSRFToken': csrftoken}, data: {action: 'send'}, dataType: 'json',
                success: function (r) {
                    if (r.error) {
                        failCount++;
                        cell.html('<span class="text-danger"><i class="fas fa-times-circle"></i> Rechazada</span><div class="small text-muted" style="white-space:pre-wrap">' + $('<div>').text(r.error).html() + '</div>');
                    } else {
                        okCount++;
                        cell.html('<span class="text-success"><i class="fas fa-check-circle"></i> Validada Nº ' + $('<div>').text(r.number || '').html() + '</span>');
                    }
                },
                error: function () {
                    failCount++;
                    cell.html('<span class="text-danger"><i class="fas fa-times-circle"></i> Error de comunicación</span>');
                },
                complete: next
            });
        }
        next();
    }
};

var dianLoaded = false;

$(function () {
    toastr.options = {closeButton: true, progressBar: true, positionClass: 'toast-top-right', timeOut: '4000'};

    $('.modal').appendTo('body');   // dentro del contenedor principal quedarían debajo del fondo oscuro

    // La tabla de la pestaña se arma la primera vez que se abre (oculta no calcula bien sus columnas).
    $('#tab-dian').on('shown.bs.tab', function () {
        history.replaceState(null, '', location.pathname + location.search + '#dian');
        if (!dianLoaded) {
            dianLoaded = true;
            ePayroll.list();
            ePayroll.loadInfo();
        } else {
            tblEPayroll.columns.adjust();
        }
    });
    $('#tab-local').on('shown.bs.tab', function () {
        history.replaceState(null, '', location.pathname + location.search);
    });

    // Desde una liquidación se llega con ?dian=AAAA-MM: abre la pestaña en ese mes.
    var wanted = new URLSearchParams(location.search).get('dian');
    if (wanted && /^\d{4}-\d{1,2}$/.test(wanted)) {
        var parts = wanted.split('-');
        $('#epYear').val(parts[0]);
        $('#epMonth').val(parseInt(parts[1], 10));
    }
    if (wanted || location.hash === '#dian') {
        bootstrap.Tab.getOrCreateInstance(document.getElementById('tab-dian')).show();
    }

    $('#epYear, #epMonth').on('change', function () {
        if (tblEPayroll) { tblEPayroll.ajax.reload(); }
        ePayroll.loadInfo();
    });

    $('#btnGenerate').on('click', function () {
        confirmAction('Se crearán los documentos de <b>' + ePayroll.periodText() + '</b> con lo digitado en las liquidaciones cerradas. Los empleados que ya tienen documento ese mes no se tocan.', function () {
            ajaxPost($.extend({action: 'generate'}, ePayroll.period()), function (r) {
                toastr.success('Creados: ' + r.created + (r.existing ? ' · Ya existían: ' + r.existing : ''));
                tblEPayroll.ajax.reload();
                ePayroll.loadInfo();
            });
        });
    });

    $('#btnSendAll').on('click', function () { ePayroll.sendAll(); });
    $('#btnRunSendAll').on('click', function () {
        var ids = $(this).data('ids') || [];
        var production = currentEnv && currentEnv.is_production;
        confirmAction('Se enviarán <b>' + ids.length + '</b> nómina(s) a la DIAN' + (production ? ' en <b>PRODUCCIÓN</b>: quedarán registradas legalmente y solo se eliminan con nota de ajuste' : ' (ambiente de pruebas)') + '.', function () {
            ePayroll.runSend(ids);
        }, production);
    });
});
