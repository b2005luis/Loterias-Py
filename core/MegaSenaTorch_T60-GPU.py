import os

import torch
from torch.utils.data import TensorDataset

from core.Loteria import Loteria
from core.MegaSenaTorch_Functions import apostas_to_tensor, extrair_resultados, features_to_tensor, gerar_aposta, label_to_tensor
from core.MegaSena_Updates import atualizar_base_historica
from core.networks.LoteriaNNTorch import LoteriaNNTorch
from repository.ApostaCandidataRepository import ApostaCandidataRepository
from repository.MySQLDatabase import MySQLDatabase
from repository.ResultadoRepository import MegaSenaResultadoRepository

# todo Regulagem de parâmetros
parameters = {
    "network": {
        "input_size": 60,
        "hidden_size": 120,
        "output_size": 1,
        "learning_rate": 0.005,
        "weight_decay": 0.07,
        "train_epochs": 1000,
        "state_path": "./networks/state"
    },
    "quantidade_numeros": 6,
    "quantidade_jogos": 5,
    "expurgo_apostas_recentes": 0,
    "expurgo": 5000,
    "limite_duplicados": 3,
    "ratio_minimo": 100,
    "taxa_classificacao": 0.95,
    "fazer_previsao": True,
    "inferir_chutes": True,
    "atualizar_base_resultados": False,
    "modo_treino": False,
    "quantidade_testes": 500,
    "max_tentativas_por_aposta": None,
    "max_tentativas_geracao": None,
    "tamanho_lote_inferencia": 64,
    "aceitar_melhor_esforco": False
}


def obter_dispositivo():
    if torch.cuda.is_available():
        return torch.device("cuda")
    return torch.device("cpu")


def formatar_aposta(aposta: list):
    if not aposta:
        return "-"
    return " ".join(f"{numero:02d}" for numero in aposta)


def calcular_metricas_regressao(predicoes, alvos):
    erro = predicoes - alvos
    return {
        "mae": erro.abs().mean().item(),
        "rmse": erro.pow(2).mean().sqrt().item()
    }


def gerar_candidata(loteria: Loteria, historico: list, parameters: dict):
    if parameters["inferir_chutes"]:
        filtro = gerar_aposta(loteria=loteria,
                              esperados=historico,
                              expurgo=parameters["expurgo"],
                              ratio_minimo=parameters["ratio_minimo"],
                              limite_duplicados=parameters["limite_duplicados"],
                              max_tentativas=parameters["max_tentativas_por_aposta"])

        if filtro["sucesso"]:
            return filtro["aposta"], filtro

        if parameters["aceitar_melhor_esforco"] and filtro["melhor_aposta"] is not None:
            return filtro["melhor_aposta"], filtro

        return None, filtro

    loteria.gerar_aposta()
    return list(loteria.aposta_candidata), {
        "sucesso": True,
        "tentativas": 1,
        "resultados_avaliados": 0,
        "ratio": None,
        "melhor_ratio": None,
        "melhor_aposta": None
    }


def pontuar_candidatas(network: LoteriaNNTorch, apostas: list, device, input_size: int):
    if not apostas:
        return list()

    with torch.no_grad():
        tensor = apostas_to_tensor(apostas, input_size).to(device)
        predicoes = network(tensor).squeeze(1).cpu().tolist()

    return [float(score) for score in predicoes]


