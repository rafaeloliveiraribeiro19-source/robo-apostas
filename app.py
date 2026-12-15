"""
APP DO ROBÔ DE ESTATÍSTICAS
===========================
Liga o robô (que vai buscar os jogos à internet) e abre uma página no
browser com os jogos ao vivo, a classificação, os marcadores e as previsões.

Como usar:
    python app.py     (ou dois cliques em abrir_app.bat)
Depois abre no browser:  http://localhost:5000
Para parar: fecha a janela preta (ou Ctrl+C).
"""

import json
from datetime import date
import sys
import threading
import webbrowser

import pymysql
import pymysql.cursors
from flask import Flask, jsonify, request, send_from_directory

import odds
import robo as robo_mod

PORTA = 5000
NOMES_CURTOS = {
    "PL": "Premier League", "PD": "La Liga", "BL1": "Bundesliga", "SA": "Serie A",
    "FL1": "Ligue 1", "PPL": "Liga Portugal", "CL": "Champions", "EX": "Exemplo",
}

app = Flask(__name__, static_folder=None)
cfg = robo_mod.ler_config()
robo = robo_mod.Robo(cfg)
LIGAS_CONFIG = robo.codigos
odds.preparar_tabelas(robo.bd.cursor)


# ---------------------------------------------------------------------
# Base de dados (uma ligação nova por pedido: é simples e seguro)
# ---------------------------------------------------------------------
def consultar(sql, params=()):
    opcoes = dict(robo.bd.opcoes, cursorclass=pymysql.cursors.DictCursor)
    con = pymysql.connect(**opcoes)
    try:
        with con.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()
    finally:
        con.close()


def liga_pedida():
    liga = (request.args.get("liga") or "").upper()
    return liga if liga else "TODAS"


def filtro_liga(liga, coluna="c.codigo"):
    """Devolve o pedaço de SQL e os parâmetros para filtrar por liga."""
    if liga == "TODAS":
        codigos = LIGAS_CONFIG
    else:
        codigos = [liga]
    marcas = ",".join(["%s"] * len(codigos))
    return f"{coluna} IN ({marcas})", list(codigos)


def texto_data(d):
    return d.strftime("%Y-%m-%dT%H:%M") if d else None


# ---------------------------------------------------------------------
# Páginas e dados
# ---------------------------------------------------------------------
@app.route("/")
def pagina():
    return send_from_directory(robo_mod.PASTA / "web", "index.html")


@app.route("/api/ligas")
def api_ligas():
    linhas = consultar("SELECT codigo, nome, pais FROM competicoes")
    por_codigo = {l["codigo"]: l for l in linhas}
    ligas = [por_codigo[c] for c in LIGAS_CONFIG if c in por_codigo]
    if "EX" in por_codigo:
        ligas.append(por_codigo["EX"])
    for l in ligas:
        l["nome"] = NOMES_CURTOS.get(l["codigo"], l["nome"])
    return jsonify(ligas)


@app.route("/api/estado")
def api_estado():
    return jsonify({
        "estado": robo.estado,
        "ultima_atualizacao": texto_data(robo.ultima_atualizacao),
        "intervalo": robo.intervalo,
        "novidades": list(reversed(robo_mod.eventos)),
        "lesoes": robo.lesoes.estado if robo.lesoes else "Sem chave do api-football.com no config.ini",
        "odds": robo.odds_estado,
    })


@app.route("/api/jogos")
def api_jogos():
    liga = liga_pedida()
    filtro, params = filtro_liga(liga)
    linhas = consultar(
        f"""SELECT c.codigo AS liga, j.data_jogo, j.estado, j.minuto, j.jornada,
                   ec.nome AS casa, ec.sigla AS sigla_casa, j.golos_casa,
                   j.golos_fora, ef.nome AS fora, ef.sigla AS sigla_fora,
                   p.resultado_previsto AS previsao, p.placar_provavel,
                   GREATEST(p.prob_casa, p.prob_empate, p.prob_fora) AS prob_previsao
            FROM jogos j
            JOIN competicoes c ON c.id = j.competicao_id
            JOIN equipas ec ON ec.id = j.equipa_casa_id
            JOIN equipas ef ON ef.id = j.equipa_fora_id
            LEFT JOIN previsoes p ON p.jogo_id = j.id
            WHERE {filtro}
              AND (j.estado IN ('IN_PLAY','PAUSED','EXTRA_TIME','PENALTY_SHOOTOUT')
                   OR j.data_jogo BETWEEN NOW() - INTERVAL 3 DAY AND NOW() + INTERVAL 5 DAY)
            ORDER BY j.data_jogo, c.codigo, ec.nome""", params)
    for l in linhas:
        l["data_jogo"] = texto_data(l["data_jogo"])
        l["prob_previsao"] = float(l["prob_previsao"]) if l["prob_previsao"] is not None else None
    return jsonify(linhas)


