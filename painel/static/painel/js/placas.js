/* Editor de placas de uma produção (Nova impressão e Alterar). */
class EditorPlacas {
  constructor(raiz, { impressoras, placas, onChange, antes }) {
    this.raiz = raiz;
    this.antes = antes || 0;  // placas que já começaram (só para numerar)
    this.impressoras = impressoras || [];
    this.onChange = onChange || (() => {});
    this.lista = document.createElement('div');
    this.lista.className = 'editor-placas';
    const acoes = document.createElement('div');
    acoes.className = 'ep-acoes';
    acoes.innerHTML = '<button type="button" class="botao">+ Adicionar placa</button>';
    acoes.querySelector('button').addEventListener('click', () => { this.adicionar({}); this.mudou(); });
    this.total = document.createElement('p');
    this.total.className = 'ep-total';
    raiz.append(this.lista, acoes, this.total);
    this.carregar(placas || [{}]);
  }

  static esc(s) {
    return String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }

  carregar(placas) {
    this.lista.innerHTML = '';
    (placas.length ? placas : [{}]).forEach(p => this.adicionar(p));
    this.mudou();
  }

  adicionar(p) {
    const e = EditorPlacas.esc;
    const div = document.createElement('div');
    div.className = 'ep-linha';
    const opts = '<option value="">Escolher depois</option>' + this.impressoras.map(i =>
      `<option value="${i.id}" ${String(i.id) === String(p.impressora || '') ? 'selected' : ''}>${e(i.nome)}${i.ocupada ? ' (ocupada)' : ''}</option>`).join('');
    div.innerHTML = `
      <span class="ep-num"></span>
      <input type="hidden" name="placa_id" value="${e(p.id || '')}"><input type="hidden" name="placa_remover" value="0">
      <label>Placa<input class="campo" name="placa_nome" maxlength="80" value="${e(p.nome)}" placeholder="Ex.: Corpo"></label>
      <label>Cor / filamento<input class="campo" name="placa_cor" maxlength="80" value="${e(p.cor)}" placeholder="Ex.: PLA branco"></label>
      <label class="ep-imp">Impressora<select class="campo" name="placa_impressora">${opts}</select></label>
      <label>Horas<input class="campo" type="number" min="0" name="placa_h" value="${e(p.h ?? '')}" inputmode="numeric"></label>
      <label>Min<input class="campo" type="number" min="0" max="59" name="placa_min" value="${e(p.min ?? '')}" inputmode="numeric"></label>
      <label>Gramas<input class="campo" name="placa_g" value="${e(p.g)}" inputmode="decimal"></label>
      <span class="ep-botoes"><button type="button" class="link pequeno" data-a="dup">Duplicar</button>
        <button type="button" class="link pequeno perigo" data-a="tirar">Tirar</button></span>
      <small class="ep-aviso" hidden></small>`;
    div.addEventListener('input', () => this.mudou());
    div.addEventListener('change', () => this.mudou());
    div.querySelector('[data-a=dup]').addEventListener('click', () => {
      const d = this.ler(div); d.id = ''; this.adicionar(d); this.mudou();
    });
    div.querySelector('[data-a=tirar]').addEventListener('click', ev => {
      const id = div.querySelector('[name=placa_id]').value;
      if (!id) { div.remove(); if (!this.lista.children.length) this.adicionar({}); this.mudou(); return; }
      const rem = div.querySelector('[name=placa_remover]');
      const tirada = rem.value === '1';
      rem.value = tirada ? '0' : '1';
      div.classList.toggle('removida', !tirada);
      ev.target.textContent = tirada ? 'Tirar' : 'Voltar';
      this.mudou();
    });
    this.lista.appendChild(div);
    return div;
  }

  ler(div) {
    const v = n => div.querySelector(`[name=${n}]`).value;
    return { id: v('placa_id'), nome: v('placa_nome'), cor: v('placa_cor'), impressora: v('placa_impressora'),
             h: v('placa_h'), min: v('placa_min'), g: v('placa_g'), removida: v('placa_remover') === '1' };
  }

  linhas() { return [...this.lista.children].map(d => this.ler(d)).filter(p => !p.removida); }

  totais() {
    let horas = 0, gramas = 0;
    this.linhas().forEach(p => {
      horas += (parseFloat(p.h) || 0) + (parseFloat(p.min) || 0) / 60;
      gramas += parseFloat(String(p.g).replace(',', '.')) || 0;
    });
    const primeira = this.linhas().find(p => p.impressora);
    return { horas, gramas, n: this.linhas().length, impressora: primeira ? primeira.impressora : '' };
  }

  mudou() {
    let n = this.antes;
    [...this.lista.children].forEach(div => {
      const d = this.ler(div);
      div.querySelector('.ep-num').textContent = d.removida ? '–' : ++n;
      const imp = this.impressoras.find(i => String(i.id) === d.impressora);
      const aviso = div.querySelector('.ep-aviso');
      aviso.hidden = !(imp && imp.ocupada) || d.removida;
      aviso.textContent = imp && imp.ocupada ? `A ${imp.nome} está imprimindo ${imp.ocupada}. Esta placa espera na fila.` : '';
    });
    const t = this.totais();
    const hh = Math.floor(t.horas), mm = Math.round((t.horas - hh) * 60);
    this.total.textContent = `${t.n} placa${t.n !== 1 ? 's' : ''}` +
      (t.horas ? ` · ${hh}h${String(mm).padStart(2, '0')} de máquina` : '') +
      (t.gramas ? ` · ${Math.round(t.gramas)} g de filamento` : '');
    this.onChange(t);
  }
}
