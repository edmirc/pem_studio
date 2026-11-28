import json
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Prefetch, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from cadastro.models import Category, Product
from encomendas.calc import campos_precificacao, dados_calculadora
from encomendas.models import ETAPAS, Impressora, ItemPedido
from painel.produtos import fatiador_da_impressora, links_arquivo
from painel.utils import destino_seguro
from vendas.models import Precificacao

from . import servicos
from .models import (ConfigEstoque, EstoqueMinimo, FalhaImpressao, Impressao, Kit, MovimentoEstoque, Producao,
                     StatusImpressao as S, StatusProducao as P, TipoMovimento, no_periodo)
from .servicos import CATEGORIA_GENERICA, ErroProducao


def _int(v, padrao=None):
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return padrao


def _num(v):
    try:
        return Decimal(str(v if v not in (None, '') else 0).replace(',', '.'))
    except InvalidOperation:
        return Decimal('0')


def _produtos_estoque():
    """Produtos com estoque próprio (kits e genéricos de encomenda ficam de fora)."""
    return (Product.objects.exclude(category__category=CATEGORIA_GENERICA).filter(kit__isnull=True)
            .select_related('category'))


def _usuario(request):
    return request.user.get_full_name() or request.user.username


# ---------------------------------------------------------------------------
# Painel das impressoras
# ---------------------------------------------------------------------------
def _producoes_ativas():
    return list(Producao.objects.filter(status__in=[P.PRODUZINDO, P.MONTAGEM])
                .select_related('produto__category', 'item_pedido__pedido__cliente')
                .prefetch_related(Prefetch('placas', queryset=Impressao.objects.select_related('impressora')
                                           .order_by('ordem', 'id'))))


@login_required
def painel(request):
    producoes = _producoes_ativas()
    placas = [pl for pr in producoes for pl in pr.placas.all()]
    impressoras = list(Impressora.objects.filter(ativa=True))
    ids = {i.pk for i in impressoras}
    fila = [pl for pl in placas if pl.status == S.FILA]
    for i in impressoras:
        i.atual = next((pl for pl in placas if pl.status == S.IMPRIMINDO and pl.impressora_id == i.pk), None)
        i.proximas = [pl for pl in fila if pl.impressora_id == i.pk]
    soltas = [pl for pl in placas if pl.status == S.IMPRIMINDO and pl.impressora_id not in ids]

    hoje = timezone.localdate()
    inicio_mes = hoje.replace(day=1)
    prontas = Producao.objects.filter(status=P.PRONTA, **no_periodo('concluido_em', inicio_mes))
    falhas = FalhaImpressao.objects.filter(**no_periodo('data', inicio_mes))
    horas_ok = Impressao.objects.filter(status=S.IMPRESSO, **no_periodo('impresso_em', inicio_mes)).aggregate(t=Sum('horas'))['t'] or 0
    f = falhas.aggregate(h=Sum('horas'), g=Sum('gramas'))
    recentes = (Producao.objects.filter(status__in=[P.PRONTA, P.CANCELADA])
                .select_related('produto__category', 'item_pedido__pedido')
                .prefetch_related('placas__impressora').order_by('-concluido_em', '-id')[:15])
    return render(request, 'producao/painel.html', {
        'menu': 'producao',
        'impressoras': impressoras, 'soltas': soltas, 'fila': fila,
        'produzindo': [pr for pr in producoes if pr.status == P.PRODUZINDO],
        'acabamento': [pr for pr in producoes if pr.status == P.MONTAGEM],
        'recentes': recentes,
        'k': {'prontas': prontas.aggregate(t=Sum('qnt_boas'))['t'] or 0,
              'perdidas': sum(p.perdidas for p in prontas),
              'falhas': falhas.count(), 'gramas_perdidas': f['g'] or 0,
              'horas': horas_ok + (f['h'] or 0),
              'imprimindo': sum(1 for pl in placas if pl.status == S.IMPRIMINDO)},
        'precisa': servicos.precisa_imprimir(limite=8),
        'livres': [i for i in impressoras if not i.atual],
        'hoje_ymd': timezone.localtime().strftime('%Y%m%d'),
    })


def _voltar(request):
    return redirect(destino_seguro(request.POST.get('voltar')) or 'producao:painel')