@app.route("/api/classificacao")
def api_classificacao():
    liga = liga_pedida()
    if liga == "TODAS":
        liga = LIGAS_CONFIG[0]
    vista = "v_classificacao_ao_vivo" if request.args.get("ao_vivo") == "1" else "v_classificacao"
    linhas = consultar(
        f"""SELECT equipa, jogos, vitorias, empates, derrotas, golos_marcados,
                   golos_sofridos, diferenca, pontos
            FROM {vista} WHERE liga = %s
            ORDER BY pontos DESC, diferenca DESC, golos_marcados DESC, equipa""", (liga,))
    for l in linhas:
        for k, v in l.items():
            if k != "equipa":
                l[k] = int(v or 0)
    return jsonify({"liga": liga, "tabela": linhas})


@app.route("/api/marcadores")
def api_marcadores():
    liga = liga_pedida()
    filtro, params = filtro_liga(liga)
    linhas = consultar(
        f"""SELECT c.codigo AS liga, jg.nome AS jogador, e.nome AS equipa,
                   m.golos, m.assistencias, m.penaltis
            FROM marcadores m
            JOIN competicoes c ON c.id = m.competicao_id
            JOIN jogadores jg  ON jg.id = m.jogador_id
            LEFT JOIN equipas e ON e.id = m.equipa_id
            WHERE {filtro} AND m.golos > 0
            ORDER BY m.golos DESC, m.assistencias DESC, jg.nome
            LIMIT 25""", params)
    return jsonify(linhas)


