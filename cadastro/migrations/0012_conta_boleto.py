"""Cria a forma de pagamento "Boleto" para usar em compras, despesas e contas a pagar."""
from django.db import migrations


def criar(apps, schema_editor):
    Contas = apps.get_model('cadastro', 'Contas')
    if not Contas.objects.filter(operacao='BOLETO').exists():
        Contas.objects.create(apelido='Boleto', banco='Boleto', name='Pagamento por boleto', operacao='BOLETO')


class Migration(migrations.Migration):
    dependencies = [('cadastro', '0011_boleto')]
    operations = [migrations.RunPython(criar, migrations.RunPython.noop)]
