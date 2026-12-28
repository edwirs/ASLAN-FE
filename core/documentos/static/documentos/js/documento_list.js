/* Listado de documentos soporte o de notas de ajuste (LISTA.tipo), con las acciones de la factura electrónica. */
$(function () {
    var CAN = {};
    try { CAN = JSON.parse(document.getElementById('can-data').textContent); } catch (e) { /* sin permisos extra */ }
    var esc = function (t) { return $('<div>').text(t == null ? '' : t).html(); };
    var pesos = function (v) { return '$' + parseFloat(v || 0).toLocaleString('es-CO', {minimumFractionDigits: 2, maximumFractionDigits: 2}); };
    var post = function (d) { return $.ajax({url: pathname, type: 'POST', dataType: 'json', headers: {'X-CSRFToken': csrftoken}, data: d, timeout: 90000}); };
    var esNota = LISTA.tipo === 'nota';
    var $rango = $('input[name="date_range"]');
    $rango.daterangepicker({locale: {format: 'YYYY-MM-DD'}, startDate: moment().startOf('month'), endDate: moment()});
    var tabla;

    function estadoHtml(r) {
        var dian = r.validado ? '<span class="status-chip ok" title="Validado por la DIAN"><i class="fas fa-check"></i></span>'
            : (r.estado_dian === 'error' ? '<span class="status-chip bad" title="' + esc('El último envío falló: ' + (r.error_dian || '')) + '"><i class="fas fa-times"></i></span>'
                : '<span class="status-chip wait" title="Guardado en el sistema. Aún no se ha enviado a la DIAN (use «Validar»)"><i class="fas fa-clock"></i></span>');
        return '<div class="d-flex justify-content-center">' + dian + '</div>';
    }

    // Columna Notas (documentos soporte): ojo gris deshabilitado sin notas; de color con notas y, al hacer clic,
    // una ventanita con las notas de ajuste del documento (cada una abre su vista dentro del sistema)
    function notasHtml(r) {
        var n = (r.notas || []).length;
        if (!n) { return '<button type="button" class="btn-notas" disabled title="Sin notas de ajuste"><i class="far fa-eye"></i></button>'; }
        return '<button type="button" class="btn-notas activo" data-id="' + r.id + '" title="' + n + (n === 1 ? ' nota de ajuste' : ' notas de ajuste') + '"><i class="far fa-eye"></i></button>';
    }

    function cerrarNotas() { $('.notas-pop').remove(); $('.btn-notas.abierto').removeClass('abierto'); }

    $(document).on('click', '.btn-notas.activo', function (e) {
        e.stopPropagation();
        var $b = $(this), abierto = $b.hasClass('abierto');
        cerrarNotas();
        if (abierto) { return; }
        var r = filaDe($b.data('id'));
        var links = (r.notas || []).map(function (x) {
            return '<a href="' + LISTA.notaVerUrl.replace(/\/0\/ver\/$/, '/' + x.id + '/ver/') + '">' + esc(x.numero) + '</a>' +
                (x.validado ? '' : ' <small class="text-muted">(sin validar)</small>');
        }).join('');
        var $pop = $('<div class="notas-pop"><div class="notas-pop-titulo">Notas de ajuste</div>' + links + '</div>').appendTo('body');
        var o = $b.offset();
        $pop.css({top: o.top + $b.outerHeight() + 4, left: Math.max(8, o.left + $b.outerWidth() / 2 - $pop.outerWidth() / 2)});
        $b.addClass('abierto');
    });
    $(document).on('click', function (e) { if (!$(e.target).closest('.notas-pop').length) { cerrarNotas(); } });
    $(window).on('resize scroll', cerrarNotas);

    function opciones(r) {
        var b = '<div class="d-inline-flex align-items-center gap-2">';
        if (!r.validado && CAN.validate) {
            b += '<button type="button" class="btn btn-success btn-validate" data-id="' + r.id + '"><i class="fas fa-paper-plane"></i> Validar</button>';
        }
        var items = '';
        if (!r.validado && CAN.edit) { items += '<li><a class="dropdown-item" href="' + pathname + r.id + '/"><i class="fas fa-edit text-warning"></i>Editar</a></li>'; }
        if (esNota && LISTA.verUrl) { items += '<li><a class="dropdown-item" href="' + LISTA.verUrl.replace(/\/0\/ver\/$/, '/' + r.id + '/ver/') + '"><i class="fas fa-eye text-primary"></i>Ver nota de ajuste</a></li>'; }
        if (r.validado && CAN.download) {
            items += '<li><a class="dropdown-item" target="_blank" href="' + pathname + r.id + '/archivo/?ver=1"><i class="fas fa-eye text-info"></i>Ver PDF</a></li>';
            items += '<li><a class="dropdown-item" href="' + pathname + r.id + '/archivo/"><i class="fas fa-file-pdf text-danger"></i>Descargar PDF</a></li>';
            items += '<li><a class="dropdown-item" href="' + pathname + r.id + '/archivo/?xml=1"><i class="fas fa-file-code text-secondary"></i>Descargar XML</a></li>';
        }
        if (r.validado && r.pdf_url) { items += '<li><a class="dropdown-item" target="_blank" rel="noopener" href="' + esc(r.pdf_url) + '"><i class="fas fa-up-right-from-square text-info"></i>Ver en Factus</a></li>'; }
        if (r.validado && CAN.print) { items += '<li><a class="dropdown-item btn-imprimir" href="#" data-id="' + r.id + '"><i class="fas fa-print text-secondary"></i>Imprimir</a></li>'; }
        if (r.validado && CAN.note && LISTA.notaUrl) { items += '<li><a class="dropdown-item" href="' + LISTA.notaUrl + '?documento=' + r.id + '"><i class="fas fa-file-circle-minus text-warning"></i>Hacer nota de ajuste</a></li>'; }
        if (!r.validado && CAN['delete']) {
            items += (items ? '<li><hr class="dropdown-divider"></li>' : '') + '<li><a class="dropdown-item text-danger btn-eliminar" href="#" data-id="' + r.id + '"><i class="fas fa-trash"></i>Eliminar</a></li>';
        }
        if (items) {
            b += '<div class="dropdown"><button class="btn btn-actions-dots" type="button" data-bs-toggle="dropdown" data-bs-boundary="viewport" aria-expanded="false"><i class="fas fa-ellipsis-h"></i></button>' +
                '<ul class="dropdown-menu dropdown-menu-end actions-dropdown-menu">' + items + '</ul></div>';
        }
        return b + '</div>';
    }

    function listar(todos) {
        var p = {action: 'search', start_date: '', end_date: ''};
        if (!todos) {
            p.start_date = $rango.data('daterangepicker').startDate.format('YYYY-MM-DD');
            p.end_date = $rango.data('daterangepicker').endDate.format('YYYY-MM-DD');
        }
        var columnas = esNota
            ? [{data: 'id'}, {data: 'numero'}, {data: 'documento.numero'}, {data: 'proveedor.names'}, {data: 'fecha'}, {data: 'concepto_nombre'}, {data: 'total'}, {data: 'estado_dian'}, {data: 'id'}]
            : [{data: 'id'}, {data: 'numero'}, {data: 'proveedor.names'}, {data: 'fecha'}, {data: 'total'}, {data: 'notas'}, {data: 'medio_pago_nombre'}, {data: 'estado_dian'}, {data: 'id'}];
        tabla = $('#data').DataTable({
            autoWidth: false, destroy: true, deferRender: true, order: [[0, 'desc']],
            ajax: {url: pathname, type: 'POST', headers: {'X-CSRFToken': csrftoken}, data: p, dataSrc: ''},
            columns: columnas,
            // La columna Total es la 4 en documentos soporte y la 6 en notas de ajuste
            columnDefs: [
                {targets: [1], render: function (d, t, r) { return d ? '<b>' + esc(d) + '</b>' : '<span class="text-muted">Sin validar</span>'; }},
                {targets: esNota ? [5] : [], render: function (d) { return '<small>' + esc(d) + '</small>'; }},
                {targets: [esNota ? 6 : 4], class: 'text-end text-nowrap', render: function (d, t) { return t === 'display' ? pesos(d) : d; }},
                {targets: esNota ? [] : [5], class: 'text-center', orderable: false, render: function (d, t, r) { return notasHtml(r); }},
                {targets: [-2], class: 'text-center', orderable: false, render: function (d, t, r) { return estadoHtml(r); }},
                {targets: [-1], class: 'text-center', orderable: false, render: function (d, t, r) { return opciones(r); }},
                {targets: '_all', render: function (d, t) { return t === 'display' ? esc(d) : d; }}
            ]
        });
    }

    $rango.on('apply.daterangepicker', function () { listar(false); });
    $('#btnVerTodos').on('click', function () { listar(true); });

    var filaDe = function (id) { return tabla.rows().data().toArray().filter(function (r) { return r.id === id; })[0] || {}; };

    $('#data tbody').on('click', '.btn-validate', function () {
        var $b = $(this), id = $b.data('id'), r = filaDe(id);
        dialog_action({
            content: '¿Validar ' + (esNota ? 'la nota de ajuste' : 'el documento soporte') + ' #' + id + ' de ' + esc(r.proveedor ? r.proveedor.names : '') +
                ' por ' + pesos(r.total) + '? Se enviará a la DIAN y, una vez validado, ya no podrá editarse ni eliminarse.',
            success: function () {
                $b.prop('disabled', true).html('<i class="fas fa-spinner fa-spin"></i> Validando...');
                post({action: 'validate', id: id}).done(function (res) {
                    if (res.error) {
                        $b.prop('disabled', false).html('<i class="fas fa-paper-plane"></i> Validar');
                        Swal.fire({icon: 'error', title: 'No se pudo validar', text: res.error});
                        tabla.ajax.reload(null, false);
                        return;
                    }
                    toastr.success(res.message);
                    (res.warnings || []).forEach(function (w) { toastr.warning(w); });
                    tabla.ajax.reload(null, false);
                }).fail(function () {
                    Swal.fire({icon: 'error', title: 'No se pudo validar', text: 'No hubo respuesta del servidor. Actualice el listado antes de reintentar: pudo haberse validado.'});
                    tabla.ajax.reload(null, false);
                });
            },
            cancel: function () {}
        });
    }).on('click', '.btn-eliminar', function (e) {
        e.preventDefault();
        var id = $(this).data('id');
        Swal.fire({icon: 'warning', title: '¿Eliminar ' + (esNota ? 'esta nota de ajuste' : 'este documento soporte') + '?',
                   text: 'Aún no se ha enviado a la DIAN. Esta acción no se puede deshacer.', showCancelButton: true,
                   confirmButtonText: 'Sí, eliminar', cancelButtonText: 'Cancelar', confirmButtonColor: '#dc3545'}).then(function (x) {
            if (!x.isConfirmed) { return; }
            post({action: 'delete', id: id}).done(function (res) {
                if (res.error) { return Swal.fire({icon: 'error', title: 'No se pudo eliminar', text: res.error}); }
                toastr.success('Eliminado');
                tabla.ajax.reload(null, false);
            });
        });
    }).on('click', '.btn-imprimir', function (e) {
        e.preventDefault();
        var iframe = document.getElementById('print_frame');
        iframe.onload = function () { iframe.contentWindow.focus(); iframe.contentWindow.print(); };
        iframe.src = pathname + $(this).data('id') + '/imprimir/';
    });

    listar(false);
});
