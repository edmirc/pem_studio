import html
import ipaddress
import json
import re
import socket
import urllib.request
from urllib.parse import urljoin, urlparse

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db.models import Count, Q
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from cadastro.models import Category, Product
from painel.produtos import FotoInvalida, apagar_foto, limpar_caminho, links_arquivo, salvar_foto
from painel.utils import destino_seguro

from .models import FONTES, CategoriaModelo, Licenca, Modelo3D, fonte_do_link, nome_do_link

POR_PAGINA = 48


# ---------------------------------------------------------------------------
# Lista
# ---------------------------------------------------------------------------
@login_required
def lista(request):
    qs = Modelo3D.objects.select_related('categoria', 'produto')
    q = request.GET.get('q', '').strip()
    cat = request.GET.get('categoria', '')
    fonte = request.GET.get('fonte', '')
    lic = request.GET.get('licenca', '')
    so = request.GET.get('so', '')
    if q:
        qs = qs.filter(Q(nome__icontains=q) | Q(autor__icontains=q) | Q(observacao__icontains=q) | Q(link__icontains=q))
    if cat == 'sem':
        qs = qs.filter(categoria__isnull=True)
    elif cat.isdigit():
        qs = qs.filter(categoria_id=int(cat))
    if fonte:
        qs = qs.filter(fonte=fonte)
    if lic in Licenca.values:
        qs = qs.filter(licenca=lic)
    if so == 'favoritos':
        qs = qs.filter(favorito=True)
    elif so == 'produtos':
        qs = qs.filter(produto__isnull=False)
    elif so == 'sem_arquivo':
        qs = qs.filter(arquivo='')
    total = qs.count()
    modelos = list(qs[:POR_PAGINA * int(request.GET.get('mais', 1) or 1)])
    for m in modelos:
        m.arq = links_arquivo(m.arquivo)
    categorias = CategoriaModelo.objects.annotate(n=Count('modelos')).order_by('nome')
    return render(request, 'modelos/lista.html', {
        'menu': 'modelos', 'modelos': modelos, 'total': total, 'tem_mais': total > len(modelos),
        'mais': int(request.GET.get('mais', 1) or 1) + 1,
        'categorias': categorias, 'sem_categoria': Modelo3D.objects.filter(categoria__isnull=True).count(),
        'fontes': Modelo3D.objects.exclude(fonte='').values_list('fonte', flat=True).distinct().order_by('fonte'),
        'licencas': Licenca.choices, 'f': {'q': q, 'categoria': cat, 'fonte': fonte, 'licenca': lic, 'so': so},
        'geral': Modelo3D.objects.count(),
    })


# ---------------------------------------------------------------------------
# Cadastro
# ---------------------------------------------------------------------------
class ModeloForm(forms.ModelForm):
    nova_categoria = forms.CharField(label='Nova categoria', max_length=80, required=False)
    foto = forms.FileField(label='Foto', required=False)
    remover_foto = forms.BooleanField(required=False)
    foto_link = forms.URLField(required=False, max_length=1000, widget=forms.HiddenInput)

    class Meta:
        model = Modelo3D
        fields = ['link', 'nome', 'categoria', 'autor', 'licenca', 'arquivo', 'favorito', 'observacao']
        widgets = {'observacao': forms.Textarea(attrs={'rows': 4}),
                   'link': forms.URLInput(attrs={'placeholder': 'https://makerworld.com/…', 'autocomplete': 'off'}),
                   'arquivo': forms.TextInput(attrs={'placeholder': r'\\192.168.3.190\hd4t\3D\…\modelo.3mf',
                                                     'spellcheck': 'false', 'autocomplete': 'off'})}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        for nome, f in self.fields.items():
            if nome not in ('favorito', 'remover_foto'):
                f.widget.attrs.setdefault('class', 'campo')
        self.fields['categoria'].empty_label = 'Sem categoria'
        self.fields['nome'].required = False

    def clean_arquivo(self):
        return limpar_caminho(self.cleaned_data.get('arquivo'))

    def clean(self):
        d = super().clean()
        if not (d.get('nome') or '').strip():
            nome = nome_do_link(d.get('link'))
            if not nome:
                self.add_error('nome', 'Dê um nome ao modelo (ou cole um link que tenha o nome).')
            d['nome'] = nome
        nova = (d.get('nova_categoria') or '').strip()
        if nova:
            d['categoria'], _ = CategoriaModelo.objects.get_or_create(nome__iexact=nova, defaults={'nome': nova[:80]})
        return d

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.nome = self.cleaned_data['nome']
        obj.categoria = self.cleaned_data.get('categoria')
        obj.fonte = fonte_do_link(obj.link) if obj.link else ''
        obj.save()
        return obj


