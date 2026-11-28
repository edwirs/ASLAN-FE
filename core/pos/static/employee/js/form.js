var input_birth_date, input_start_date, input_retire_date;

$(function () {
    input_birth_date = $('input[name="birth_date"]');
    input_start_date = $('input[name="start_date"]');
    input_retire_date = $('input[name="retire_date"]');

    input_birth_date.datetimepicker({
        useCurrent: false,
        format: 'YYYY-MM-DD',
        locale: 'es',
        keepOpen: false,
    });
    input_start_date.datetimepicker({
        useCurrent: false,
        format: 'YYYY-MM-DD',
        locale: 'es',
        keepOpen: false,
    });
    input_retire_date.datetimepicker({
        useCurrent: false,
        format: 'YYYY-MM-DD',
        locale: 'es',
        keepOpen: false,
    });
    
    $('.select2').select2({
        language: 'es',
        theme: 'bootstrap4'
    });

    $('input[name="salary"]')
        .TouchSpin({
            min: 0.01,
            max: 100000000,
            step: 0.01,
            decimals: 2,
            boostat: 5,
            maxboostedstep: 10,
            prefix: '$'
        })
        .on('change touchspin.on.min touchspin.on.max', function () {
            $('input[name="pvp"]').trigger("touchspin.updatesettings", {min: parseFloat($(this).val())});
        })
        .on('keypress', function (e) {
            return validate_text_box({'event': e, 'type': 'decimals'});
        });

    $('input[name="base_salary"]')
        .TouchSpin({
            min: 0.01,
            max: 100000000,
            step: 0.01,
            decimals: 2,
            boostat: 5,
            maxboostedstep: 10,
            prefix: '$'
        })
        .on('change touchspin.on.min touchspin.on.max', function () {
            $('input[name="pvp"]').trigger("touchspin.updatesettings", {min: parseFloat($(this).val())});
        })
        .on('keypress', function (e) {
            return validate_text_box({'event': e, 'type': 'decimals'});
        });

    $('input[name="dni"]')
        .on('keypress', function (e) {
            return validate_text_box({'event': e, 'type': 'numbers_letters'});
        })
        .on('keyup', function (e) {
            var value = $(this).val();
            $(this).val(value.toUpperCase());
        });

    // --- Esquema 70/30: la remuneración total se reparte en parte salarial (salario base) y parte no salarial ---
    var $salary = $('input[name="salary"]'), $base = $('input[name="base_salary"]');
    var baseTouched = false;

    function num(value) {
        var n = parseFloat(String(value || '').replace(/[^0-9.\-]/g, ''));
        return isNaN(n) ? 0 : n;
    }

    function money(value) {
        return '$' + Math.round(value).toLocaleString('es-CO');
    }

    function updateSplit() {
        var total = num($salary.val()), base = num($base.val());
        var box = $('#splitInfo');
        if (!total) { return box.empty(); }
        var nonSalary = total - base;
        if (nonSalary < 0) {
            return box.html('<span class="text-danger"><i class="fas fa-exclamation-circle"></i> El salario base no puede ser mayor que la remuneración total.</span>');
        }
        if (nonSalary === 0) {
            return box.html('<span class="text-muted"><i class="fas fa-check"></i> Todo es salarial (sin esquema 70/30).</span>');
        }
        var share = nonSalary / total * 100;
        var html = '<div><b>Parte salarial:</b> ' + money(base) + ' (' + (100 - share).toFixed(0) + ' %)</div>' +
                   '<div><b>Parte no salarial:</b> ' + money(nonSalary) + ' (' + share.toFixed(0) + ' %)</div>';
        if (share > 40) {
            html += '<div class="text-danger mt-1"><i class="fas fa-exclamation-triangle"></i> Lo no salarial supera el 40 % de la remuneración total: el exceso cuenta para seguridad social (Ley 1393 de 2010, art. 30).</div>';
        }
        box.html(html);
    }

    // Empleado existente: el salario solo se cambia desde su historial (con fecha de vigencia).
    if ($salary.prop('readonly')) {
        $('.bootstrap-touchspin-up, .bootstrap-touchspin-down').prop('disabled', true).css('pointer-events', 'none');
    }

    // Si no se toca el salario base, sigue al total (así quien no maneja 70/30 no tiene que digitarlo dos veces).
    if ($base.val() && num($base.val()) !== num($salary.val())) { baseTouched = true; }
    $base.on('keydown touchspin.on.startspin', function () { baseTouched = true; });
    $salary.on('keyup change', function () {
        if (!baseTouched) { $base.val(num($salary.val()).toFixed(2)); }
        updateSplit();
    });
    $base.on('keyup change', updateSplit);
    updateSplit();
});
