// Direcciones de la API de Factus por ambiente (se proponen si el campo está vacío o conserva la del otro ambiente).
var DEFAULT_URLS = {sandbox: 'https://api-sandbox.factus.com.co', production: 'https://api.factus.com.co'};

$(function () {
    var $env = $('select[name="environment"]');
    var $purpose = $('select[name="purpose"]');
    var $url = $('input[name="api_url"]');

    function labels() {
        $('#lblPurpose').text($purpose.find('option:selected').text());
        $('#lblEnvironment').text($env.find('option:selected').text());
    }

    $env.on('change', function () {
        var current = ($url.val() || '').trim();
        var isDefault = !current || current === DEFAULT_URLS.sandbox || current === DEFAULT_URLS.production;
        if (isDefault) { $url.val(DEFAULT_URLS[$env.val()] || ''); }
        labels();
    });
    $purpose.on('change', labels);
    labels();
    if (!($url.val() || '').trim()) { $url.val(DEFAULT_URLS[$env.val()] || ''); }
});
