import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('producao', '0004_placas_dados')]

    operations = [
        migrations.RemoveField(model_name='movimentoestoque', name='impressao'),
        migrations.RemoveField(model_name='impressao', name='produto'),
        migrations.RemoveField(model_name='impressao', name='item_pedido'),
        migrations.RemoveField(model_name='impressao', name='descricao'),
        migrations.RemoveField(model_name='impressao', name='qnt'),
        migrations.RemoveField(model_name='impressao', name='qnt_boas'),
        migrations.RemoveField(model_name='impressao', name='calculo'),
        migrations.RemoveField(model_name='impressao', name='concluido_em'),
        migrations.AlterField(
            model_name='impressao', name='producao',
            field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='placas',
                                    to='producao.producao', verbose_name='Produção'),
        ),
    ]
