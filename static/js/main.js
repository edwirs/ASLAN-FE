function getCookie(name) {
    let cookieValue = null;
    if (document.cookie && document.cookie !== '') {
        const cookies = document.cookie.split(';');
        for (let i = 0; i < cookies.length; i++) {
            const cookie = cookies[i].trim();
            // Does this cookie string begin with the name we want?
            if (cookie.substring(0, name.length + 1) === (name + '=')) {
                cookieValue = decodeURIComponent(cookie.substring(name.length + 1));
                break;
            }
        }
    }
    return cookieValue;
}

const csrftoken = getCookie('csrftoken');
const pathname = window.location.pathname;

$(function () {
    $('.table').on('draw.dt', function () {
        enable_tooltip();
    });
});

// Menús de acciones («⋯») dentro de las tablas: la tabla recorta lo que se sale de sus bordes (overflow), así que con
// pocos registros el menú quedaba cortado. Al abrirse se pasa a posición fija: se dibuja por encima de todo y Popper lo
// acomoda hacia arriba o abajo según el espacio disponible.
document.addEventListener('shown.bs.dropdown', function (event) {
    var toggle = event.target;
    if (!toggle.closest || !toggle.closest('.dataTables_wrapper')) { return; }
    var instance = bootstrap.Dropdown.getInstance(toggle);
    if (instance && instance._popper) {
        instance._popper.setOptions(function (options) { return Object.assign({}, options, {strategy: 'fixed'}); });
        instance._popper.update();
    }
});