@login_required
@require_POST
def acao_placa(request, pk, acao):
    placa = get_object_or_404(Impressao.objects.select_related('producao__produto__category', 'impressora'), pk=pk)
    try:
        if acao == 'iniciar':
            impressora = Impressora.objects.filter(pk=_int(request.POST.get('impressora'))).first()
            servicos.iniciar(placa, impressora)
            messages.success(request, f'{placa.nome} imprimindo na {placa.impressora}.')
        elif acao == 'impresso':
            servicos.marcar_impresso(placa)
            prod = Producao.objects.get(pk=placa.producao_id)
            if prod.status == P.MONTAGEM:
                messages.success(request, f'Todas as placas de {prod.nome} impressas. Falta o acabamento.')
            else:
                messages.success(request, f'{placa.nome}: impressa. {prod.resumo_placas}.')
        elif acao == 'falhou':
            reimprimir = bool(request.POST.get('reimprimir'))
            servicos.falhou(placa, (request.POST.get('motivo') or '').strip(), reimprimir)
            messages.warning(request, f'Falha registrada. {placa.nome} ' + ('voltou para a fila.' if reimprimir else 'ficou parada.'))
        elif acao == 'cancelar':
            servicos.cancelar_placa(placa)
            messages.info(request, f'{placa.nome} tirada da produção.')
        elif acao == 'voltar':
            servicos.voltar_placa(placa)
            messages.info(request, f'{placa.nome} voltou para "{placa.get_status_display()}".')
    except ErroProducao as e:
        messages.error(request, str(e))
    return _voltar(request)


@login_required
@require_POST
def acao(request, pk, acao):
    prod = get_object_or_404(Producao.objects.select_related('produto__category', 'item_pedido__pedido'), pk=pk)
    try:
        if acao == 'pronta':
            boas = _int(request.POST.get('boas'), prod.qnt)
            servicos.concluir(prod, boas, usuario=_usuario(request))
            if prod.vai_para_estoque and boas:
                messages.success(request, f'{boas} × {prod.nome} entrou no estoque.')
            else:
                messages.success(request, f'{prod.nome}: pronta.')
        elif acao == 'repetir':
            nova = servicos.repetir(prod)
            messages.success(request, f'{nova.nome} na fila de novo ({len(nova.placas_ativas())} placa(s)).')
        elif acao == 'cancelar':
            servicos.cancelar_producao(prod)
            messages.info(request, f'Produção de {prod.nome} cancelada.')
        elif acao == 'voltar':
            servicos.voltar_producao(prod)
            messages.info(request, f'{prod.nome} voltou para "{prod.get_status_display()}".')
    except ErroProducao as e:
        messages.error(request, str(e))
    return _voltar(request)


# ---------------------------------------------------------------------------
# Placas no formulário (nova impressão e alterar)
# ---------------------------------------------------------------------------
def _ler_placas(request):
    """Lê as linhas de placas do formulário. Devolve {id: dados} das existentes e a lista das novas."""
    imps = {i.pk: i for i in Impressora.objects.all()}
    campos = ['placa_id', 'placa_nome', 'placa_cor', 'placa_impressora', 'placa_h', 'placa_min', 'placa_g', 'placa_remover']
    colunas = [request.POST.getlist(c) for c in campos]
    existentes, novas = {}, []
    for pid, nome, cor, imp, h, mi, g, rem in zip(*colunas):
        horas = (_num(h) + _num(mi) / 60).quantize(Decimal('0.01'))
        d = {'nome_placa': nome.strip(), 'cor': cor.strip(), 'impressora': imps.get(_int(imp)),
             'horas': horas, 'gramas': _num(g) or None, 'remover': rem == '1'}
        if _int(pid):
            existentes[_int(pid)] = d
        elif not d['remover']:
            novas.append(d)
    return existentes, novas


def _placa_json(d, pk=None):
    horas = Decimal(str(d.get('horas') or 0))
    minutos = int(round(horas * 60))
    imp = d.get('impressora')
    return {'id': pk, 'nome': d.get('nome_placa') or '', 'cor': d.get('cor') or '',
            'impressora': (imp.pk if hasattr(imp, 'pk') else imp) or '', 'h': minutos // 60, 'min': minutos % 60,
            'g': str(d['gramas']) if d.get('gramas') not in (None, '') else ''}


