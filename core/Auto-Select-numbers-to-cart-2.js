let jogos = [
    [3, 12, 18, 20, 25, 59],
    [3, 6, 9, 10, 12, 57],
    [3, 4, 5, 12, 20, 55],
    [1, 12, 18, 20, 30, 38],
    [3, 6, 12, 13, 18, 38]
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
    window.location.href = "https://www.loteriasonline.caixa.gov.br/silce-web/#/mega-sena/especial";
});
