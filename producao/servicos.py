"""Regras da fila de impressão e do estoque."""
from collections import defaultdict

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from .models import (ConfigEstoque, EstoqueMinimo, FalhaImpressao, Impressao, KitPeca, MovimentoEstoque, Producao,
                     StatusImpressao as S, StatusProducao as P, TipoMovimento)

CATEGORIA_GENERICA = 'Encomendas'  # "Peça personalizada", "Frete / entrega": não têm estoque


class ErroProducao(Exception):
    pass


# ---------------------------------------------------------------------------
# Saldos
# ---------------------------------------------------------------------------
def saldos():
    """{produto_id: quantidade em estoque}"""
    return {l['produto_id']: l['t'] or 0
            for l in MovimentoEstoque.objects.order_by().values('produto_id').annotate(t=Sum('qnt'))}


def saldo(produto):
    return MovimentoEstoque.objects.filter(produto=produto).aggregate(t=Sum('qnt'))['t'] or 0


def composicoes():
    """{produto_id do kit: [(peca_id, qnt), ...]}"""
    r = defaultdict(list)
    for kit_pid, peca_id, qnt in KitPeca.objects.values_list('kit__produto_id', 'peca_id', 'qnt'):
        r[kit_pid].append((peca_id, qnt))
    return dict(r)


def reservados():
    """{produto_id: peças separadas para pedidos ainda não entregues} (kits viram as peças deles)"""
    from encomendas.models import ETAPAS, ItemPedido
    comp = composicoes()
    r = defaultdict(int)
    for l in (ItemPedido.objects.filter(pedido__status__in=ETAPAS, produto__isnull=False)
              .exclude(produto__category__category=CATEGORIA_GENERICA)
              .order_by().values('produto_id').annotate(t=Sum('qnt'))):
        for pid, q in comp.get(l['produto_id'], [(l['produto_id'], 1)]):
            r[pid] += (l['t'] or 0) * q
    return dict(r)


