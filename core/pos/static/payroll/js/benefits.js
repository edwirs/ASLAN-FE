// Prestaciones sociales: prima, cesantías e intereses.
var STATE_CLASS = {pending: 'bg-secondary', draft: 'bg-warning text-dark', paid: 'bg-success', consigned: 'bg-primary'};
var rowsData = [];

$(function () {
    toastr.options = {closeButton: true, progressBar: true, positionClass: 'toast-top-right', timeOut: '3500'};
    enable_tooltip();

    function params() { return {kind: $('#bKind').val(), year: $('#bYear').val(), semester: $('#bKind').val() === 'prima' ? $('#bSemester').val() : 0}; }
    function esc(t) { return $('<div>').text(t == null ? '' : t).html(); }

    function deadline() {
        var p = params(), y = parseInt(p.year, 10), text;
        if (p.kind === 'prima') { text = p.semester === '1' ? 'Pagar a más tardar el <b>30 de junio de ' + y + '</b>.' : 'Pagar a más tardar el <b>20 de diciembre de ' + y + '</b>.'; }
        else { text = 'Intereses: pagar al empleado antes del <b>31 de enero de ' + (y + 1) + '</b>. Cesantías: consignar al fondo antes del <b>14 de febrero de ' + (y + 1) + '</b>.'; }
        $('#bDeadline').html('<div class="alert alert-light border py-2 small mb-2"><i class="fas fa-calendar-check text-primary"></i> ' + text + '</div>');
    }

    function render() {
        var html = '', total = 0;
        rowsData.forEach(function (r) {
            total += r.amount;
            var amount = (CAN_CHANGE && r.editable)
                ? '<div class="input-group input-group-sm"><span class="input-group-text">$</span><input type="number" class="form-control text-end amt" min="0" step="1000" data-id="' + r.id + '" data-saved="' + r.amount + '" value="' + r.amount + '"></div>'
                : formatMoney(r.amount);
            var base = r.kind === 'intereses' ? '<span class="text-muted">12 % anual</span>' :
                '<span data-bs-toggle="tooltip" data-bs-html="true" title="Salario base ' + formatMoney(r.base_salary) + '<br>Variable promedio ' + formatMoney(r.variable) + '<br>Auxilio de transporte ' + formatMoney(r.transport) + '">' + formatMoney(r.base_total) + '</span>';
            var state = '<span class="badge ' + (STATE_CLASS[r.state] || 'bg-secondary') + '">' + esc(r.state_name) + '</span>' + (r.run ? '<div class="small text-muted">' + esc(r.run) + '</div>' : '') + (r.consigned_on ? '<div class="small text-muted">' + r.consigned_on + '</div>' : '');
            html += '<tr data-id="' + r.id + '"><td><input type="checkbox" class="chk" value="' + r.id + '"></td><td><b>' + esc(r.employee) + '</b>' + (r.fund && r.kind === 'cesantias' ? '<div class="small text-muted">' + esc(r.fund) + '</div>' : '') + '</td>' +
                '<td>' + esc(r.kind_name) + (r.contract_end ? ' <span class="badge bg-dark">retiro</span>' : '') + '</td><td class="small">' + r.start + ' – ' + r.end + '</td><td class="text-center">' + r.days + '</td><td class="text-end">' + base + '</td><td class="text-end">' + amount + '</td><td>' + state + '</td></tr>';
        });
        $('#tblBenefits tbody').html(html || '<tr><td colspan="8" class="text-center text-muted py-3">Sin datos. Pulse «Calcular» para liquidar este periodo.</td></tr>');
        $('#bTotal').text(formatMoney(total));
        $('#chkAll').prop('checked', false);
        enable_tooltip();
    }

    function load() {
        deadline();
        $('#boxSemester').toggle($('#bKind').val() === 'prima');
        post($.extend({action: 'list'}, params()), function (r) { rowsData = r.rows; $('#bNotes').empty(); render(); });
    }

    function selectedIds() { return $('.chk:checked').map(function () { return this.value; }).get(); }

    $('#bKind, #bYear, #bSemester').on('change', load);
    $('#btnCalc').on('click', function () {
        post($.extend({action: 'calculate'}, params()), function (r) {
            rowsData = r.rows; render();
            if (r.notes && r.notes.length) { $('#bNotes').html('<div class="alert alert-warning py-2 small"><b>Observaciones:</b><ul class="mb-0">' + r.notes.map(function (n) { return '<li>' + esc(n) + '</li>'; }).join('') + '</ul></div>'); }
            else { $('#bNotes').empty(); }
            toastr.success('Calculado: ' + r.saved + ' registro(s)');
        });
    });
    $('#btnExport').on('click', function (e) { e.preventDefault(); var p = params(); window.location.href = EXPORT_URL + '?kind=' + p.kind + '&year=' + p.year + '&semester=' + p.semester; });
    $('#chkAll').on('change', function () { $('.chk').prop('checked', this.checked); });

    // Corregir el valor de una prestación antes de aplicarla.
    $('#tblBenefits').on('change', '.amt', function () {
        var input = $(this), previous = input.data('saved');
        post({action: 'update_amount', id: input.data('id'), amount: input.val() || 0}, function () { input.data('saved', input.val()); toastr.success('Valor actualizado'); load(); },
            undefined, function () { input.val(previous); });
    });

    $('#btnApply').on('click', function () {
        var ids = selectedIds(), run = $('#bRun').val();
        if (!ids.length) { return showMessage('info', 'Nada seleccionado', 'Marque las prestaciones que quiere aplicar.'); }
        if (!run) { return showMessage('info', 'Falta la liquidación', 'Seleccione la liquidación en borrador a la que se aplicarán.'); }
        var hasCes = rowsData.some(function (r) { return ids.indexOf(String(r.id)) >= 0 && r.kind === 'cesantias'; });
        var go = function (direct) {
            post({action: 'apply', run_id: run, ids: ids, direct: direct ? 'true' : 'false'}, function (r) {
                var msg = r.applied + ' prestación(es) aplicada(s) a la liquidación.' + (r.errors.length ? '\n\nNo se aplicaron:\n- ' + r.errors.join('\n- ') : '');
                showMessage(r.errors.length ? 'warning' : 'success', 'Listo', msg).then(load);
            });
        };
        if (hasCes) { confirmAction('Las cesantías normalmente se <b>consignan al fondo</b>, no se pagan con la nómina. ¿Desea pagarlas <b>directamente</b> al empleado (por ejemplo, por retiro)?', function () { go(true); }, true); }
        else { go(false); }
    });
    $('#btnUnapply').on('click', function () {
        var ids = selectedIds();
        if (!ids.length) { return showMessage('info', 'Nada seleccionado', 'Marque las prestaciones que quiere quitar de la liquidación.'); }
        confirmAction('Se quitarán de la liquidación en borrador (siguen calculadas).', function () {
            post({action: 'unapply', ids: ids}, function (r) { if (r.errors.length) { showMessage('warning', 'Algunas no se quitaron', r.errors.join('\n')); } load(); });
        }, true);
    });
    $('#btnConsign').on('click', function () {
        var ids = selectedIds();
        if (!ids.length) { return showMessage('info', 'Nada seleccionado', 'Marque las cesantías que ya consignó al fondo.'); }
        Swal.fire({title: 'Fecha de la consignación', input: 'date', inputValue: new Date().toISOString().substr(0, 10), showCancelButton: true, confirmButtonText: 'Marcar como consignadas', cancelButtonText: 'Cancelar'})
            .then(function (res) { if (res.isConfirmed && res.value) { post({action: 'consign', ids: ids, date: res.value}, function () { toastr.success('Registrado'); load(); }); } });
    });

    load();
});
