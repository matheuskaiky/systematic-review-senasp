// Listas longas da Nova execução (aba Busca: UFs e termos): um campo para filtrar, as fichas do que está marcado e a contagem
// na legenda. Sem JavaScript a página é a de antes. O script não envia nada, não muda `name`, `value` nem o estado `checked`
// (exceto pelo botão de desmarcar de cada ficha) e monta os elementos só com `createElement` e `textContent`.
(function () {
  "use strict";

  // Texto sem acento e em minúsculas, para o filtro: a marca combinante do NFD sai, e "São" casa com "sao".
  function normalizar(texto) {
    return texto.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
  }

  // Texto de uma opção para o filtro: o código e a descrição unidos por um espaço ("PI Piauí").
  function textoDaOpcao(rotulo) {
    var codigo = rotulo.querySelector(".ep-termo").textContent;
    var resto = [];
    rotulo.querySelectorAll("span").forEach(function (s) {
      if (!s.classList.contains("ep-termo")) { resto.push(s.textContent); }
    });
    return resto.length ? codigo + " " + resto.join(" ") : codigo;
  }

  function montar(conjunto) {
    var legenda = conjunto.querySelector(":scope > legend");
    var textoLegenda = legenda.textContent;
    var rotulos = Array.from(conjunto.children).filter(function (el) {
      return el.tagName === "LABEL" && el.classList.contains("ep-opcao");
    });
    var todosDesativados = rotulos.length > 0 && rotulos.every(function (r) { return r.querySelector("input").disabled; });

    conjunto.classList.add("ep-com-filtro");

    var filtro = document.createElement("input");
    filtro.type = "search";
    filtro.className = "ep-filtro";
    filtro.placeholder = "Filtrar";
    filtro.setAttribute("aria-label", "Filtrar: " + textoLegenda);
    filtro.disabled = todosDesativados;

    var fichas = document.createElement("ul");
    fichas.className = "ep-fichas";
    fichas.setAttribute("aria-label", "Marcados: " + textoLegenda);

    var lista = document.createElement("div");
    lista.className = "ep-opcoes-lista";

    var contagem = document.createElement("span");
    contagem.className = "ep-contagem";

    legenda.after(filtro);
    filtro.after(fichas);
    fichas.after(lista);
    rotulos.forEach(function (r) { lista.appendChild(r); });
    legenda.appendChild(document.createTextNode(" "));
    legenda.appendChild(contagem);

    function marcados() {
      return rotulos.filter(function (r) { return r.querySelector("input").checked; });
    }

    // Refaz as fichas (na ordem das opções) e a contagem a partir do estado atual das caixas.
    function atualizar() {
      while (fichas.firstChild) { fichas.removeChild(fichas.firstChild); }
      marcados().forEach(function (r) {
        var codigo = r.querySelector(".ep-termo").textContent;
        var ficha = document.createElement("li");
        ficha.className = "ep-ficha";
        ficha.appendChild(document.createTextNode(codigo + " "));
        var remover = document.createElement("button");
        remover.type = "button";
        remover.className = "ep-ficha-remover";
        remover.textContent = "×";
        remover.setAttribute("aria-label", "Desmarcar " + codigo);
        remover.disabled = todosDesativados;
        remover.addEventListener("click", function () {
          r.querySelector("input").checked = false;
          atualizar();
          filtro.focus();
        });
        ficha.appendChild(remover);
        fichas.appendChild(ficha);
      });
      var n = marcados().length;
      contagem.textContent = n === 0 ? "(nenhum marcado)" : n === 1 ? "(1 marcado)" : "(" + n + " marcados)";
    }

    // Esconde as opções cujo texto não contém o que foi digitado (sem acento, minúsculas, pontas aparadas).
    function filtrar() {
      var termo = normalizar(filtro.value.trim());
      rotulos.forEach(function (r) {
        r.hidden = termo !== "" && normalizar(textoDaOpcao(r)).indexOf(termo) === -1;
      });
    }

    filtro.addEventListener("input", filtrar);
    filtro.addEventListener("keydown", function (e) {
      if (e.key === "Enter") { e.preventDefault(); }
      if (e.key === "Escape") { filtro.value = ""; filtrar(); }
    });
    conjunto.addEventListener("change", function (e) {
      if (e.target.type === "checkbox") { atualizar(); }
    });

    atualizar();
  }

  Array.from(document.querySelectorAll("fieldset[data-escolha]")).forEach(montar);
})();
