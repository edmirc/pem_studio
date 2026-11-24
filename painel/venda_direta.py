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
            n = len(linhas)
            messages.success(request, f'Venda para {cliente} registrada: {n} produto{"s" if n != 1 else ""}, '
                                      f'{brl(total)} no {dict(FormaPagamento.choices)[pagamento]}.')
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
