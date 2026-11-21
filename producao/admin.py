from django.contrib import admin

from .models import (ConfigEstoque, EstoqueMinimo, FalhaImpressao, Impressao, Kit, KitPeca, MovimentoEstoque,
                     Producao)


class PlacaInline(admin.TabularInline):
    model = Impressao
    extra = 0
    fields = ('ordem', 'nome_placa', 'cor', 'impressora', 'horas', 'gramas', 'status', 'iniciado_em', 'impresso_em')


@admin.register(Producao)
class ProducaoAdmin(admin.ModelAdmin):
    list_display = ('id', 'produto', 'descricao', 'qnt', 'qnt_boas', 'status', 'criado_em', 'concluido_em')
    list_filter = ('status',)
    search_fields = ('produto__product', 'descricao')
    raw_id_fields = ('item_pedido',)
    inlines = [PlacaInline]


@admin.register(FalhaImpressao)
class FalhaAdmin(admin.ModelAdmin):
    list_display = ('data', 'placa', 'impressora', 'horas', 'gramas', 'motivo')


@admin.register(MovimentoEstoque)
class MovimentoEstoqueAdmin(admin.ModelAdmin):
    list_display = ('data', 'produto', 'tipo', 'qnt', 'observacao', 'usuario')
    list_filter = ('tipo', 'data')
    search_fields = ('produto__product', 'observacao')
    raw_id_fields = ('producao', 'venda_feira', 'venda_interna')


admin.site.register(EstoqueMinimo)
admin.site.register(ConfigEstoque)


class KitPecaInline(admin.TabularInline):
    model = KitPeca
    extra = 1


@admin.register(Kit)
class KitAdmin(admin.ModelAdmin):
    list_display = ('produto', 'embalagem', 'outros', 'minutos_montagem')
    inlines = [KitPecaInline]
