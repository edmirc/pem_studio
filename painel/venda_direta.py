"""Venda direta com vários produtos para o mesmo cliente (cada produto vira uma linha de venda)."""
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.db import transaction
from django.shortcuts import redirect, render
from django.utils import timezone

from cadastro.models import CadClientes, Product
from vendas.models import FormaPagamento, Precificacao, VendasInternas

from .templatetags.painel_tags import brl
from .utils import destino_seguro

CENT = Decimal('0.01')


def _dec(v):
    s = str(v or '').strip().replace('R$', '').replace(' ', '')
    if ',' in s:
        s = s.replace('.', '').replace(',', '.')
    try:
        return Decimal(s).quantize(CENT)
    except InvalidOperation:
        return None


def _produtos():
    from producao.servicos import kits_possiveis, reservados, saldos
    precos = {p.product_id: (p.vanda or p.sugerido) for p in Precificacao.objects.all()}
    s = saldos()
    kits = kits_possiveis(s, reservados())
    lista = []
    for p in Product.objects.exclude(category__category='Encomendas').select_related('category').order_by('category__category', 'product'):
        lista.append({'id': p.pk, 'nome': p.product, 'cat': p.category.category,
                      'preco': str(precos[p.pk]) if precos.get(p.pk) is not None else '',
                      'mini': p.url_mini if (p.miniatura or p.imagem) else '',
                      'estoque': f'kit · dá para {kits[p.pk]}' if p.pk in kits else
                                 (f'{s[p.pk]} em estoque' if p.pk in s else '')})
    return lista


def nova(request):
    """Tela de venda com vários produtos. Chamada pelo cadastro genérico em /vendas-internas/novo/."""
    erros, linhas = {}, []
    if request.method == 'POST':
        cliente = CadClientes.objects.filter(pk=request.POST.get('client') or 0).first()
        data = request.POST.get('date') or ''
        pagamento = request.POST.get('pagment')
        validos = set(Product.objects.values_list('pk', flat=True))
        itens = list(zip(request.POST.getlist('produto'), request.POST.getlist('qnt'), request.POST.getlist('preco')))
        if not itens and request.POST.get('product'):
            # formato antigo (um produto, valor total): continua aceito
            q = request.POST.get('qnt') or '1'
            total = _dec(request.POST.get('valor'))
            try:
                unit = (total / max(1, int(q))).quantize(CENT) if total is not None else ''
            except ValueError:
                unit = ''
            itens = [(request.POST['product'], q, str(unit))]
        for pid, q, preco in itens:
            try:
                pid, q = int(pid), int(q)
            except (TypeError, ValueError):
                continue
            unit = _dec(preco)
            if pid in validos and q > 0:
                linhas.append({'produto': pid, 'qnt': q, 'preco': str(unit) if unit is not None else ''})
                if unit is None:
                    erros['itens'] = 'Coloque o preço de todos os produtos.'
        try:
            from datetime import date as _d
            data = _d.fromisoformat(data)
        except ValueError:
            erros['date'] = 'Informe a data da venda.'
        frete = _dec(request.POST.get('frete')) if (request.POST.get('frete') or '').strip() else Decimal('0')
        if frete is None or frete < 0:
            erros['frete'] = 'Taxa de entrega inválida.'
        if not cliente:
            erros['client'] = 'Escolha o cliente.'
        if pagamento not in dict(FormaPagamento.choices):
            erros['pagment'] = 'Escolha a forma de pagamento.'
        if not linhas:
            erros['itens'] = 'Adicione pelo menos um produto.'
        if not erros:
            with transaction.atomic():
                total = Decimal('0')
                for l in linhas:
                    valor = (Decimal(l['preco']) * l['qnt']).quantize(CENT)
                    VendasInternas.objects.create(date=data, client=cliente, product_id=l['produto'], qnt=l['qnt'],
                                                  valor=valor, pagment=pagamento)
                    total += valor
                if frete:
                    # taxa de entrega: linha à parte, sem estoque; no caixa aparece como "Taxa de entrega"
                    from encomendas.servicos import _produto_generico
                    VendasInternas.objects.create(date=data, client=cliente, product=_produto_generico('Frete / entrega'),
                                                  qnt=1, valor=frete, pagment=pagamento)
            n = len(linhas)
            extra = f' + {brl(frete)} de entrega' if frete else ''
            messages.success(request, f'Venda para {cliente} registrada: {n} produto{"s" if n != 1 else ""}, '
                                      f'{brl(total)}{extra} no {dict(FormaPagamento.choices)[pagamento]}.')
            if request.POST.get('outra'):
                return redirect('painel:novo', 'vendas-internas')
            proximo = destino_seguro(request.POST.get('proximo'))
            return redirect(proximo) if proximo else redirect('painel:lista', 'vendas-internas')
        messages.error(request, ' '.join(erros.values()))
    v = request.POST if request.method == 'POST' else {
        'date': timezone.localdate().isoformat(), 'client': request.GET.get('cliente', ''), 'pagment': ''}
    return render(request, 'painel/venda_direta.html', {
        'menu': 'vendas-internas', 'clientes': CadClientes.objects.order_by('name'), 'v': v, 'erros': erros,
        'formas': FormaPagamento.choices, 'produtos': _produtos(), 'linhas': linhas,
        'proximo': destino_seguro(request.GET.get('proximo') or request.POST.get('proximo')) or '',
    })


