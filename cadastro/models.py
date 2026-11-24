from django.db import models

class Category(models.Model):
    id = models.BigAutoField(primary_key=True, verbose_name="ID")
    category = models.CharField(max_length=150, verbose_name= "Categoria", unique=True)

    def __str__(self):
         return self.category

    class Meta:
        verbose_name = "Categoria"
        verbose_name_plural = "Categorias"
        ordering = ("category",)


class Product(models.Model):
    id = models.BigAutoField(primary_key=True, verbose_name='ID', unique=True)
    product = models.CharField(max_length=200, verbose_name='Produto', unique=True)
    category = models.ForeignKey(Category, on_delete=models.CASCADE, verbose_name='Categoria')
    imagem = models.FileField('Foto', upload_to='produtos/', blank=True, max_length=255)
    miniatura = models.FileField(upload_to='produtos/', blank=True, max_length=255, editable=False)
    arquivo = models.CharField('Arquivo 3D (caminho)', max_length=500, blank=True,
                               help_text='Caminho do arquivo na rede, ex.: \\\\192.168.3.190\\hd4t\\3D\\vaso.3mf')

    def __str__(self):
        return self.product

    def _url_foto(self, nome, campo):
        if not campo:
            return ''
        from django.urls import reverse
        return reverse(nome, args=[self.pk]) + '?v=' + campo.name.rsplit('/', 1)[-1][:40]

    @property
    def url_foto(self):
        return self._url_foto('painel:produto_foto', self.imagem)

    @property
    def url_mini(self):
        return self._url_foto('painel:produto_mini', self.miniatura or self.imagem)

    class Meta:
        verbose_name="Produtos"
        verbose_name_plural = "Produtos"
        ordering = ("product",)

class FilamentBrand(models.Model):
    id = models.BigAutoField(primary_key= True, verbose_name="ID")
    name = models.CharField(max_length=150, verbose_name="Nome", unique=True)

    def __str__(self):
        return self.name
    

    class Meta:
            verbose_name="Marca de filamento"
            verbose_name_plural = "Marcas de filamento"
            ordering = ('name',)


class FilametType(models.Model):
     id = models.BigAutoField(primary_key=True, verbose_name="ID")
     type = models.CharField(max_length=50, unique=True, verbose_name='Tipo')

     def __str__(self):
        return self.type
    

     class Meta:
        verbose_name = "Tipo de filamento"
        verbose_name_plural ="Tipos de filamento"


class Filment(models.Model):
     id = models.BigAutoField(primary_key=True, verbose_name="ID")
     name = models.CharField(max_length=200, verbose_name="Filamento")
     color = models.CharField(max_length=100, verbose_name="Cor")
     filamentType = models.ForeignKey(FilametType, on_delete=models.CASCADE, verbose_name="Tipo")
     filamentBrand = models.ForeignKey(FilamentBrand, on_delete=models.CASCADE, verbose_name="Marca")

     class Meta:
          verbose_name = "FilamentoS"
          verbose_name_plural ="Filamentos"
          ordering = ('name', 'color')

     def __str__(self):
          return f'{self.name} ({self.filamentBrand})'


class CadFeiras(models.Model):
    id = models.BigAutoField(primary_key=True, verbose_name='ID')
    date = models.DateField(verbose_name="data")
    name = models.CharField(max_length=200, verbose_name="Nome")
    local = models.CharField(max_length=200, verbose_name="Local")

    def __str__(self):
        return f'{str(self.date)}, {self.name}'

    class Meta:
        verbose_name = 'Cadasro de feiras'
        verbose_name_plural = 'Cadastro de feiras'
        ordering = ('-id',)

class CadClientes(models.Model):
    id = models.BigAutoField(primary_key=True, verbose_name='ID')
    name = models.CharField(max_length=250, verbose_name='Nome', unique=True)
    cpf = models.CharField(max_length=20, verbose_name='CPF', unique=True, null=True, blank=True)
    date_nasc = models.DateField(verbose_name="Data de Nascimento", null=True, blank=True)
    telefone = models.CharField(max_length=15, verbose_name='Telefone', unique=True)
    endereco = models.CharField(max_length=300, verbose_name="Endereço", null=True, blank=True)

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.name = self.name.title()
        return super().save(*args, **kwargs)

    class Meta:
        verbose_name = "Cadastro de Cliente"
        verbose_name_plural = ("Cadastro de clientes")
        ordering = ('name',)

class OperacaoFinaceira(models.TextChoices):
    CREDITO = 'CREDITO', 'Crédito'
    DEBITO = 'DEBITO', 'Débito'
    PIX = 'PIX', 'PIX'
    SAQUE = 'SAQUE', 'Saque'
    DINHEIRO = 'DINHEIRO', 'Dinheiro'
    BOLETO = 'BOLETO', 'Boleto'


class Contas(models.Model):
    id = models.BigAutoField(primary_key=True, verbose_name="ID")
    banco = models.CharField(max_length=200, verbose_name="Cartão")
    name = models.CharField(max_length=200, verbose_name='Nome do titular')
    operacao = models.CharField(max_length=50, choices= OperacaoFinaceira, verbose_name='Operação')
    apelido = models.CharField(max_length=200, verbose_name='Nome do Cartão')
    dia_fechamento = models.PositiveSmallIntegerField('Dia de fechamento da fatura', null=True, blank=True,
                                                      help_text='Só para cartão de crédito.')
    dia_vencimento = models.PositiveSmallIntegerField('Dia de vencimento da fatura', null=True, blank=True,
                                                      help_text='Só para cartão de crédito.')

    def __str__(self):
        return self.apelido

    @property
    def e_credito(self):
        return self.operacao == OperacaoFinaceira.CREDITO

    @property
    def fatura_configurada(self):
        return bool(self.e_credito and self.dia_fechamento and self.dia_vencimento)

    class Meta:
        verbose_name = 'Contas Bancarias'
        verbose_name_plural = 'Contas Bancarias'
        ordering = ('apelido',)



class UnidadeMedida(models.TextChoices):
    UNIDADE = 'UN', 'Unidade'
    PACOTE = 'PCT', 'Pacote'
    METRO = 'M', 'Metro'
    QUILO = 'KG', 'Quilo'
    GRAMA = 'G', 'Grama'
    LITRO = 'L', 'Litro'
    ROLO = 'RL', 'Rolo'


class Insumo(models.Model):
    """Materiais gerais: embalagens, ímãs, argolas, tinta, cola, etc."""
    id = models.BigAutoField(primary_key=True, verbose_name="ID")
    name = models.CharField(max_length=200, unique=True, verbose_name="Insumo")
    unidade = models.CharField(max_length=5, choices=UnidadeMedida.choices, default=UnidadeMedida.UNIDADE, verbose_name="Unidade")
    observacao = models.CharField(max_length=300, null=True, blank=True, verbose_name="Observação")

    def __str__(self):
        return self.name

    class Meta:
        verbose_name = "Insumo"
        verbose_name_plural = "Insumos"
        ordering = ('name',)
