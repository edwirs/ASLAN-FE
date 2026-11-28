// Prestaciones sociales: prima, cesantías e intereses.
var STATE_CLASS = {pending: 'bg-secondary', draft: 'bg-warning text-dark', paid: 'bg-success', consigned: 'bg-primary'};
var rowsData = [];
var table = null;   // DataTable de la tabla de prestaciones

$(function () {
    toastr.options = {closeButton: true, progressBar: true, positionClass: 'toast-top-right', timeOut: '3500'};
    enable_tooltip();

    function params() { return {kind: $('#bKind').val(), year: $('#bYear').val(), semester: $('#bKind').val() === 'prima' ? $('#bSemester').val() : 0}; }
    function esc(t) { return $('<div>').text(t == null ? '' : t).html(); }

    function deadline() {
        var p = params(), y = parseInt(p.year, 10), text;
        if (p.kind === 'prima') { text = p.semester === '1' ? 'Pagar a más tardar el 30 de junio de ' + y : 'Pagar a más tardar el 20 de diciembre de ' + y; }
        else { text = 'Intereses: pagar antes del 31 de enero de ' + (y + 1) + '<br>Cesantías: consignar antes del 14 de febrero de ' + (y + 1); }
        $('#tileDeadline').html(text);
    }

    // Filas marcadas (de todas las páginas de la tabla, no solo de la visible).
    function allChecks() { return table ? $(table.rows().nodes()).find('.chk') : $(); }
    function selectedIds() { return allChecks().filter(':checked').map(function () { return this.value; }).get(); }
    function updateSelection() {
        var n = selectedIds().length;
        $('#selInfo').text(n ? n + (n === 1 ? ' seleccionada' : ' seleccionadas') : 'Ninguna seleccionada');
        var all = allChecks();
        $('#chkAll').prop('checked', all.length > 0 && all.length === all.filter(':checked').length);
    }

    // Liquidación sugerida: la del periodo donde vence el pago (prima: junio o diciembre; intereses: enero siguiente).
    // Si solo hay una en borrador se deja esa. Si la persona ya eligió otra, no se le cambia.
    var runTouched = false;
    function suggestRun() {
        var $select = $('#bRun');
        if (!$select.length || runTouched) { return; }
        var p = params(), y = parseInt(p.year, 10), target;
        if (p.kind === 'prima') { target = p.semester === '1' ? [y, 6] : [y, 12]; } else { target = [y + 1, 1]; }
        var options = $select.find('option[data-year]'), match = null, hint = '';
        options.each(function () {
            var o = $(this);
            if (parseInt(o.data('year'), 10) === target[0] && parseInt(o.data('month'), 10) === target[1]) { match = o; }   // la última del mes (Q2 o mensual)
        });
        if (match) { hint = 'Sugerida: la del periodo donde vence el pago.'; }
        else if (options.length === 1) { match = options.first(); hint = 'Sugerida: es la única liquidación en borrador.'; }
        $select.val(match ? match.val() : '');
        $('#runHint').text(hint);
    }

    function renderSummary(total) {
        $('#tileCount').text(rowsData.length);
        $('#tileTotal').text(formatMoney(total));
        var counts = {};
        rowsData.forEach(function (r) { var k = r.state; counts[k] = counts[k] || {n: 0, name: r.state_name}; counts[k].n++; });
        var html = Object.keys(counts).map(function (k) {
            return '<span class="badge ' + (STATE_CLASS[k] || 'bg-secondary') + ' me-1">' + counts[k].n + ' · ' + esc(counts[k].name) + '</span>';
        }).join('');
        $('#tileStates').html(html || '<span class="text-muted small">—</span>');
    }

    function render() {
        var html = '', total = 0;
        rowsData.forEach(function (r) {
            total += r.amount;
            var amount = (CAN_CHANGE && r.editable)
                ? '<div class="input-group input-group-sm"><span class="input-group-text">$</span><input type="number" class="form-control text-end amt" min="0" step="1000" data-id="' + r.id + '" data-saved="' + r.amount + '" value="' + Number(r.amount).toFixed(2) + '"></div>'
                : formatMoney(r.amount);
            var base = r.kind === 'intereses' ? '<span class="text-muted">12 % anual</span>' :
                '<span data-bs-toggle="tooltip" data-bs-html="true" title="Salario base ' + formatMoney(r.base_salary) + '<br>Variable promedio ' + formatMoney(r.variable) + '<br>Auxilio de transporte ' + formatMoney(r.transport) + '">' + formatMoney(r.base_total) + '</span>';
            var state = '<span class="badge ' + (STATE_CLASS[r.state] || 'bg-secondary') + '">' + esc(r.state_name) + '</span>' + (r.run ? '<div class="small text-muted">' + esc(r.run) + '</div>' : '') + (r.consigned_on ? '<div class="small text-muted">' + r.consigned_on + '</div>' : '');
            html += '<tr data-id="' + r.id + '"><td><input type="checkbox" class="chk" value="' + r.id + '"></td><td><b>' + esc(r.employee) + '</b>' + (r.fund && r.kind === 'cesantias' ? '<div class="small text-muted">' + esc(r.fund) + '</div>' : '') + '</td>' +
                '<td>' + esc(r.kind_name) + (r.contract_end ? ' <span class="badge bg-dark">retiro</span>' : '') + '</td><td class="small">' + r.start + ' – ' + r.end + '</td><td class="text-center">' + r.days + '</td>' +
                '<td class="text-end" data-order="' + r.base_total + '">' + base + '</td><td class="text-end" data-order="' + r.amount + '">' + amount + '</td><td>' + state + '</td></tr>';
        });
        if (table) { table.destroy(); }
        $('.tooltip').remove();
        $('#tblBenefits tbody').html(html);
        table = $('#tblBenefits').DataTable({
            autoWidth: false,
            pageLength: 25,
            order: [[1, 'asc']],
            columnDefs: [{orderable: false, targets: [0]}],
            drawCallback: function () { refreshTooltips(); }
        });
        renderSummary(total);
        updateSelection();
    }

    function load() {
        deadline();
        suggestRun();
        $('#boxSemester').toggle($('#bKind').val() === 'prima');
        post($.extend({action: 'list'}, params()), function (r) { rowsData = r.rows; $('#bNotes').empty(); render(); });
    }

    $('#bRun').on('change', function () { runTouched = true; $('#runHint').text(''); });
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
    $('#chkAll').on('change', function () {
        // Marca solo lo que cumple la búsqueda actual de la tabla.
        if (!table) { return; }
        var checked = this.checked;
        $(table.rows({search: 'applied'}).nodes()).find('.chk').prop('checked', checked);
        updateSelection();
    });
    $('#tblBenefits').on('change', '.chk', updateSelection);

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
