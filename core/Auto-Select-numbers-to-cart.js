let apostas = [
    [2, 3, 10, 18, 42, 55],
    [6, 15, 34, 36, 48, 56],
    [5, 6, 8, 11, 53, 58],
    [7, 18, 23, 25, 32, 35],
    [13, 21, 24, 38, 45, 53],
    [6, 19, 27, 28, 45, 49],
    [14, 29, 30, 36, 44, 47],
    [5, 7, 19, 31, 33, 36],
    [3, 16, 39, 54, 58, 60],
    [10, 20, 34, 43, 44, 53]
];

function marcarJogo(jogo) {
    jogo.map(function (n) {
        n = (n < 10) ? ("#n0" + n) : ("#n" + n);
        document.querySelector(n).click();
    });
}

apostas.forEach(function (jogo) {
    marcarJogo(jogo);
    document.querySelector("#colocarnocarrinho").click();
    window.location.href = "https://www.loteriasonline.caixa.gov.br/silce-web/#/mega-sena";
});