def gerar_apostas(loteria: Loteria,
                  network: LoteriaNNTorch,
                  historico: list,
                  parameters: dict,
                  device,
                  apostaCandidataRepository: ApostaCandidataRepository = None):
    estatisticas = {
        "candidatas_geradas": 0,
        "candidatas_unicas": 0,
        "duplicadas": 0,
        "tentativas_filtro": 0,
        "rejeitadas_filtro": 0,
        "fallback_melhor_esforco": 0,
        "rejeitadas_score": 0,
        "selecionadas": 0,
        "lotes_processados": 0,
        "melhor_score": None
    }

    selecionadas = list()
    candidatas_vistas = set()
    interromper = False
    max_candidatas = parameters["max_tentativas_geracao"]

    while (len(selecionadas) < parameters["quantidade_jogos"]
           and (max_candidatas is None or estatisticas["candidatas_geradas"] < max_candidatas)
           and not interromper):
        lote = list()
        limite_lote = parameters["tamanho_lote_inferencia"]

        if not parameters["fazer_previsao"]:
            limite_lote = min(limite_lote, parameters["quantidade_jogos"] - len(selecionadas))

        while (len(lote) < limite_lote
               and (max_candidatas is None or estatisticas["candidatas_geradas"] < max_candidatas)):
            aposta, filtro = gerar_candidata(loteria=loteria,
                                             historico=historico,
                                             parameters=parameters)

            estatisticas["tentativas_filtro"] += filtro.get("tentativas", 1)

            if aposta is None:
                estatisticas["rejeitadas_filtro"] += 1
                interromper = True
                break

            estatisticas["candidatas_geradas"] += 1

            if filtro.get("sucesso") is False:
                estatisticas["fallback_melhor_esforco"] += 1

            chave = tuple(aposta)
            if chave in candidatas_vistas:
                estatisticas["duplicadas"] += 1
                continue

            candidatas_vistas.add(chave)
            estatisticas["candidatas_unicas"] += 1
            lote.append(aposta)

        if not lote:
            break

        if parameters["fazer_previsao"]:
            scores = pontuar_candidatas(network=network,
                                        apostas=lote,
                                        device=device,
                                        input_size=parameters["network"]["input_size"])
        else:
            scores = [None] * len(lote)

        if parameters["fazer_previsao"]:
            melhores_scores = [score for score in scores if score is not None and score == score]
            if melhores_scores:
                melhor_lote = max(melhores_scores)
                if estatisticas["melhor_score"] is None or melhor_lote > estatisticas["melhor_score"]:
                    estatisticas["melhor_score"] = melhor_lote

        ordem = sorted(range(len(lote)),
                       key=lambda indice: scores[indice] if scores[indice] is not None else float("-inf"),
                       reverse=True)

        for indice in ordem:
            if len(selecionadas) >= parameters["quantidade_jogos"]:
                break

            aposta = lote[indice]
            score = scores[indice]

            if parameters["fazer_previsao"] and (score is None or not score >= parameters["taxa_classificacao"]):
                estatisticas["rejeitadas_score"] += 1
                continue

            selecionadas.append({
                "aposta": aposta,
                "score": score
            })
            loteria.apostas.append(aposta)
            estatisticas["selecionadas"] = len(selecionadas)

            if parameters["fazer_previsao"] and apostaCandidataRepository is not None:
                apostaCandidataRepository.cadastrar_aposta_candidata(aposta, f"{score:.2f}")

        estatisticas["lotes_processados"] += 1
        if estatisticas["lotes_processados"] % 10 == 0:
            melhor_score = estatisticas["melhor_score"]
            melhor_score_texto = f"{melhor_score:.4f}" if melhor_score is not None else "-"
            print(f"Inferência: {estatisticas['candidatas_geradas']} candidatas | "
                  f"selecionadas {len(selecionadas)}/{parameters['quantidade_jogos']} | "
                  f"melhor score={melhor_score_texto} taxa={parameters['taxa_classificacao']}", flush=True)

    return selecionadas, estatisticas


def exibir_codigo_apostas(selecionadas: list):
    print("\n=== Código para preenchimento de apostas ===")

    if not selecionadas:
        print("apostas = []")
        return

    print("apostas = [")
    for indice, item in enumerate(selecionadas):
        virgula = "," if indice < len(selecionadas) - 1 else ""
        print(f"    {item['aposta']}{virgula}")
    print("]")


def exibir_relatorio(selecionadas: list,
                     estatisticas: dict,
                     quantidade_numeros: int,
                     expectativa: set,
                     ultimo_concurso):
    print("\n=== Relatório de apostas ===")
    print(f"Último concurso conferido: {ultimo_concurso}")
    print(f"Apostas selecionadas: {len(selecionadas)}")

    if not selecionadas:
        print("Nenhuma aposta atingiu os critérios configurados.")

    for indice, item in enumerate(selecionadas, 1):
        aposta = item["aposta"]
        score = item["score"]
        acertos = sorted(set(aposta).intersection(expectativa))
        acuracia = (len(acertos) / quantidade_numeros) * 100
        score_texto = f"{score:.4f}" if score is not None else "não avaliada"

        print(f"#{indice} [{formatar_aposta(aposta)}] "
              f"score={score_texto} acertos={len(acertos)} ({acuracia:.1f}%) "
              f"-> {formatar_aposta(acertos)}")

    print(f"Candidatas geradas: {estatisticas['candidatas_geradas']} | "
          f"únicas: {estatisticas['candidatas_unicas']} | "
          f"duplicadas: {estatisticas['duplicadas']}")
    melhor_score = estatisticas.get("melhor_score")
    melhor_score_texto = f"{melhor_score:.4f}" if melhor_score is not None else "-"
    print(f"Filtro: tentativas={estatisticas['tentativas_filtro']} "
          f"rejeitadas={estatisticas['rejeitadas_filtro']} "
          f"fallback={estatisticas['fallback_melhor_esforco']} | "
          f"score rejeitadas={estatisticas['rejeitadas_score']} | "
          f"melhor score={melhor_score_texto}")

    exibir_codigo_apostas(selecionadas)