@login_required
def editar(request, pk=None):
    obj = get_object_or_404(Modelo3D, pk=pk) if pk else None
    if request.method == 'POST':
        form = ModeloForm(request.POST, request.FILES, instance=obj)
        if form.is_valid():
            m = form.save()
            try:
                if request.FILES.get('foto'):
                    salvar_foto(m, request.FILES['foto'])
                elif form.cleaned_data.get('remover_foto'):
                    apagar_foto(m)
                elif form.cleaned_data.get('foto_link') and not m.imagem:
                    _foto_da_internet(m, form.cleaned_data['foto_link'])
            except FotoInvalida as e:
                messages.warning(request, str(e))
            messages.success(request, f'Modelo "{m}" salvo.')
            if request.POST.get('outro'):
                return redirect('modelos:novo')
            return redirect(destino_seguro(request.POST.get('voltar')) or 'modelos:lista')
        messages.error(request, 'Confira os campos destacados.')
    else:
        form = ModeloForm(instance=obj, initial={'link': request.GET.get('link', '')} if not obj else None)
    return render(request, 'modelos/form.html', {
        'menu': 'modelos', 'form': form, 'obj': obj, 'arq': links_arquivo(obj.arquivo) if obj else None,
        'categorias_produto': Category.objects.exclude(category='Encomendas').order_by('category'),
        'voltar': destino_seguro(request.GET.get('voltar') or request.POST.get('voltar')) or '',
    })


@login_required
@require_POST
def apagar(request, pk):
    m = get_object_or_404(Modelo3D, pk=pk)
    nome = str(m)
    apagar_foto(m, salvar=False)
    m.delete()
    messages.info(request, f'Modelo "{nome}" apagado da biblioteca.')
    return redirect('modelos:lista')


@login_required
@require_POST
def favorito(request, pk):
    m = get_object_or_404(Modelo3D, pk=pk)
    m.favorito = not m.favorito
    m.save(update_fields=['favorito', 'atualizado_em'])
    return redirect(destino_seguro(request.POST.get('voltar')) or 'modelos:lista')


@login_required
@require_POST
def criar_produto(request, pk):
    """Transforma o modelo em produto do catálogo (nome, foto e caminho do arquivo vão junto)."""
    m = get_object_or_404(Modelo3D, pk=pk)
    if m.produto_id:
        return redirect('painel:editar', 'produtos', m.produto_id)
    cat = Category.objects.filter(pk=request.POST.get('categoria') or 0).first()
    if not cat:
        messages.error(request, 'Escolha a categoria do produto.')
        return redirect('modelos:editar', pk=pk)
    nome = (request.POST.get('nome') or m.nome).strip()[:200]
    produto = Product.objects.filter(product__iexact=nome).first()
    if produto:
        messages.info(request, f'Já existia o produto "{produto}": o modelo foi ligado a ele.')
    else:
        produto = Product.objects.create(product=nome, category=cat, arquivo=m.arquivo)
        if m.imagem:
            try:
                with m.imagem.open('rb') as f:
                    salvar_foto(produto, SimpleUploadedFile(m.imagem.name.rsplit('/', 1)[-1], f.read()))
            except (OSError, FotoInvalida):
                pass
        messages.success(request, f'Produto "{produto}" criado a partir do modelo. Confira e faça a precificação.')
    m.produto = produto
    m.save(update_fields=['produto', 'atualizado_em'])
    return redirect('painel:editar', 'produtos', produto.pk)


