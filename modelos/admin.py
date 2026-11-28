from django.contrib import admin

from .models import CategoriaModelo, Modelo3D


@admin.register(Modelo3D)
class Modelo3DAdmin(admin.ModelAdmin):
    list_display = ('nome', 'categoria', 'fonte', 'licenca', 'produto', 'favorito')
    list_filter = ('categoria', 'fonte', 'licenca', 'favorito')
    search_fields = ('nome', 'autor', 'link', 'observacao')


admin.site.register(CategoriaModelo)
