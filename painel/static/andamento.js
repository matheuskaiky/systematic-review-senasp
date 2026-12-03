// Andamento da execução paga: pergunta ao painel, a cada poucos segundos e só com a aba visível, como vai a
// execução, e atualiza os cartões. Sem JavaScript a página funciona igual: mostra os números do momento em que
// foi aberta.
(function () {
  var caixa = document.getElementById("andamento");
  if (!caixa) { return; }

  var url = caixa.getAttribute("data-andamento-url");
  var intervaloTexto = caixa.getAttribute("data-proxima-em-s");
  if (!url || !intervaloTexto || !/^[1-9][0-9]{0,3}$/.test(intervaloTexto)) { return; }

  var intervaloS = Number(intervaloTexto);
  if (intervaloS < 1 || intervaloS > 3600) { return; }

  var ativo = true;
  var emVoo = false;
  var timer = null;

  function visivel() {
    return document.visibilityState === "visible";
  }

  function cancelarTimer() {
    if (timer !== null) {
      clearTimeout(timer);
      timer = null;
    }
  }

  function definirTexto(id, texto) {
    var el = document.getElementById(id);
    if (el) { el.textContent = texto; }
  }

  function respostaValida(d) {
    if (!d || typeof d !== "object" || Array.isArray(d)) { return false; }
    if (typeof d.terminado !== "boolean") { return false; }
    if (typeof d.estado_rotulo !== "string") { return false; }
    if (!Number.isSafeInteger(d.chamadas) || d.chamadas < 0) { return false; }
    if (!Number.isSafeInteger(d.com_erro) || d.com_erro < 0) { return false; }
    if (d.custo_texto !== null && typeof d.custo_texto !== "string") { return false; }
    if (typeof d.ultima_chamada_texto !== "string") { return false; }
    if (!d.terminado) {
      if (!Number.isSafeInteger(d.proxima_em_s) || d.proxima_em_s < 1 || d.proxima_em_s > 3600) {
        return false;
      }
    }
    return true;
  }

  function falhar() {
    if (!ativo) { return; }
    ativo = false;
    cancelarTimer();
    if (document.getElementById("andamento-falhou")) { return; }
    var p = document.createElement("p");
    p.className = "aviso";
    p.setAttribute("role", "status");
    p.id = "andamento-falhou";
    p.textContent = "Não foi possível atualizar o andamento. Recarregue a página para tentar de novo.";
    if (caixa.parentNode) {
      caixa.parentNode.insertBefore(p, caixa.nextSibling);
    }
  }

  function agendar(segundos) {
    cancelarTimer();
    if (ativo && !emVoo && visivel()) {
      timer = setTimeout(buscar, segundos * 1000);
    }
  }

  function aplicar(d) {
    definirTexto("andamento-estado", d.estado_rotulo);
    definirTexto("andamento-chamadas", String(d.chamadas));
    definirTexto("andamento-com-erro", String(d.com_erro));
    if (typeof d.custo_texto === "string") {
      definirTexto("andamento-custo", d.custo_texto);
    }
    definirTexto("andamento-ultima", d.ultima_chamada_texto);
    if (d.terminado) {
      ativo = false;
      cancelarTimer();
      return;
    }
    if (visivel()) {
      agendar(d.proxima_em_s);
    }
  }

  function buscar() {
    if (!ativo || emVoo) { return; }
    cancelarTimer();
    emVoo = true;
    fetch(url, { headers: { "Accept": "application/json" }, credentials: "same-origin" })
      .then(function (resp) {
        if (resp.status !== 200) { throw new Error("status"); }
        return resp.json();
      })
      .then(function (dados) {
        emVoo = false;
        if (!respostaValida(dados)) {
          falhar();
          return;
        }
        aplicar(dados);
      })
      .catch(function () {
        emVoo = false;
        falhar();
      });
  }

  document.addEventListener("visibilitychange", function () {
    if (!ativo) { return; }
    if (!visivel()) {
      cancelarTimer();
      return;
    }
    if (!emVoo && timer === null) {
      buscar();
    }
  });

  if (visivel()) {
    agendar(intervaloS);
  }
})();