@app.route("/api/previsoes")
def api_previsoes():
    liga = liga_pedida()
    filtro, params = filtro_liga(liga)
    linhas = consultar(
        f"""SELECT j.id AS jogo_id, c.codigo AS liga, j.data_jogo, j.estado,
                   ec.nome AS casa, ef.nome AS fora,
                   p.golos_casa_prev, p.golos_fora_prev, p.resultado_previsto AS previsao,
                   p.prob_casa, p.prob_empate, p.prob_fora, p.placar_provavel,
                   p.prob_placar, p.prob_mais_2_5, p.prob_ambas_marcam,
                   p.prob_casa_base, p.prob_empate_base, p.prob_fora_base,
                   p.golos_casa_base, p.golos_fora_base, p.fatores,
                   j.equipa_casa_id, j.equipa_fora_id, DATE(j.data_jogo) AS dia,
                   j.golos_casa, j.golos_fora,
                   CASE WHEN j.estado NOT IN ('FINISHED','AWARDED') OR j.golos_casa IS NULL THEN NULL
                        WHEN j.golos_casa > j.golos_fora THEN '1'
                        WHEN j.golos_casa = j.golos_fora THEN 'X' ELSE '2' END AS real_
            FROM previsoes p
            JOIN jogos j       ON j.id  = p.jogo_id
            JOIN competicoes c ON c.id  = j.competicao_id
            JOIN equipas ec    ON ec.id = j.equipa_casa_id
            JOIN equipas ef    ON ef.id = j.equipa_fora_id
            WHERE {filtro}
            ORDER BY (j.estado IN ('FINISHED','AWARDED')), j.data_jogo""", params)
    feitas = [l for l in linhas if l["real_"]]
    acertos = sum(1 for l in feitas if l["real_"] == l["previsao"])
    placares_certos = sum(1 for l in feitas
                          if l["placar_provavel"] == f"{l['golos_casa']}-{l['golos_fora']}")

    # prováveis marcadores de cada jogo
    marcadores = {}
    ids = [l["jogo_id"] for l in linhas]
    if ids:
        marcas = ",".join(["%s"] * len(ids))
        for m in consultar(
                f"""SELECT pm.jogo_id, jg.nome AS jogador, pm.prob_marcar,
                           (pm.equipa_id = j.equipa_casa_id) AS da_casa
                    FROM previsoes_marcadores pm
                    JOIN jogadores jg ON jg.id = pm.jogador_id
                    JOIN jogos j      ON j.id  = pm.jogo_id
                    WHERE pm.jogo_id IN ({marcas})
                    ORDER BY pm.prob_marcar DESC""", ids):
            marcadores.setdefault(m["jogo_id"], []).append({
                "jogador": m["jogador"], "prob": float(m["prob_marcar"]),
                "lado": "casa" if m["da_casa"] else "fora"})

    # lesionados de cada equipa (lista do dia do jogo, ±1 dia)
    lesoes = {}
    if ids:
        for m in consultar(
                f"""SELECT j.id AS jogo_id, (le.equipa_id = j.equipa_casa_id) AS da_casa,
                           le.jogador, le.tipo, le.motivo
                    FROM jogos j
                    JOIN lesoes le ON le.equipa_id IN (j.equipa_casa_id, j.equipa_fora_id)
                                  AND le.data_jogo BETWEEN DATE(j.data_jogo) - INTERVAL 1 DAY
                                                       AND DATE(j.data_jogo) + INTERVAL 1 DAY
                    WHERE j.id IN ({marcas}) AND j.estado IN ('SCHEDULED','TIMED')
                    ORDER BY le.tipo DESC, le.jogador""", ids):
            lista = lesoes.setdefault(m["jogo_id"], [])
            if not any(x["jogador"] == m["jogador"] for x in lista):
                lista.append({"jogador": m["jogador"], "tipo": m["tipo"], "motivo": m["motivo"],
                              "lado": "casa" if m["da_casa"] else "fora"})

    for l in linhas:
        l["data_jogo"] = texto_data(l["data_jogo"])
        for k in ("golos_casa_prev", "golos_fora_prev", "prob_casa", "prob_empate", "prob_fora",
                  "prob_placar", "prob_mais_2_5", "prob_ambas_marcam", "prob_casa_base",
                  "prob_empate_base", "prob_fora_base", "golos_casa_base", "golos_fora_base"):
            l[k] = float(l[k]) if l[k] is not None else None
        l["real"] = l.pop("real_")
        l["marcadores"] = marcadores.get(l["jogo_id"], [])
        l["fatores"] = json.loads(l["fatores"]) if l["fatores"] else []
        l["lesoes"] = lesoes.get(l["jogo_id"], [])
        l["lesoes_disponiveis"] = l["dia"] is not None and (l["dia"] - date.today()).days <= 1
        for k in ("equipa_casa_id", "equipa_fora_id", "dia"):
            l.pop(k, None)
    return jsonify({"previsoes": linhas, "acertos": acertos, "avaliadas": len(feitas),
                    "placares_certos": placares_certos})


@app.route("/api/teste")
def api_teste():
    """Quanto o robô acerta a sério: previsões feitas só com os jogos anteriores."""
    liga = liga_pedida()
    filtro, params = filtro_liga(liga)
    resumo = consultar(
        f"""SELECT COUNT(*) AS jogos, SUM(t.acertou_1x2) AS acertos,
                   SUM(t.acertou_placar) AS exatos, SUM(t.acertou_golos) AS acertos_golos,
                   SUM(t.acertou_ambas) AS acertos_ambas,
                   SUM(t.real_1x2 = '1') AS casa_ganhou,
                   SUM(GREATEST(t.prob_casa, t.prob_empate, t.prob_fora) >= 60) AS confiantes,
                   SUM(GREATEST(t.prob_casa, t.prob_empate, t.prob_fora) >= 60 AND t.acertou_1x2) AS confiantes_certos
            FROM previsoes_teste t JOIN competicoes c ON c.id = t.competicao_id
            WHERE {filtro}""", params)[0]
    resumo = {k: int(v or 0) for k, v in resumo.items()}
    ultimos = consultar(
        f"""SELECT c.codigo AS liga, j.data_jogo, ec.nome AS casa, ef.nome AS fora,
                   j.golos_casa, j.golos_fora, t.previsao, t.placar_prev,
                   GREATEST(t.prob_casa, t.prob_empate, t.prob_fora) AS confianca,
                   t.acertou_1x2, t.acertou_placar
            FROM previsoes_teste t
            JOIN jogos j       ON j.id  = t.jogo_id
            JOIN competicoes c ON c.id  = t.competicao_id
            JOIN equipas ec    ON ec.id = j.equipa_casa_id
            JOIN equipas ef    ON ef.id = j.equipa_fora_id
            WHERE {filtro}
            ORDER BY j.data_jogo DESC, j.id DESC
            LIMIT 30""", params)
    for l in ultimos:
        l["data_jogo"] = texto_data(l["data_jogo"])
        l["confianca"] = float(l["confianca"])
    return jsonify({"resumo": resumo, "ultimos": ultimos})


