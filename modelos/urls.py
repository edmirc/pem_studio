from django.urls import path

from . import views

app_name = 'modelos'

urlpatterns = [
    path('', views.lista, name='lista'),
    path('novo/', views.editar, name='novo'),
    path('ler-link/', views.ler_link, name='ler_link'),
    path('<int:pk>/', views.editar, name='editar'),
    path('<int:pk>/apagar/', views.apagar, name='apagar'),
    path('<int:pk>/favorito/', views.favorito, name='favorito'),
    path('<int:pk>/criar-produto/', views.criar_produto, name='criar_produto'),
    path('<int:pk>/foto/', views.foto, name='foto'),
    path('<int:pk>/foto/mini/', views.foto, {'mini': True}, name='mini'),
]
