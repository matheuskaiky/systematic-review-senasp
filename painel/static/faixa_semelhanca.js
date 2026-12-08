/* Faixa de semelhança da busca por sentido: as duas alças não se cruzam e mostram os valores ao mover; o filtro vale ao aplicar. */
(function () {
  var minimo = document.getElementById("faixa-min");
  var maximo = document.getElementById("faixa-max");
  if (!minimo || !maximo) { return; }
  var trilho = document.querySelector("#faixa-semelhanca .faixa-trilho");
  var textoDe = document.getElementById("faixa-de");
  var textoAte = document.getElementById("faixa-ate");

  function atualizar() {
    var a = Number(minimo.value);
    var b = Number(maximo.value);
    if (textoDe) { textoDe.textContent = a + "%"; }
    if (textoAte) { textoAte.textContent = b + "%"; }
    if (trilho) {
      var inicio = Number(minimo.min);
      var span = (Number(minimo.max) - inicio) || 1;
      trilho.style.setProperty("--de-pct", ((a - inicio) / span * 100) + "%");
      trilho.style.setProperty("--ate-pct", ((b - inicio) / span * 100) + "%");
    }
  }

  minimo.addEventListener("input", function () {
    if (Number(minimo.value) > Number(maximo.value)) { minimo.value = maximo.value; }
    atualizar();
  });
  maximo.addEventListener("input", function () {
    if (Number(maximo.value) < Number(minimo.value)) { maximo.value = minimo.value; }
    atualizar();
  });
  atualizar();
})();
