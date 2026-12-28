$(function () {
    var esc = function (t) { return $('<div>').text(t == null ? '' : t).html(); };
    var COLOR_TIPO = {convenio: 'bg-primary', particular: 'bg-info text-dark', plan_exequial: 'bg-secondary'};

    var tabla = $('#data').DataTable({
        autoWidth: false, destroy: true, deferRender: true, order: [[0, 'desc']],
        ajax: {
            url: pathname, type: 'POST', headers: {'X-CSRFToken': csrftoken}, dataSrc: '',
            data: function (d) { d.action = 'search'; d.tipo = $('#filtroTipo').val(); d.estado = $('#filtroEstado').val(); }
        },
        columns: [
            {data: 'numero'}, {data: 'creado'}, {data: 'tipo_nombre'}, {data: 'cliente'}, {data: 'fallecido_nombre'},
            {data: 'servicios'}, {data: 'salas'}, {data: 'estado'}, {data: 'id'}
        ],
        columnDefs: [
            {targets: [0], render: function (d, t, r) { return t === 'sort' ? r.id : '<b>' + esc(d) + '</b>'; }},
            {targets: [2], render: function (d, t, r) { return '<span class="badge ' + (COLOR_TIPO[r.tipo] || 'bg-secondary') + '">' + esc(d) + '</span>'; }},
            {targets: [3], render: function (d) { return d ? esc(d.names) : '<span class="text-muted">Sin cliente</span>'; }},
            {targets: [4], render: function (d) { return d ? esc(d) : '<span class="text-muted">Sin nombre</span>'; }},
            {targets: [5], render: function (d) { return d.length ? d.map(esc).join('<br>') : '<span class="text-muted">Ninguno</span>'; }},
            {targets: [6], render: function (d) {
                return d.map(function (s) {
                    return '<span class="sf-sala-chip mb-1"><span class="sf-punto" style="background:' + esc(s.color) + '"></span>' + esc(s.sala) + ' · ' + esc(s.inicio.slice(8, 10) + '/' + s.inicio.slice(5, 7) + ' ' + s.inicio.slice(11)) + '</span>';
                }).join('<br>');
            }},
            {targets: [7], render: function (d, t, r) {
                var b = '<span class="badge ' + (d === 'cotizacion' ? 'bg-warning text-dark' : 'bg-success') + '">' + esc(r.estado_nombre) + '</span>';
                if (r.faltantes.length) {
                    b += '<div class="sf-faltan text-warning-emphasis mt-1" title="' + esc(r.faltantes.join(', ')) + '"><i class="fas fa-triangle-exclamation"></i> Faltan ' + r.faltantes.length + ' dato(s)</div>';
                }
                return b;
            }},
            {targets: [8], class: 'text-center text-nowrap', orderable: false, render: function (d) {
                var b = '';
                if (CAN_CHANGE) { b += '<a href="' + pathname + d + '/" class="btn btn-warning btn-sm" title="Ver y editar"><i class="fas fa-edit"></i></a> '; }
                if (CAN_DELETE) { b += '<button type="button" class="btn btn-danger btn-sm btn-eliminar" data-id="' + d + '" title="Eliminar"><i class="fas fa-trash"></i></button>'; }
                return b;
            }}
        ]
    });

    $('#filtroTipo, #filtroEstado').on('change', function () { tabla.ajax.reload(); });

    $('#data').on('click', '.btn-eliminar', function () {
        var r = tabla.row($(this).closest('tr')).data();
        dialog_action({
            title: 'Eliminar', type: 'red', content: '¿Eliminar el servicio <b>' + esc(r.numero) + '</b> ' + esc(r.fallecido_nombre) + '? Se liberan sus salas. No se puede deshacer.',
            cancel: function () {},
            success: function () {
                $.ajax({url: pathname, type: 'POST', data: {action: 'delete', id: r.id}, dataType: 'json', headers: {'X-CSRFToken': csrftoken}})
                    .done(function (res) { if (res.error) { message_error(res.error); return; } tabla.ajax.reload(); });
            }
        });
    });
});
