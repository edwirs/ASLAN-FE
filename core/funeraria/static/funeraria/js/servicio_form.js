/**
 * Recepción de un servicio funerario por pasos: 1 tipo · 2 cliente · 3 fallecido · 4 servicios.
 * La misma pantalla crea y edita (SF.servicio trae lo ya guardado). Los valores los recalcula el servidor al guardar.
 */
$(function () {
    var esc = AgendaSalas.esc;
    var pesos = function (v) { return '$ ' + Math.round(v || 0).toLocaleString('es-CO'); };
    var NOMBRE_TIPO = {convenio: 'Convenio', particular: 'Particular', plan_exequial: 'Plan exequial'};
    // Por ahora quien recepciona un convenio no ve valores (tarifas, subtotales ni total). Se mostrarán más adelante.
    var MOSTRAR_VALORES_CONVENIO = false;
    function verValores() { return st.tipo !== 'convenio' || MOSTRAR_VALORES_CONVENIO; }

    // ---------------------------------------------------------------- estado
    var st = {
        tipo: null, cliente: null, clienteTexto: '', sinCliente: false, solicitante: '',
        f: {nombre: '', tipo_documento: '', documento: '', ciudad_fallecimiento: null, sitio: '', ciudad_velacion: null, ciudad_destino: null},
        observaciones: '',
        lineas: {},      // concepto -> {cantidad}
        reservas: {},    // concepto -> {sala, inicio, fin}
        opciones: [],    // servicios que se pueden elegir (tarifas del convenio o tabla particular)
    };
    var editando = !!SF.servicio, paso = 1, pasoMax = 1, tarifasCargadas = null;

    function post(datos) {
        return $.ajax({url: window.location.pathname, type: 'POST', data: datos, dataType: 'json', headers: {'X-CSRFToken': csrftoken}})
            .then(function (r) { if (r && r.error) { message_error(r.error); return $.Deferred().reject(r.error); } return r; });
    }

    function opcion(id) { return st.opciones.find(function (o) { return o.servicio === id; }); }

    // ---------------------------------------------------------------- precarga (edición)
    if (editando) {
        var s = SF.servicio;
        st.tipo = s.tipo;
        st.cliente = s.cliente ? s.cliente.id : null;
        st.clienteTexto = s.cliente ? s.cliente.text : '';
        st.sinCliente = s.tipo === 'particular' && !s.cliente;
        st.solicitante = s.solicitante || '';
        st.f = {nombre: s.fallecido_nombre || '', tipo_documento: s.fallecido_tipo_documento || '', documento: s.fallecido_documento || '',
            ciudad_fallecimiento: s.ciudad_fallecimiento, sitio: s.sitio_fallecimiento || '', ciudad_velacion: s.ciudad_velacion, ciudad_destino: s.ciudad_destino};
        st.observaciones = s.observaciones || '';
        s.lineas.forEach(function (l) { st.lineas[l.concepto] = {cantidad: l.cantidad}; });
        s.reservas.forEach(function (r) { st.reservas[r.concepto] = {sala: r.sala, inicio: r.inicio, fin: r.fin}; });
        pasoMax = 4;
        $('#sfEstado').text(s.estado_nombre).addClass(s.estado === 'cotizacion' ? 'bg-warning text-dark' : 'bg-success');
        if (s.faltantes.length) {
            $('#sfFaltan').removeClass('d-none').html('<i class="fas fa-triangle-exclamation"></i> <b>Falta por diligenciar:</b> ' + s.faltantes.map(esc).join(' · '));
        }
        $('.sf-tipo').prop('disabled', true);   // el tipo no se cambia una vez registrado
    }

    // ---------------------------------------------------------------- paso 1
    $('.sf-tipo').on('click', function () {
        var tipo = $(this).data('tipo');
        if (st.tipo !== tipo) {
            st.tipo = tipo; st.cliente = null; st.clienteTexto = ''; st.sinCliente = false; st.lineas = {}; st.reservas = {}; tarifasCargadas = null;
            if (tipo === 'particular') { ponerBasicos(); }
        }
        pasoMax = Math.max(pasoMax, 2);
        ir(2);
    });

    // ---------------------------------------------------------------- paso 2
    var $cli = $('#selCliente').select2({theme: 'bootstrap4', language: 'es', placeholder: 'Buscar cliente…', allowClear: true, data: []});
    var clientesTipo = null;

    function cargarClientes() {
        if (clientesTipo === st.tipo) { return $.Deferred().resolve(); }
        return post({action: 'clientes', tipo: st.tipo}).then(function (lista) {
            clientesTipo = st.tipo;
            $cli.empty().append(new Option('', '', false, false));
            lista.forEach(function (c) {
                var o = new Option(c.text + (c.zona ? ' · ' + c.zona : ''), c.id, false, false);
                o.dataset.tarifas = c.tarifas;
                $cli.append(o);
            });
            if (st.cliente && !lista.some(function (c) { return c.id === st.cliente; })) {
                $cli.append(new Option(st.clienteTexto + ' (ya no está activo)', st.cliente, false, false));
            }
            $cli.val(st.cliente || '').trigger('change.select2');
            ayudaCliente(lista.length);
        });
    }

    function ayudaCliente(cuantos) {
        var t = '';
        if (st.tipo === 'convenio') {
            var o = $cli.find('option:selected')[0];
            t = cuantos === 0 ? 'No hay clientes parametrizados como convenio. Créalos en <b>Convenios y tarifas</b>.' :
                (o && o.value ? (o.dataset.tarifas || 0) + ' servicio(s) con tarifa pactada.' : 'Se listan los clientes parametrizados como convenio.');
        } else {
            t = 'Se listan los clientes parametrizados como particulares.';
        }
        $('#ayudaCliente').html(t);
    }

    $cli.on('change', function () {
        var id = parseInt($cli.val(), 10) || null;
        if (id !== st.cliente) {
            st.cliente = id;
            st.clienteTexto = id ? $cli.find('option:selected').text() : '';
            if (st.tipo === 'convenio') { st.lineas = {}; st.reservas = {}; tarifasCargadas = null; }
        }
        ayudaCliente(null);
        resumenPasos();
    });
    $('#sinCliente').on('change', function () {
        st.sinCliente = this.checked;
        $cli.prop('disabled', this.checked);
        $('#btnNuevoCliente').prop('disabled', this.checked);
        if (this.checked) { $cli.val('').trigger('change'); }
        $('#fNombreReq').toggle(!this.checked);
        resumenPasos();
    });
    $('#solicitante').on('input', function () { st.solicitante = this.value; });

    $('#btnNuevoCliente').on('click', function () {
        $('#modalCliente input').val('');
        bootstrap.Modal.getOrCreateInstance(document.getElementById('modalCliente')).show();
    });
    $('#btnGuardarCliente').on('click', function () {
        post({action: 'crear_cliente', names: $('#ncNombre').val(), document_type: $('#ncTipoDoc').val(), dni: $('#ncDni').val(),
            mobile: $('#ncMovil').val(), email: $('#ncEmail').val()}).then(function (c) {
            bootstrap.Modal.getInstance(document.getElementById('modalCliente')).hide();
            $cli.append(new Option(c.text, c.id, true, true)).trigger('change');
        });
    });

    // ---------------------------------------------------------------- paso 3
    $('.sel-municipio').select2({
        theme: 'bootstrap4', language: 'es', placeholder: 'Buscar ciudad…', allowClear: true, minimumInputLength: 2,
        ajax: {
            url: window.location.pathname, type: 'POST', delay: 250, headers: {'X-CSRFToken': csrftoken},
            data: function (p) { return {action: 'municipios', term: p.term}; },
            processResults: function (data) { return {results: Array.isArray(data) ? data : []}; }
        }
    });
    var CIUDADES = {fCiudadFallecimiento: 'ciudad_fallecimiento', fCiudadVelacion: 'ciudad_velacion', fCiudadDestino: 'ciudad_destino'};
    $.each(CIUDADES, function (id, campo) {
        var v = st.f[campo];
        if (v) { $('#' + id).append(new Option(v.text, v.id, true, true)).trigger('change'); }
        $('#' + id).on('change', function () {
            var d = $(this).select2('data')[0];
            st.f[campo] = d && d.id ? {id: parseInt(d.id, 10), text: d.text} : null;
            resumenPasos();
        });
    });
    $('#fNombre').val(st.f.nombre).on('input', function () { st.f.nombre = this.value.toUpperCase(); resumenPasos(); });
    $('#fTipoDoc').val(st.f.tipo_documento).on('change', function () { st.f.tipo_documento = this.value; });
    $('#fDocumento').val(st.f.documento).on('input', function () { st.f.documento = this.value; });
    if (st.f.sitio) { $('#sitio_' + st.f.sitio).prop('checked', true); }
    $('input[name="sitio"]').on('change', function () { st.f.sitio = this.value; });
    $('#btnSinSitio').on('click', function () { $('input[name="sitio"]').prop('checked', false); st.f.sitio = ''; });
    $('#observaciones').val(st.observaciones).on('input', function () { st.observaciones = this.value; });
    $('#solicitante').val(st.solicitante);

    // ---------------------------------------------------------------- paso 4
    function ponerBasicos() {
        st.lineas = {};
        Object.keys(st.reservas).forEach(function (k) { delete st.reservas[k]; });
        SF.tabla.forEach(function (c) { if (c.tabla_particular === 'basico' && c.grupo !== 'destino') { st.lineas[c.producto.id] = {cantidad: 1}; } });
    }

    function cargarOpciones() {
        if (st.tipo === 'particular') {
            st.opciones = SF.tabla.map(function (c) {
                return {servicio: c.producto.id, nombre: c.nombre, valor: c.precio_particular, usa_sala: c.usa_sala, horas_sala: c.horas_sala,
                    grupo: c.grupo, tabla: c.tabla_particular};
            });
            return $.Deferred().resolve();
        }
        if (!st.cliente) { st.opciones = []; return $.Deferred().resolve(); }
        if (tarifasCargadas === st.cliente) { return $.Deferred().resolve(); }
        return post({action: 'tarifas', cliente: st.cliente}).then(function (lista) {
            tarifasCargadas = st.cliente;
            st.opciones = lista;
            // Un servicio ya guardado cuya tarifa se quitó: se muestra para poder quitarlo
            Object.keys(st.lineas).forEach(function (k) {
                if (!opcion(parseInt(k, 10))) {
                    var l = (SF.servicio && SF.servicio.lineas || []).find(function (x) { return x.concepto === parseInt(k, 10); });
                    st.opciones.push({servicio: parseInt(k, 10), nombre: (l ? l.nombre : 'Servicio') + ' (sin tarifa vigente)', valor: l ? l.valor : 0,
                        usa_sala: l ? l.usa_sala : false, horas_sala: 24, sinTarifa: true});
                }
            });
        });
    }

    function filaServicio(o) {
        var sel = !!st.lineas[o.servicio], l = st.lineas[o.servicio] || {cantidad: 1}, r = st.reservas[o.servicio];
        var tipoInput = o.grupo === 'destino' ? 'radio' : 'checkbox';
        var etiqueta = '';
        if (st.tipo === 'particular' && o.grupo !== 'destino') {
            etiqueta = o.tabla === 'basico' ? ' <span class="badge sf-badge-basico">Básico</span>' : ' <span class="badge sf-badge-adicional">Adicional</span>';
        }
        var sala = '';
        if (o.usa_sala) {
            var salaObj = r ? SF.salas.find(function (x) { return x.id === r.sala; }) : null;
            sala = sel ? (r ? '<button type="button" class="btn btn-sm btn-light border btn-sala" data-id="' + o.servicio + '"><span class="sf-sala-chip"><span class="sf-punto" style="background:' + esc(salaObj ? salaObj.color : '#999') + '"></span>' + esc(salaObj ? salaObj.nombre : 'Sala') + ' · ' + esc(AgendaSalas.corta(AgendaSalas.aFecha(r.inicio))) + '</span></button>'
                : '<button type="button" class="btn btn-sm btn-warning btn-sala" data-id="' + o.servicio + '"><i class="fas fa-door-open"></i> Asignar sala</button>')
                : '<span class="text-muted small"><i class="fas fa-door-open"></i> Usa sala</span>';
        }
        return '<tr class="' + (sel ? 'sel' : '') + '" data-id="' + o.servicio + '">' +
            '<td><input class="form-check-input chk-servicio" type="' + tipoInput + '" name="' + (tipoInput === 'radio' ? 'destino' : 'srv' + o.servicio) + '" ' + (sel ? 'checked' : '') + '></td>' +
            '<td>' + esc(o.nombre) + etiqueta + (o.sinTarifa ? ' <span class="badge bg-danger">Sin tarifa</span>' : '') + '</td>' +
            (verValores() ? '<td class="text-end text-nowrap">' + pesos(o.valor) + '</td>' : '') +
            '<td class="text-center"><input type="number" class="form-control form-control-sm cant mx-auto" min="1" max="999" value="' + l.cantidad + '" ' + (sel ? '' : 'disabled') + '></td>' +
            (verValores() ? '<td class="text-end text-nowrap fw-semibold">' + (sel ? pesos(o.valor * l.cantidad) : '') + '</td>' : '') +
            '<td>' + sala + '</td></tr>';
    }

    function pintarServicios() {
        var $tb = $('#tablaServicios tbody').empty(), html = '';
        $('#sinTarifas').addClass('d-none');
        if (st.tipo === 'convenio') {
            $('#tituloServicios').text('Servicios del convenio');
            if (!st.opciones.length) {
                $('#sinTarifas').removeClass('d-none').html('Este convenio no tiene tarifas. Agrégalas en <b>Convenios y tarifas</b>.');
            }
            st.opciones.forEach(function (o) { html += filaServicio(o); });
        } else {
            $('#tituloServicios').text('Tabla particular');
            ['funerario', 'agencia', 'destino'].forEach(function (g) {
                var del = st.opciones.filter(function (o) { return o.grupo === g; });
                if (!del.length) { return; }
                html += '<tr class="sf-grupo"><th colspan="6">' + esc(SF.grupos[g]) + (g === 'destino' ? ' · elige uno' : '') + '</th></tr>';
                if (g === 'destino') {
                    var ninguno = !del.some(function (o) { return st.lineas[o.servicio]; });
                    html += '<tr data-id=""><td><input class="form-check-input chk-servicio" type="radio" name="destino" ' + (ninguno ? 'checked' : '') + '></td><td class="text-muted" colspan="5">Sin destino final por ahora</td></tr>';
                }
                del.forEach(function (o) { html += filaServicio(o); });
            });
        }
        $tb.html(html);
        pintarResumen();
    }

    $('#tablaServicios').on('change', '.chk-servicio', function () {
        var $tr = $(this).closest('tr'), id = parseInt($tr.data('id'), 10) || null;
        if (this.type === 'radio') {   // destino final: uno solo
            st.opciones.filter(function (o) { return o.grupo === 'destino'; }).forEach(function (o) { delete st.lineas[o.servicio]; delete st.reservas[o.servicio]; });
            if (id) { st.lineas[id] = {cantidad: 1}; }
        } else if (this.checked) {
            st.lineas[id] = {cantidad: 1};
        } else {
            delete st.lineas[id];
            delete st.reservas[id];
        }
        pintarServicios();
        var o = id && opcion(id);
        if (o && o.usa_sala && st.lineas[id] && !st.reservas[id]) { abrirSala(id); }
    });
    $('#tablaServicios').on('change', '.cant', function () {
        var id = parseInt($(this).closest('tr').data('id'), 10);
        if (st.lineas[id]) { st.lineas[id].cantidad = Math.min(Math.max(parseInt(this.value, 10) || 1, 1), 999); }
        pintarServicios();
    });
    $('#tablaServicios').on('click', '.btn-sala', function () { abrirSala(parseInt($(this).data('id'), 10)); });
    $('#btnSoloBasicos').on('click', function () { ponerBasicos(); pintarServicios(); resumenPasos(); });

    function total() {
        return Object.keys(st.lineas).reduce(function (t, k) {
            var o = opcion(parseInt(k, 10));
            return t + (o ? o.valor * st.lineas[k].cantidad : 0);
        }, 0);
    }

    function pintarResumen() {
        var html = '';
        if (st.tipo === 'particular') {
            var sub = {basico: 0, adicional: 0, destino: 0};
            Object.keys(st.lineas).forEach(function (k) {
                var o = opcion(parseInt(k, 10));
                if (!o) { return; }
                sub[o.grupo === 'destino' ? 'destino' : (o.tabla === 'basico' ? 'basico' : 'adicional')] += o.valor * st.lineas[k].cantidad;
            });
            html += '<div class="linea"><span>Servicios básicos</span><b>' + pesos(sub.basico) + '</b></div>';
            html += '<div class="linea"><span>Adicionales</span><b>' + pesos(sub.adicional) + '</b></div>';
            html += '<div class="linea"><span>Destino final</span><b>' + pesos(sub.destino) + '</b></div>';
            $('#resumenNota').text(st.sinCliente ? 'Se guarda como cotización (sin cliente).' : '');
        } else {
            Object.keys(st.lineas).forEach(function (k) {
                var o = opcion(parseInt(k, 10));
                if (o) { html += '<div class="linea"><span>' + esc(o.nombre) + (st.lineas[k].cantidad > 1 ? ' x' + st.lineas[k].cantidad : '') + '</span>' + (verValores() ? '<b>' + pesos(o.valor * st.lineas[k].cantidad) + '</b>' : '') + '</div>'; }
            });
            if (!html) { html = '<div class="text-muted small">Marca los servicios que se solicitan.</div>'; }
            $('#resumenNota').text('');
        }
        $('#resumenLineas').html(html);
        $('#resumenTotal').text(pesos(total()));
        $('#resumenTotalFila').toggleClass('d-none', !verValores());
        $('#tablaServicios .col-valor').toggleClass('d-none', !verValores());
        resumenPasos();
    }

    // ---------------------------------------------------------------- asignar sala
    var modalSala = document.getElementById('modalSala'), salaDe = null, sel = {}, agDesde, agCache = {};
    var agenda = new AgendaSalas(document.getElementById('agenda'), {
        onElegir: function (sala, inicio) {
            var o = opcion(salaDe);
            sel.sala = sala;
            sel.inicio = AgendaSalas.aTexto(inicio);
            sel.fin = AgendaSalas.aTexto(new Date(inicio.getTime() + (o && o.horas_sala ? o.horas_sala : 24) * 36e5));
            formSala();
        },
        onAbrir: function (r) {
            alert_sweetalert({type: 'info', title: r.numero + ' · ' + r.fallecido, html: esc(r.cliente) + '<br>' + esc(r.servicio_nombre) + '<br>' +
                esc(AgendaSalas.corta(r.inicio)) + ' → ' + esc(AgendaSalas.corta(r.fin)), callback: function () {}});
        }
    });
    SF.salas.forEach(function (s) { $('#salaSel').append(new Option(s.nombre, s.id)); });

    function hoy0() { var d = new Date(); d.setHours(0, 0, 0, 0); return d; }

    function propiasMenos(concepto) {
        return Object.keys(st.reservas).filter(function (k) { return parseInt(k, 10) !== concepto && st.lineas[k]; }).map(function (k) {
            var o = opcion(parseInt(k, 10));
            return Object.assign({etiqueta: 'Este servicio · ' + (o ? o.nombre : '')}, st.reservas[k]);
        });
    }

    function cargarAgenda() {
        var dias = parseInt($('#agDias').val(), 10);
        $('#agDesde').val(AgendaSalas.aTexto(agDesde).slice(0, 10));
        var clave = AgendaSalas.aTexto(agDesde).slice(0, 10) + '/' + dias;
        var pintar = function (datos) {
            agenda.pintar(datos, agDesde, dias, {propias: propiasMenos(salaDe), nueva: sel, excluirServicio: SF.servicio ? SF.servicio.id : null});
            revisarChoque();
        };
        if (agCache[clave]) { pintar(agCache[clave]); return; }
        post({action: 'agenda', desde: clave.split('/')[0], dias: dias}).then(function (datos) { agCache[clave] = datos; pintar(datos); });
    }

    function revisarChoque() {
        var msg = [];
        if (sel.sala && sel.inicio && sel.fin) {
            if (AgendaSalas.aFecha(sel.fin) <= AgendaSalas.aFecha(sel.inicio)) { msg.push('La salida debe ser después de la entrada.'); }
            agenda.choques(sel).forEach(function (r) {
                msg.push('Se cruza con ' + esc(r.numero) + ' ' + esc(r.fallecido) + ' (' + esc(AgendaSalas.corta(r.inicio)) + ' → ' + esc(AgendaSalas.corta(r.fin)) + ').');
            });
            propiasMenos(salaDe).forEach(function (r) {
                if (r.sala === sel.sala && AgendaSalas.aFecha(r.inicio) < AgendaSalas.aFecha(sel.fin) && AgendaSalas.aFecha(sel.inicio) < AgendaSalas.aFecha(r.fin)) {
                    msg.push('Se cruza con otra sala de este mismo servicio.');
                }
            });
        }
        $('#salaChoque').toggleClass('d-none', !msg.length).html(msg.join('<br>'));
        return !msg.length;
    }

    function formSala() {
        var s = SF.salas.find(function (x) { return x.id === sel.sala; });
        $('#salaSel').val(sel.sala || '');
        $('#salaPunto').css('background', s ? s.color : 'transparent');
        $('#salaInicio').val(sel.inicio || '');
        $('#salaFin').val(sel.fin || '');
        if (sel.inicio && sel.fin) {
            var h = (AgendaSalas.aFecha(sel.fin) - AgendaSalas.aFecha(sel.inicio)) / 36e5;
            $('#salaDuracion').text(h > 0 ? 'Duración: ' + (Math.round(h * 10) / 10) + ' h' : '');
        } else {
            $('#salaDuracion').text('');
        }
        cargarAgenda();
    }

    function abrirSala(concepto) {
        var o = opcion(concepto);
        salaDe = concepto;
        sel = st.reservas[concepto] ? Object.assign({}, st.reservas[concepto]) : {};
        if (!sel.inicio) {
            var t = new Date(); t.setMinutes(0, 0, 0); t = new Date(t.getTime() + 36e5);
            sel.inicio = AgendaSalas.aTexto(t);
            sel.fin = AgendaSalas.aTexto(new Date(t.getTime() + (o && o.horas_sala ? o.horas_sala : 24) * 36e5));
        }
        agDesde = sel.inicio ? AgendaSalas.aFecha(sel.inicio) : hoy0();
        agDesde.setHours(0, 0, 0, 0);
        agDesde = new Date(agDesde.getTime() - 864e5);   // un día antes, para ver lo que viene saliendo
        $('#salaConcepto').text(o ? o.nombre : '');
        $('#btnQuitarSala').toggleClass('d-none', !st.reservas[concepto]);
        agCache = {};
        bootstrap.Modal.getOrCreateInstance(modalSala).show();
        formSala();
    }

    $('#salaSel').on('change', function () { sel.sala = parseInt(this.value, 10) || null; formSala(); });
    $('#salaInicio').on('change', function () {
        var antes = sel.inicio && sel.fin ? AgendaSalas.aFecha(sel.fin) - AgendaSalas.aFecha(sel.inicio) : 24 * 36e5;
        sel.inicio = this.value;
        if (this.value) { sel.fin = AgendaSalas.aTexto(new Date(AgendaSalas.aFecha(this.value).getTime() + Math.max(antes, 36e5))); }
        formSala();
    });
    $('#salaFin').on('change', function () { sel.fin = this.value; formSala(); });
    $('#agAntes, #agDespues').on('click', function () {
        var dias = parseInt($('#agDias').val(), 10);
        agDesde = new Date(agDesde.getTime() + (this.id === 'agAntes' ? -1 : 1) * Math.max(Math.floor(dias / 2), 1) * 864e5);
        cargarAgenda();
    });
    $('#agHoy').on('click', function () { agDesde = hoy0(); cargarAgenda(); });
    $('#agDesde').on('change', function () { if (this.value) { agDesde = AgendaSalas.aFecha(this.value + 'T00:00'); cargarAgenda(); } });
    $('#agDias').on('change', cargarAgenda);
    $('#btnAsignarSala').on('click', function () {
        if (!sel.sala) { message_error('Elige la sala (o haz clic en la agenda).'); return; }
        if (!sel.inicio || !sel.fin) { message_error('Escribe la entrada y la salida.'); return; }
        if (!revisarChoque()) { return; }
        st.reservas[salaDe] = {sala: sel.sala, inicio: sel.inicio, fin: sel.fin};
        bootstrap.Modal.getInstance(modalSala).hide();
        pintarServicios();
    });
    $('#btnQuitarSala').on('click', function () {
        delete st.reservas[salaDe];
        bootstrap.Modal.getInstance(modalSala).hide();
        pintarServicios();
    });

    // ---------------------------------------------------------------- pasos
    function falta(n) {
        if (n === 1) { return !st.tipo; }
        if (n === 2) { return !st.cliente && !st.sinCliente; }
        if (n === 3) { return !st.f.nombre && !st.sinCliente; }
        if (n === 4) {
            var claves = Object.keys(st.lineas);
            if (!claves.length) { return true; }
            return claves.some(function (k) { var o = opcion(parseInt(k, 10)); return o && o.usa_sala && !st.reservas[k]; });
        }
        return false;
    }

    function resumenPasos() {
        $('#res1').text(st.tipo ? NOMBRE_TIPO[st.tipo] : 'Sin elegir');
        $('#res2').text(st.sinCliente ? 'Cotización sin cliente' : (st.clienteTexto ? st.clienteTexto.split(' - ')[0] : 'Sin elegir'));
        $('#res3').text(st.f.nombre || (st.sinCliente ? 'Opcional en cotización' : 'Sin datos'));
        var n = Object.keys(st.lineas).length;
        $('#res4').text(n ? n + (verValores() ? ' · ' + pesos(total()) : ' servicio(s)') : 'Ninguno');
        $('.sf-paso').each(function () {
            var k = parseInt($(this).data('paso'), 10);
            $(this).toggleClass('activo', k === paso).toggleClass('hecho', k !== paso && k <= pasoMax && !falta(k))
                .toggleClass('falta', k !== paso && k < pasoMax && falta(k)).prop('disabled', k > pasoMax);
        });
        $('#btnRegistrar span').text(st.sinCliente ? 'Guardar cotización' : (editando ? 'Guardar cambios' : 'Registrar'));
    }

    function validarPaso(n) {
        if (n === 1 && !st.tipo) { message_error('Elige el tipo de servicio.'); return false; }
        if (n === 2 && !st.cliente && !st.sinCliente) { message_error('Elige el cliente.'); return false; }
        if (n === 3 && !st.f.nombre.trim() && !st.sinCliente) { message_error('Escribe el nombre del fallecido.'); $('#fNombre').focus(); return false; }
        return true;
    }

    function ir(n) {
        paso = n;
        pasoMax = Math.max(pasoMax, n);
        $('.sf-panel').addClass('d-none');
        $('.sf-panel[data-panel="' + n + '"]').removeClass('d-none');
        $('.tipo-convenio').toggle(st.tipo === 'convenio');
        $('.tipo-particular').toggle(st.tipo === 'particular');
        $('.sf-tipo').removeClass('elegido').filter('[data-tipo="' + st.tipo + '"]').addClass('elegido');
        $('#lblCliente').text(st.tipo === 'convenio' ? 'Cliente de convenio' : 'Cliente particular');
        $('#btnAnterior').prop('disabled', n === 1);
        $('#btnSiguiente').toggle(n < 4);
        $('#btnRegistrar').toggle(n === 4 || editando);
        if (n === 2) {
            $('#sinCliente').prop('checked', st.sinCliente);
            $cli.prop('disabled', st.sinCliente);
            cargarClientes();
        }
        if (n === 3) { $('#fNombreReq').toggle(!st.sinCliente); setTimeout(function () { $('#fNombre').focus(); }, 50); }
        if (n === 4) { cargarOpciones().then(pintarServicios); }
        resumenPasos();
    }

    $('#sfPasos').on('click', '.sf-paso', function () {
        var n = parseInt($(this).data('paso'), 10);
        if (n > paso) { for (var k = paso; k < n; k++) { if (!validarPaso(k)) { return; } } }
        ir(n);
    });
    $('#btnSiguiente').on('click', function () { if (validarPaso(paso)) { ir(paso + 1); } });
    $('#btnAnterior').on('click', function () { if (paso > 1) { ir(paso - 1); } });

    // ---------------------------------------------------------------- guardar
    $('#btnRegistrar').on('click', function () {
        for (var k = 1; k <= 3; k++) { if (!validarPaso(k)) { ir(k); return; } }
        var sinSala = Object.keys(st.lineas).filter(function (k) { var o = opcion(parseInt(k, 10)); return o && o.usa_sala && !st.reservas[k]; });
        var datos = {
            tipo: st.tipo, cliente: st.cliente, sin_cliente: st.sinCliente, solicitante: st.solicitante, observaciones: st.observaciones,
            fallecido: {nombre: st.f.nombre, tipo_documento: st.f.tipo_documento, documento: st.f.documento, sitio: st.f.sitio,
                ciudad_fallecimiento: st.f.ciudad_fallecimiento ? st.f.ciudad_fallecimiento.id : null,
                ciudad_velacion: st.f.ciudad_velacion ? st.f.ciudad_velacion.id : null,
                ciudad_destino: st.f.ciudad_destino ? st.f.ciudad_destino.id : null},
            lineas: Object.keys(st.lineas).map(function (k) { return {concepto: parseInt(k, 10), cantidad: st.lineas[k].cantidad}; }),
            reservas: Object.keys(st.reservas).filter(function (k) { return st.lineas[k]; }).map(function (k) { return Object.assign({concepto: parseInt(k, 10)}, st.reservas[k]); }),
        };
        var aviso = '¿Guardar ' + (st.sinCliente ? 'la cotización' : 'el servicio') + (verValores() ? ' por <b>' + pesos(total()) + '</b>' : '') + '?';
        if (!datos.lineas.length) { aviso += '<br><small class="text-warning">No hay servicios elegidos: podrás agregarlos después.</small>'; }
        if (sinSala.length) { aviso += '<br><small class="text-warning">Hay ' + sinSala.length + ' servicio(s) de sala sin sala asignada.</small>'; }
        dialog_action({
            title: 'Confirmación', content: aviso, cancel: function () {},
            success: function () {
                loading({text: 'Guardando…'});
                post({action: 'save', datos: JSON.stringify(datos)}).then(function (r) {
                    alert_sweetalert({type: 'success', title: r.numero, message: r.estado === 'cotizacion' ? 'Cotización guardada.' : 'Servicio registrado.', timer: 1800,
                        callback: function () { location.href = SF.listUrl; }});
                }).always(function () { $.LoadingOverlay('hide'); });
            }
        });
    });

    // ---------------------------------------------------------------- inicio
    if (editando) {
        cargarOpciones().then(function () { ir(4); });
    } else {
        ir(1);
    }
});
