import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import torch
from torch.utils.data import TensorDataset

from core.Loteria import Loteria
from core.MegaSenaTorch_Functions import apostas_to_tensor, excede_limite_duplicados, extrair_resultados, \
    features_to_tensor, gerar_aposta, label_to_tensor, verificar_duplicidade_entre_apostas
from core.MegaSena_Updates import atualizar_base_historica
from core.networks.LoteriaNNTorch import LoteriaNNTorch
from repository.ApostaCandidataRepository import ApostaCandidataRepository
from repository.MySQLDatabase import MySQLDatabase
from repository.ResultadoRepository import MegaSenaResultadoRepository

# todo Regulagem de parâmetros
parameters = {
    "network": {
        "hidden_size": 256,
        "output_size": 1,
        "layers": 1,
        "learning_rate": 1e-3,
        "weight_decay": 2e-5,
        "train_epochs": 500,
        "state_path": "./core/networks/state"
    },
    "quantidade_numeros_aposta": 6,
    "quantidade_numeros_resultado": 6,
    "template_minimo": 1,
    "template_maximo": 60,
    "quantidade_apostas": 10,
    "janela_expurgo_resultados": 0,
    "limite_numeros_comuns": 1,
    "percentual_minimo_aprovacao": 100,
    "score_minimo": 1,
    "usar_previsao_rede": True,
    "filtrar_por_historico": True,
    "persistir_apostas_candidatas": False,
    "atualizar_base_resultados": False,
    "treinar_modelo": False,
    "quantidade_testes_validacao": 100,
    "max_tentativas_por_aposta": 1,
    "max_candidatas_geracao": 1000,
    "tamanho_lote_inferencia": 100,
    "aceitar_melhor_candidata_fallback": True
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


def validar_parameters(parameters: dict):
    template_minimo = parameters["template_minimo"]
    template_maximo = parameters["template_maximo"]
    tamanho_template = template_maximo - template_minimo + 1

    if template_minimo < 1 or template_maximo <= template_minimo:
        raise ValueError("template_minimo/template_maximo inválidos")

    if parameters["quantidade_numeros_aposta"] <= 0 or parameters["quantidade_numeros_aposta"] > tamanho_template:
        raise ValueError("quantidade_numeros_aposta inválida para o template")

    if parameters["quantidade_numeros_resultado"] <= 0 or parameters["quantidade_numeros_resultado"] > tamanho_template:
        raise ValueError("quantidade_numeros_resultado inválida para o template")

    if parameters["quantidade_apostas"] <= 0:
        raise ValueError("quantidade_apostas deve ser maior que zero")

    if parameters["janela_expurgo_resultados"] < 0:
        raise ValueError("janela_expurgo_resultados não pode ser negativa")

    limite_maximo_util = min(parameters["quantidade_numeros_aposta"],
                             parameters["quantidade_numeros_resultado"])
    if not 0 <= parameters["limite_numeros_comuns"] < limite_maximo_util:
        raise ValueError("limite_numeros_comuns deve ser menor que a menor quantidade de números")

    if not 0 <= parameters["percentual_minimo_aprovacao"] <= 100:
        raise ValueError("percentual_minimo_aprovacao deve estar entre 0 e 100")

    if parameters["quantidade_testes_validacao"] <= 0:
        raise ValueError("quantidade_testes_validacao deve ser maior que zero")

    if parameters["tamanho_lote_inferencia"] <= 0:
        raise ValueError("tamanho_lote_inferencia deve ser maior que zero")

    for chave in ("max_tentativas_por_aposta", "max_candidatas_geracao"):
        valor = parameters[chave]
        if valor is not None and valor <= 0:
            raise ValueError(f"{chave} deve ser None ou maior que zero")

    if parameters["atualizar_base_resultados"] and parameters["quantidade_numeros_resultado"] != 6:
        raise ValueError("atualizar_base_resultados só suporta resultados de 6 dezenas")


def obter_dimensoes_entrada(parameters: dict):
    tamanho_entrada = parameters["template_maximo"] - parameters["template_minimo"] + 1
    return tamanho_entrada, parameters["template_minimo"]


def montar_colunas_resultados(quantidade_numeros_resultado: int) -> str:
    colunas = ["Concurso"]
    colunas.extend(f"Coluna{indice}" for indice in range(1, quantidade_numeros_resultado + 1))
    colunas.append("Ganhadores")
    return ", ".join(colunas)


def gerar_candidata(loteria: Loteria, historico: list, parameters: dict):
    if parameters["filtrar_por_historico"]:
        filtro = gerar_aposta(loteria=loteria,
                              esperados=historico,
                              janela_expurgo_resultados=parameters["janela_expurgo_resultados"],
                              percentual_minimo_aprovacao=parameters["percentual_minimo_aprovacao"],
                              limite_numeros_comuns=parameters["limite_numeros_comuns"],
                              max_tentativas=parameters["max_tentativas_por_aposta"])

        if filtro["sucesso"]:
            return filtro["aposta"], filtro

        if parameters["aceitar_melhor_candidata_fallback"] and filtro["melhor_aposta"] is not None:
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


def pontuar_candidatas(network: LoteriaNNTorch, apostas: list, device, tamanho_entrada: int, offset_entrada: int):
    if not apostas:
        return list()

    with torch.no_grad():
        tensor = apostas_to_tensor(apostas, tamanho_entrada, offset_entrada).to(device)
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
        "rejeitadas_duplicadas": 0,
        "selecionadas": 0,
        "lotes_processados": 0,
        "melhor_score": None
    }

    tamanho_entrada, offset_entrada = obter_dimensoes_entrada(parameters)
    selecionadas = list()
    selecionadas_conjuntos = list()
    candidatas_vistas = set()
    interromper = False
    max_candidatas = parameters["max_candidatas_geracao"]

    while (len(selecionadas) < parameters["quantidade_apostas"]
           and (max_candidatas is None or estatisticas["candidatas_geradas"] < max_candidatas)
           and not interromper):
        lote = list()
        limite_lote = parameters["tamanho_lote_inferencia"]

        if not parameters["usar_previsao_rede"]:
            limite_lote = min(limite_lote, parameters["quantidade_apostas"] - len(selecionadas))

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

            fallback = filtro.get("sucesso") is False
            if fallback:
                estatisticas["fallback_melhor_esforco"] += 1

            chave = tuple(aposta)
            if chave in candidatas_vistas:
                estatisticas["duplicadas"] += 1
                continue

            candidatas_vistas.add(chave)
            estatisticas["candidatas_unicas"] += 1
            lote.append({
                "aposta": aposta,
                "fallback": fallback,
                "melhor_ratio": filtro.get("melhor_ratio")
            })

        if not lote:
            break

        if parameters["usar_previsao_rede"]:
            scores = pontuar_candidatas(network=network,
                                        apostas=[item["aposta"] for item in lote],
                                        device=device,
                                        tamanho_entrada=tamanho_entrada,
                                        offset_entrada=offset_entrada)
        else:
            scores = [None] * len(lote)

        if parameters["usar_previsao_rede"]:
            melhores_scores = [score for score in scores if score is not None and score == score]
            if melhores_scores:
                melhor_lote = max(melhores_scores)
                if estatisticas["melhor_score"] is None or melhor_lote > estatisticas["melhor_score"]:
                    estatisticas["melhor_score"] = melhor_lote

        ordem = sorted(range(len(lote)),
                       key=lambda indice: scores[indice] if scores[indice] is not None else float("-inf"),
                       reverse=True)

        for indice in ordem:
            if len(selecionadas) >= parameters["quantidade_apostas"]:
                break

            item = lote[indice]
            aposta = item["aposta"]
            score = scores[indice]

            if parameters["usar_previsao_rede"] and (score is None or not score >= parameters["score_minimo"]):
                estatisticas["rejeitadas_score"] += 1
                continue

            if excede_limite_duplicados(aposta, selecionadas_conjuntos, parameters["limite_numeros_comuns"]):
                estatisticas["rejeitadas_duplicadas"] += 1
                continue

            selecionadas.append({
                "aposta": aposta,
                "score": score,
                "fallback": item["fallback"],
                "melhor_ratio": item["melhor_ratio"]
            })
            selecionadas_conjuntos.append(set(aposta))
            loteria.apostas.append(aposta)
            estatisticas["selecionadas"] = len(selecionadas)

            if parameters["usar_previsao_rede"] and apostaCandidataRepository is not None:
                apostaCandidataRepository.cadastrar_aposta_candidata(aposta, f"{score:.2f}")

        estatisticas["lotes_processados"] += 1
        if estatisticas["lotes_processados"] % 10 == 0:
            melhor_score = estatisticas["melhor_score"]
            melhor_score_texto = f"{melhor_score:.4f}" if melhor_score is not None else "-"
            print(f"Inferência: {estatisticas['candidatas_geradas']} candidatas | "
                  f"selecionadas {len(selecionadas)}/{parameters['quantidade_apostas']} | "
                  f"melhor score={melhor_score_texto} taxa={parameters['score_minimo']}", flush=True)

    violacoes = verificar_duplicidade_entre_apostas(
        [item["aposta"] for item in selecionadas],
        parameters["limite_numeros_comuns"])
    if violacoes:
        estatisticas["duplicadas_entre_selecionadas"] = len(violacoes)
        for violacao in violacoes:
            print(f"Aviso: apostas #{violacao['indice_a'] + 1} e #{violacao['indice_b'] + 1} "
                  f"compartilham {len(violacao['numeros_comuns'])} número(s): "
                  f"{formatar_aposta(violacao['numeros_comuns'])}")

    return selecionadas, estatisticas