def _impressoras_json():
    ocupadas = {pl.impressora_id: pl.nome for pl in Impressao.objects.filter(status=S.IMPRIMINDO)
                .select_related('producao__produto')}
    return [{'id': i.pk, 'nome': i.nome, 'fatiador': fatiador_da_impressora(i), 'ocupada': ocupadas.get(i.pk, '')}
            for i in Impressora.objects.filter(ativa=True)]


def _historico_json(produto_ids):
    """{produto_id: [{id, rotulo, qnt, placas, calculo}]} das últimas produções de cada produto."""
    r = {}
    qs = (Producao.objects.filter(produto_id__in=produto_ids).exclude(status=P.CANCELADA)
          .prefetch_related('placas__impressora').order_by('-id'))
    for pr in qs:
        lista = r.setdefault(str(pr.produto_id), [])
        if len(lista) >= 8:
            continue
        ativas = pr.placas_ativas()
        maquinas = ', '.join(dict.fromkeys(str(p.impressora) for p in ativas if p.impressora_id)) or 'sem impressora'
        lista.append({'id': pr.pk, 'qnt': pr.qnt, 'calculo': pr.calculo,
                      'rotulo': f'{pr.criado_em:%d/%m/%y} · {pr.qnt} peça{"s" if pr.qnt != 1 else ""} · '
                                f'{len(ativas)} placa{"s" if len(ativas) != 1 else ""} ({maquinas}) · {pr.tempo_texto or "sem tempo"}',
                      'placas': [_placa_json(d) for d in servicos.placas_de(pr)]})
    return r


# ---------------------------------------------------------------------------
# Nova impressão (produto + placas + preço, numa página só)
# ---------------------------------------------------------------------------
def _itens_abertos():
    itens = (ItemPedido.objects.filter(pedido__status__in=ETAPAS).exclude(produto__kit__isnull=False)
             .select_related('pedido__cliente', 'produto').prefetch_related('producoes__placas').order_by('pedido__prazo', 'id'))
    return [{'item': it, 'falta': servicos.andamento_item(it)['falta']} for it in itens]


@login_required
def nova(request):
    produtos = list(_produtos_estoque().order_by('product'))
    precos = {p.product_id: p for p in Precificacao.objects.all()}
    saldos = servicos.saldos()
    itens = _itens_abertos()

    if request.method == 'POST':
        r = _salvar_nova(request)
        if r:
            return r

    # pré-preenchimento: ?produto=  ?item=  ?de=<produção>
    inicial = {'produto': '', 'item': '', 'qnt': 1, 'placas': [_placa_json({})], 'calculo': None, 'origem': ''}
    if request.method == 'POST':
        existentes, novas = _ler_placas(request)
        inicial.update(produto=request.POST.get('produto', ''), item=request.POST.get('item', ''),
                       qnt=request.POST.get('qnt', 1), placas=[_placa_json(d) for d in novas] or inicial['placas'])
        try:
            inicial['calculo'] = json.loads(request.POST.get('calculo') or 'null')
        except ValueError:
            pass
    elif request.GET.get('de'):
        base = Producao.objects.filter(pk=_int(request.GET['de'])).prefetch_related('placas__impressora').first()
        if base:
            inicial.update(produto=base.produto_id or '', item=base.item_pedido_id or '', qnt=base.qnt,
                           placas=[_placa_json(d) for d in servicos.placas_de(base)], calculo=base.calculo,
                           origem=f'Placas copiadas da {base.numero}.')
    elif request.GET.get('item'):
        it = ItemPedido.objects.filter(pk=_int(request.GET['item'])).select_related('produto').first()
        if it:
            falta = next((x['falta'] for x in itens if x['item'].pk == it.pk), it.qnt) or it.qnt
            placas, calc, origem = servicos.sugestao_item(it, falta)
            inicial.update(item=it.pk, produto=it.produto_id or '', qnt=falta,
                           placas=[_placa_json(d) for d in placas], calculo=calc, origem=f'Sugestão: {origem}.')
    elif request.GET.get('produto'):
        pid = _int(request.GET['produto'])
        inicial.update(produto=pid or '', qnt=_int(request.GET.get('qnt'), 1) or 1)

    info = {str(p.pk): {
        'nome': p.product, 'estoque': saldos.get(p.pk, 0),
        'custo': str(precos[p.pk].custo) if p.pk in precos and precos[p.pk].custo is not None else None,
        'venda': str(precos[p.pk].vanda or precos[p.pk].sugerido or '') if p.pk in precos else None,
        'mini': p.url_mini if (p.miniatura or p.imagem) else '',
        'arquivo': links_arquivo(p.arquivo),
    } for p in produtos}
    info_itens = {str(x['item'].pk): {'produto': x['item'].produto_id, 'nome': x['item'].nome, 'falta': x['falta']}
                  for x in itens}
    sugestoes_itens = {}
    for x in itens:
        placas, calc, origem = servicos.sugestao_item(x['item'], x['falta'])
        sugestoes_itens[str(x['item'].pk)] = {'placas': [_placa_json(d) for d in placas], 'calculo': calc,
                                              'origem': f'Sugestão: {origem}.'}
    return render(request, 'producao/nova.html', {
        'menu': 'producao', 'produtos': produtos, 'categorias': Category.objects.exclude(category=CATEGORIA_GENERICA),
        'itens': itens, 'inicial': inicial, 'dados': dados_calculadora(), 'info': info, 'info_itens': info_itens,
        'sugestoes_itens': sugestoes_itens, 'historico': _historico_json([p.pk for p in produtos]),
        'impressoras': _impressoras_json(),
        'post': request.POST if request.method == 'POST' else {},
    })