# ---------------------------------------------------------------------
# Apostas mais prováveis
# ---------------------------------------------------------------------
TIPOS_APOSTA = {"vencedor": "Vencedor", "dupla": "Dupla hipótese",
                "golos": "Golos (mais/menos 2,5)", "ambas": "Ambas marcam"}


def opcoes_aposta(p1, px, p2, mais25, ambas, casa, fora):
    """Todas as apostas simples de um jogo, com a probabilidade (0 a 1)."""
    return [
        ("vencedor", "1", f"Vitória {casa}", p1),
        ("vencedor", "X", "Empate", px),
        ("vencedor", "2", f"Vitória {fora}", p2),
        ("dupla", "1X", f"{casa} ou empate", p1 + px),
        ("dupla", "X2", f"Empate ou {fora}", px + p2),
        ("dupla", "12", f"{casa} ou {fora} (não há empate)", p1 + p2),
        ("golos", "+2.5", "Mais de 2,5 golos", mais25),
        ("golos", "-2.5", "Menos de 2,5 golos", 1 - mais25),
        ("ambas", "SIM", "Ambas marcam: sim", ambas),
        ("ambas", "NAO", "Ambas marcam: não", 1 - ambas),
    ]


def acertou(codigo, gc, gf):
    return {
        "1": gc > gf, "X": gc == gf, "2": gc < gf,
        "1X": gc >= gf, "X2": gc <= gf, "12": gc != gf,
        "+2.5": gc + gf > 2, "-2.5": gc + gf < 3,
        "SIM": gc > 0 and gf > 0, "NAO": gc == 0 or gf == 0,
    }[codigo]


def faixa(prob):
    """Faixas de 10%: 0.73 -> 70 (quer dizer 70% a 80%)."""
    return min(int(prob * 10), 9) * 10