@login_required
def foto(request, pk, mini=False):
    m = get_object_or_404(Modelo3D, pk=pk)
    campo = (m.miniatura or m.imagem) if mini else m.imagem
    if not campo:
        raise Http404('Modelo sem foto.')
    try:
        resp = FileResponse(campo.open('rb'))
    except OSError:
        raise Http404('Foto não encontrada.')
    resp['Cache-Control'] = 'private, max-age=2592000'
    return resp


# ---------------------------------------------------------------------------
# Ler o link (nome, autor e foto da página do modelo)
# ---------------------------------------------------------------------------
DOMINIOS = {d for d, _ in FONTES}
AGENTE = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36'


class LeituraFalhou(Exception):
    pass


def _endereco_publico(url):
    """Só busca em https/http de endereços públicos (nunca na rede interna)."""
    u = urlparse(url)
    if u.scheme not in ('http', 'https') or not u.hostname:
        return False
    try:
        for info in socket.getaddrinfo(u.hostname, u.port or (443 if u.scheme == 'https' else 80)):
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                return False
    except (socket.gaierror, ValueError):
        return False
    return True


def _baixar(url, limite):
    if not _endereco_publico(url):
        raise LeituraFalhou('endereço não permitido')
    req = urllib.request.Request(url, headers={'User-Agent': AGENTE, 'Accept-Language': 'pt-BR,pt;q=0.9,en;q=0.8'})
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            if not _endereco_publico(r.geturl()):
                raise LeituraFalhou('redirecionou para endereço não permitido')
            dados = r.read(limite + 1)
            if len(dados) > limite:
                raise LeituraFalhou('arquivo grande demais')
            return dados, r.headers.get_content_charset() or 'utf-8', r.geturl()
    except LeituraFalhou:
        raise
    except Exception as e:  # rede, 403 do site, tempo esgotado…
        raise LeituraFalhou(str(e)[:120])


def _meta(pagina, *nomes):
    for n in nomes:
        for padrao in (rf'<meta[^>]+(?:property|name)=["\']{re.escape(n)}["\'][^>]*content=["\']([^"\']+)["\']',
                       rf'<meta[^>]+content=["\']([^"\']+)["\'][^>]*(?:property|name)=["\']{re.escape(n)}["\']'):
            m = re.search(padrao, pagina, re.I)
            if m:
                return html.unescape(m.group(1)).strip()
    return ''


def ler_pagina(link):
    host = (urlparse(link).hostname or '').lower().removeprefix('www.')
    if not any(host == d or host.endswith('.' + d) for d in DOMINIOS):
        raise LeituraFalhou('site não suportado')
    dados, cod, final = _baixar(link, 3 * 1024 * 1024)
    pagina = dados.decode(cod, errors='replace')
    titulo = _meta(pagina, 'og:title', 'twitter:title')
    if not titulo:
        m = re.search(r'<title[^>]*>(.*?)</title>', pagina, re.I | re.S)
        titulo = html.unescape(m.group(1)).strip() if m else ''
    titulo = re.split(r'\s+[|\-–]\s+(?:Free\s+3D|MakerWorld|Printables|Thingiverse|Cults|Download)', titulo, maxsplit=1)[0].strip()
    imagem = _meta(pagina, 'og:image', 'twitter:image')
    return {'nome': titulo[:200], 'imagem': urljoin(final, imagem) if imagem else '',
            'autor': _meta(pagina, 'author', 'og:article:author', 'twitter:creator')[:120]}


def _foto_da_internet(modelo, url):
    try:
        dados, _, _ = _baixar(url, 15 * 1024 * 1024)
    except LeituraFalhou:
        return False
    salvar_foto(modelo, SimpleUploadedFile('foto.jpg', dados))
    return True


@login_required
def ler_link(request):
    link = (request.GET.get('link') or '').strip()
    r = {'fonte': fonte_do_link(link), 'nome': nome_do_link(link), 'imagem': '', 'autor': '', 'lido': False}
    existente = Modelo3D.objects.filter(link=link).exclude(pk=request.GET.get('pk') or 0).first() if link else None
    if existente:
        r['existente'] = {'id': existente.pk, 'nome': existente.nome}
    if link:
        try:
            dados = ler_pagina(link)
            r.update({k: v for k, v in dados.items() if v})
            r['lido'] = True
        except LeituraFalhou as e:
            r['erro'] = str(e)
    return JsonResponse(r)