def _salvar_nova(request):
    """Cria a produção. Devolve o redirect, ou None se houver erro (a página é mostrada de novo)."""
    try:
        calc = json.loads(request.POST.get('calculo') or '{}')
        assert isinstance(calc, dict)
    except (ValueError, AssertionError):
        calc = {}
    item = ItemPedido.objects.filter(pk=_int(request.POST.get('item'))).select_related('produto', 'pedido').first()
    produto = Product.objects.filter(pk=_int(request.POST.get('produto'))).first()
    novo_nome = (request.POST.get('novo_produto') or '').strip()
    cat = None
    if request.POST.get('modo_produto') == 'novo':
        if not novo_nome:
            messages.error(request, 'Digite o nome do produto novo.')
            return None
        existente = Product.objects.filter(product__iexact=novo_nome).first()
        if existente:
            produto = existente
            messages.info(request, f'O produto "{existente}" já existia e foi usado.')
        else:
            cat = Category.objects.filter(pk=_int(request.POST.get('nova_categoria'))).first()
            if not cat:
                messages.error(request, 'Escolha a categoria do produto novo.')
                return None
            produto = None
    if not produto and not cat and not item:
        messages.error(request, 'Escolha o produto (ou o item de um pedido) que vai imprimir.')
        return None
    kit_escolhido = produto or (item.produto if item and item.produto_id else None)
    if kit_escolhido and Kit.objects.filter(produto=kit_escolhido).exists():
        messages.error(request, f'"{kit_escolhido}" é um kit: imprima as peças dele separadamente.')
        return None
    _, placas = _ler_placas(request)
    if not placas:
        messages.error(request, 'Coloque pelo menos uma placa.')
        return None
    qnt = max(1, _int(request.POST.get('qnt'), 1) or 1)
    obs = (request.POST.get('observacao') or '').strip()[:300]

    with transaction.atomic():
        if cat:
            produto = Product.objects.create(product=novo_nome[:200], category=cat)
            messages.success(request, f'Produto "{produto}" cadastrado.')
        if not produto and item and item.produto_id:
            produto = item.produto
        prod = servicos.criar_producao(placas, produto=produto, item=item, descricao=item.nome if item else '',
                                       qnt=qnt, calculo=calc or None, observacao=obs)
        if request.POST.get('salvar_preco') and produto and calc.get('custo_peca'):
            try:
                campos = campos_precificacao(calc)
                pr = Precificacao.objects.filter(product=produto).first() or Precificacao(product=produto)
                for k, v in campos.items():
                    setattr(pr, k, v)
                pr.save()
                messages.success(request, f'Preço de "{produto}" salvo: custo {pr.custo} · venda {pr.vanda}.')
            except (KeyError, TypeError, InvalidOperation):
                messages.warning(request, 'Não deu para salvar o preço (cálculo incompleto).')

    n = len(placas)
    if request.POST.get('comecar'):
        comecou, usadas = [], set()
        for pl in prod.placas.select_related('impressora').order_by('ordem', 'id'):
            if pl.impressora_id and pl.impressora_id not in usadas and not servicos.ocupada(pl.impressora):
                try:
                    servicos.iniciar(pl)
                    comecou.append(str(pl.impressora))
                    usadas.add(pl.impressora_id)
                except ErroProducao:
                    pass
        resto = n - len(comecou)
        if comecou:
            messages.success(request, f'{prod.nome}: imprimindo na {", ".join(comecou)}.'
                             + (f' {resto} placa{"s" if resto != 1 else ""} na fila.' if resto else ''))
        else:
            messages.warning(request, f'{prod.nome} na fila: as impressoras escolhidas estão ocupadas ou sem impressora.')
    else:
        messages.success(request, f'{prod.nome} na fila ({n} placa{"s" if n != 1 else ""}).')
    return redirect('producao:painel')


