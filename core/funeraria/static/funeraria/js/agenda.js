/**
 * Agenda de salas de velación: una línea de tiempo con una fila por sala (con su color) y los días en el eje horizontal.
 *
 *   var agenda = new AgendaSalas(contenedor, {
 *       onElegir: function (salaId, inicioDate) {},   // clic en un espacio de una sala (hora redondeada)
 *       onAbrir: function (reserva) {},               // clic en una reserva existente
 *   });
 *   agenda.pintar({salas: [...], reservas: [...]}, desdeDate, dias, {propias: [...], nueva: {sala, inicio, fin}, excluirServicio: id});
 *
 * Las fechas llegan como 'AAAA-MM-DDTHH:MM' (hora de Colombia) y se manejan como hora local del navegador.
 */
(function () {
    var DIAS = ['Dom', 'Lun', 'Mar', 'Mié', 'Jue', 'Vie', 'Sáb'];
    var MESES = ['ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'sep', 'oct', 'nov', 'dic'];

    function esc(t) {
        return String(t == null ? '' : t).replace(/[&<>"']/g, function (c) {
            return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c];
        });
    }

    function aFecha(texto) {
        if (texto instanceof Date) { return texto; }
        var p = String(texto).split(/[-T:]/).map(Number);
        return new Date(p[0], p[1] - 1, p[2], p[3] || 0, p[4] || 0);
    }

    function pad(n) { return (n < 10 ? '0' : '') + n; }

    function aTexto(d) {
        return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()) + 'T' + pad(d.getHours()) + ':' + pad(d.getMinutes());
    }

    function corta(d) {
        return pad(d.getDate()) + ' ' + MESES[d.getMonth()] + ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes());
    }

    function seCruzan(a, b) { return a.inicio < b.fin && b.inicio < a.fin; }

    function AgendaSalas(contenedor, opciones) {
        this.el = contenedor;
        this.op = opciones || {};
    }

    AgendaSalas.prototype.pintar = function (datos, desde, dias, extra) {
        extra = extra || {};
        var self = this, ini = new Date(desde.getFullYear(), desde.getMonth(), desde.getDate()), ms = dias * 864e5;
        var fin = new Date(ini.getTime() + ms), salas = datos.salas || [];
        var pos = function (d) { return Math.min(Math.max((d - ini) / ms, 0), 1) * 100; };

        if (!salas.length) {
            this.el.innerHTML = '<div class="sf-ag-vacia"><i class="fas fa-door-closed fa-2x mb-2"></i><br>No hay salas activas. Créalas en <b>Salas de velación</b>.</div>';
            return;
        }
        // Reservas de otros servicios (las del servicio que se edita se pintan aparte, como «propias»)
        var otras = (datos.reservas || []).filter(function (r) { return !extra.excluirServicio || r.servicio !== extra.excluirServicio; })
            .map(function (r) { return Object.assign({}, r, {inicio: aFecha(r.inicio), fin: aFecha(r.fin)}); });
        var propias = (extra.propias || []).map(function (r) { return Object.assign({}, r, {inicio: aFecha(r.inicio), fin: aFecha(r.fin)}); });
        var nueva = extra.nueva && extra.nueva.sala ? {sala: extra.nueva.sala, inicio: aFecha(extra.nueva.inicio), fin: aFecha(extra.nueva.fin)} : null;

        var html = '<div class="sf-agenda-int"><div class="sf-ag-fila sf-ag-cab"><div class="sf-ag-nombre text-muted">Sala</div><div class="sf-ag-pista">';
        var hoy = new Date();
        for (var i = 0; i < dias; i++) {
            var d = new Date(ini.getTime() + i * 864e5);
            var esHoy = d.toDateString() === hoy.toDateString();
            html += '<div class="sf-ag-dia' + (esHoy ? ' hoy' : '') + '">' + DIAS[d.getDay()] + ' ' + d.getDate() + ' ' + MESES[d.getMonth()] +
                (dias <= 7 ? '<div class="horas"><span>0h</span><span>6h</span><span>12h</span><span>18h</span><span></span></div>' : '') + '</div>';
        }
        html += '</div></div>';

        salas.forEach(function (s) {
            html += '<div class="sf-ag-fila" data-sala="' + s.id + '"><div class="sf-ag-nombre"><span class="sf-punto" style="background:' + esc(s.color) + '"></span>' + esc(s.nombre) + '</div><div class="sf-ag-pista">';
            var paso = dias <= 7 ? 6 : 24;
            for (var h = paso; h < dias * 24; h += paso) {
                html += '<div class="sf-ag-linea' + (h % 24 === 0 ? ' dia' : '') + '" style="left:' + (h / (dias * 24) * 100) + '%"></div>';
            }
            if (hoy > ini && hoy < fin) { html += '<div class="sf-ag-ahora" style="left:' + pos(hoy) + '%" title="Ahora"></div>'; }
            otras.filter(function (r) { return r.sala === s.id && r.inicio < fin && r.fin > ini; }).forEach(function (r) {
                var choque = nueva && nueva.sala === s.id && seCruzan(nueva, r);
                html += '<div class="sf-ag-bloque' + (choque ? ' choque' : '') + '" data-reserva="' + r.id + '" style="left:' + pos(r.inicio) + '%;width:' + (pos(r.fin) - pos(r.inicio)) + '%;background:' + esc(s.color) + '" title="' +
                    esc(r.numero + ' · ' + r.fallecido + '\n' + r.cliente + ' · ' + r.servicio_nombre + '\n' + corta(r.inicio) + ' → ' + corta(r.fin)) + '">' + esc(r.numero + ' ' + r.fallecido) + '</div>';
            });
            propias.filter(function (r) { return r.sala === s.id && r.inicio < fin && r.fin > ini; }).forEach(function (r) {
                html += '<div class="sf-ag-bloque propio" style="left:' + pos(r.inicio) + '%;width:' + (pos(r.fin) - pos(r.inicio)) + '%;background:' + esc(s.color) + '" title="' + esc((r.etiqueta || 'Este servicio') + '\n' + corta(r.inicio) + ' → ' + corta(r.fin)) + '">' + esc(r.etiqueta || 'Este servicio') + '</div>';
            });
            if (nueva && nueva.sala === s.id && nueva.inicio < fin && nueva.fin > ini) {
                html += '<div class="sf-ag-bloque nuevo" style="left:' + pos(nueva.inicio) + '%;width:' + Math.max(pos(nueva.fin) - pos(nueva.inicio), .5) + '%;background:' + esc(s.color) + ';color:#fff" title="' + esc('Nueva: ' + corta(nueva.inicio) + ' → ' + corta(nueva.fin)) + '">Nueva · ' + esc(corta(nueva.inicio)) + '</div>';
            }
            html += '</div></div>';
        });
        html += '</div>';
        this.el.innerHTML = html;
        this.otras = otras;

        this.el.querySelectorAll('.sf-ag-fila[data-sala] .sf-ag-pista').forEach(function (pista) {
            pista.addEventListener('click', function (e) {
                var bloque = e.target.closest('.sf-ag-bloque');
                if (bloque) {
                    if (bloque.dataset.reserva && self.op.onAbrir) {
                        var r = otras.find(function (x) { return String(x.id) === bloque.dataset.reserva; });
                        if (r) { self.op.onAbrir(r); }
                    }
                    return;
                }
                if (!self.op.onElegir) { return; }
                var caja = pista.getBoundingClientRect(), frac = (e.clientX - caja.left) / caja.width;
                var t = new Date(ini.getTime() + frac * ms);
                t.setMinutes(0, 0, 0);   // a la hora en punto
                self.op.onElegir(parseInt(pista.parentNode.dataset.sala, 10), t);
            });
        });
    };

    /** Reservas de otros servicios que se cruzan con {sala, inicio, fin}. */
    AgendaSalas.prototype.choques = function (sel) {
        if (!sel || !sel.sala) { return []; }
        var n = {inicio: aFecha(sel.inicio), fin: aFecha(sel.fin)};
        return (this.otras || []).filter(function (r) { return r.sala === sel.sala && seCruzan(n, r); });
    };

    AgendaSalas.aFecha = aFecha;
    AgendaSalas.aTexto = aTexto;
    AgendaSalas.corta = corta;
    AgendaSalas.esc = esc;
    window.AgendaSalas = AgendaSalas;
})();
