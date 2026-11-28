"""Biblioteca de modelos 3D: links do MakerWorld (e outros sites) organizados por categoria."""
import re
from urllib.parse import unquote, urlparse

from django.db import models
from django.urls import reverse

from cadastro.models import Product

FONTES = [
    ('makerworld.com', 'MakerWorld'), ('printables.com', 'Printables'), ('thingiverse.com', 'Thingiverse'),
    ('cults3d.com', 'Cults3D'), ('myminifactory.com', 'MyMiniFactory'), ('thangs.com', 'Thangs'),
    ('crealitycloud.com', 'Creality Cloud'), ('grabcad.com', 'GrabCAD'),
]


def fonte_do_link(link):
    host = (urlparse(link or '').hostname or '').lower().removeprefix('www.')
    for dominio, nome in FONTES:
        if host == dominio or host.endswith('.' + dominio):
            return nome
    return host or ''


def nome_do_link(link):
    """Tenta tirar o nome do modelo do endereço. Ex.: makerworld.com/pt/models/123456-vaso-geometrico → Vaso geometrico"""
    caminho = unquote(urlparse(link or '').path or '')
    partes = [p for p in caminho.split('/') if p]
    for p in reversed(partes):
        p = re.sub(r'^\d+[-_]', '', p)          # tira o número do começo (123456-nome)
        p = re.sub(r'\.(html?|php)$', '', p)
        if p and not p.isdigit() and p.lower() not in ('models', 'model', 'thing', 'things', 'en', 'pt', 'pt-br', 'files'):
            texto = re.sub(r'[-_]+', ' ', p).strip()
            return texto[:1].upper() + texto[1:]
    return ''


class CategoriaModelo(models.Model):
    nome = models.CharField('Categoria', max_length=80, unique=True)

    class Meta:
        verbose_name = 'Categoria de modelo'
        verbose_name_plural = 'Categorias de modelos'
        ordering = ('nome',)

    def __str__(self):
        return self.nome


class Licenca(models.TextChoices):
    VERIFICAR = 'VERIFICAR', 'Verificar licença'
    COMERCIAL = 'COMERCIAL', 'Pode vender'
    PESSOAL = 'PESSOAL', 'Só uso pessoal'


class Modelo3D(models.Model):
    PREFIXO_FOTO = 'modelo'

    nome = models.CharField('Nome', max_length=200)
    link = models.URLField('Link', max_length=600, blank=True)
    categoria = models.ForeignKey(CategoriaModelo, on_delete=models.SET_NULL, null=True, blank=True,
                                  related_name='modelos', verbose_name='Categoria')
    fonte = models.CharField('Site', max_length=80, blank=True)
    autor = models.CharField('Autor', max_length=120, blank=True)
    licenca = models.CharField('Licença', max_length=10, choices=Licenca.choices, default=Licenca.VERIFICAR,
                               help_text='Antes de vender, confira a licença na página do modelo.')
    arquivo = models.CharField('Arquivo baixado (caminho)', max_length=500, blank=True)
    imagem = models.FileField('Foto', upload_to='modelos/', blank=True, max_length=255)
    miniatura = models.FileField(upload_to='modelos/', blank=True, max_length=255, editable=False)
    produto = models.ForeignKey(Product, on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='modelos_3d', verbose_name='Produto do catálogo')
    favorito = models.BooleanField('Favorito', default=False)
    observacao = models.TextField('Anotações', blank=True,
                                  help_text='Configurações que funcionaram, cores, tempo, ajustes…')
    criado_em = models.DateTimeField(auto_now_add=True)
    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Modelo 3D'
        verbose_name_plural = 'Modelos 3D'
        ordering = ('-favorito', 'nome')

    def __str__(self):
        return self.nome

    def save(self, *args, **kwargs):
        if self.link and not self.fonte:
            self.fonte = fonte_do_link(self.link)
        super().save(*args, **kwargs)

    def _url(self, nome, campo):
        if not campo:
            return ''
        return reverse(nome, args=[self.pk]) + '?v=' + campo.name.rsplit('/', 1)[-1][:40]

    @property
    def url_foto(self):
        return self._url('modelos:foto', self.imagem)

    @property
    def url_mini(self):
        return self._url('modelos:mini', self.miniatura or self.imagem)
