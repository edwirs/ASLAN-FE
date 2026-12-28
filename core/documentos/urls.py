from django.urls import path

from core.documentos import views

# Todos los nombres empiezan por «documentos_»: así el middleware bloquea el módulo si la empresa no lo tiene contratado.
urlpatterns = [
    path('soporte/', views.DocumentoSoporteListView.as_view(), name='documentos_soporte_list'),
    path('soporte/nuevo/', views.DocumentoSoporteFormView.as_view(), name='documentos_soporte_create'),
    path('soporte/<int:pk>/', views.DocumentoSoporteFormView.as_view(), name='documentos_soporte_update'),
    path('soporte/<int:pk>/archivo/', views.DocumentoSoporteArchivoView.as_view(), name='documentos_soporte_file'),
    path('soporte/<int:pk>/imprimir/', views.DocumentoSoporteImprimirView.as_view(), name='documentos_soporte_print'),
    path('notas-ajuste/', views.NotaAjusteListView.as_view(), name='documentos_nota_list'),
    path('notas-ajuste/nueva/', views.NotaAjusteFormView.as_view(), name='documentos_nota_create'),
    path('notas-ajuste/<int:pk>/ver/', views.NotaAjusteVerView.as_view(), name='documentos_nota_detail'),
    path('notas-ajuste/<int:pk>/archivo/', views.NotaAjusteArchivoView.as_view(), name='documentos_nota_file'),
    path('notas-ajuste/<int:pk>/imprimir/', views.NotaAjusteImprimirView.as_view(), name='documentos_nota_print'),
]
