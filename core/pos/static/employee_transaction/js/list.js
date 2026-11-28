var transaction = {
    list: function () {
        $('#data').DataTable({
            autoWidth: false,
            destroy: true,
            deferRender: true,
            responsive: true,
            ajax: {
                url: pathname,
                type: 'POST',
                headers: {
                    'X-CSRFToken': csrftoken
                },
                data: {
                    action: 'search'
                },
                dataSrc: ""
            },
            columns: [
                {data: "employee"},           // empleado
                {data: "transaction_type"},   // tipo
                {data: "source"},             // origen
                {data: "amount"},             // valor
                {data: "created_at"},         // fecha
                {data: "id"}                  // botones
            ],
            columnDefs: [

                // MONTO
                {
                    targets: [3],
                    class: 'text-center',
                    render: function (data, type, row) {
                        var html = '$ ' + parseFloat(data).toLocaleString('es-CO');
                        if (type !== 'display') { return html; }
                        if (row.installment_amount) {
                            var quota = '$' + parseFloat(row.installment_amount).toLocaleString('es-CO');
                            html += '<br><small class="text-muted">' + row.installments + ' cuotas de ' + quota + '</small>';
                        }
                        // Cuánto falta por descontar (solo si ya tuvo descuentos en nómina).
                        if (row.is_paid) {
                            html += '<br><span class="badge bg-success">Pagado</span>';
                        } else if (parseFloat(row.balance) < parseFloat(data)) {
                            html += '<br><small class="text-primary">saldo $' + parseFloat(row.balance).toLocaleString('es-CO') +
                                (row.remaining_installments ? ' · faltan ' + row.remaining_installments + ' cuota(s)' : '') + '</small>';
                        }
                        return html;
                    }
                },

                // BOTONES
                {
                    targets: [-1],
                    class: 'text-center',
                    orderable: false,
                    render: function (data, type, row) {

                        var buttons = '';

                        buttons += '<a href="'+ pathname +'/update/'+ row.id +'/" class="btn btn-warning btn-sm" title="Editar"><i class="fas fa-edit"></i></a> ';

                        buttons += '<a href="'+ pathname +'/delete/'+ row.id +'/" class="btn btn-danger btn-sm" title="Eliminar"><i class="fas fa-trash"></i></a> ';

                        buttons += '<button data-id="'+row.id+'" class="btn btn-secondary btn-sm btn-print"><i class="fas fa-print"></i></button>';

                        return buttons;
                    }
                }
            ],
            rowCallback: function (row, data) {

            },
            initComplete: function () {
                enable_tooltip();
            }
        });

        $('#data thead th').css('background-color', '#ffffff');
    }
};

$(function () {
    transaction.list();

    $('#data tbody').on('click', '.btn-print', function(){

        let id = $(this).data('id');

        let iframe = document.createElement('iframe');
        iframe.style.display = 'none';
        document.body.appendChild(iframe);

        iframe.src = pathname + '/print/transaction/' + id + '/';

        iframe.onload = function(){
            iframe.contentWindow.focus();
            iframe.contentWindow.print();

            iframe.contentWindow.onafterprint = function(){
                iframe.remove();
            };
        };

    });
});