// Pantalla de un empleado dentro de una liquidación: días y novedades.
$(function () {
    toastr.options = {closeButton: true, progressBar: true, positionClass: 'toast-top-right', timeOut: '3000'};
    function reload() { window.location.reload(); }
    enable_tooltip();

    $('#btnSaveDays').on('click', function () { post({action: 'save_header', days_worked: $('#lDays').val()}, reload); });
    $('#btnRecalc').on('click', function () { post({action: 'recalculate'}, reload); });
    bindConceptEditor(reload);
});
