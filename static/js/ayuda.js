// Botones de ayuda «?» (mismo comportamiento que en ASLAN-POLICY): el texto del aviso vive en un <template> y solo aparece al hacer clic.
//
//   <span class="ayuda-modulo"><button type="button" class="btn-ayuda" aria-label="Ayuda"><i class="fa-solid fa-question"></i></button>
//   <template>Texto de la ayuda (admite HTML)</template></span>
//
// Opcional en el span: data-titulo="Título" y data-placement="top|bottom|left|right". Funciona también en ventanas (modales).
(function () {
    var abiertos = [];

    function cerrarTodos(excepto) {
        abiertos.forEach(function (p) { if (p !== excepto) { p.hide(); } });
    }

    function iniciar(caja) {
        if (caja.dataset.ayudaListo) { return; }
        var boton = caja.querySelector('.btn-ayuda'), plantilla = caja.querySelector('template');
        if (!boton || !plantilla || !plantilla.innerHTML.trim()) { caja.remove(); return; }
        caja.dataset.ayudaListo = '1';
        var pop = bootstrap.Popover.getOrCreateInstance(boton, {
            html: true, trigger: 'manual', container: 'body', placement: caja.dataset.placement || 'bottom', customClass: 'ayuda-pop', sanitize: false,
            title: '<i class="fa-solid fa-circle-info"></i> ' + (caja.dataset.titulo || 'Ayuda'), content: plantilla.innerHTML
        });
        abiertos.push(pop);
        boton.addEventListener('click', function (e) { e.preventDefault(); e.stopPropagation(); cerrarTodos(pop); pop.toggle(); });
    }

    function buscar(raiz) {
        (raiz || document).querySelectorAll('.ayuda-modulo').forEach(iniciar);
    }

    document.addEventListener('click', function (e) { if (!e.target.closest('.popover')) { cerrarTodos(); } });
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape') { cerrarTodos(); } });
    document.addEventListener('shown.bs.modal', function (e) { buscar(e.target); });
    if (document.readyState === 'loading') { document.addEventListener('DOMContentLoaded', function () { buscar(); }); } else { buscar(); }
    window.iniciarAyudas = buscar;   // por si una pantalla agrega ayudas dinámicamente
})();
