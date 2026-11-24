"""Relatório de impressão: o que foi impresso na semana / mês e quanto custou."""
import csv
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.db.models import F, Sum
from django.http import HttpResponse
from django.shortcuts import render
from django.utils import timezone

from encomendas.calc import custo_kg_medio
from encomendas.models import Configuracao, Impressora
from financas.models import CompraFilamento, CompraInsumo
from vendas.models import Precificacao

from .models import FalhaImpressao, Impressao, Producao, StatusImpressao as S, StatusProducao as P

ZERO = Decimal('0')
CENT = Decimal('0.01')
MESES = ['janeiro', 'fevereiro', 'março', 'abril', 'maio', 'junho', 'julho', 'agosto', 'setembro', 'outubro',
         'novembro', 'dezembro']
DIAS = ['seg', 'ter', 'qua', 'qui', 'sex', 'sáb', 'dom']


def _data(txt, padrao):
    try:
        return date.fromisoformat(txt)
    except (TypeError, ValueError):
        return padrao


def periodo(request):
    """(início, fim, tipo, título, anterior, próximo) do período pedido. Semana começa na segunda."""
    hoje = timezone.localdate()
    tipo = request.GET.get('periodo', 'semana')
    ref = _data(request.GET.get('data'), hoje)
    if tipo == 'mes':
        ini = ref.replace(day=1)
        fim = (ini + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        titulo = f'{MESES[ini.month - 1].capitalize()} de {ini.year}'
        ant, prox = ini - timedelta(days=1), fim + timedelta(days=1)
    elif tipo == 'personalizado':
        ini = _data(request.GET.get('de'), hoje.replace(day=1))
        fim = _data(request.GET.get('ate'), hoje)
        if fim < ini:
            ini, fim = fim, ini
        titulo = f'{ini:%d/%m/%Y} a {fim:%d/%m/%Y}'
        ant = prox = None
    else:
        tipo = 'semana'
        ini = ref - timedelta(days=ref.weekday())
        fim = ini + timedelta(days=6)
        titulo = f'Semana de {ini:%d/%m} a {fim:%d/%m/%Y}'
        ant, prox = ini - timedelta(days=7), ini + timedelta(days=7)
    if prox and prox > hoje:
        prox = None
    return ini, fim, tipo, titulo, ant, prox


def montar(ini, fim):
    cfg = Configuracao.atual()
    kg = custo_kg_medio() or ZERO
    imps = {i.pk: i for i in Impressora.objects.all()}

    placas = list(Impressao.objects.filter(status=S.IMPRESSO, impresso_em__date__gte=ini, impresso_em__date__lte=fim)
                  .select_related('producao__produto__category', 'producao__item_pedido__pedido', 'impressora')
                  .order_by('impresso_em'))
    falhas = list(FalhaImpressao.objects.filter(data__date__gte=ini, data__date__lte=fim)
                  .select_related('placa__producao__produto', 'impressora').order_by('data'))
    prontas = list(Producao.objects.filter(status=P.PRONTA, concluido_em__date__gte=ini, concluido_em__date__lte=fim)
                   .select_related('produto__category', 'item_pedido__pedido__cliente').prefetch_related('placas__impressora'))

    def custo_maquina(imp_id, horas):
        imp = imps.get(imp_id)
        return (Decimal(horas) * (imp.custo_hora if imp else Decimal('2'))).quantize(CENT)

    def energia(imp_id, horas):
        imp = imps.get(imp_id)
        w = imp.potencia_media_w if imp else 150
        return (Decimal(horas) * Decimal(w) / 1000 * cfg.preco_kwh).quantize(CENT)

    def filamento(gramas):
        return (Decimal(gramas or 0) * kg / 1000).quantize(CENT)

    # --- por impressora ---------------------------------------------------
    dias_periodo = (fim - ini).days + 1
    por_imp = {}
    for i in imps.values():
        por_imp[i.pk] = {'imp': i, 'placas': 0, 'horas': ZERO, 'gramas': ZERO, 'falhas': 0, 'horas_falha': ZERO,
                         'gramas_falha': ZERO}
    sem = {'imp': None, 'placas': 0, 'horas': ZERO, 'gramas': ZERO, 'falhas': 0, 'horas_falha': ZERO, 'gramas_falha': ZERO}
    for pl in placas:
        d = por_imp.get(pl.impressora_id, sem)
        d['placas'] += 1
        d['horas'] += pl.horas or 0
        d['gramas'] += pl.gramas or 0
    for f in falhas:
        d = por_imp.get(f.impressora_id, sem)
        d['falhas'] += 1
        d['horas_falha'] += f.horas or 0
        d['gramas_falha'] += f.gramas or 0
    linhas_imp = []
    for pk, d in list(por_imp.items()) + ([(None, sem)] if sem['placas'] or sem['falhas'] else []):
        if not d['placas'] and not d['falhas'] and not (d['imp'] and d['imp'].ativa):
            continue
        horas_tot = d['horas'] + d['horas_falha']
        d['ocupacao'] = int(round(float(horas_tot) / (dias_periodo * 24) * 100)) if dias_periodo else 0
        d['custo_maquina'] = custo_maquina(pk, horas_tot)
        d['energia'] = energia(pk, horas_tot)
        d['custo_filamento'] = filamento(d['gramas'] + d['gramas_falha'])
        d['custo'] = d['custo_maquina'] + d['custo_filamento']
        linhas_imp.append(d)
    linhas_imp.sort(key=lambda d: (-(d['horas'] + d['horas_falha']), str(d['imp'] or 'zzz')))

    # --- totais -------------------------------------------------------------
    horas_ok = sum((pl.horas or 0) for pl in placas)
    gramas_ok = sum((pl.gramas or 0) for pl in placas)
    horas_f = sum((f.horas or 0) for f in falhas)
    gramas_f = sum((f.gramas or 0) for f in falhas)
    custo_maq_ok = sum((custo_maquina(pl.impressora_id, pl.horas or 0) for pl in placas), ZERO)
    custo_maq_f = sum((custo_maquina(f.impressora_id, f.horas or 0) for f in falhas), ZERO)
    energia_tot = sum((energia(pl.impressora_id, pl.horas or 0) for pl in placas), ZERO) + \
        sum((energia(f.impressora_id, f.horas or 0) for f in falhas), ZERO)
    t = {
        'placas': len(placas), 'falhas': len(falhas), 'horas': horas_ok, 'horas_falha': horas_f,
        'gramas': gramas_ok, 'gramas_falha': gramas_f,
        'pecas': sum((pr.qnt_boas or 0) for pr in prontas), 'perdidas': sum(pr.perdidas for pr in prontas),
        'producoes': len(prontas),
        'filamento': filamento(gramas_ok), 'filamento_falha': filamento(gramas_f),
        'maquina': custo_maq_ok, 'maquina_falha': custo_maq_f, 'energia': energia_tot,
        'kg': kg, 'preco_kwh': cfg.preco_kwh,
    }
    t['custo'] = t['filamento'] + t['maquina']
    t['custo_falhas'] = t['filamento_falha'] + t['maquina_falha']
    t['custo_total'] = t['custo'] + t['custo_falhas']
    t['taxa_falha'] = int(round(len(falhas) * 100 / (len(falhas) + len(placas)))) if (falhas or placas) else 0
    t['custo_peca'] = (t['custo_total'] / t['pecas']).quantize(CENT) if t['pecas'] else None

    # --- dinheiro que saiu: compras no período --------------------------------
    cf = CompraFilamento.objects.filter(date__gte=ini, date__lte=fim)
    ci = CompraInsumo.objects.filter(date__gte=ini, date__lte=fim)
    compras = {
        'filamento': cf.aggregate(v=Sum('valor'))['v'] or ZERO,
        'filamento_kg': (Decimal(cf.aggregate(g=Sum(F('qnt') * F('peso')))['g'] or 0) / 1000).quantize(Decimal('0.1')),
        'insumos': ci.aggregate(v=Sum('valor'))['v'] or ZERO,
        'n_filamento': cf.count(), 'n_insumos': ci.count(),
    }
    compras['total'] = compras['filamento'] + compras['insumos']

    # --- por produto (produções concluídas) ---------------------------------
    precos = {p.product_id: (p.vanda or p.sugerido) for p in Precificacao.objects.all()}
    por_prod = {}
    for pr in prontas:
        chave = pr.produto_id or f'item-{pr.item_pedido_id}-{pr.descricao}'
        d = por_prod.setdefault(chave, {'pr': pr, 'nome': pr.nome, 'produto': pr.produto, 'pecas': 0, 'perdidas': 0,
                                        'placas': 0, 'horas': ZERO, 'gramas': ZERO, 'custo': ZERO,
                                        'destino': set()})
        d['pecas'] += pr.qnt_boas or 0
        d['perdidas'] += pr.perdidas
        for pl in pr.placas_ativas():
            d['placas'] += 1
            d['horas'] += pl.horas or 0
            d['gramas'] += pl.gramas or 0
            d['custo'] += custo_maquina(pl.impressora_id, pl.horas or 0) + filamento(pl.gramas)
        d['destino'].add(pr.pedido.numero if pr.pedido else 'Estoque')
    linhas_prod = []
    for d in por_prod.values():
        d['custo_peca'] = (d['custo'] / d['pecas']).quantize(CENT) if d['pecas'] else None
        d['preco'] = precos.get(d['produto'].pk) if d['produto'] else None
        d['destino'] = ', '.join(sorted(d['destino'], key=lambda x: (x != 'Estoque', x)))
        linhas_prod.append(d)
    linhas_prod.sort(key=lambda d: -d['pecas'])

    # --- horas por dia (gráfico) --------------------------------------------
    horas_dia = defaultdict(float)
    for pl in placas:
        horas_dia[timezone.localtime(pl.impresso_em).date()] += float(pl.horas or 0)
    dias, valores = [], []
    if dias_periodo <= 62:
        for n in range(dias_periodo):
            dia = ini + timedelta(days=n)
            dias.append(f'{DIAS[dia.weekday()]} {dia:%d}' if dias_periodo <= 7 else f'{dia:%d/%m}')
            valores.append(round(horas_dia.get(dia, 0), 1))
    grafico = {'rotulos': dias, 'valores': valores}

    return {'placas': placas, 'falhas': falhas, 'prontas': prontas, 'por_impressora': linhas_imp,
            'por_produto': linhas_prod, 't': t, 'compras': compras, 'grafico': grafico}


@login_required
def relatorio(request):
    ini, fim, tipo, titulo, ant, prox = periodo(request)
    dados = montar(ini, fim)
    if request.GET.get('formato') == 'csv':
        resp = HttpResponse(content_type='text/csv; charset=utf-8')
        resp['Content-Disposition'] = f'attachment; filename="impressoes-{ini:%Y%m%d}-{fim:%Y%m%d}.csv"'
        resp.write('﻿')
        w = csv.writer(resp, delimiter=';')
        w.writerow(['Data', 'Situação', 'Produção', 'Peça', 'Placa', 'Cor', 'Impressora', 'Horas', 'Gramas', 'Destino'])
        for pl in dados['placas']:
            pr = pl.producao
            w.writerow([timezone.localtime(pl.impresso_em).strftime('%d/%m/%Y %H:%M'), 'Impressa', pr.numero, pr.nome,
                        pl.nome_placa, pl.cor, pl.impressora or '', str(pl.horas).replace('.', ','),
                        str(pl.gramas or '').replace('.', ','), pr.pedido.numero if pr.pedido else 'Estoque'])
        for f in dados['falhas']:
            pr = f.placa.producao
            w.writerow([timezone.localtime(f.data).strftime('%d/%m/%Y %H:%M'), 'Falhou' + (f': {f.motivo}' if f.motivo else ''),
                        pr.numero, pr.nome, f.placa.nome_placa, f.placa.cor, f.impressora or '',
                        str(f.horas).replace('.', ','), str(f.gramas or '').replace('.', ','), ''])
        return resp
    params = request.GET.copy()
    params['formato'] = 'csv'
    return render(request, 'producao/relatorio.html', {
        'menu': 'rel_impressao', 'ini': ini, 'fim': fim, 'tipo': tipo, 'titulo': titulo,
        'anterior': ant, 'proximo': prox, 'csv': params.urlencode(), **dados,
    })