def exibir_codigo_apostas(selecionadas: list):
    print("\n=== Código para preenchimento de apostas ===")

    if not selecionadas:
        print("apostas = []")
        return

    print("apostas = [")
    for indice, item in enumerate(selecionadas):
        virgula = "," if indice < len(selecionadas) - 1 else ""
        comentario = "  # fallback" if item.get("fallback") else ""
        print(f"    {item['aposta']}{virgula}{comentario}")
    print("]")


def exibir_relatorio(selecionadas: list,
                     estatisticas: dict,
                     quantidade_numeros_resultado: int,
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
        acuracia = (len(acertos) / quantidade_numeros_resultado) * 100
        score_texto = f"{score:.4f}" if score is not None else "não avaliada"

        marcador = " [FALLBACK]" if item.get("fallback") else ""
        melhor_ratio = item.get("melhor_ratio")
        ratio_texto = f" melhor_ratio={melhor_ratio:.2f}%" if melhor_ratio is not None else ""

        print(f"#{indice} [{formatar_aposta(aposta)}]{marcador} "
              f"score={score_texto} acertos={len(acertos)} ({acuracia:.1f}%) "
              f"-> {formatar_aposta(acertos)}{ratio_texto}")

    print(f"Candidatas geradas: {estatisticas['candidatas_geradas']} | "
          f"únicas: {estatisticas['candidatas_unicas']} | "
          f"duplicadas: {estatisticas['duplicadas']}")
    melhor_score = estatisticas.get("melhor_score")
    melhor_score_texto = f"{melhor_score:.4f}" if melhor_score is not None else "-"
    print(f"Filtro: tentativas={estatisticas['tentativas_filtro']} "
          f"rejeitadas={estatisticas['rejeitadas_filtro']} "
          f"fallback={estatisticas['fallback_melhor_esforco']} | "
          f"score rejeitadas={estatisticas['rejeitadas_score']} | "
          f"duplicadas selecionadas={estatisticas['rejeitadas_duplicadas']} | "
          f"melhor score={melhor_score_texto}")

    exibir_codigo_apostas(selecionadas)


def mega_sena():
    validar_parameters(parameters)

    device = obter_dispositivo()
    print(f"Dispositivo: {device}")

    tamanho_entrada, offset_entrada = obter_dimensoes_entrada(parameters)
    project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    state_path = os.path.join(project_root, parameters["network"]["state_path"])

    network = LoteriaNNTorch(input_size=tamanho_entrada,
                             hidden_size=parameters["network"]["hidden_size"],
                             output_size=parameters["network"]["output_size"],
                             layers=parameters["network"]["layers"])
    network.to(device)

    database = MySQLDatabase()
    database.open_connection()

    if not database.is_connected():
        print("Não foi possível conectar ao banco de dados.")
        return

    try:
        resultadoRepository = MegaSenaResultadoRepository(database=database)
        apostaCandidataRepository = (
            ApostaCandidataRepository(database=database)
            if parameters["persistir_apostas_candidatas"]
            else None
        )

        loteria = Loteria(quantidade_numeros=parameters["quantidade_numeros_aposta"])
        loteria.set_template_aposta(primeiro_numero=parameters["template_minimo"],
                                    ultimo_numero=parameters["template_maximo"])

        if parameters["atualizar_base_resultados"]:
            atualizar_base_historica(database=database)

        download = resultadoRepository.listar_resultados(
            montar_colunas_resultados(parameters["quantidade_numeros_resultado"]))

        if not download:
            raise ValueError("Nenhum resultado encontrado na base de dados")

        dados = extrair_resultados(download=download,
                                   quantidade_numeros_resultado=parameters["quantidade_numeros_resultado"],
                                   menor_numero=parameters["template_minimo"],
                                   maior_numero=parameters["template_maximo"])

        if dados["invalidos"]:
            print(f"Aviso: {len(dados['invalidos'])} registro(s) inválido(s) ignorado(s).")
            for invalido in dados["invalidos"][:3]:
                print(f"  índice={invalido['indice']} motivo={invalido['motivo']}")

        x_data = dados["features"]
        y_data = dados["labels"]
        concursos = dados["concursos"]
        k = len(x_data)
        quantidade_testes = parameters["quantidade_testes_validacao"]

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

        if parameters["treinar_modelo"]:
            dataset = TensorDataset(features_to_tensor(train_x, tamanho_entrada, offset_entrada),
                                    label_to_tensor(train_y))
            x_test_tensor = features_to_tensor(test_x, tamanho_entrada, offset_entrada)
            y_test_tensor = label_to_tensor(test_y)

            network.calibrate_loss(dataset,
                                   epochs=parameters["network"]["train_epochs"],
                                   learning_rate=parameters["network"]["learning_rate"],
                                   weight_decay=parameters["network"]["weight_decay"],
                                   device=device,
                                   progresso_a_cada=50)

            network.export_network(state_path)

            network.eval()
            with torch.no_grad():
                predicoes = network(x_test_tensor.to(device))
                alvos = y_test_tensor.to(device)
                metricas = calcular_metricas_regressao(predicoes, alvos)

            print("\n=== Relatório de treinamento ===")
            print(f"MAE: {metricas['mae']:.4f} | RMSE: {metricas['rmse']:.4f}")
        else:
            if parameters["usar_previsao_rede"]:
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
                             quantidade_numeros_resultado=parameters["quantidade_numeros_resultado"],
                             expectativa=expectativa,
                             ultimo_concurso=ultimo_concurso)

    finally:
        database.close_connection()


if __name__ == "__main__":
    mega_sena()