def mega_sena():
    device = obter_dispositivo()
    print(f"Dispositivo: {device}")

    network = LoteriaNNTorch(input_size=parameters["network"]["input_size"],
                             hidden_size=parameters["network"]["hidden_size"],
                             output_size=parameters["network"]["output_size"])
    network.to(device)

    database = MySQLDatabase()
    database.open_connection()

    if not database.is_connected():
        print("Não foi possível conectar ao banco de dados.")
        return

    try:
        resultadoRepository = MegaSenaResultadoRepository(database=database)
        apostaCandidataRepository = ApostaCandidataRepository(database=database)

        loteria = Loteria(quantidade_numeros=parameters["quantidade_numeros"],
                          quantidade_apostas=parameters["quantidade_jogos"])
        loteria.set_template_aposta(primeiro_numero=1, ultimo_numero=60)

        if parameters["atualizar_base_resultados"]:
            atualizar_base_historica(database=database)

        download = resultadoRepository.listar_resultados(
            "Concurso, Coluna1, Coluna2, Coluna3, Coluna4, Coluna5, Coluna6, Ganhadores")

        if not download:
            raise ValueError("Nenhum resultado encontrado na base de dados")

        dados = extrair_resultados(download=download,
                                   quantidade_numeros=parameters["quantidade_numeros"],
                                   menor_numero=1,
                                   maior_numero=60)

        if dados["invalidos"]:
            print(f"Aviso: {len(dados['invalidos'])} registro(s) inválido(s) ignorado(s).")
            for invalido in dados["invalidos"][:3]:
                print(f"  índice={invalido['indice']} motivo={invalido['motivo']}")

        x_data = dados["features"]
        y_data = dados["labels"]
        concursos = dados["concursos"]
        k = len(x_data)
        quantidade_testes = parameters["quantidade_testes"]

        if quantidade_testes <= 0 or k <= quantidade_testes:
            raise ValueError(f"Dados insuficientes: {k} registros para {quantidade_testes} teste(s)")

        inicio_teste = k - quantidade_testes
        train_x = x_data[:inicio_teste]
        train_y = y_data[:inicio_teste]
        test_x = x_data[inicio_teste:]
        test_y = y_data[inicio_teste:]
        test_concursos = concursos[inicio_teste:]

        ultimo_concurso = concursos[-1]
        expectativa = set(x_data[-1])

        print(f"Registros válidos: {k} | Treino: {inicio_teste} | "
              f"Teste: {quantidade_testes} | Último concurso: {ultimo_concurso}")
        print(f"Teste cronológico: concursos {test_concursos[0]} a {test_concursos[-1]}")

        if parameters["modo_treino"]:
            dataset = TensorDataset(features_to_tensor(train_x, parameters["network"]["input_size"]),
                                    label_to_tensor(train_y))
            x_test_tensor = features_to_tensor(test_x, parameters["network"]["input_size"])
            y_test_tensor = label_to_tensor(test_y)

            network.calibrate_loss(dataset,
                                   epochs=parameters["network"]["train_epochs"],
                                   learning_rate=parameters["network"]["learning_rate"],
                                   weight_decay=parameters["network"]["weight_decay"],
                                   device=device,
                                   progresso_a_cada=50)

            network.export_network(parameters["network"]["state_path"])

            network.eval()
            with torch.no_grad():
                predicoes = network(x_test_tensor.to(device))
                alvos = y_test_tensor.to(device)
                metricas = calcular_metricas_regressao(predicoes, alvos)

            print("\n=== Relatório de treinamento ===")
            print(f"MAE: {metricas['mae']:.4f} | RMSE: {metricas['rmse']:.4f}")
        else:
            if parameters["fazer_previsao"]:
                state_path = parameters["network"]["state_path"]
                state_file = os.path.join(state_path, "state_network")

                if not os.path.exists(state_file):
                    raise FileNotFoundError(f"Modelo não encontrado em {state_file}")

                network.load_state_dict(torch.load(state_file, map_location=device))
                network.to(device)
                network.eval()

            selecionadas, estatisticas = gerar_apostas(loteria=loteria,
                                                        network=network,
                                                        historico=x_data,
                                                        parameters=parameters,
                                                        device=device,
                                                        apostaCandidataRepository=apostaCandidataRepository)

            exibir_relatorio(selecionadas=selecionadas,
                             estatisticas=estatisticas,
                             quantidade_numeros=parameters["quantidade_numeros"],
                             expectativa=expectativa,
                             ultimo_concurso=ultimo_concurso)

    finally:
        database.close_connection()


if __name__ == "__main__":
    mega_sena()
