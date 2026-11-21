"""Cada impressão antiga vira uma produção com uma placa."""
from django.db import migrations


def migrar(apps, schema_editor):
    Impressao = apps.get_model('producao', 'Impressao')
    Producao = apps.get_model('producao', 'Producao')
    Falha = apps.get_model('producao', 'FalhaImpressao')
    Movimento = apps.get_model('producao', 'MovimentoEstoque')
    for imp in Impressao.objects.filter(producao__isnull=True).order_by('id'):
        st = imp.status
        status_prod = {'FILA': 'PRODUZINDO', 'IMPRIMINDO': 'PRODUZINDO', 'IMPRESSO': 'MONTAGEM',
                       'PRONTA': 'PRONTA', 'FALHOU': 'CANCELADA', 'CANCELADA': 'CANCELADA'}.get(st, 'PRODUZINDO')
        prod = Producao.objects.create(
            produto_id=imp.produto_id, item_pedido_id=imp.item_pedido_id, descricao=imp.descricao, qnt=imp.qnt,
            qnt_boas=imp.qnt_boas, status=status_prod, calculo=imp.calculo, observacao=imp.observacao,
            montagem_em=imp.impresso_em if st in ('IMPRESSO', 'PRONTA') else None,
            concluido_em=imp.concluido_em if st in ('PRONTA', 'FALHOU', 'CANCELADA') else None)
        Producao.objects.filter(pk=prod.pk).update(criado_em=imp.criado_em)
        imp.producao = prod
        if st == 'PRONTA':
            imp.status = 'IMPRESSO'
        elif st == 'FALHOU':
            Falha.objects.create(placa=imp, data=imp.concluido_em or imp.criado_em, impressora_id=imp.impressora_id,
                                 horas=imp.horas, gramas=imp.gramas, motivo=imp.observacao[:200])
        imp.save()
        Movimento.objects.filter(impressao=imp).update(producao=prod)


class Migration(migrations.Migration):
    dependencies = [('producao', '0003_placas_1')]
    operations = [migrations.RunPython(migrar, migrations.RunPython.noop)]
