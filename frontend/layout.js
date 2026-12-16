/* Aluguel Seguro — cabeçalho único + barra inferior do celular.
 *
 * Como usar numa página do app:
 *   <div data-layout-header></div>          (onde o cabeçalho entra)
 *   <div data-layout-footer></div>          (opcional, rodapé)
 *   <script src="/layout.js" defer></script>
 *
 * Páginas que não incluem este script não são afetadas. Se a página já
 * tiver um <header class="topo"> com <nav class="menu"> (menu antigo
 * colado no HTML) e incluir o script, o cabeçalho antigo é trocado por
 * este. Páginas públicas (sem placeholder e sem menu do app) ficam como
 * estão. Para desligar numa página: <body data-sem-layout>.
 */
(function () {
  'use strict';

  var LINKS_PRINCIPAIS = [
    { href: '/', rotulo: 'Painel', chave: 'painel' },
    { href: '/novo-aluguel.html', rotulo: '+ Novo aluguel', chave: 'novo', destaque: true },
    { href: '/pagamentos.html', rotulo: 'Cobrar', chave: 'cobrar' },
    { href: '/contratos.html', rotulo: 'Contratos', chave: 'contratos' }
  ];

  var LINKS_MAIS = [
    { href: '/novo-aluguel.html', rotulo: '+ Novo aluguel' },
    { href: '/cadastro-imovel.html', rotulo: 'Cadastrar imóvel' },
    { href: '/cadastro-inquilino.html', rotulo: 'Inquilinos' },
    { href: '/analise-inquilino.html', rotulo: 'Análise do inquilino' },
    { href: '/historico-inquilino.html', rotulo: 'Histórico do inquilino' },
    { href: '/cadastro-contrato.html', rotulo: 'Novo contrato' },
    { href: '/vistoria.html', rotulo: 'Vistoria com fotos' },
    { href: '/cadastro-proprietario.html', rotulo: 'Meus dados' },
    { href: '/assinatura.html', rotulo: 'Minha assinatura' }
  ];

  var ICONES = {
    painel: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 10.5 12 3l9 7.5"/><path d="M5 9.5V21h14V9.5"/></svg>',
    cobrar: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>',
    contratos: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/><path d="M9 13h6M9 17h6"/></svg>',
    mais: '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="1.8"/><circle cx="12" cy="12" r="1.8"/><circle cx="19" cy="12" r="1.8"/></svg>'
  };

  function paginaAtual() {
    var caminho = window.location.pathname || '/';
    if (caminho === '/' || caminho === '/dashboard.html') return 'painel';
    if (caminho === '/pagamentos.html') return 'cobrar';
    if (caminho === '/contratos.html') return 'contratos';
    if (caminho === '/novo-aluguel.html') return 'novo';
    return 'mais';
  }

  function linkHTML(link, atual) {
    var classe = link.destaque ? ' class="menu-destaque"' : '';
    var corrente = link.chave && link.chave === atual ? ' aria-current="page"' : '';
    if (link.chave && link.chave === atual) {
      classe = ' class="' + (link.destaque ? 'menu-destaque ' : '') + 'ativo"';
    }
    return '<a href="' + link.href + '"' + classe + corrente + '>' + link.rotulo + '</a>';
  }

  function cabecalhoHTML(atual) {
    var principais = LINKS_PRINCIPAIS.map(function (l) { return linkHTML(l, atual); }).join('');
    var mais = LINKS_MAIS.map(function (l) { return linkHTML(l, atual); }).join('');
    return '' +
      '<div class="marca">' +
        '<img src="/favicon.svg" alt="">Aluguel <span>Seguro</span>' +
        '<a class="sair js-sair" href="/login.html">Sair</a>' +
      '</div>' +
      '<nav class="menu" aria-label="Menu principal">' + principais +
        '<details class="menu-mais"><summary>Mais &#9662;</summary>' +
        '<div class="menu-mais-lista">' + mais + '</div></details>' +
      '</nav>';
  }

  function barraInferiorHTML(atual) {
    function item(chave, href, rotulo) {
      var ativo = chave === atual;
      return '<a href="' + href + '" class="barra-item' + (ativo ? ' ativo' : '') + '"' +
        (ativo ? ' aria-current="page"' : '') + '>' + ICONES[chave] +
        '<span>' + rotulo + '</span></a>';
    }
    var maisAtivo = atual === 'mais' || atual === 'novo';
    var linksMais = LINKS_MAIS.map(function (l) { return linkHTML(l, atual); }).join('');
    return '' +
      '<div class="barra-mais" id="barra-mais" hidden>' +
        '<p class="barra-mais-titulo">Mais opções</p>' + linksMais +
        '<a href="/login.html" class="js-sair">Sair</a>' +
      '</div>' +
      '<nav class="barra-inferior" aria-label="Navegação principal">' +
        item('painel', '/', 'Painel') +
        item('cobrar', '/pagamentos.html', 'Cobrar') +
        item('contratos', '/contratos.html', 'Contratos') +
        '<button type="button" class="barra-item' + (maisAtivo ? ' ativo' : '') + '"' +
          ' id="barra-mais-btn" aria-expanded="false" aria-controls="barra-mais">' +
          ICONES.mais + '<span>Mais</span></button>' +
      '</nav>';
  }

  function sair(evento) {
    evento.preventDefault();
    fetch('/api/logout', { method: 'POST' })
      .then(function () { window.location.href = '/login.html'; })
      .catch(function () { window.location.href = '/login.html'; });
  }

  function montar() {
    if (document.documentElement.dataset.layoutMontado) return;
    if (!document.body || document.body.hasAttribute('data-sem-layout')) return;

    var atual = paginaAtual();
    var placeholder = document.querySelector('[data-layout-header]');
    var existente = document.querySelector('header.topo');
    var ehPaginaDoApp = Boolean(placeholder) ||
      Boolean(existente && existente.querySelector('nav.menu')) ||
      document.body.hasAttribute('data-layout');
    if (!ehPaginaDoApp) return; // página pública: não mexe em nada

    document.documentElement.dataset.layoutMontado = '1';

    var cabecalho = document.createElement('header');
    cabecalho.className = 'topo topo--app';
    cabecalho.innerHTML = cabecalhoHTML(atual);
    if (placeholder) {
      placeholder.replaceWith(cabecalho);
    } else if (existente) {
      existente.replaceWith(cabecalho);
    } else {
      document.body.insertBefore(cabecalho, document.body.firstChild);
    }

    var rodape = document.querySelector('[data-layout-footer]');
    if (rodape) {
      var footer = document.createElement('footer');
      footer.className = 'rodape';
      footer.textContent = 'Aluguel Seguro — contrato, Pix direto e vistoria, tudo registrado.';
      rodape.replaceWith(footer);
    }

    if (!document.body.hasAttribute('data-sem-barra-inferior') &&
        !document.querySelector('.barra-inferior')) {
      var barra = document.createElement('div');
      barra.innerHTML = barraInferiorHTML(atual);
      while (barra.firstChild) document.body.appendChild(barra.firstChild);
      document.body.classList.add('com-barra-inferior');

      var btn = document.getElementById('barra-mais-btn');
      var folha = document.getElementById('barra-mais');
      function fechar() {
        folha.hidden = true;
        btn.setAttribute('aria-expanded', 'false');
      }
      btn.addEventListener('click', function () {
        var abrir = folha.hidden;
        folha.hidden = !abrir;
        btn.setAttribute('aria-expanded', abrir ? 'true' : 'false');
      });
      folha.addEventListener('click', function (e) {
        if (e.target.closest('a')) fechar();
      });
      document.addEventListener('click', function (e) {
        if (!folha.hidden && !folha.contains(e.target) && !btn.contains(e.target)) fechar();
      });
      document.addEventListener('keydown', function (e) {
        if (e.key === 'Escape' && !folha.hidden) { fechar(); btn.focus(); }
      });
    }

    document.querySelectorAll('.js-sair').forEach(function (a) {
      a.addEventListener('click', sair);
    });
  }

  window.AluguelSeguroLayout = { montar: montar };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', montar);
  } else {
    montar();
  }
})();