def kits_possiveis(s=None, r=None):
    """{produto_id do kit: quantos kits dá para montar com o estoque disponível}"""
    s = saldos() if s is None else s
    r = reservados() if r is None else r
    res = {}
    for kit_pid, pecas in composicoes().items():
        if pecas:
            res[kit_pid] = max(0, min((s.get(pid, 0) - r.get(pid, 0)) // q for pid, q in pecas))
    return res


def em_producao():
    """{produto_id: peças na fila, imprimindo ou em acabamento, indo para o estoque}"""
    r = defaultdict(int)
    for l in (Producao.objects.filter(status__in=[P.PRODUZINDO, P.MONTAGEM], produto__isnull=False)
              .order_by().values('produto_id').annotate(t=Sum('qnt'))):
        r[l['produto_id']] += l['t'] or 0
    return dict(r)


def minimos():
    return dict(EstoqueMinimo.objects.values_list('produto_id', 'minimo'))


def precisa_imprimir(limite=None):
    """Produtos com disponível (estoque − reservado) abaixo do mínimo, já contando o que está em produção."""
    from cadastro.models import Product
    mins = {k: v for k, v in minimos().items() if v}
    if not mins:
        return []
    s, r, p = saldos(), reservados(), em_producao()
    lista = []
    for prod in Product.objects.filter(pk__in=mins.keys()):
        disp = s.get(prod.pk, 0) - r.get(prod.pk, 0)
        falta = mins[prod.pk] - disp - p.get(prod.pk, 0)
        if disp < mins[prod.pk]:
            lista.append({'produto': prod, 'disponivel': disp, 'minimo': mins[prod.pk],
                          'producao': p.get(prod.pk, 0), 'falta': max(0, falta)})
    lista.sort(key=lambda x: (-x['falta'], x['disponivel'] - x['minimo']))
    return lista[:limite] if limite else lista


def _generico(produto):
    return produto.category.category == CATEGORIA_GENERICA


# ---------------------------------------------------------------------------
# Vendas -> saída do estoque (chamado pelos sinais)
# ---------------------------------------------------------------------------
def _sincronizar(campo, venda, produto, data, qnt, tipo, obs):
    """Refaz a(s) saída(s) de estoque de uma venda. Venda de kit tira cada peça do kit."""
    inicio = ConfigEstoque.atual().inicio
    filtro = {campo: venda}
    desejado = []
    if qnt and qnt > 0 and data >= inicio and not _generico(produto):
        pecas = list(KitPeca.objects.filter(kit__produto=produto).values_list('peca_id', 'qnt'))
        if pecas:
            obs = f'Kit {produto.product} · {obs}'[:300]
            desejado = [(pid, qnt * q) for pid, q in pecas]
        elif not hasattr(produto, 'kit'):
            desejado = [(produto.pk, qnt)]
    atuais = {(m.produto_id, -m.qnt): m for m in MovimentoEstoque.objects.filter(**filtro)}
    for pid, q in desejado:
        m = atuais.pop((pid, q), None)
        if m:
            if m.data != data or m.observacao != obs or m.tipo != tipo:
                m.data, m.observacao, m.tipo = data, obs, tipo
                m.save(update_fields=['data', 'observacao', 'tipo'])
        else:
            MovimentoEstoque.objects.create(produto_id=pid, data=data, tipo=tipo, qnt=-q, observacao=obs, **filtro)
    for m in atuais.values():
        m.delete()


def sincronizar_venda_feira(venda):
    feira = venda.nomeFeira
    _sincronizar('venda_feira', venda, venda.product, feira.date, venda.qnt, TipoMovimento.VENDA_FEIRA, feira.name)


def sincronizar_venda_interna(venda):
    _sincronizar('venda_interna', venda, venda.product, venda.date, venda.qnt or 0, TipoMovimento.VENDA_DIRETA,
                 str(venda.client))


def ressincronizar_vendas(desde=None):
    """Refaz as saídas de todas as vendas (usado quando muda a data de início do estoque)."""
    from vendas.models import Feiras, VendasInternas
    inicio = desde or ConfigEstoque.atual().inicio
    MovimentoEstoque.objects.filter(venda_feira__isnull=False, data__lt=inicio).delete()
    MovimentoEstoque.objects.filter(venda_interna__isnull=False, data__lt=inicio).delete()
    for v in Feiras.objects.filter(nomeFeira__date__gte=inicio).select_related('nomeFeira', 'product__category'):
        sincronizar_venda_feira(v)
    for v in VendasInternas.objects.filter(date__gte=inicio).select_related('client', 'product__category'):
        sincronizar_venda_interna(v)


# ---------------------------------------------------------------------------
# Ajustes manuais
# ---------------------------------------------------------------------------
def ajustar(produto, tipo, qnt, obs='', usuario='', data=None):
    if tipo not in (TipoMovimento.ENTRADA, TipoMovimento.SAIDA, TipoMovimento.PERDA):
        raise ErroProducao('Tipo de ajuste inválido.')
    if qnt <= 0:
        raise ErroProducao('Informe uma quantidade maior que zero.')
    sinal = 1 if tipo == TipoMovimento.ENTRADA else -1
    return MovimentoEstoque.objects.create(produto=produto, tipo=tipo, qnt=sinal * qnt, observacao=obs[:300],
                                           usuario=usuario, data=data or timezone.localdate())


def definir_contagem(produto, contado, usuario='', obs=''):
    """Lança a diferença para o saldo ficar igual ao que foi contado. Retorna a diferença."""
    dif = contado - saldo(produto)
    if dif:
        MovimentoEstoque.objects.create(produto=produto, tipo=TipoMovimento.CONTAGEM, qnt=dif, usuario=usuario,
                                        observacao=obs or f'Contagem: {contado} na prateleira')
    return dif


# ---------------------------------------------------------------------------
# Produções e placas
# ---------------------------------------------------------------------------
def _num(v, padrao=None):
    from decimal import Decimal, InvalidOperation
    if v in (None, ''):
        return padrao
    try:
        return Decimal(str(v).replace(',', '.'))
    except InvalidOperation:
        return padrao


def ocupada(impressora, exceto=None):
    qs = Impressao.objects.filter(impressora=impressora, status=S.IMPRIMINDO).select_related('producao__produto')
    if exceto:
        qs = qs.exclude(pk=exceto.pk)
    return qs.first()


@transaction.atomic
def criar_producao(placas, produto=None, item=None, descricao='', qnt=1, calculo=None, observacao=''):
    """placas: lista de dicts com nome_placa, cor, impressora, horas, gramas, observacao."""
    if not placas:
        placas = [{}]
    prod = Producao.objects.create(produto=produto, item_pedido=item, descricao='' if produto else (descricao or (item.nome if item else '')),
                                   qnt=max(1, int(qnt or 1)), calculo=calculo or None, observacao=(observacao or '')[:300])
    for i, d in enumerate(placas, 1):
        Impressao.objects.create(producao=prod, ordem=i, nome_placa=(d.get('nome_placa') or '')[:80],
                                 cor=(d.get('cor') or '')[:80], impressora=d.get('impressora'),
                                 horas=_num(d.get('horas'), 0) or 0, gramas=_num(d.get('gramas')),
                                 observacao=(d.get('observacao') or '')[:300])
    return prod


def placas_de(prod):
    """Cópia das placas para criar outra produção igual."""
    return [{'nome_placa': p.nome_placa, 'cor': p.cor, 'impressora': p.impressora, 'horas': p.horas,
             'gramas': p.gramas} for p in prod.placas_ativas()]


def repetir(prod):
    """Nova produção igual (mesmas placas), toda na fila."""
    return criar_producao(placas_de(prod), produto=prod.produto, item=prod.item_pedido, descricao=prod.descricao,
                          qnt=prod.qnt, calculo=prod.calculo, observacao=prod.observacao)


def atualizar_producao(prod):
    """Produção vai para acabamento quando todas as placas foram impressas (e volta se uma placa voltar)."""
    if prod.status not in (P.PRODUZINDO, P.MONTAGEM):
        return
    ativas = list(Impressao.objects.filter(producao=prod).exclude(status=S.CANCELADA))
    if not ativas:
        prod.status, prod.concluido_em = P.CANCELADA, timezone.now()
    elif all(p.status == S.IMPRESSO for p in ativas):
        if prod.status != P.MONTAGEM:
            prod.status, prod.montagem_em = P.MONTAGEM, timezone.now()
    else:
        prod.status, prod.montagem_em = P.PRODUZINDO, None
    prod.save(update_fields=['status', 'montagem_em', 'concluido_em'])
    atualizar_pedido(prod)


@transaction.atomic
def iniciar(placa, impressora=None):
    if placa.status != S.FILA:
        raise ErroProducao('Esta placa não está na fila.')
    impressora = impressora or placa.impressora
    if not impressora:
        raise ErroProducao('Escolha a impressora.')
    outra = ocupada(impressora, exceto=placa)
    if outra:
        raise ErroProducao(f'A {impressora} já está imprimindo {outra.nome}. Finalize aquela placa antes.')
    placa.impressora = impressora
    placa.status = S.IMPRIMINDO
    placa.iniciado_em = timezone.now()
    placa.save()
    atualizar_producao(placa.producao)


@transaction.atomic
def marcar_impresso(placa):
    if placa.status != S.IMPRIMINDO:
        raise ErroProducao('Esta placa não está imprimindo.')
    placa.status = S.IMPRESSO
    placa.impresso_em = timezone.now()
    placa.save()
    atualizar_producao(placa.producao)


@transaction.atomic
def falhou(placa, motivo='', reimprimir=True):
    """Registra a falha. A placa volta para a fila (ou fica parada esperando decisão)."""
    if placa.status not in (S.IMPRIMINDO, S.IMPRESSO):
        raise ErroProducao('Só dá para marcar falha em uma placa começada.')
    FalhaImpressao.objects.create(placa=placa, impressora=placa.impressora, horas=placa.horas, gramas=placa.gramas,
                                  motivo=(motivo or '')[:200])
    placa.status = S.FILA if reimprimir else S.FALHOU
    placa.iniciado_em = placa.impresso_em = None
    placa.save()
    atualizar_producao(placa.producao)


@transaction.atomic
def concluir(prod, boas=None, usuario=''):
    if prod.status != P.MONTAGEM:
        raise ErroProducao('As placas desta produção ainda não terminaram de imprimir.')
    boas = prod.qnt if boas is None else boas
    if boas < 0 or boas > prod.qnt:
        raise ErroProducao(f'As peças boas devem ficar entre 0 e {prod.qnt}.')
    prod.status, prod.qnt_boas, prod.concluido_em = P.PRONTA, boas, timezone.now()
    prod.save()
    if prod.vai_para_estoque and boas:
        maquinas = ', '.join(sorted({str(p.impressora) for p in prod.placas_ativas() if p.impressora_id}))
        destino = f' · {prod.pedido.numero}' if prod.pedido else ''
        MovimentoEstoque.objects.update_or_create(
            producao=prod, defaults={'produto': prod.produto, 'tipo': TipoMovimento.IMPRESSAO, 'qnt': boas,
                                     'data': timezone.localdate(), 'usuario': usuario,
                                     'observacao': f'{prod.numero}{" · " + maquinas if maquinas else ""}{destino}'[:300]})
    atualizar_pedido(prod)


@transaction.atomic
def cancelar_placa(placa):
    if placa.status not in (S.FILA, S.FALHOU):
        raise ErroProducao('Só dá para tirar uma placa que ainda não começou.')
    placa.status = S.CANCELADA
    placa.save()
    atualizar_producao(placa.producao)


@transaction.atomic
def cancelar_producao(prod):
    if prod.status not in (P.PRODUZINDO, P.MONTAGEM):
        raise ErroProducao('Esta produção já terminou.')
    if any(p.status == S.IMPRIMINDO for p in prod.placas.all()):
        raise ErroProducao('Tem placa imprimindo. Termine ou marque a falha antes de cancelar.')
    prod.placas.filter(status__in=[S.FILA, S.FALHOU]).update(status=S.CANCELADA)
    prod.status, prod.concluido_em = P.CANCELADA, timezone.now()
    prod.save()


@transaction.atomic
def voltar_placa(placa):
    """Desfaz o último passo de uma placa (clique errado)."""
    prod = placa.producao
    if prod.status == P.PRONTA:
        raise ErroProducao('A produção já foi concluída. Desfaça a conclusão primeiro.')
    if placa.status == S.IMPRESSO:
        placa.status, placa.impresso_em = S.IMPRIMINDO, None
        if placa.impressora_id and ocupada(placa.impressora, exceto=placa):
            raise ErroProducao(f'A {placa.impressora} já está com outra placa.')
    elif placa.status == S.IMPRIMINDO:
        placa.status, placa.iniciado_em = S.FILA, None
    elif placa.status in (S.CANCELADA, S.FALHOU):
        placa.status = S.FILA
        if prod.status == P.CANCELADA:
            prod.status, prod.concluido_em = P.PRODUZINDO, None
            prod.save()
    else:
        raise ErroProducao('Não há o que desfazer.')
    placa.save()
    atualizar_producao(prod)


@transaction.atomic
def voltar_producao(prod):
    """Desfaz a conclusão (tira do estoque) ou o cancelamento."""
    if prod.status == P.PRONTA:
        MovimentoEstoque.objects.filter(producao=prod).delete()
        prod.status, prod.qnt_boas, prod.concluido_em = P.MONTAGEM, None, None
        prod.save()
    elif prod.status == P.CANCELADA:
        prod.placas.filter(status=S.CANCELADA).update(status=S.FILA)
        prod.status, prod.concluido_em = P.PRODUZINDO, None
        prod.save()
        atualizar_producao(prod)
    else:
        raise ErroProducao('Não há o que desfazer.')


@transaction.atomic
def editar_producao(prod, qnt=None, observacao=None, placas=None, novas=None):
    """Altera a produção. placas: {id: dados} das placas existentes (só mexe nas que não começaram);
    'remover': True tira a placa. novas: lista de dados de placas novas."""
    if prod.status not in (P.PRODUZINDO, P.MONTAGEM):
        raise ErroProducao('Esta produção já terminou e não pode ser alterada.')
    if qnt is not None:
        prod.qnt = max(1, int(qnt))
    if observacao is not None:
        prod.observacao = observacao[:300]
    prod.save()
    for placa in prod.placas.all():
        d = (placas or {}).get(placa.pk)
        if not d:
            continue
        if d.get('remover'):
            if placa.editavel:
                placa.status = S.CANCELADA
                placa.save()
            continue
        placa.nome_placa = (d.get('nome_placa') or '')[:80]
        placa.cor = (d.get('cor') or '')[:80]
        placa.observacao = (d.get('observacao') or '')[:300]
        if placa.editavel:
            placa.impressora = d.get('impressora')
            placa.horas = _num(d.get('horas'), 0) or 0
            placa.gramas = _num(d.get('gramas'))
        placa.save()
    ordem = max([p.ordem for p in prod.placas.all()] or [0])
    for d in novas or []:
        ordem += 1
        Impressao.objects.create(producao=prod, ordem=ordem, nome_placa=(d.get('nome_placa') or '')[:80],
                                 cor=(d.get('cor') or '')[:80], impressora=d.get('impressora'),
                                 horas=_num(d.get('horas'), 0) or 0, gramas=_num(d.get('gramas')),
                                 observacao=(d.get('observacao') or '')[:300])
    prod = Producao.objects.get(pk=prod.pk)
    if prod.status == P.MONTAGEM or prod.status == P.PRODUZINDO:
        atualizar_producao(prod)


def historico(produto, limite=8):
    """Últimas produções do produto (para copiar as placas)."""
    return list(Producao.objects.filter(produto=produto).exclude(status=P.CANCELADA)
                .prefetch_related('placas__impressora').order_by('-id')[:limite])


def sugestao_item(item, falta=None):
    """Placas sugeridas para imprimir o que falta de um item de pedido.
    Usa a última produção do mesmo produto; senão o cálculo do orçamento; senão uma placa em branco."""
    from encomendas.models import Impressora
    falta = andamento_item(item)['falta'] if falta is None else falta
    calc = item.calculo or {}
    anterior = None
    if item.produto_id and not _generico(item.produto):
        h = historico(item.produto, 1)
        anterior = h[0] if h else None
    if anterior:
        return placas_de(anterior), calc or anterior.calculo, f'placas copiadas da {anterior.numero}'
    if calc:
        imp = Impressora.objects.filter(pk=calc.get('impressora_id') or 0).first()
        horas = (_num(calc.get('horas'), 0) or 0) + (_num(calc.get('minutos'), 0) or 0) / 60
        por_placa = max(1, int(calc.get('pecas') or 1))
        vezes = max(1, -(-max(falta, 1) // por_placa))
        placas = [{'nome_placa': f'Mesa {i}' if vezes > 1 else '', 'impressora': imp, 'horas': round(horas, 2),
                   'gramas': calc.get('gramas')} for i in range(1, vezes + 1)]
        return placas, calc, 'tempo e gramas do orçamento'
    return [{}], None, 'placa em branco'


def mandar_item_para_fila(item):
    """Pedido -> fila: cria a produção do que falta do item. Devolve (produção, origem das placas) ou None."""
    falta = andamento_item(item)['falta']
    if falta <= 0:
        return None
    if item.produto_id and hasattr(item.produto, 'kit'):
        raise ErroProducao(f'"{item.nome}" é um kit: imprima as peças dele separadamente.')
    placas, calc, origem = sugestao_item(item, falta)
    prod = criar_producao(placas, produto=item.produto if item.produto_id else None, item=item,
                          descricao=item.nome, qnt=falta, calculo=calc)
    return prod, origem


# ---------------------------------------------------------------------------
# Pedido acompanha a produção
# ---------------------------------------------------------------------------
def andamento_item(item):
    """Quantas peças do item já foram impressas / estão prontas pela fila."""
    impressas = prontas = em_andamento = 0
    andando = comecou = False
    for pr in item.producoes.all():
        if pr.status == P.PRONTA:
            prontas += pr.qnt_boas or 0
            impressas += pr.qnt_boas or 0
        elif pr.status == P.MONTAGEM:
            impressas += pr.qnt
        if pr.status in (P.PRODUZINDO, P.MONTAGEM):
            andando = True
            em_andamento += pr.qnt
        if pr.status != P.CANCELADA and any(p.status != S.FILA for p in pr.placas.all()):
            comecou = True
    return {'impressas': impressas, 'prontas': prontas, 'andando': andando, 'comecou': comecou,
            'falta': max(0, item.qnt - prontas - em_andamento)}


def atualizar_pedido(prod):
    """Move o pedido para frente conforme as produções dele andam (nunca para trás)."""
    from encomendas.models import ETAPAS, StatusPedido
    pedido = prod.pedido
    if not pedido or pedido.status not in ETAPAS:
        return
    itens = list(pedido.itens.prefetch_related('producoes__placas'))
    if not itens:
        return
    andamentos = [andamento_item(i) for i in itens]
    if all(a['prontas'] >= it.qnt for a, it in zip(andamentos, itens)):
        nova = StatusPedido.PRONTO
    elif all(a['impressas'] >= it.qnt for a, it in zip(andamentos, itens)):
        nova = StatusPedido.ACABAMENTO
    elif any(a['comecou'] for a in andamentos):
        nova = StatusPedido.IMPRIMINDO
    else:
        return
    if ETAPAS.index(nova) > ETAPAS.index(pedido.status):
        pedido.status = nova
        pedido.save(update_fields=['status'])