# ---------------------------------------------------------------------------
# Taxa de entrega depois da venda (cliente decidiu receber em casa)
# ---------------------------------------------------------------------------
def _frete():
    from encomendas.servicos import _produto_generico
    return _produto_generico('Frete / entrega')


def info_entrega(venda):
    """A "venda" é o conjunto de linhas do mesmo cliente na mesma data. Devolve os produtos e a taxa dela."""
    from financas.servicos import e_taxa_entrega
    if e_taxa_entrega(venda.product):
        return None
    linhas = list(VendasInternas.objects.filter(client=venda.client, date=venda.date)
                  .select_related('product__category').order_by('id'))
    taxa = next((l for l in linhas if e_taxa_entrega(l.product)), None)
    produtos = [l for l in linhas if not e_taxa_entrega(l.product)]
    return {'taxa': taxa, 'produtos': produtos, 'total_produtos': sum((l.valor for l in produtos), Decimal('0')),
            'formas': FormaPagamento.choices}


def entrega(request, pk):
    """Acrescenta, muda ou tira a taxa de entrega da venda (mesmo cliente e data da venda `pk`)."""
    from django.contrib.auth.decorators import login_required  # noqa: F401 (protegido na URL)
    from django.shortcuts import get_object_or_404
    venda = get_object_or_404(VendasInternas.objects.select_related('client', 'product__category'), pk=pk)
    voltar = redirect('painel:editar', 'vendas-internas', pk)
    if request.method != 'POST':
        return voltar
    info = info_entrega(venda)
    if info is None:
        messages.error(request, 'Esta linha já é a taxa de entrega: altere o valor direto no formulário.')
        return voltar
    texto = '' if request.POST.get('tirar') else (request.POST.get('frete') or '').strip()
    valor = _dec(texto) if texto else Decimal('0')
    pagamento = request.POST.get('pagment') or venda.pagment
    if valor is None or valor < 0 or pagamento not in dict(FormaPagamento.choices):
        messages.error(request, 'Taxa de entrega inválida.')
        return voltar
    taxa = info['taxa']
    nome_forma = dict(FormaPagamento.choices)[pagamento]
    if valor == 0:
        if taxa:
            taxa.delete()
            messages.info(request, f'Taxa de entrega de {venda.client} retirada (e tirada do caixa).')
        return voltar
    if taxa:
        taxa.valor, taxa.pagment = valor, pagamento
        taxa.save()
        messages.success(request, f'Taxa de entrega alterada para {brl(valor)} no {nome_forma}.')
    else:
        VendasInternas.objects.create(date=venda.date, client=venda.client, product=_frete(), qnt=1, valor=valor,
                                      pagment=pagamento)
        messages.success(request, f'Taxa de entrega de {brl(valor)} no {nome_forma} acrescentada à venda de {venda.client}.')
    return voltar