# ---------------------------------------------------------------------------
# Alterar uma produção (placas na fila)
# ---------------------------------------------------------------------------
@login_required
def alterar(request, pk):
    prod = get_object_or_404(Producao.objects.select_related('produto__category', 'item_pedido__pedido__cliente'), pk=pk)
    if request.method == 'POST':
        existentes, novas = _ler_placas(request)
        try:
            servicos.editar_producao(prod, qnt=_int(request.POST.get('qnt'), prod.qnt),
                                     observacao=(request.POST.get('observacao') or '').strip(),
                                     placas=existentes, novas=novas)
            messages.success(request, f'Produção de {prod.nome} alterada.')
            return _voltar(request)
        except ErroProducao as e:
            messages.error(request, str(e))
    placas = list(prod.placas.select_related('impressora').order_by('ordem', 'id'))
    editaveis = [p for p in placas if p.editavel]
    travadas = [p for p in placas if not p.editavel and p.status != S.CANCELADA]
    return render(request, 'producao/alterar.html', {
        'menu': 'producao', 'prod': prod, 'travadas': travadas,
        'placas_json': [_placa_json({'nome_placa': p.nome_placa, 'cor': p.cor, 'impressora': p.impressora,
                                     'horas': p.horas, 'gramas': p.gramas}, p.pk) for p in editaveis],
        'impressoras': _impressoras_json(),
        'pode': prod.status in (P.PRODUZINDO, P.MONTAGEM),
        'voltar': destino_seguro(request.GET.get('voltar') or request.POST.get('voltar')) or '',
    })


# ---------------------------------------------------------------------------
# Estoque
# ---------------------------------------------------------------------------
@login_required
def estoque(request):
    s, r, p, m = servicos.saldos(), servicos.reservados(), servicos.em_producao(), servicos.minimos()
    precos = {x.product_id: x for x in Precificacao.objects.all()}
    q = request.GET.get('q', '').strip()
    cat = _int(request.GET.get('categoria'))
    filtro = request.GET.get('filtro', '')
    qs = _produtos_estoque().order_by('product')
    if q:
        qs = qs.filter(product__icontains=q)
    if cat:
        qs = qs.filter(category_id=cat)
    linhas, total_pecas, valor_venda, valor_custo, abaixo, negativos = [], 0, Decimal('0'), Decimal('0'), 0, 0
    for prod in qs:
        saldo, res, prod_n, minimo = s.get(prod.pk, 0), r.get(prod.pk, 0), p.get(prod.pk, 0), m.get(prod.pk, 0)
        disp = saldo - res
        pr = precos.get(prod.pk)
        venda = (pr.vanda or pr.sugerido) if pr else None
        situacao = 'negativo' if saldo < 0 else 'abaixo' if minimo and disp < minimo else 'zerado' if saldo == 0 else 'ok'
        l = {'p': prod, 'saldo': saldo, 'reservado': res, 'disponivel': disp, 'producao': prod_n, 'minimo': minimo,
             'venda': venda, 'situacao': situacao, 'sugestao': max(0, minimo - disp - prod_n) if minimo else 0}
        if saldo > 0:
            total_pecas += saldo
            valor_venda += (venda or 0) * saldo
            valor_custo += ((pr.custo if pr else None) or 0) * saldo
        abaixo += situacao == 'abaixo'
        negativos += situacao == 'negativo'
        if filtro == 'com' and saldo <= 0:
            continue
        if filtro == 'abaixo' and situacao not in ('abaixo', 'negativo'):
            continue
        if filtro == 'zerado' and saldo != 0:
            continue
        linhas.append(l)
    if filtro == 'abaixo':
        linhas.sort(key=lambda x: (x['disponivel'] - x['minimo']))
    return render(request, 'producao/estoque.html', {
        'menu': 'estoque', 'linhas': linhas, 'q': q, 'cat': cat, 'filtro': filtro,
        'categorias': Category.objects.exclude(category=CATEGORIA_GENERICA),
        'k': {'pecas': total_pecas, 'venda': valor_venda, 'custo': valor_custo, 'abaixo': abaixo, 'negativos': negativos,
              'producao': sum(p.values())},
        'inicio': ConfigEstoque.atual().inicio,
    })


