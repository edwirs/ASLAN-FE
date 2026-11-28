// Una pestaña por servicio (facturación / nómina). Cada una muestra un bloque por ambiente (sandbox / producción).
var credentials = {};   // purpose -> filas

function esc(text) {
    return $('<div>').text(text == null ? '' : text).html();
}

function mask(text) {
    text = text || '';
    return text.length > 6 ? text.substr(0, 3) + '••••' + text.substr(-3) : '••••';
}

var factusCredential = {
    // Dibuja los bloques de ambiente de un servicio.
    render: function (container) {
        var purpose = $(container).data('purpose');
        var createUrl = $(container).data('create-url');
        var rows = credentials[purpose] || [];
        var html = '';
        CREDENTIAL_ENVIRONMENTS.forEach(function (env) {
            var envRows = rows.filter(function (r) { return r.environment.id === env.key; });
            var inUse = envRows.some(function (r) { return r.is_active; });
            var isProd = env.key === 'production';
            html += '<div class="col-lg-6"><div class="card h-100 border ' + (inUse ? (isProd ? 'border-success' : 'border-primary') : '') + '">';
            html += '<div class="card-header d-flex justify-content-between align-items-center">';
            html += '<h5 class="mb-0"><i class="fas ' + (isProd ? 'fa-rocket' : 'fa-flask') + '"></i> ' + esc(env.title) + '</h5>';
            html += inUse ? '<span class="badge bg-success"><i class="fas fa-check"></i> En uso</span>' : '<span class="badge bg-secondary">No se usa</span>';
            html += '</div><div class="card-body">';
            if (!envRows.length) {
                html += '<p class="text-muted mb-3">Aún no está configurado.</p>';
                html += '<a href="' + createUrl + '?purpose=' + purpose + '&environment=' + env.key + '" class="btn btn-primary btn-sm me-2"><i class="fas fa-plus"></i> Configurar</a>';
                if (purpose === 'payroll' && CAN_COPY_INVOICE) {
                    html += '<button type="button" class="btn btn-outline-secondary btn-sm" rel="copy" data-environment="' + env.key + '" title="Crea la credencial de nómina con los mismos datos de facturación (quedan independientes)"><i class="fas fa-copy"></i> Copiar datos de facturación</button>';
                }
            }
            envRows.forEach(function (r, index) {
                html += (index ? '<hr>' : '');
                html += '<div class="mb-2"><b>' + esc(r.name) + '</b></div>';
                html += '<dl class="row mb-2 small"><dt class="col-4">URL</dt><dd class="col-8 text-break">' + esc(r.api_url) + '</dd>';
                html += '<dt class="col-4">Usuario</dt><dd class="col-8 text-break">' + esc(r.username) + '</dd>';
                html += '<dt class="col-4">Client ID</dt><dd class="col-8">' + esc(mask(r.client_id)) + '</dd></dl>';
                if (!r.is_active) {
                    html += '<button type="button" class="btn btn-success btn-sm me-1" rel="activate" data-id="' + r.id + '" data-purpose="' + purpose + '"><i class="fas fa-check"></i> Usar este ambiente</button>';
                }
                html += '<a href="' + pathname + 'update/' + r.id + '/" class="btn btn-warning btn-sm me-1" title="Editar"><i class="fas fa-edit"></i> Editar</a>';
                html += '<a href="' + pathname + 'delete/' + r.id + '/" class="btn btn-danger btn-sm" title="Eliminar"><i class="fas fa-trash"></i></a>';
            });
            html += '</div></div></div>';
        });
        $(container).html(html);
    },
    load: function (container) {
        var purpose = $(container).data('purpose');
        $.ajax({
            url: pathname, type: 'POST', headers: {'X-CSRFToken': csrftoken},
            data: {action: 'search', purpose: purpose}, dataType: 'json',
            success: function (rows) {
                credentials[purpose] = rows;
                factusCredential.render(container);
            },
            error: function () {
                $(container).html('<div class="col-12 text-danger">No fue posible cargar las credenciales.</div>');
            }
        });
    },
    reload: function (purpose) {
        factusCredential.load($('.credential-envs[data-purpose="' + purpose + '"]'));
    }
};

$(function () {
    toastr.options = {closeButton: true, progressBar: true, positionClass: 'toast-top-right', timeOut: '3000', extendedTimeOut: '1000'};

    $('.credential-envs').each(function () { factusCredential.load(this); });

    // La pestaña elegida se recuerda en la dirección (para volver a ella después de editar).
    var hash = (window.location.hash || '').replace('#', '');
    if (hash) {
        var tab = document.getElementById('tab-' + hash);
        if (tab) { bootstrap.Tab.getOrCreateInstance(tab).show(); }
    }
    $('button[data-bs-toggle="tab"]').on('shown.bs.tab', function (e) {
        history.replaceState(null, '', '#' + $(e.target).data('purpose'));
    });

    $(document)
        .off('click.credentials')
        .on('click.credentials', 'button[rel="activate"]', function () {
            var id = $(this).data('id'), purpose = $(this).data('purpose');
            dialog_action({
                'content': 'Este ambiente pasará a ser el que use el sistema para este servicio (el que estaba en uso quedará sin usar). ¿Continuar?',
                'success': function () {
                    $.ajax({
                        url: pathname, type: 'POST', headers: {'X-CSRFToken': csrftoken},
                        data: {action: 'activate', id: id}, dataType: 'json',
                        success: function (data) {
                            if (data.error) { return message_error(data.error); }
                            toastr.success('Ambiente en uso actualizado');
                            factusCredential.reload(purpose);
                        },
                        error: function () { message_error('Ocurrió un error al activar la credencial'); }
                    });
                },
                'cancel': function () {}
            });
        })
        .on('click.credentials', 'button[rel="copy"]', function () {
            var environment = $(this).data('environment');
            dialog_action({
                'content': 'Se creará la credencial de nómina con los mismos datos de facturación de este ambiente. Después podrá editarla sin afectar la de facturación. ¿Continuar?',
                'success': function () {
                    $.ajax({
                        url: pathname, type: 'POST', headers: {'X-CSRFToken': csrftoken},
                        data: {action: 'copy_from_invoice', environment: environment}, dataType: 'json',
                        success: function (data) {
                            if (data.error) { return message_error(data.error); }
                            toastr.success('Credencial de nómina creada');
                            factusCredential.reload('payroll');
                        },
                        error: function () { message_error('Ocurrió un error al copiar la credencial'); }
                    });
                },
                'cancel': function () {}
            });
        });
});
