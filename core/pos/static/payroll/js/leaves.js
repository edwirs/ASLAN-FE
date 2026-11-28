// Ausencias con rango de fechas.
$(function () {
    toastr.options = {closeButton: true, progressBar: true, positionClass: 'toast-top-right', timeOut: '3000'};
    enable_tooltip();
    function reload() { window.location.reload(); }

    // Tabla de ausencias: mismo aspecto y controles que las demás tablas del sistema (datatables.css).
    var table = $('#tblLeaves');
    if ($.fn.DataTable) {
        table.DataTable({
            autoWidth: false,
            destroy: true,
            pageLength: 25,
            order: [[2, 'desc']],
            columnDefs: [{orderable: false, targets: [5, 6, 7]}],
            drawCallback: function () { refreshTooltips(); }
        });
    }

    // Vista previa: cómo se reparten los días entre las quincenas.
    function preview() {
        var start = $('#lStart').val(), end = $('#lEnd').val();
        if (!start || !end || end < start) { return $('#lPreview').empty(); }
        post({action: 'preview', start_date: start, end_date: end}, function (r) {
            if (!r.rows.length) { return $('#lPreview').html('<span class="text-muted">Esas fechas no caen en ningún periodo.</span>'); }
            var total = r.rows.reduce(function (sum, x) { return sum + x.days; }, 0);
            $('#lPreview').html('<b>Reparto de ' + total + ' día(s):</b> ' + r.rows.map(function (x) {
                return '<span class="badge bg-light text-dark border me-1">' + $('<div>').text(x.label).html() + ': ' + x.days + ' d · ' + x.status + '</span>';
            }).join(''));
        });
    }
    $('#lStart').on('change', function () { if (!$('#lEnd').val() || $('#lEnd').val() < $(this).val()) { $('#lEnd').val($(this).val()); } preview(); });
    $('#lEnd').on('change', preview);

    $('#btnAddLeave').on('click', function () {
        post({action: 'add', employee_id: $('#lEmployee').val(), kind: $('#lKind').val(), start_date: $('#lStart').val(), end_date: $('#lEnd').val(), note: $('#lNote').val()}, function (r) {
            var extra = r.closed && r.closed.length ? '\nLas liquidaciones ya cerradas (' + r.closed.join(', ') + ') no se modifican: si la ausencia las afecta, reábralas.' : '';
            Swal.fire({icon: 'success', title: 'Ausencia registrada', text: 'Se aplicó a las liquidaciones en borrador.' + extra}).then(reload);
        });
    });
    table.on('click', '[data-delete]', function () {
        var id = $(this).data('delete');
        confirmAction('Se eliminará la ausencia y sus días se quitarán de las liquidaciones en borrador.', function () { post({action: 'delete', id: id}, reload); }, true);
    });
});
