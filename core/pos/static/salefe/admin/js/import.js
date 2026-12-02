// Importar a Factus una factura emitida con otro proveedor (Siigo, Alegra…). HTML en salefe/admin/_import.html.
$(function () {
    var modalEl = document.getElementById('modalFeImport');
    if (!modalEl) {
        return;   // sin el permiso la ventana no se dibuja
    }
    var modal = new bootstrap.Modal(modalEl);
    var offcanvasEl = document.getElementById('offcanvasFeTools');
    var $tbody = $('#tblImpItems tbody');
    var $error = $('#impError');
    var $button = $('#btnImpRun');
    var buttonHtml = $button.html();

    function num(text) {
        var value = String(text === undefined || text === null ? '' : text).replace(/\s/g, '');
        if (value.indexOf(',') !== -1 && value.indexOf('.') === -1) { value = value.replace(',', '.'); }
        var n = parseFloat(value);
        return isNaN(n) ? 0 : n;
    }

    function money(n) {
        return '$' + n.toLocaleString('es-CO', {minimumFractionDigits: 2, maximumFractionDigits: 2});
    }

    function round2(n) {
        return Math.round((n + Number.EPSILON) * 100) / 100;
    }

    function itemsTotal() {
        var total = 0;
        $tbody.find('tr').each(function () {
            var $row = $(this);
            var subtotal = round2(num($row.find('.imp-qty').val()) * num($row.find('.imp-price').val()));
            var rate = num($row.find('.imp-tax option:selected').data('rate'));
            var line = subtotal + round2(subtotal * rate / 100);
            $row.find('.imp-line').text(money(line));
            total += line;
        });
        return total;
    }

    // Compara la suma de los ítems con el total de la factura: Factus acepta 1 peso de diferencia
    function refreshTotals() {
        var total = itemsTotal();
        $('#impItemsTotal').text(money(total));
        var expected = num($('#impTotal').val());
        var $check = $('#impTotalCheck');
        if (!expected) { return $check.html(''); }
        if (Math.abs(total - expected) <= 1) {
            $check.html('<span class="text-success"><i class="fas fa-circle-check"></i> Coincide con la suma de los ítems</span>');
        } else {
            $check.html('<span class="text-danger"><i class="fas fa-triangle-exclamation"></i> Los ítems suman ' + money(total) + '</span>');
        }
    }

    function addItem() {
        var row = document.getElementById('tplImpItem').content.cloneNode(true);
        $tbody.append(row);
        refreshTotals();
    }

    function reset() {
        $('#formFeImport')[0].reset();
        $('#impCufeCount').text('0');
        $('#impDueWrap').prop('hidden', true);
        $error.prop('hidden', true).text('');
        $tbody.empty();
        addItem();
        refreshTotals();
        $button.prop('disabled', false).html(buttonHtml);
    }

    function showError(message) {
        $error.text(message).prop('hidden', false);
        var body = modalEl.querySelector('.modal-body');
        body.scrollTo({top: body.scrollHeight, behavior: 'smooth'});
    }

    function collect() {
        var items = [];
        $tbody.find('tr').each(function () {
            var $row = $(this);
            items.push({
                name: $row.find('.imp-name').val(),
                quantity: $row.find('.imp-qty').val(),
                price: $row.find('.imp-price').val(),
                tax: $row.find('.imp-tax').val()
            });
        });
        return {
            number: $('#impNumber').val(),
            cufe: $('#impCufe').val(),
            issue_date: $('#impDate').val(),
            expected_total: $('#impTotal').val(),
            observation: $('#impObs').val(),
            customer: {
                document_code: $('#impDocType').val(),
                identification: $('#impIdent').val(),
                names: $('#impNames').val(),
                person_type: $('#impPerson').val(),
                address: $('#impAddress').val(),
                email: $('#impEmail').val()
            },
            items: items,
            payment: {type: $('#impPayType').val(), due_date: $('#impDue').val(), method: $('#impPayMethod').val()}
        };
    }

    function send() {
        $error.prop('hidden', true);
        $button.prop('disabled', true).html('<span class="spinner-border spinner-border-sm"></span> Importando…');
        $.ajax({
            url: pathname, type: 'POST', headers: {'X-CSRFToken': csrftoken}, dataType: 'json',
            data: {action: 'import_invoice', payload: JSON.stringify(collect())},
            success: function (data) {
                if (data.error) {
                    $button.prop('disabled', false).html(buttonHtml);
                    return showError(data.error);
                }
                modal.hide();
                Swal.fire({
                    icon: 'success', title: 'Factura importada',
                    html: 'La factura <b>' + data.number + '</b> quedó registrada en Factus. Ya puede hacerle una nota crédito, con referencia a esa factura.',
                    showCancelButton: true, confirmButtonText: 'Ir a notas crédito', cancelButtonText: 'Cerrar'
                }).then(function (result) {
                    if (result.isConfirmed) { window.location.href = '/pos/creditnotefe/admin/add/'; }
                    else { if (typeof tblSale !== 'undefined' && tblSale) { tblSale.ajax.reload(null, false); } }
                });
            },
            error: function () {
                $button.prop('disabled', false).html(buttonHtml);
                showError('No hubo respuesta del servidor. Revise su conexión e intente de nuevo.');
            }
        });
    }

    // Del panel lateral a la ventana
    $('#btnFeOpenImport').on('click', function () {
        var open = function () { reset(); modal.show(); };
        var panel = bootstrap.Offcanvas.getInstance(offcanvasEl);
        if (panel) {
            offcanvasEl.addEventListener('hidden.bs.offcanvas', open, {once: true});
            panel.hide();
        } else {
            open();
        }
    });

    $('#btnImpAddItem').on('click', addItem);
    $tbody.on('click', '.imp-remove', function () {
        $(this).closest('tr').remove();
        if (!$tbody.find('tr').length) { addItem(); }
        refreshTotals();
    });
    $tbody.on('input change', '.imp-qty, .imp-price, .imp-tax', refreshTotals);
    $('#impTotal').on('input', refreshTotals);
    $('#impCufe').on('input', function () {
        $('#impCufeCount').text($(this).val().replace(/\s/g, '').length);
    });
    $('#impPayType').on('change', function () {
        $('#impDueWrap').prop('hidden', $(this).val() !== 'credit');
    });
    // NIT -> persona jurídica; cédula y demás -> natural (se puede cambiar)
    $('#impDocType').on('change', function () {
        $('#impPerson').val($(this).val() === '31' ? 'juridica' : 'natural');
    });
    $button.on('click', send);
});