@login_required
def produto(request, pk):
    prod = get_object_or_404(Product.objects.select_related('category'), pk=pk)
    kit = Kit.objects.filter(produto=prod).first()
    if kit:
        return redirect('producao:kit', pk=kit.pk)
    if request.method == 'POST':
        op = request.POST.get('op')
        try:
            if op == 'ajuste':
                servicos.ajustar(prod, request.POST.get('tipo'), _int(request.POST.get('qnt'), 0),
                                 (request.POST.get('observacao') or '').strip(), _usuario(request))
                messages.success(request, 'Estoque ajustado.')
            elif op == 'contagem':
                contado = _int(request.POST.get('contado'))
                if contado is None or contado < 0:
                    raise ErroProducao('Informe quantas peças você contou.')
                dif = servicos.definir_contagem(prod, contado, _usuario(request))
                messages.success(request, f'Estoque acertado para {contado}' + (f' ({dif:+d}).' if dif else ' (já estava certo).'))
            elif op == 'minimo':
                minimo = max(0, _int(request.POST.get('minimo'), 0) or 0)
                EstoqueMinimo.objects.update_or_create(produto=prod, defaults={'minimo': minimo})
                messages.success(request, f'Estoque mínimo: {minimo}.')
            elif op == 'apagar':
                mv = get_object_or_404(MovimentoEstoque, pk=_int(request.POST.get('mov')), produto=prod)
                if mv.automatico:
                    raise ErroProducao('Este lançamento é automático: corrija a venda ou a impressão de origem.')
                mv.delete()
                messages.info(request, 'Lançamento apagado.')
        except ErroProducao as e:
            messages.error(request, str(e))
        return redirect('producao:produto', pk=pk)

    movs = list(MovimentoEstoque.objects.filter(produto=prod).select_related('producao', 'venda_feira__nomeFeira')
                .order_by('data', 'id'))
    acumulado = 0
    for mv in movs:
        acumulado += mv.qnt
        mv.saldo_apos = acumulado
    movs.reverse()
    pagina = Paginator(movs, 50).get_page(request.GET.get('pagina'))
    saldo = acumulado
    reservado = servicos.reservados().get(prod.pk, 0)
    minimo = servicos.minimos().get(prod.pk, 0)
    pr = Precificacao.objects.filter(product=prod).first()
    hoje = timezone.localdate()
    vendidos_90 = -(MovimentoEstoque.objects.filter(produto=prod, tipo__in=[TipoMovimento.VENDA_FEIRA, TipoMovimento.VENDA_DIRETA],
                                                    data__gte=hoje - timedelta(days=90)).aggregate(t=Sum('qnt'))['t'] or 0)
    return render(request, 'producao/produto.html', {
        'menu': 'estoque', 'prod': prod, 'pagina': pagina, 'saldo': saldo, 'reservado': reservado,
        'disponivel': saldo - reservado, 'minimo': minimo, 'pr': pr, 'vendidos_90': vendidos_90,
        'andamento': Producao.objects.filter(produto=prod, status__in=[P.PRODUZINDO, P.MONTAGEM])
                     .prefetch_related('placas'),
        'reservas': ItemPedido.objects.filter(produto=prod, pedido__status__in=ETAPAS).select_related('pedido__cliente'),
        'tipos_ajuste': [(TipoMovimento.ENTRADA, 'Entrada (+)'), (TipoMovimento.SAIDA, 'Saída (−)'),
                         (TipoMovimento.PERDA, 'Perda / quebra (−)')],
    })


