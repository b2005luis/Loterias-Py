import torch

from core.Loteria import Loteria


def extrair_resultados(download: list,
                       quantidade_numeros: int = 6,
                       menor_numero: int = 1,
                       maior_numero: int = 60):
    concursos = list()
    features = list()
    labels = list()
    invalidos = list()

    for indice, row in enumerate(download):
        try:
            if row is None or len(row) < quantidade_numeros + 2:
                raise ValueError("linha incompleta")

            concurso = int(row[0])
            numeros = [int(numero) for numero in row[1:quantidade_numeros + 1]]
            rotulo = row[quantidade_numeros + 1]
            float(rotulo)

            if len(set(numeros)) != quantidade_numeros:
                raise ValueError("números duplicados")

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


def gerar_aposta(loteria: Loteria,
                 esperados: list,
                 expurgo: int,
                 ratio_minimo: float,
                 limite_duplicados: int,
                 max_tentativas: int = None):
    if expurgo > 0:
        janela = list(esperados[-expurgo:])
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
        conjunto_candidata = set(candidata)

        aprovadas = sum(1 for row in conjuntos_janela
                        if len(conjunto_candidata.intersection(row)) <= limite_duplicados)
        ratio = (aprovadas / total_janela) * 100

        if ratio > melhor_ratio:
            melhor_ratio = ratio
            melhor_aposta = candidata

        if tentativa % 1000 == 0:
            print(f"Filtro: {tentativa} tentativas | melhor ratio={melhor_ratio:.2f}%", flush=True)

        if ratio >= ratio_minimo:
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


def apostas_to_tensor(apostas: list, quantidade_numeros: int = 60):
    tensor = torch.zeros(len(apostas), quantidade_numeros)

    if not apostas:
        return tensor

    indices = torch.tensor(apostas, dtype=torch.long) - 1
    tensor[torch.arange(len(apostas)).unsqueeze(1), indices] = 1

    return tensor


def aposta_to_tensor(aposta: list, quantidade_numeros: int = 60):
    return apostas_to_tensor([aposta], quantidade_numeros)


def features_to_tensor(features: list, quantidade_numeros: int = 60):
    return apostas_to_tensor(features, quantidade_numeros)


def label_to_tensor(labels: list):
    return torch.tensor([float(label[0]) for label in labels],
                        dtype=torch.float32).unsqueeze(1)
