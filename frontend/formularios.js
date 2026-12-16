/*
 * formularios.js — máscaras, validação e ViaCEP compartilhados dos formulários
 * do Aluguel Seguro (cadastro-*.html, novo-aluguel.html, pagamentos.html,
 * contratos.html).
 *
 * Uso declarativo no HTML:
 *   <input data-mascara="cpf|cnpj|cpf-cnpj|cep|whatsapp|moeda">
 *   <input data-mascara="cep"
 *          data-viacep-endereco="id-do-endereco"
 *          data-viacep-cidade="id-da-cidade"   (opcional)
 *          data-viacep-uf="id-da-uf"           (opcional)
 *          data-viacep-status="id-do-status">  (opcional)
 *
 * Ou programático: window.Formularios.validarCPF(...), .parseValor(...),
 * .buscarViaCEP(...), .copiarTexto(...), .linkWhatsApp(...).
 *
 * Nenhuma função inventa dado: CEP não encontrado ou sem rede mantém o que a
 * pessoa digitou e só avisa para preencher manualmente. O CEP em si não é
 * enviado ao backend (não há coluna de CEP); ele só ajuda a preencher
 * endereço/cidade/UF, que já fazem parte das APIs existentes.
 */
(function (global) {
  'use strict';

  /* ---------------- utilidades básicas ---------------- */

  function somenteDigitos(valor) {
    return String(valor == null ? '' : valor).replace(/\D/g, '');
  }

  function somenteAlfanumerico(valor) {
    return String(valor == null ? '' : valor).replace(/[^0-9A-Za-z]/g, '').toUpperCase();
  }

  /* ---------------- máscaras ---------------- */

  function mascaraCPF(valor) {
    var d = somenteDigitos(valor).slice(0, 11);
    if (d.length > 9) return d.slice(0, 3) + '.' + d.slice(3, 6) + '.' + d.slice(6, 9) + '-' + d.slice(9);
    if (d.length > 6) return d.slice(0, 3) + '.' + d.slice(3, 6) + '.' + d.slice(6);
    if (d.length > 3) return d.slice(0, 3) + '.' + d.slice(3);
    return d;
  }

  function mascaraCNPJ(valor) {
    // Aceita o CNPJ alfanumérico (letras nas 12 primeiras posições).
    var d = somenteAlfanumerico(valor).slice(0, 14);
    if (d.length > 12) return d.slice(0, 2) + '.' + d.slice(2, 5) + '.' + d.slice(5, 8) + '/' + d.slice(8, 12) + '-' + d.slice(12);
    if (d.length > 8) return d.slice(0, 2) + '.' + d.slice(2, 5) + '.' + d.slice(5, 8) + '/' + d.slice(8);
    if (d.length > 5) return d.slice(0, 2) + '.' + d.slice(2, 5) + '.' + d.slice(5);
    if (d.length > 2) return d.slice(0, 2) + '.' + d.slice(2);
    return d;
  }

  function mascaraCpfCnpj(valor) {
    var bruto = somenteAlfanumerico(valor);
    // Com letra ou mais de 11 caracteres só pode ser CNPJ.
    if (/[A-Z]/.test(bruto) || bruto.length > 11) return mascaraCNPJ(bruto);
    return mascaraCPF(bruto);
  }

  function mascaraCEP(valor) {
    var d = somenteDigitos(valor).slice(0, 8);
    return d.length > 5 ? d.slice(0, 5) + '-' + d.slice(5) : d;
  }

  // Normaliza telefone brasileiro: tira +55 e o 0 de tronco, se vierem.
  function digitosTelefone(valor) {
    var d = somenteDigitos(valor);
    if ((d.length === 12 || d.length === 13) && d.indexOf('55') === 0) d = d.slice(2);
    if (d.length === 12 && d.charAt(0) === '0') d = d.slice(1);
    return d.slice(0, 11);
  }

  function mascaraWhatsApp(valor) {
    var d = digitosTelefone(valor);
    if (d.length === 0) return '';
    if (d.length <= 2) return '(' + d;
    var ddd = '(' + d.slice(0, 2) + ') ';
    var resto = d.slice(2);
    if (resto.length > 5) {
      // Celular (9 dígitos) quebra 5-4; fixo (8 dígitos) quebra 4-4.
      var corte = resto.length > 8 ? 5 : 4;
      return ddd + resto.slice(0, corte) + '-' + resto.slice(corte);
    }
    return ddd + resto;
  }

  // Dinheiro digitado como centavos: "150000" -> "1.500,00".
  function mascaraMoeda(valor) {
    var d = somenteDigitos(valor).replace(/^0+(?=\d)/, '').slice(0, 12);
    if (!d) return '';
    var centavos = ('00' + d).slice(-2);
    var reais = d.length > 2 ? d.slice(0, -2) : '0';
    reais = reais.replace(/\B(?=(\d{3})+(?!\d))/g, '.');
    return reais + ',' + centavos;
  }

  var MASCARAS = {
    'cpf': mascaraCPF,
    'cnpj': mascaraCNPJ,
    'cpf-cnpj': mascaraCpfCnpj,
    'cep': mascaraCEP,
    'whatsapp': mascaraWhatsApp,
    'telefone': mascaraWhatsApp,
    'moeda': mascaraMoeda
  };

  var INPUTMODES = {
    'cpf': 'numeric', 'cnpj': 'text', 'cpf-cnpj': 'text', 'cep': 'numeric',
    'whatsapp': 'tel', 'telefone': 'tel', 'moeda': 'decimal'
  };

  function aplicarMascara(input, tipo) {
    var mascara = MASCARAS[tipo];
    if (!input || !mascara || input.dataset.mascaraLigada) return;
    input.dataset.mascaraLigada = tipo;
    if (!input.getAttribute('inputmode') && INPUTMODES[tipo]) {
      input.setAttribute('inputmode', INPUTMODES[tipo]);
    }
    input.addEventListener('input', function () {
      var formatado = mascara(input.value);
      if (formatado !== input.value) input.value = formatado;
      input.removeAttribute('aria-invalid');
    });
    if (input.value) input.value = mascara(input.value);
  }

  /* ---------------- validação de documentos ---------------- */

  function validarCPF(valor) {
    var d = somenteDigitos(valor);
    if (d.length !== 11 || /^(\d)\1{10}$/.test(d)) return false;
    for (var pos = 9; pos <= 10; pos++) {
      var soma = 0;
      for (var i = 0; i < pos; i++) soma += Number(d.charAt(i)) * (pos + 1 - i);
      var dv = (soma * 10) % 11;
      if (dv === 10) dv = 0;
      if (dv !== Number(d.charAt(pos))) return false;
    }
    return true;
  }

  function validarCNPJ(valor) {
    var d = somenteAlfanumerico(valor);
    if (d.length !== 14 || /^([0-9A-Z])\1{13}$/.test(d)) return false;
    // Dígitos verificadores são sempre numéricos; o cálculo usa o código
    // ASCII de cada caractere menos 48 (vale p/ CNPJ numérico e alfanumérico).
    if (!/^\d{2}$/.test(d.slice(12))) return false;
    var pesos = [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2];
    for (var pos = 12; pos <= 13; pos++) {
      var soma = 0;
      for (var i = 0; i < pos; i++) {
        soma += (d.charCodeAt(i) - 48) * pesos[pesos.length - pos + i];
      }
      var resto = soma % 11;
      var dv = resto < 2 ? 0 : 11 - resto;
      if (dv !== Number(d.charAt(pos))) return false;
    }
    return true;
  }

  function validarCpfCnpj(valor) {
    var bruto = somenteAlfanumerico(valor);
    if (/[A-Z]/.test(bruto) || bruto.length > 11) return validarCNPJ(bruto);
    return validarCPF(bruto);
  }

  /* ---------------- validação de WhatsApp / CEP ---------------- */

  function validarWhatsApp(valor) {
    var d = digitosTelefone(valor);
    if (d.length !== 10 && d.length !== 11) return false;
    var ddd = Number(d.slice(0, 2));
    if (ddd < 11 || ddd > 99) return false;
    if (/^(\d)\1+$/.test(d)) return false;
    // Celular brasileiro tem 9 dígitos e começa com 9.
    if (d.length === 11 && d.charAt(2) !== '9') return false;
    return true;
  }

  function validarCEP(valor) {
    return somenteDigitos(valor).length === 8;
  }

  // Link wa.me pronto, ou null se o telefone não for um WhatsApp válido.
  function linkWhatsApp(telefone, mensagem) {
    if (!validarWhatsApp(telefone)) return null;
    var fone = '55' + digitosTelefone(telefone);
    return 'https://wa.me/' + fone + (mensagem ? '?text=' + encodeURIComponent(mensagem) : '');
  }

  /* ---------------- valores em R$ ---------------- */

  // Aceita "1.500,00", "R$ 1.500,00", "1500.00", "1500" e número.
  // Retorna NaN para vazio/inválido (quem chama decide se é erro).
  function parseValor(valor) {
    if (typeof valor === 'number') return isFinite(valor) ? valor : NaN;
    var texto = String(valor == null ? '' : valor).trim().replace(/^R\$\s*/i, '').replace(/\s/g, '');
    if (!texto) return NaN;
    var negativo = texto.charAt(0) === '-';
    if (negativo) texto = texto.slice(1);
    var numero;
    if (texto.indexOf(',') >= 0) {
      // Formato pt-BR: ponto é milhar, vírgula é decimal.
      if (!/^\d{1,3}(\.\d{3})*(,\d{1,2})?$|^\d+(,\d{1,2})?$/.test(texto)) return NaN;
      numero = parseFloat(texto.replace(/\./g, '').replace(',', '.'));
    } else if (/^\d{1,3}(\.\d{3})+$/.test(texto)) {
      numero = parseFloat(texto.replace(/\./g, '')); // "1.500" = mil e quinhentos
    } else {
      if (!/^\d+(\.\d{1,2})?$/.test(texto)) return NaN;
      numero = parseFloat(texto);
    }
    return negativo ? -numero : numero;
  }

  function formatarValor(valor) {
    var numero = parseValor(valor);
    if (isNaN(numero)) return '';
    return numero.toLocaleString('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }

  function formatarReais(valor) {
    var numero = parseValor(valor);
    if (isNaN(numero)) return '';
    return numero.toLocaleString('pt-BR', { style: 'currency', currency: 'BRL' });
  }

  /* ---------------- ViaCEP ---------------- */

  // Resolve sempre (nunca rejeita): { ok, motivo, dados }.
  // motivo: 'incompleto' | 'nao-encontrado' | 'rede' quando ok=false.
  function buscarViaCEP(cep, fetchFn) {
    var digitos = somenteDigitos(cep);
    if (digitos.length !== 8) {
      return Promise.resolve({ ok: false, motivo: 'incompleto', dados: null });
    }
    var buscar = fetchFn || (typeof fetch !== 'undefined' ? fetch : null);
    if (!buscar) return Promise.resolve({ ok: false, motivo: 'rede', dados: null });
    var opcoes = {};
    var timer = null;
    if (typeof AbortController !== 'undefined') {
      var controle = new AbortController();
      opcoes.signal = controle.signal;
      timer = setTimeout(function () { controle.abort(); }, 8000);
    }
    return buscar('https://viacep.com.br/ws/' + digitos + '/json/', opcoes)
      .then(function (r) {
        if (timer) clearTimeout(timer);
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      })
      .then(function (dados) {
        if (!dados || dados.erro) return { ok: false, motivo: 'nao-encontrado', dados: null };
        return { ok: true, motivo: '', dados: dados };
      })
      .catch(function () {
        if (timer) clearTimeout(timer);
        return { ok: false, motivo: 'rede', dados: null };
      });
  }

  function elemento(ref) {
    if (!ref) return null;
    return typeof ref === 'string' ? document.getElementById(ref) : ref;
  }

  function preencher(input, valor) {
    if (!input || valor == null || valor === '') return;
    input.value = valor;
    input.dataset.viacepValor = valor;
    input.dispatchEvent(new Event('input', { bubbles: true }));
    input.dispatchEvent(new Event('change', { bubbles: true }));
  }

  /*
   * Liga um campo de CEP ao endereço/cidade/UF. Busca ao completar 8 dígitos
   * ou ao sair do campo. Falha graciosa: avisa no status e não apaga nada.
   * Endereço digitado à mão nunca é sobrescrito; cidade/UF (derivados do
   * CEP) são atualizados a cada busca bem-sucedida e podem ser editados
   * depois. Sem campo de cidade/UF, o endereço recebe o texto completo.
   */
  function ligarViaCEP(opcoes) {
    var cep = elemento(opcoes.cep);
    if (!cep || cep.dataset.viacepLigado) return;
    cep.dataset.viacepLigado = '1';
    var endereco = elemento(opcoes.endereco);
    var cidade = elemento(opcoes.cidade);
    var uf = elemento(opcoes.uf);
    var status = elemento(opcoes.status);
    var ultimoBuscado = '';

    function avisar(texto) { if (status) status.textContent = texto; }

    function buscar() {
      var digitos = somenteDigitos(cep.value);
      if (digitos.length !== 8 || digitos === ultimoBuscado) return;
      ultimoBuscado = digitos;
      avisar('Buscando o CEP...');
      buscarViaCEP(digitos).then(function (res) {
        if (somenteDigitos(cep.value) !== digitos) return; // CEP mudou no meio
        if (!res.ok) {
          ultimoBuscado = ''; // permite tentar de novo saindo do campo
          avisar(res.motivo === 'nao-encontrado'
            ? 'CEP não encontrado. Confira o CEP ou preencha o endereço manualmente.'
            : 'Não foi possível buscar o CEP agora. Preencha o endereço manualmente.');
          return;
        }
        var d = res.dados;
        var logradouro = [d.logradouro, d.bairro].filter(Boolean).join(', ');
        var manual = endereco && endereco.value.trim() &&
          endereco.value !== endereco.dataset.viacepValor;
        if (endereco && logradouro && !manual) {
          var texto = logradouro;
          if (!cidade && !uf) {
            // Sem campos próprios, guarda cidade/UF/CEP no próprio endereço.
            texto += (d.localidade ? ', ' + d.localidade : '') +
              (d.uf ? '/' + d.uf : '') + ' — CEP ' + mascaraCEP(digitos);
          } else if (!uf && d.uf) {
            texto += ' — ' + d.uf;
          }
          preencher(endereco, texto);
        }
        preencher(cidade, d.localidade);
        preencher(uf, d.uf);
        if (manual && logradouro) {
          avisar('CEP encontrado: ' + logradouro +
            (d.localidade ? ', ' + d.localidade : '') + (d.uf ? '/' + d.uf : '') +
            '. Seu endereço digitado foi mantido — confira se está certo.');
        } else if (logradouro) {
          avisar('Endereço preenchido pelo CEP. Confira e complete com o número/complemento.');
        } else {
          avisar('Cidade/UF preenchidas pelo CEP. Complete o endereço manualmente.');
        }
      });
    }

    cep.addEventListener('input', function () {
      if (somenteDigitos(cep.value).length === 8) buscar();
      else ultimoBuscado = '';
    });
    cep.addEventListener('blur', buscar);
    cep.addEventListener('keydown', function (e) {
      if (e.key === 'Enter') { e.preventDefault(); buscar(); }
    });
  }

  /* ---------------- copiar com feedback ---------------- */

  /* Link da área do inquilino com token revogável/expirável (009).
   * O link antigo só com o ID do contrato não dá mais acesso: quem
   * gera é o backend, e cada geração cria um token novo. */
  function gerarLinkInquilino(contratoId) {
    return fetch('/api/contratos/' + encodeURIComponent(contratoId) +
                 '/link-inquilino', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: '{}'
    }).then(function (r) {
      return r.json().then(function (j) {
        if (!r.ok || !j.link) throw new Error(j.erro || 'Não foi possível gerar o link.');
        return j.link.charAt(0) === '/' ? location.origin + j.link : j.link;
      });
    });
  }

  /* Cobrar no WhatsApp: gera o link com token e abre a conversa.
   * mensagemSemLink é o texto antes de "Pague pelo link: ...". */
  function abrirCobrancaWhatsApp(telefone, contratoId, mensagemSemLink, botao) {
    var original = botao ? botao.textContent : '';
    if (botao) { botao.disabled = true; botao.textContent = 'Gerando link...'; }
    return gerarLinkInquilino(contratoId).then(function (link) {
      var url = linkWhatsApp(telefone, mensagemSemLink + ' Pague pelo link: ' + link);
      if (url) window.open(url, '_blank', 'noopener');
      else alert('Cadastre o WhatsApp do inquilino para cobrar por aqui.');
    }).catch(function (e) {
      alert(e.message || 'Não foi possível gerar o link de cobrança.');
    }).then(function () {
      if (botao) { botao.disabled = false; botao.textContent = original; }
    });
  }

  function copiarTexto(texto, botao) {
    var original = botao ? botao.textContent : '';
    function feedback(ok) {
      if (!botao) return;
      botao.textContent = ok ? 'Copiado!' : 'Não foi possível copiar';
      setTimeout(function () { botao.textContent = original; }, 2500);
    }
    function viaTextarea() {
      try {
        var ta = document.createElement('textarea');
        ta.value = texto;
        ta.setAttribute('readonly', '');
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        var ok = document.execCommand('copy');
        document.body.removeChild(ta);
        return ok;
      } catch (e) {
        return false;
      }
    }
    var promessa;
    if (typeof navigator !== 'undefined' && navigator.clipboard && navigator.clipboard.writeText) {
      promessa = navigator.clipboard.writeText(texto).then(
        function () { return true; },
        function () { return viaTextarea(); }
      );
    } else {
      promessa = Promise.resolve(viaTextarea());
    }
    return promessa.then(function (ok) { feedback(ok); return ok; });
  }

  /* ---------------- ajuda de validação nos formulários ---------------- */

  // Marca o campo, mostra a mensagem no status e foca. Retorna false p/ uso
  // direto no submit: if (!F.erroNoCampo(input, 'msg', statusEl)) return;
  function erroNoCampo(input, mensagem, statusEl) {
    if (input) {
      input.setAttribute('aria-invalid', 'true');
      if (input.focus) input.focus();
    }
    if (statusEl) {
      statusEl.textContent = ' ' + mensagem;
      statusEl.className = '';
    }
    return false;
  }

  /* ---------------- ligação automática via data-* ---------------- */

  function ligarAutomaticos(raiz) {
    var escopo = raiz || document;
    escopo.querySelectorAll('[data-mascara]').forEach(function (input) {
      aplicarMascara(input, input.getAttribute('data-mascara'));
    });
    escopo.querySelectorAll('[data-viacep-endereco]').forEach(function (cep) {
      ligarViaCEP({
        cep: cep,
        endereco: cep.getAttribute('data-viacep-endereco'),
        cidade: cep.getAttribute('data-viacep-cidade'),
        uf: cep.getAttribute('data-viacep-uf'),
        status: cep.getAttribute('data-viacep-status')
      });
    });
  }

  var Formularios = {
    somenteDigitos: somenteDigitos,
    digitosTelefone: digitosTelefone,
    mascaraCPF: mascaraCPF,
    mascaraCNPJ: mascaraCNPJ,
    mascaraCpfCnpj: mascaraCpfCnpj,
    mascaraCEP: mascaraCEP,
    mascaraWhatsApp: mascaraWhatsApp,
    mascaraMoeda: mascaraMoeda,
    aplicarMascara: aplicarMascara,
    validarCPF: validarCPF,
    validarCNPJ: validarCNPJ,
    validarCpfCnpj: validarCpfCnpj,
    validarWhatsApp: validarWhatsApp,
    validarCEP: validarCEP,
    linkWhatsApp: linkWhatsApp,
    parseValor: parseValor,
    formatarValor: formatarValor,
    formatarReais: formatarReais,
    buscarViaCEP: buscarViaCEP,
    ligarViaCEP: ligarViaCEP,
    copiarTexto: copiarTexto,
    gerarLinkInquilino: gerarLinkInquilino,
    abrirCobrancaWhatsApp: abrirCobrancaWhatsApp,
    erroNoCampo: erroNoCampo,
    ligarAutomaticos: ligarAutomaticos
  };

  global.Formularios = Formularios;
  if (typeof module !== 'undefined' && module.exports) module.exports = Formularios;

  if (typeof document !== 'undefined') {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', function () { ligarAutomaticos(); });
    } else {
      ligarAutomaticos();
    }
  }
})(typeof window !== 'undefined' ? window : globalThis);
