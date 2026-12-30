import torch

from core.Loteria import Loteria


def extrair_resultados(download: list,
                       quantidade_numeros_resultado: int = 6,
                       menor_numero: int = 1,
                       maior_numero: int = 60):
    concursos = list()
    features = list()
    labels = list()
    invalidos = list()

    for indice, row in enumerate(download):
        try:
            if row is None or len(row) < quantidade_numeros_resultado + 2:
                raise ValueError("linha incompleta")

            concurso = int(row[0])
            numeros = [int(numero) for numero in row[1:quantidade_numeros_resultado + 1]]
            rotulo = row[quantidade_numeros_resultado + 1]
            float(rotulo)

            if any(numero < menor_numero or numero > maior_numero for numero in numeros):
                raise ValueError("número fora do intervalo")

            concursos.append(concurso)
            features.append(sorted(numeros))
            labels.append([rotulo])
        except (TypeError, ValueError) as erro:
            invalidos.append({
                "indice": indice,
                "linha": list(row) if row is not None else row,
                "motivo": str(erro)
            })

    ordem = sorted(range(len(concursos)), key=lambda indice: concursos[indice])

    return {
        "concursos": [concursos[indice] for indice in ordem],
        "features": [features[indice] for indice in ordem],
        "labels": [labels[indice] for indice in ordem],
        "invalidos": invalidos
    }


def excede_limite_duplicados(aposta: list,
                             conjuntos_referencia: list,
                             limite_numeros_comuns: int) -> bool:
    conjunto_aposta = set(aposta)
    return any(len(conjunto_aposta.intersection(referencia)) > limite_numeros_comuns
               for referencia in conjuntos_referencia)


def verificar_duplicidade_entre_apostas(apostas: list,
                                        limite_numeros_comuns: int) -> list:
    violacoes = list()
    conjuntos = [set(aposta) for aposta in apostas]

    for indice_a in range(len(conjuntos)):
        for indice_b in range(indice_a + 1, len(conjuntos)):
            comuns = sorted(conjuntos[indice_a].intersection(conjuntos[indice_b]))
            if len(comuns) > limite_numeros_comuns:
                violacoes.append({
                    "indice_a": indice_a,
                    "indice_b": indice_b,
                    "aposta_a": apostas[indice_a],
                    "aposta_b": apostas[indice_b],
                    "numeros_comuns": comuns
                })

    return violacoes


def gerar_aposta(loteria: Loteria,
                 esperados: list,
                 janela_expurgo_resultados: int,
                 percentual_minimo_aprovacao: float,
                 limite_numeros_comuns: int,
                 max_tentativas: int = None):
    if janela_expurgo_resultados > 0:
        janela = list(esperados[-janela_expurgo_resultados:])
    else:
        janela = list(esperados)

    if not janela:
        raise ValueError("Não há histórico suficiente para validar a aposta")

    conjuntos_janela = [set(row) for row in janela]
    total_janela = len(conjuntos_janela)
    melhor_aposta = None
    melhor_ratio = -1.0
    tentativa = 0

    while max_tentativas is None or tentativa < max_tentativas:
        tentativa += 1
        loteria.gerar_aposta()
        candidata = list(loteria.aposta_candidata)

        aprovadas = sum(1 for row in conjuntos_janela
                        if not excede_limite_duplicados(candidata, [row], limite_numeros_comuns))
        ratio = (aprovadas / total_janela) * 100

        if ratio > melhor_ratio:
            melhor_ratio = ratio
            melhor_aposta = candidata

        if tentativa % 1000 == 0:
            print(f"Filtro: {tentativa} tentativas | melhor ratio={melhor_ratio:.2f}%", flush=True)

        if ratio >= percentual_minimo_aprovacao:
            return {
                "sucesso": True,
                "aposta": candidata,
                "tentativas": tentativa,
                "resultados_avaliados": total_janela,
                "ratio": ratio,
                "melhor_ratio": melhor_ratio,
                "melhor_aposta": melhor_aposta
            }

    return {
        "sucesso": False,
        "aposta": None,
        "tentativas": tentativa,
        "resultados_avaliados": total_janela,
        "ratio": None,
        "melhor_ratio": melhor_ratio,
        "melhor_aposta": melhor_aposta
    }


def apostas_to_tensor(apostas: list, tamanho_entrada: int = 60, offset_entrada: int = 1):
    tensor = torch.zeros(len(apostas), tamanho_entrada)

    if not apostas:
        return tensor

    indices = torch.tensor(apostas, dtype=torch.long) - offset_entrada
    if indices.min().item() < 0 or indices.max().item() >= tamanho_entrada:
        raise ValueError("Número fora do intervalo do template")

    tensor[torch.arange(len(apostas)).unsqueeze(1), indices] = 1

    return tensor


def aposta_to_tensor(aposta: list, tamanho_entrada: int = 60, offset_entrada: int = 1):
    return apostas_to_tensor([aposta], tamanho_entrada, offset_entrada)


def features_to_tensor(features: list, tamanho_entrada: int = 60, offset_entrada: int = 1):
    return apostas_to_tensor(features, tamanho_entrada, offset_entrada)


def label_to_tensor(labels: list):
    return torch.tensor([float(label[0]) for label in labels],
                        dtype=torch.float32).unsqueeze(1)