@app.route("/api/apostas")
def api_apostas():
    liga = liga_pedida()
    filtro, params = filtro_liga(liga)

    # 1) Acerto real na época: para cada jogo testado, cada aposta que o robô
    #    teria feito, agrupada por tipo e por faixa de probabilidade.
    historico = consultar(
        f"""SELECT t.prob_casa, t.prob_empate, t.prob_fora, t.prob_mais_2_5, t.prob_ambas,
                   j.golos_casa, j.golos_fora
            FROM previsoes_teste t
            JOIN jogos j       ON j.id = t.jogo_id
            JOIN competicoes c ON c.id = t.competicao_id
            WHERE {filtro}""", params)
    calib = {}  # (tipo, faixa) -> [jogos, acertos]
    melhor_por_jogo = [0, 0]
    for h in historico:
        ops = opcoes_aposta(float(h["prob_casa"]) / 100, float(h["prob_empate"]) / 100,
                            float(h["prob_fora"]) / 100, float(h["prob_mais_2_5"]) / 100,
                            float(h["prob_ambas"]) / 100, "", "")
        for tipo, codigo, _txt, prob in ops:
            c = calib.setdefault((tipo, faixa(prob)), [0, 0])
            c[0] += 1
            c[1] += acertou(codigo, h["golos_casa"], h["golos_fora"])
        # "a aposta mais provável" de cada jogo (sem duplas hipóteses)
        tipo, codigo, _txt, prob = max((o for o in ops if o[0] != "dupla"), key=lambda o: o[3])
        melhor_por_jogo[0] += 1
        melhor_por_jogo[1] += acertou(codigo, h["golos_casa"], h["golos_fora"])

    # 2) Próximos jogos com previsão
    jogos = consultar(
        f"""SELECT j.id AS jogo_id, c.codigo AS liga, j.data_jogo, ec.nome AS casa, ef.nome AS fora,
                   p.prob_casa, p.prob_empate, p.prob_fora, p.prob_mais_2_5, p.prob_ambas_marcam,
                   p.placar_provavel
            FROM previsoes p
            JOIN jogos j       ON j.id  = p.jogo_id
            JOIN competicoes c ON c.id  = j.competicao_id
            JOIN equipas ec    ON ec.id = j.equipa_casa_id
            JOIN equipas ef    ON ef.id = j.equipa_fora_id
            WHERE {filtro} AND j.estado IN ('SCHEDULED','TIMED') AND p.prob_casa IS NOT NULL
            ORDER BY j.data_jogo""", params)
    # odds reais das casas (aparecem uns dias antes de cada jogo)
    ids = [j["jogo_id"] for j in jogos]
    odds_reais = {}
    if ids:
        marcas = ",".join(["%s"] * len(ids))
        for o in consultar(f"SELECT * FROM odds_jogos WHERE jogo_id IN ({marcas})", ids):
            odds_reais[o["jogo_id"]] = {"1": o["odd_casa"], "X": o["odd_empate"], "2": o["odd_fora"],
                                        "+2.5": o["odd_mais"], "-2.5": o["odd_menos"]}
    apostas = []
    for j in jogos:
        ops = opcoes_aposta(float(j["prob_casa"]) / 100, float(j["prob_empate"]) / 100,
                            float(j["prob_fora"]) / 100, float(j["prob_mais_2_5"]) / 100,
                            float(j["prob_ambas_marcam"]) / 100, j["casa"], j["fora"])
        for tipo, codigo, texto, prob in ops:
            jogos_h, certos_h = calib.get((tipo, faixa(prob)), [0, 0])
            apostas.append({
                "jogo_id": j["jogo_id"], "liga": j["liga"], "data_jogo": texto_data(j["data_jogo"]),
                "casa": j["casa"], "fora": j["fora"], "tipo": tipo, "tipo_nome": TIPOS_APOSTA[tipo],
                "codigo": codigo, "aposta": texto, "prob": round(100 * prob, 1),
                "odd_justa": round(1 / prob, 2) if prob > 0 else None,
                "faixa": faixa(prob), "hist_jogos": jogos_h,
                "hist_pct": round(100 * certos_h / jogos_h, 1) if jogos_h else None,
            })
            odd = (odds_reais.get(j["jogo_id"]) or {}).get(codigo)
            apostas[-1]["odd_casa"] = float(odd) if odd else None
            apostas[-1]["valor"] = round(100 * (prob * float(odd) - 1), 1) if odd else None
    apostas.sort(key=lambda a: -a["prob"])

    calibracao = [{"tipo": t, "tipo_nome": TIPOS_APOSTA[t], "faixa": f, "jogos": v[0],
                   "acertos": v[1], "pct": round(100 * v[1] / v[0], 1)}
                  for (t, f), v in sorted(calib.items()) if v[0] >= 5]
    return jsonify({
        "apostas": apostas, "calibracao": calibracao,
        "melhor_por_jogo": {"jogos": melhor_por_jogo[0], "acertos": melhor_por_jogo[1]},
    })


@app.route("/api/lucro")
def api_lucro():
    """Prova de lucro: a época com odds reais + o registo feito antes dos jogos."""
    liga = liga_pedida()
    return jsonify({
        "passado": odds.lucro_passado(robo.bd.cursor, liga),
        "registo": odds.resumo_registo(robo.bd.cursor, liga),
        "margem": int(odds.MARGEM * 100), "odd_maxima": odds.ODD_MAXIMA,
    })


# ---------------------------------------------------------------------
# Arranque
# ---------------------------------------------------------------------
def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    threading.Thread(target=robo.correr_em_fundo, daemon=True).start()
    endereco = f"http://localhost:{PORTA}"
    print("=" * 60)
    print("  APP DO ROBÔ DE ESTATÍSTICAS")
    print(f"  Abre no browser: {endereco}")
    print("  Para parar: fecha esta janela (ou Ctrl+C)")
    print("=" * 60)
    if "--sem-browser" not in sys.argv:
        threading.Timer(1.5, webbrowser.open, args=(endereco,)).start()
    app.run(host="127.0.0.1", port=PORTA, debug=False, use_reloader=False)


if __name__ == "__main__":
    main()
