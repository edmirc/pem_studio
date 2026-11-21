/* Tela "Nova impressão": escolhe a peça, monta as placas, calcula o preço e manda para a fila. */
(function () {
  const $ = id => document.getElementById(id);
  const ler = id => JSON.parse($(id).textContent);
  const brl = v => Number(v).toLocaleString('pt-BR', { style: 'currency', currency: 'BRL' });
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const info = ler('info-produtos'), itens = ler('info-itens'), sugestoes = ler('sugestoes-itens');
  const historico = ler('historico-produtos'), impressoras = ler('impressoras');
  const raiz = $('calc');
  const calc = new Calculadora(raiz, ler('dados-calc'));
  const form = $('form-nova'), modo = $('modo');
  const selProd = $('f-produto'), selItem = $('f-item'), qnt = $('f-qnt'), selHist = $('f-hist');

  // na calculadora, peças/impressora/tempo/gramas vêm das placas
  ['nome', 'pecas', 'impressora', 'horas', 'gramas'].forEach(c => {
    const el = raiz.querySelector(`[data-c=${c}]`);
    if (el) el.closest('.grupo-campo').hidden = true;
  });

  let editor = null;  // o editor chama sincronizar() já ao ser criado
  editor = new EditorPlacas($('placas'), { impressoras, placas: ler('placas-inicial'), onChange: sincronizar });
  const inicial = ler('calc-inicial');
  if (inicial) calc.carregar(inicial);

  function sincronizar() {
    if (!editor) return;
    const t = editor.totais();
    calc.set('pecas', Math.max(1, parseInt(qnt.value, 10) || 1));
    calc.set('horas', Math.floor(t.horas));
    calc.set('minutos', Math.round((t.horas % 1) * 60));
    calc.set('gramas', t.gramas ? Math.round(t.gramas * 10) / 10 : '');
    if (t.impressora) calc.set('impressora', t.impressora);
    calc.atualizar();
    resumo();
    atualizarArquivo();
  }
  qnt.addEventListener('input', sincronizar);

  function trocarModo(m) {
    modo.value = m;
    document.querySelectorAll('[data-modo]').forEach(b => b.classList.toggle('ativo', b.dataset.modo === m));
    document.querySelectorAll('[data-painel]').forEach(p => { p.hidden = p.dataset.painel !== m; });
    if (m === 'novo') $('f-novo').focus();
    atualizarInfo(); montarHistorico();
  }
  document.querySelectorAll('[data-modo]').forEach(b => b.addEventListener('click', () => trocarModo(b.dataset.modo)));

  function produtoAtual() {
    if (modo.value === 'catalogo') return info[selProd.value] ? selProd.value : '';
    if (modo.value === 'encomenda') { const it = itens[selItem.value]; return it && it.produto ? String(it.produto) : ''; }
    return '';
  }

  function htmlArquivo(a) {
    if (!a) return '';
    const imp = editor && impressoras.find(i => String(i.id) === String(editor.totais().impressora));
    const pref = imp ? imp.fatiador : 'creality';
    const fat = a.fatiadores.slice().sort((x, y) => (x.chave !== pref) - (y.chave !== pref));
    const bot = fat.map((f, i) => `<a class="botao${i ? '' : ' primario'}" href="${esc(f.url)}">Abrir no ${esc(f.nome)}</a>`).join('');
    return `<div class="info-arquivo"><code>${esc(a.caminho)}</code><span>${bot}<a class="botao" href="${esc(a.pasta)}">Abrir a pasta</a></span></div>`;
  }
  function atualizarArquivo() {
    const box = document.querySelector('#info-produto .info-arquivo'), p = info[produtoAtual()];
    if (box && p && p.arquivo) box.outerHTML = htmlArquivo(p.arquivo);
  }

  function atualizarInfo() {
    const el = $('info-produto'), pid = produtoAtual(), p = info[pid];
    const linhaPreco = $('linha-preco'), chkPreco = $('f-preco');
    if (modo.value === 'novo') {
      el.hidden = false;
      el.textContent = 'O produto será cadastrado ao mandar para a fila. Quando as peças ficarem prontas, entram no estoque.';
      linhaPreco.hidden = false;
    } else if (p) {
      el.hidden = false;
      el.innerHTML = (p.mini ? `<img class="info-foto" src="${esc(p.mini)}" alt="">` : '') + '<div>' +
        `Em estoque: <b>${p.estoque}</b> · ` + (p.venda ? `preço de venda atual <b>${brl(p.venda)}</b>${p.custo ? ` (custo ${brl(p.custo)})` : ''}` : 'ainda sem preço cadastrado') +
        htmlArquivo(p.arquivo) + '</div>';
      linhaPreco.hidden = false;
      if (!chkPreco.dataset.mexeu) chkPreco.checked = !p.venda;
    } else if (modo.value === 'encomenda' && itens[selItem.value]) {
      el.hidden = false;
      el.textContent = 'Peça personalizada: vai para o pedido, não para o estoque.';
      linhaPreco.hidden = true; chkPreco.checked = false;
    } else {
      el.hidden = true; linhaPreco.hidden = !pid;
    }
    resumo();
  }
  $('f-preco').addEventListener('change', e => { e.target.dataset.mexeu = '1'; });

  function montarHistorico() {
    const lista = historico[produtoAtual()] || [];
    $('historico').hidden = !lista.length;
    selHist.innerHTML = '<option value="">Escolha…</option>' + lista.map((h, i) => `<option value="${i}">${esc(h.rotulo)}</option>`).join('');
  }
  function usarHistorico(h, quantidade) {
    editor.carregar(h.placas);
    if (h.calculo) calc.carregar(h.calculo);
    qnt.value = quantidade || h.qnt;
    $('origem').textContent = `Placas copiadas da impressão de ${h.rotulo.split(' · ')[0]}. Ajuste o que mudou.`;
    sincronizar();
  }
  selHist.addEventListener('change', () => {
    const h = (historico[produtoAtual()] || [])[selHist.value];
    if (h) usarHistorico(h, qnt.value !== '1' ? qnt.value : null);
  });

  selProd.addEventListener('change', () => {
    const lista = historico[selProd.value] || [];
    if (lista.length) usarHistorico(lista[0], qnt.value !== '1' ? qnt.value : null);
    else { editor.carregar([{}]); $('origem').textContent = 'Primeira impressão deste produto: preencha as placas.'; }
    calc.set('nome', (info[selProd.value] || {}).nome || '');
    atualizarInfo(); montarHistorico(); sincronizar();
  });
  selItem.addEventListener('change', () => {
    const it = itens[selItem.value], sug = sugestoes[selItem.value];
    if (it && sug) {
      editor.carregar(sug.placas);
      if (sug.calculo) calc.carregar(sug.calculo);
      qnt.value = it.falta || 1;
      $('origem').textContent = sug.origem;
      calc.set('nome', it.nome);
    }
    atualizarInfo(); montarHistorico(); sincronizar();
  });

  function resumo() {
    if (!editor) return;
    const r = calc.resultado(), t = editor.totais();
    const livres = new Set(), comeca = [];
    editor.linhas().forEach(p => {
      const imp = impressoras.find(i => String(i.id) === p.impressora);
      if (imp && !imp.ocupada && !livres.has(imp.id)) { livres.add(imp.id); comeca.push(imp.nome); }
    });
    const n = parseInt(qnt.value, 10) || 1;
    let txt = `${n} peça${n > 1 ? 's' : ''} em ${t.n} placa${t.n !== 1 ? 's' : ''}`;
    if ($('f-comecar').checked) txt += comeca.length ? ` · começa agora na ${comeca.join(', ')}` : ' · fica na fila (sem impressora livre escolhida)';
    if (r.preco_peca) txt += ` · preço sugerido ${brl(r.preco_peca)} por peça`;
    $('resumo-envio').textContent = txt + '.';
    $('b-enviar').textContent = $('f-comecar').checked && comeca.length ? 'Começar a imprimir' : 'Mandar para a fila';
  }
  raiz.addEventListener('calc:atualizado', resumo);
  $('f-comecar').addEventListener('change', resumo);

  form.addEventListener('submit', e => {
    const m = modo.value;
    if (m === 'catalogo' && !selProd.value) { e.preventDefault(); alert('Escolha o produto.'); return; }
    if (m === 'novo' && (!$('f-novo').value.trim() || !$('f-cat').value)) { e.preventDefault(); alert('Digite o nome e escolha a categoria do produto novo.'); return; }
    if (m === 'encomenda' && !selItem.value) { e.preventDefault(); alert('Escolha o item do pedido.'); return; }
    if (m !== 'catalogo') selProd.value = '';
    if (m !== 'encomenda') selItem.value = '';
    form.calculo.value = JSON.stringify(calc.resultado());
  });

  trocarModo(modo.value);
  const temPlacasIniciais = ler('placas-inicial').some(p => p.nome || p.h || p.min || p.g || p.impressora);
  if (!temPlacasIniciais && modo.value === 'catalogo' && selProd.value) selProd.dispatchEvent(new Event('change'));
  else {
    const p = info[produtoAtual()];
    if (p && !raiz.querySelector('[data-c=nome]').value) calc.set('nome', p.nome);
    sincronizar();
  }
})();
