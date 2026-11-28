// Página de una nómina electrónica: encabezado, envío a la DIAN y eliminación. El editor de conceptos está en payroll/js/common.js.
$(function () {
    toastr.options = {closeButton: true, progressBar: true, positionClass: 'toast-top-right', timeOut: '3000'};

    function reload() { window.location.reload(); }
    enable_tooltip();

    // --- encabezado y acciones ---
    $('#btnSaveHeader').on('click', function () {
        post({action: 'save_header', days_worked: $('#hDays').val(), period_code: $('#hPeriod').val(),
              payment_dates: $('#hDates').val(), observation: $('#hObs').val()}, reload);
    });
    $('#btnRecalc').on('click', function () { post({action: 'recalculate'}, reload); });
    $('#btnRebuild').on('click', function () {
        confirmAction('Se rehará este documento con lo digitado en las liquidaciones cerradas del mes. Lo que haya agregado o cambiado solo aquí se perderá.', function () {
            post({action: 'rebuild'}, reload);
        }, true);
    });
    $('#btnSend').on('click', function () {
        confirmAction('Se enviará esta nómina a la <b>DIAN</b> por Factus. Revise que los valores estén correctos: una vez validada solo se elimina con una nota de ajuste.', function () {
            Swal.fire({title: 'Enviando a la DIAN...', allowOutsideClick: false, didOpen: function () { Swal.showLoading(); }});
            $.ajax({
                url: pathname, type: 'POST', headers: {'X-CSRFToken': csrftoken}, data: {action: 'send'}, dataType: 'json',
                success: function (r) {
                    if (r.error) { return showMessage('error', 'La nómina no se validó', r.error).then(reload); }
                    Swal.fire({icon: 'success', title: 'Nómina validada', text: 'Número ' + (r.number || ''), timer: 2000, showConfirmButton: false}).then(reload);
                },
                error: function () { showMessage('error', 'No se pudo completar', 'Ocurrió un error al enviar la nómina.'); }
            });
        });
    });
    $('#btnDeleteDraft').on('click', function () {
        confirmAction('Se eliminará este documento (y, si ya se había enviado sin validar, también en Factus).', function () {
            post({action: 'delete_draft'}, function (r) { window.location.href = r.redirect || LIST_URL; });
        }, true);
    });
    $('#btnAdjust').on('click', function () {
        confirmAction('Se enviará una <b>nota de ajuste de eliminación</b> a la DIAN: la nómina validada quedará sin efecto.\nEsta acción no se puede deshacer.', function () {
            post({action: 'adjust'}, function () {
                Swal.fire({icon: 'success', title: 'Nómina eliminada ante la DIAN', timer: 2000, showConfirmButton: false}).then(reload);
            });
        }, true);
    });

    // --- conceptos (editor compartido con la liquidación) ---
    bindConceptEditor(reload);
});
