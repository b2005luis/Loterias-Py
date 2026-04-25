let jogos = [
   [4, 9, 24, 26, 43, 50],
   [11, 14, 28, 36, 41, 52],
   [5, 23, 50, 51, 52, 56],
   [3, 4, 12, 19, 31, 44],
   [6, 8, 15, 27, 38, 42]
];

function marcarJogo(jogo) {
    jogo.map(function (n) {
        n = (n < 10) ? ("#n0" + n) : ("#n" + n);
        document.querySelector(n).click();
    });
}

jogos.forEach(function (jogo) {
    marcarJogo(jogo);
    document.querySelector("#colocarnocarrinho").click();
    window.location.href = "https://www.loteriasonline.caixa.gov.br/silce-web/#/mega-sena";
});
