// Liquidación de contrato (retiro).
$(function () {
    toastr.options = {closeButton: true, progressBar: true, positionClass: 'toast-top-right', timeOut: '3000'};
    function total() {
        var sum = 0;
        $('#tblSettlement .s-amount').each(function () { sum += parseFloat($(this).val()) || 0; });
        $('#sTotal').text(formatMoney(sum));
    }
    total();
    $('#tblSettlement').on('input change', '.s-amount', total);

    $('#btnSettle').on('click', function () {
        var overrides = {};
        $('#tblSettlement tbody tr').each(function () {
            overrides[$(this).data('kind')] = {days: $(this).find('.s-days').val() || 0, amount: $(this).find('.s-amount').val() || 0};
        });
        var run = $('#sRun').val();
        if (!run) { return showMessage('info', 'Falta la liquidación', 'Seleccione la liquidación a la que se aplicará.'); }
        confirmAction('Se agregarán estas prestaciones a la liquidación del empleado (si ya estaban, se reemplazan). Después podrá revisarlas y cerrar la liquidación.', function () {
            post({action: 'apply', run_id: run, overrides: JSON.stringify(overrides)}, function (r) {
                Swal.fire({icon: 'success', title: 'Liquidación de contrato aplicada', text: r.applied + ' concepto(s) agregado(s).', timer: 1800, showConfirmButton: false})
                    .then(function () { window.location.href = r.url; });
            });
        });
    });
});
