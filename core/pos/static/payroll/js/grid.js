// Grilla de novedades: edición directa por celda, columnas elegibles y copia del periodo anterior.
$(function () {
    toastr.options = {closeButton: true, progressBar: true, positionClass: 'toast-top-right', timeOut: '2500'};
    enable_tooltip();
    $('.modal').appendTo('body');

    // ---- columnas visibles (se recuerdan en el navegador) ----
    var STORE = 'payroll-grid-columns';
    function visibleKeys() {
        try { var saved = JSON.parse(localStorage.getItem(STORE) || 'null'); if (Array.isArray(saved)) { return saved; } } catch (e) {}
        return DEFAULT_KEYS.slice();
    }
    function applyColumns(keys) {
        $('.gcol').each(function () { $(this).toggleClass('col-hidden', keys.indexOf($(this).data('key')) < 0); });
        $('.col-toggle').each(function () { $(this).prop('checked', keys.indexOf($(this).data('key')) >= 0); });
    }
    applyColumns(visibleKeys());
    $('.col-toggle').on('change', function () {
        var keys = $('.col-toggle:checked').map(function () { return $(this).data('key'); }).get();
        localStorage.setItem(STORE, JSON.stringify(keys));
        applyColumns(keys);
    });
    $('#btnResetCols').on('click', function () { localStorage.removeItem(STORE); applyColumns(DEFAULT_KEYS.slice()); });

    // Los valores se muestran sin ceros de más (4 en vez de 4.00).
    function tidy(value) { return value === '' || value == null || isNaN(Number(value)) ? '' : String(Number(value)); }
    $('.grid td.gcell input').each(function () { var v = tidy($(this).val()); $(this).val(v).data('saved', v); });

    // ---- guardado por celda ----
    function flash(td, cls) { td.addClass(cls); setTimeout(function () { td.removeClass(cls); }, 900); }

    $('.grid').on('change', 'td.gcell input', function () {
        var input = $(this), td = input.closest('td'), row = input.closest('tr'), previous = input.data('saved');
        post({action: 'save_cell', line_id: input.data('line'), key: input.data('key'), value: input.val()}, function (r) {
            var shown = r.cell.value ? tidy(r.cell.value) : '';
            input.val(shown).data('saved', shown);
            row.find('.c-earned').text(formatMoney(r.line.earned));
            row.find('.c-ded').text(formatMoney(r.line.deductions));
            row.find('.c-net').text(formatMoney(r.line.net)).toggleClass('text-danger', r.line.net < 0);
            $('#tileAcc').text(formatMoney(r.summary.accruals));
            $('#tileDed').text(formatMoney(r.summary.deductions));
            $('#tileNet').text(formatMoney(r.summary.net));
            flash(td, 'saved');
        }, undefined, function () { input.val(previous); flash(td, 'error'); input.trigger('focus'); });
    });

    // ---- teclado: Enter / flechas bajan y suben por la misma columna ----
    $('.grid').on('keydown', 'td.gcell input', function (e) {
        var key = $(this).data('key'), row = $(this).closest('tr');
        var target = null;
        if (e.key === 'Enter' || e.key === 'ArrowDown') { target = row.nextAll('tr').find('td.gcell input[data-key="' + key + '"]').first(); }
        else if (e.key === 'ArrowUp') { target = row.prevAll('tr').find('td.gcell input[data-key="' + key + '"]').first(); }
        else { return; }
        e.preventDefault();
        $(this).trigger('change');   // guarda antes de mover el foco
        if (target && target.length) { target.trigger('focus').trigger('select'); }
    });
    $('.grid').on('focus', 'td.gcell input', function () { $(this).trigger('select'); });

    // ---- copiar del periodo anterior ----
    $('#btnCopyPrev').on('click', function () {
        $('#prevBody').html('<div class="text-muted">Cargando...</div>');
        bootstrap.Modal.getOrCreateInstance(document.getElementById('modalPrev')).show();
        post({action: 'previous_summary'}, function (info) {
            if (!info.previous) {
                $('#btnRunCopy').prop('disabled', true);
                return $('#prevBody').html('<div class="alert alert-warning mb-0">No hay una liquidación del periodo anterior de la cual copiar.</div>');
            }
            if (!info.items.length) {
                $('#btnRunCopy').prop('disabled', true);
                return $('#prevBody').html('<div class="alert alert-info mb-0">La <b>' + $('<div>').text(info.previous).html() + '</b> no tiene novedades para copiar.</div>');
            }
            var html = '<p>Se copiarán a esta liquidación, para los mismos empleados, los conceptos que marque de la <b>' + $('<div>').text(info.previous).html() +
                '</b>. Lo que ya esté digitado no se duplica. Los marcados son los que normalmente se repiten.</p><div class="list-group">';
            info.items.forEach(function (item, i) {
                html += '<label class="list-group-item d-flex justify-content-between align-items-center"><span><input class="form-check-input me-2 copy-key" type="checkbox" value="' +
                    $('<div>').text(item.key).html() + '"' + (item.recurring ? ' checked' : '') + '> ' + $('<div>').text(item.label).html() +
                    '</span><span class="badge bg-secondary">' + item.employees + ' empleado(s)</span></label>';
            });
            $('#prevBody').html(html + '</div>');
            $('#btnRunCopy').prop('disabled', false);
        });
    });
    $('#btnRunCopy').on('click', function () {
        var keys = $('.copy-key:checked').map(function () { return this.value; }).get();
        if (!keys.length) { return showMessage('info', 'Nada seleccionado', 'Marque al menos un concepto para copiar.'); }
        post({action: 'copy_previous', keys: keys}, function (r) {
            Swal.fire({icon: 'success', title: 'Copiado', text: r.copied + ' concepto(s) copiado(s)' + (r.skipped ? ' · ' + r.skipped + ' ya existían' : ''), timer: 1800, showConfirmButton: false})
                .then(function () { window.location.reload(); });
        });
    });
});
