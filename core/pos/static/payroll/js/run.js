// Pantalla de una liquidación (un periodo, todos los empleados).
$(function () {
    toastr.options = {closeButton: true, progressBar: true, positionClass: 'toast-top-right', timeOut: '3000'};
    function reload() { window.location.reload(); }
    enable_tooltip();

    // Tabla de empleados: mismo aspecto y controles que las demás tablas del sistema (datatables.css).
    var table = $('#tblRun');
    if (table.length && $.fn.DataTable && table.find('tbody tr').length) {
        table.DataTable({
            autoWidth: false,
            destroy: true,
            pageLength: 25,
            order: [[0, 'asc']],
            columnDefs: [{orderable: false, targets: [4, 6, 7]}],
            drawCallback: function () { refreshTooltips(); }
        });
    }

    // Descuento de préstamos y adelantos editable por empleado (se guarda al salir del campo o con Enter).
    table.on('keydown', '.loans-input', function (e) { if (e.key === 'Enter') { e.preventDefault(); $(this).blur(); } });
    table.on('change', '.loans-input', function () {
        var input = $(this), row = input.closest('tr'), previous = input.data('saved');
        post({action: 'set_loans', line_id: input.data('line'), amount: input.val() || 0}, function (r) {
            input.val(Math.round(r.line.loans)).data('saved', Math.round(r.line.loans));
            row.find('.c-deductions').contents().first().replaceWith(formatMoney(r.line.deductions));
            row.find('.c-net').text(formatMoney(r.line.net)).toggleClass('text-danger', r.line.net < 0);
            $('#tileAcc').text(formatMoney(r.summary.accruals));
            $('#tileDed').text(formatMoney(r.summary.deductions));
            $('#tileNet').text(formatMoney(r.summary.net));
            toastr.success('Descuento actualizado');
        }, undefined, function () { input.val(previous); });   // si falla, vuelve al valor anterior
    });

    $('#btnRecalc').on('click', function () {
        // Si se registró un préstamo o adelanto después de crear la liquidación, hay que volver a traer lo pendiente.
        Swal.fire({
            icon: 'question', title: 'Recalcular la liquidación', showDenyButton: true, showCancelButton: true,
            html: 'Los valores automáticos (sueldo, auxilio, aportes) se recalculan siempre.<br><br>¿Quiere <b>volver a traer los préstamos y adelantos pendientes</b> de Transacciones? ' +
                  '(descarta los descuentos que haya editado a mano).',
            confirmButtonText: 'Sí, traer pendientes', denyButtonText: 'No, conservar mis descuentos', cancelButtonText: 'Cancelar'
        }).then(function (result) {
            if (result.isConfirmed) { post({action: 'recalculate', reset_loans: 'true'}, reload); }
            else if (result.isDenied) { post({action: 'recalculate'}, reload); }
        });
    });
    $('#btnUpdate').on('click', function () { post({action: 'update', payment_date: $('#runPayment').val(), notes: $('#runNotes').val()}, function () { toastr.success('Guardado'); }); });
    $('#btnAddEmployee').on('click', function () {
        var id = $('#addEmployee').val();
        if (!id) { return; }
        post({action: 'add_employee', employee_id: id}, reload);
    });
    table.on('click', '[data-remove]', function () {
        var id = $(this).data('remove');
        confirmAction('Se quitará al empleado de esta liquidación (no se borra del sistema).', function () { post({action: 'remove_line', id: id}, reload); }, true);
    });
    $('#btnClose').on('click', function () {
        confirmAction('Al <b>liquidar</b> se bloquea la edición y se descuentan los préstamos y adelantos pendientes de cada empleado. Podrá reabrirla mientras no haya nóminas electrónicas validadas de este mes.', function () {
            post({action: 'close'}, function () {
                Swal.fire({icon: 'success', title: 'Liquidación cerrada', timer: 1500, showConfirmButton: false}).then(reload);
            });
        });
    });
    $('#btnReopen').on('click', function () {
        confirmAction('Se reabrirá la liquidación y se les devolverá a los empleados lo descontado de sus préstamos y adelantos.', function () { post({action: 'reopen'}, reload); }, true);
    });
    $('#btnDelete').on('click', function () {
        confirmAction('Se eliminará esta liquidación con todas sus novedades' + ($('#btnReopen').length ? ' (está cerrada: los préstamos descontados volverán a quedar pendientes)' : '') + '.', function () {
            post({action: 'delete'}, function (r) { window.location.href = r.redirect; });
        }, true);
    });
});
