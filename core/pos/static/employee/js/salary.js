// Historial de salarios de un empleado.
$(function () {
    toastr.options = {closeButton: true, progressBar: true, positionClass: 'toast-top-right', timeOut: '3000'};
    enable_tooltip();
    function reload() { window.location.reload(); }

    function updateSplit() {
        var total = parseFloat($('#sSalary').val()) || 0, base = parseFloat($('#sBase').val()) || total;
        var box = $('#sSplit');
        if (!total) { return; }
        if (base > total) { return box.html('<span class="text-danger">El salario base no puede ser mayor que el total.</span>'); }
        if (base === total) { return box.text('Todo es salarial (sin 70/30).'); }
        var share = (total - base) / total * 100;
        box.html('Parte no salarial: <b>' + formatMoney(total - base) + '</b> (' + share.toFixed(0) + ' %)' +
            (share > 40 ? ' <span class="text-danger">· supera el 40 %: el exceso cuenta para seguridad social.</span>' : ''));
    }
    $('#sSalary, #sBase').on('keyup change', updateSplit);

    $('#btnAddChange').on('click', function () {
        post({action: 'add', effective_date: $('#sDate').val(), salary: $('#sSalary').val(), base_salary: $('#sBase').val(), note: $('#sNote').val()}, function () {
            Swal.fire({icon: 'success', title: 'Cambio registrado', timer: 1400, showConfirmButton: false}).then(reload);
        });
    });
    $('[data-delete]').on('click', function () {
        var id = $(this).data('delete');
        confirmAction('Se quitará este cambio de salario. Lo que esté en borrador se recalculará con el salario anterior.', function () {
            post({action: 'delete', id: id}, reload);
        }, true);
    });
});
