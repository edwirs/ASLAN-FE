from django.urls import path

from core.funeraria import views

# Todos los nombres empiezan por «funeraria_»: así el middleware de módulos los bloquea si la empresa no tiene el módulo.
urlpatterns = [
    path('servicios/', views.ServicioListView.as_view(), name='funeraria_servicio_list'),
    path('servicios/nuevo/', views.ServicioFormView.as_view(), name='funeraria_servicio_create'),
    path('servicios/<int:pk>/', views.ServicioFormView.as_view(), name='funeraria_servicio_update'),
    path('agenda/', views.AgendaView.as_view(), name='funeraria_agenda'),
    path('convenios/', views.ClienteListView.as_view(), name='funeraria_cliente_list'),
    path('convenios/nuevo/', views.ClienteFormView.as_view(), name='funeraria_cliente_create'),
    path('convenios/<int:pk>/', views.ClienteFormView.as_view(), name='funeraria_cliente_update'),
    path('productos/', views.ProductoView.as_view(), name='funeraria_producto_list'),
    path('salas/', views.SalaView.as_view(), name='funeraria_sala_list'),
]