@login_required
def contagem(request):
    cfg = ConfigEstoque.atual()
    cat = _int(request.GET.get('categoria') or request.POST.get('categoria'))
    if request.method == 'POST':
        if request.POST.get('op') == 'inicio':
            from datetime import date
            try:
                novo = date.fromisoformat(request.POST.get('inicio', ''))
            except ValueError:
                messages.error(request, 'Data inválida.')
                return redirect('producao:contagem')
            cfg.inicio = novo
            cfg.save()
            servicos.ressincronizar_vendas(novo)
            messages.success(request, f'O estoque agora conta as vendas a partir de {novo:%d/%m/%Y}.')
            return redirect('producao:contagem')
        n, usuario = 0, _usuario(request)
        with transaction.atomic():
            for chave, valor in request.POST.items():
                if not chave.startswith('c_') or str(valor).strip() == '':
                    continue
                contado = _int(valor)
                prod = Product.objects.filter(pk=_int(chave[2:])).first()
                if prod is None or contado is None or contado < 0:
                    continue
                if servicos.definir_contagem(prod, contado, usuario):
                    n += 1
        messages.success(request, f'Contagem salva: {n} produto{"s" if n != 1 else ""} acertado{"s" if n != 1 else ""}.'
                         if n else 'Contagem salva: tudo já batia com o sistema.')
        return redirect('producao:estoque')
    s = servicos.saldos()
    qs = _produtos_estoque().order_by('category__category', 'product')
    if cat:
        qs = qs.filter(category_id=cat)
    return render(request, 'producao/contagem.html', {
        'menu': 'estoque', 'linhas': [{'p': p, 'saldo': s.get(p.pk, 0)} for p in qs], 'cfg': cfg, 'cat': cat,
        'categorias': Category.objects.exclude(category=CATEGORIA_GENERICA),
    })


# ---------------------------------------------------------------------------
# Pedido -> fila de impressão
# ---------------------------------------------------------------------------
@login_required
@require_POST
def pedido_para_fila(request, pk):
    """Manda o que falta de um item (ou de todos os itens) do pedido direto para a fila."""
    from encomendas.models import Pedido
    pedido = get_object_or_404(Pedido, pk=pk)
    if pedido.status not in ETAPAS:
        messages.error(request, 'Este pedido já foi entregue ou cancelado.')
        return redirect('encomendas:pedido', pk=pk)
    itens = pedido.itens.select_related('produto__category').prefetch_related('producoes__placas')
    item_pk = _int(request.POST.get('item'))
    if item_pk:
        itens = itens.filter(pk=item_pk)
    criadas, avisos = [], []
    for it in itens:
        if it.produto_id and Kit.objects.filter(produto=it.produto).exists():
            if item_pk:
                avisos.append(f'"{it.nome}" é um kit: imprima as peças dele separadamente.')
            continue
        if it.produto_id and it.produto.category.category == CATEGORIA_GENERICA and it.produto.product.startswith('Frete'):
            continue
        try:
            r = servicos.mandar_item_para_fila(it)
        except ErroProducao as e:
            avisos.append(str(e))
            continue
        if r:
            prod, origem = r
            criadas.append(f'{prod.qnt}× {prod.nome} ({origem})')
    if criadas:
        messages.success(request, 'Na fila de impressão: ' + '; '.join(criadas) + '. Use "Alterar" na tela de impressão para ajustar as placas.')
    elif not avisos:
        messages.info(request, 'Nada para mandar: as peças deste pedido já estão na fila ou prontas.')
    for a in avisos:
        messages.warning(request, a)
    return redirect('encomendas:pedido', pk=pk)
