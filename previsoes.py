"""
PREVISÕES DO ROBÔ
=================
Para cada jogo dos próximos 7 dias o robô calcula:
  - os golos esperados de cada equipa
  - a probabilidade de vitória da casa (1), empate (X) e vitória fora (2)
  - o resultado mais provável (ex.: 2-1)
  - a probabilidade de haver mais de 2,5 golos e de as duas equipas marcarem
  - os jogadores com mais probabilidade de marcar
  - os prós e contras de cada equipa

Como funciona (modelo de Poisson, muito usado no futebol):
  1) Vê quantos golos cada equipa marca e sofre por jogo, comparado com
     a média da liga -> "força de ataque" e "força de defesa".
  2) Golos esperados da casa = média de golos das equipas da casa na liga
                              (é assim que entra a vantagem de jogar em casa)
                              x ataque da equipa da casa
                              x defesa da equipa visitante.
     (o mesmo para a equipa de fora)   -> PREVISÃO BASE
  3) PREVISÃO REVISTA: corrige os golos esperados com
       - a forma (pontos nos últimos 5 jogos)
       - as lesões (se falta um marcador, a equipa perde os golos dele)
  4) Com os golos esperados, a fórmula de Poisson dá a probabilidade de
     cada resultado (0-0, 1-0, 0-1, 1-1, ...). Somando, sai o resto.
"""

import datetime as dt
import json
import math

from lesoes import mesmo_jogador

DIAS_A_PREVER = 7
MAX_GOLOS = 10        # resultados de 0-0 até 10-10
PESO_MEDIA = 6        # com poucos jogos, a força de cada equipa puxa para a média (6 = melhor no teste)
LIMITE_GOLOS = 4.0    # nunca prevê mais de 4 golos esperados para uma equipa

# Quanto as lesões e a forma mexem na previsão
PESO_MARCADOR_LESIONADO = 0.7   # outro jogador marca parte dos golos que ele marcaria
PERDA_POR_LESIONADO = 0.015     # cada outro jogador fora tira 1,5% ao ataque...
GANHO_ADVERSARIO = 0.012        # ...e dá 1,2% ao ataque do adversário
LIMITE_LESOES = 0.12            # no máximo 12% de efeito dos "outros" lesionados
PESO_FORMA = 0.04               # por cada ponto/jogo acima da média da época
LIMITE_FORMA = 0.08


def preparar_tabelas(cursor):
    """Acrescenta à base de dados as colunas/tabelas novas, sem apagar nada."""
    def acrescentar(cur, tabela, novas):
        cur.execute("""SELECT COLUMN_NAME FROM information_schema.COLUMNS
                       WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s""", (tabela,))
        colunas = {linha[0] for linha in cur.fetchall()}
        for nome, tipo in novas.items():
            if nome not in colunas:
                cur.execute(f"ALTER TABLE {tabela} ADD COLUMN {nome} {tipo}")

    with cursor() as cur:
        acrescentar(cur, "previsoes", {
            "placar_provavel": "VARCHAR(7) NULL",
            "prob_placar": "DECIMAL(5,2) NULL",
            "prob_mais_2_5": "DECIMAL(5,2) NULL",
            "prob_ambas_marcam": "DECIMAL(5,2) NULL",
            "prob_casa_base": "DECIMAL(5,2) NULL",
            "prob_empate_base": "DECIMAL(5,2) NULL",
            "prob_fora_base": "DECIMAL(5,2) NULL",
            "golos_casa_base": "DECIMAL(4,2) NULL",
            "golos_fora_base": "DECIMAL(4,2) NULL",
            "fatores": "TEXT NULL",
        })
        acrescentar(cur, "equipas", {"nome_completo": "VARCHAR(100) NULL"})
        cur.execute("""
            CREATE TABLE IF NOT EXISTS previsoes_marcadores (
                jogo_id     INT NOT NULL,
                jogador_id  INT NOT NULL,
                equipa_id   INT NOT NULL,
                prob_marcar DECIMAL(5,2) NOT NULL,
                PRIMARY KEY (jogo_id, jogador_id),
                FOREIGN KEY (jogo_id)    REFERENCES jogos(id),
                FOREIGN KEY (jogador_id) REFERENCES jogadores(id),
                FOREIGN KEY (equipa_id)  REFERENCES equipas(id)
            )""")
        cur.execute("""
            CREATE TABLE IF NOT EXISTS lesoes (
                id             INT AUTO_INCREMENT PRIMARY KEY,
                competicao_id  INT NOT NULL,
                equipa_id      INT NOT NULL,
                data_jogo      DATE NOT NULL,
                jogador        VARCHAR(80) NOT NULL,
                tipo           VARCHAR(30) NOT NULL,      -- Fora ou Dúvida
                motivo         VARCHAR(80),
                atualizado_em  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE KEY uk_lesao (equipa_id, data_jogo, jogador),
                FOREIGN KEY (competicao_id) REFERENCES competicoes(id),
                FOREIGN KEY (equipa_id)     REFERENCES equipas(id)
            )""")


def poisson(k, media):
    return math.exp(-media) * media ** k / math.factorial(k)


def suavizar(valor, jogos):
    """Com poucos jogos, aproxima a força de 1 (= igual à média da liga)."""
    return (valor * jogos + 1.0 * PESO_MEDIA) / (jogos + PESO_MEDIA)


def calcular_jogo(lam_casa, lam_fora):
    p1 = px = p2 = mais25 = ambas = 0.0
    melhor = {"1": ((1, 0), -1.0), "X": ((0, 0), -1.0), "2": ((0, 1), -1.0)}
    for a in range(MAX_GOLOS + 1):
        pa = poisson(a, lam_casa)
        for b in range(MAX_GOLOS + 1):
            p = pa * poisson(b, lam_fora)
            if a > b:
                p1 += p
            elif a == b:
                px += p
            else:
                p2 += p
            if a + b > 2:
                mais25 += p
            if a > 0 and b > 0:
                ambas += p
            tipo = "1" if a > b else ("X" if a == b else "2")
            if p > melhor[tipo][1]:
                melhor[tipo] = ((a, b), p)
    total = p1 + px + p2
    p1, px, p2 = p1 / total, px / total, p2 / total
    resultado = max((p1, "1"), (px, "X"), (p2, "2"))[1]
    # resultado exato mais provável DENTRO da previsão (ex.: previsão 1 -> 2-1)
    (golos_a, golos_b), prob_placar = melhor[resultado]
    return {
        "p1": p1, "px": px, "p2": p2, "resultado": resultado,
        "placar": f"{golos_a}-{golos_b}", "prob_placar": prob_placar,
        "mais25": mais25, "ambas": ambas,
    }


def limitar(valor, limite):
    return max(-limite, min(limite, valor))


def registo(v, e, d):
    pts = (3 * v + e) / max(v + e + d, 1)
    return f"{v}V {e}E {d}D ({pts:.1f} pts/jogo)", pts


# ---------------------------------------------------------------------
# Peças do modelo (usadas nas previsões e no teste da época)
# ---------------------------------------------------------------------
def somar_jogo(ligas, equipas, comp, casa, fora, gc, gf):
    """Junta um jogo terminado às contas da liga e das duas equipas."""
    l = ligas.setdefault(comp, {"gc": 0, "gf": 0, "jogos": 0, "v_casa": 0, "empates": 0, "v_fora": 0})
    l["gc"] += gc; l["gf"] += gf; l["jogos"] += 1
    l["v_casa" if gc > gf else "empates" if gc == gf else "v_fora"] += 1
    for eq, marc, sofr, lado in ((casa, gc, gf, "c"), (fora, gf, gc, "f")):
        e = equipas.setdefault((comp, eq), {
            "mc": 0, "sc": 0, "jc": 0, "mf": 0, "sf": 0, "jf": 0,
            "vc": 0, "ec": 0, "dc": 0, "vf": 0, "ef": 0, "df": 0, "ultimos": []})
        e["m" + lado] += marc; e["s" + lado] += sofr; e["j" + lado] += 1
        res = "V" if marc > sofr else "E" if marc == sofr else "D"
        e[{"V": "v", "E": "e", "D": "d"}[res] + lado] += 1
        e["ultimos"].append(res)   # por ordem de data


def golos_base(liga, ec, ef):
    """Golos esperados (casa, fora) só com ataque/defesa em casa e fora. None = poucos dados."""
    if not liga or liga["jogos"] < 4 or not ec or not ef or not ec["jc"] or not ef["jf"]:
        return None
    media_casa = liga["gc"] / liga["jogos"]
    media_fora = liga["gf"] / liga["jogos"]
    if media_casa <= 0 or media_fora <= 0:
        return None
    # Força de cada equipa com TODOS os jogos (casa + fora). Testado na época:
    # funciona melhor do que separar casa e fora, porque há poucos jogos de cada.
    # A vantagem de jogar em casa entra pela média de golos da casa na liga.
    media = (media_casa + media_fora) / 2

    def forca(e):
        jogos = e["jc"] + e["jf"]
        ataque = suavizar((e["mc"] + e["mf"]) / jogos / media, jogos)
        defesa = suavizar((e["sc"] + e["sf"]) / jogos / media, jogos)
        return ataque, defesa

    ataque_casa, defesa_casa = forca(ec)
    ataque_fora, defesa_fora = forca(ef)
    return (min(max(media_casa * ataque_casa * defesa_fora, 0.05), LIMITE_GOLOS),
            min(max(media_fora * ataque_fora * defesa_casa, 0.05), LIMITE_GOLOS))


def forma(e):
    """Pontos por jogo na época e nos últimos 5 jogos, e o multiplicador da forma."""
    jogos_total = e["jc"] + e["jf"]
    pts_epoca = (3 * (e["vc"] + e["vf"]) + e["ec"] + e["ef"]) / max(jogos_total, 1)
    ult = e["ultimos"][-5:]
    pts_forma = sum(3 if r == "V" else 1 if r == "E" else 0 for r in ult) / max(len(ult), 1)
    mult = 1 + limitar(PESO_FORMA * (pts_forma - pts_epoca), LIMITE_FORMA)
    return {"ultimos": "".join(ult), "pts_forma": pts_forma, "pts_epoca": pts_epoca,
            "jogos": jogos_total, "mult": mult}


# ---------------------------------------------------------------------
def fazer_previsoes(cursor):
    with cursor() as cur:
        cur.execute("""SELECT competicao_id, equipa_casa_id, equipa_fora_id,
                              golos_casa, golos_fora, data_jogo
                       FROM jogos
                       WHERE estado IN ('FINISHED','AWARDED') AND golos_casa IS NOT NULL
                       ORDER BY data_jogo""")
        terminados = cur.fetchall()

        cur.execute(f"""SELECT id, competicao_id, equipa_casa_id, equipa_fora_id, data_jogo
                        FROM jogos
                        WHERE estado IN ('SCHEDULED','TIMED')
                          AND data_jogo <= NOW() + INTERVAL {DIAS_A_PREVER} DAY""")
        a_prever = cur.fetchall()

        cur.execute("""SELECT m.competicao_id, m.equipa_id, m.jogador_id, m.golos, jg.nome
                       FROM marcadores m JOIN jogadores jg ON jg.id = m.jogador_id
                       WHERE m.golos > 0 AND m.equipa_id IS NOT NULL""")
        marcadores = cur.fetchall()

        cur.execute("""SELECT equipa_id, data_jogo, jogador, tipo, motivo FROM lesoes
                       WHERE data_jogo >= CURDATE() - INTERVAL 1 DAY""")
        lesoes = cur.fetchall()
        cur.execute("""SELECT DISTINCT competicao_id FROM lesoes
                       WHERE data_jogo >= CURDATE() - INTERVAL 1 DAY""")
        ligas_com_lesoes = {linha[0] for linha in cur.fetchall()}

    # -- números de cada liga e de cada equipa ---------------------------
    ligas = {}    # comp -> {"gc","gf","jogos","v_casa","empates","v_fora"}
    equipas = {}  # (comp, equipa) -> contadores
    for comp, casa, fora, gc, gf, _data in terminados:
        somar_jogo(ligas, equipas, comp, casa, fora, gc, gf)

    # classificação de cada liga (para os prós/contras)
    posicoes = {}
    for comp in ligas:
        tabela = []
        for (c, eq), e in equipas.items():
            if c == comp:
                pts = 3 * (e["vc"] + e["vf"]) + e["ec"] + e["ef"]
                dif = e["mc"] + e["mf"] - e["sc"] - e["sf"]
                tabela.append((-pts, -dif, eq))
        tabela.sort()
        for i, (_, _, eq) in enumerate(tabela, start=1):
            posicoes[(comp, eq)] = (i, len(tabela))

    golos_equipa = {k: e["mc"] + e["mf"] for k, e in equipas.items()}
    por_equipa = {}
    for comp, eq, jogador_id, golos, nome in marcadores:
        por_equipa.setdefault((comp, eq), []).append((golos, jogador_id, nome))

    lesoes_equipa = {}
    for equipa_id, data, jogador, tipo, motivo in lesoes:
        lesoes_equipa.setdefault(equipa_id, []).append((data, jogador, tipo, motivo))

    def lesionados(equipa, data_jogo):
        """Jogadores fora/em dúvida para o jogo (lista do dia do jogo, ±1 dia)."""
        d = data_jogo.date()
        vistos, lista = set(), []
        for data, jogador, tipo, motivo in lesoes_equipa.get(equipa, []):
            if abs((data - d).days) <= 1 and jogador not in vistos:
                vistos.add(jogador)
                lista.append((jogador, tipo, motivo))
        return lista

    previsoes, prev_marcadores = [], []
    for jogo_id, comp, casa, fora, data_jogo in a_prever:
        liga = ligas.get(comp)
        ec, ef = equipas.get((comp, casa)), equipas.get((comp, fora))
        golos = golos_base(liga, ec, ef)
        if golos is None:
            continue  # ainda não há jogos suficientes para prever

        # 1) PREVISÃO BASE (ataque/defesa em casa e fora)
        base_casa, base_fora = golos
        base = calcular_jogo(base_casa, base_fora)

        # 2) PREVISÃO REVISTA: forma + lesões
        fatores = []
        mult = {casa: 1.0, fora: 1.0}
        info = {}
        for eq, e in ((casa, ec), (fora, ef)):
            info[eq] = forma(e)
            mult[eq] *= info[eq]["mult"]

        dados_lesoes = {}
        for eq, adversario in ((casa, fora), (fora, casa)):
            lista = lesionados(eq, data_jogo)
            marcadores_eq = por_equipa.get((comp, eq), [])
            total = golos_equipa.get((comp, eq)) or 0
            parte_perdida, outros, importantes = 0.0, 0, []
            for jogador, tipo, motivo in lista:
                peso = 1.0 if tipo == "Fora" else 0.5
                marcador = next((m for m in marcadores_eq if mesmo_jogador(jogador, m[2])), None)
                if marcador and total > 0:
                    parte_perdida += peso * min(marcador[0] / total, 1.0)
                    importantes.append((marcador[2], marcador[0], tipo))
                else:
                    outros += peso
            efeito_outros = min(outros * PERDA_POR_LESIONADO, LIMITE_LESOES)
            mult[eq] *= (1 - PESO_MARCADOR_LESIONADO * min(parte_perdida, 0.8)) * (1 - efeito_outros)
            mult[adversario] *= 1 + min(outros * GANHO_ADVERSARIO, LIMITE_LESOES)
            dados_lesoes[eq] = (lista, importantes)

        lam_casa = min(max(base_casa * mult[casa], 0.05), LIMITE_GOLOS)
        lam_fora = min(max(base_fora * mult[fora], 0.05), LIMITE_GOLOS)
        r = calcular_jogo(lam_casa, lam_fora)

        # 3) PRÓS E CONTRAS
        def fator(lado, bom, texto):
            fatores.append({"lado": lado, "tipo": "pro" if bom else "contra", "texto": texto})

        pct_casa = round(100 * liga["v_casa"] / liga["jogos"])
        fator("casa", True, f"Joga em casa (nesta liga a equipa da casa ganha {pct_casa}% dos jogos)")
        txt, pts = registo(ec["vc"], ec["ec"], ec["dc"])
        if pts >= 1.8:
            fator("casa", True, f"Forte em casa: {txt}")
        elif pts <= 1.0:
            fator("casa", False, f"Fraca em casa: {txt}")
        else:
            fator("casa", True if pts >= 1.4 else False, f"Em casa: {txt}")
        txt, pts = registo(ef["vf"], ef["ef"], ef["df"])
        fator("fora", False, "Joga fora de casa")
        if pts >= 1.6:
            fator("fora", True, f"Forte fora de casa: {txt}")
        elif pts <= 0.9:
            fator("fora", False, f"Fraca fora de casa: {txt}")
        else:
            fator("fora", pts >= 1.3, f"Fora de casa: {txt}")

        media_marcados = (liga["gc"] + liga["gf"]) / (2 * liga["jogos"])
        for eq, e, lado in ((casa, ec, "casa"), (fora, ef, "fora")):
            i = info[eq]
            pos, n = posicoes.get((comp, eq), (None, None))
            if pos and pos <= 4:
                fator(lado, True, f"{pos}.º lugar na classificação")
            elif pos and pos > n - 3:
                fator(lado, False, f"{pos}.º lugar (zona de descida)")
            if len(i["ultimos"]) >= 3:
                if i["pts_forma"] >= 2.0:
                    fator(lado, True, f"Boa forma: {i['ultimos']} nos últimos jogos")
                elif i["pts_forma"] <= 0.8:
                    fator(lado, False, f"Má forma: {i['ultimos']} nos últimos jogos")
            marc = (e["mc"] + e["mf"]) / max(i["jogos"], 1)
            sofr = (e["sc"] + e["sf"]) / max(i["jogos"], 1)
            if marc >= 1.3 * media_marcados:
                fator(lado, True, f"Ataque forte: {marc:.1f} golos por jogo")
            elif marc <= 0.75 * media_marcados:
                fator(lado, False, f"Ataque fraco: {marc:.1f} golos por jogo")
            if sofr <= 0.75 * media_marcados:
                fator(lado, True, f"Defesa sólida: sofre {sofr:.1f} golos por jogo")
            elif sofr >= 1.3 * media_marcados:
                fator(lado, False, f"Defesa fraca: sofre {sofr:.1f} golos por jogo")
            lista, importantes = dados_lesoes[eq]
            for nome, golos, tipo in importantes:
                estado = "não joga" if tipo == "Fora" else "em dúvida"
                fator(lado, False, f"{nome} ({golos} golos) {estado}")
            if lista:
                fora_n = sum(1 for j in lista if j[1] == "Fora")
                duvida_n = len(lista) - fora_n
                partes = []
                if fora_n:
                    partes.append(f"{fora_n} lesionado{'s' if fora_n > 1 else ''}/castigado{'s' if fora_n > 1 else ''}")
                if duvida_n:
                    partes.append(f"{duvida_n} em dúvida")
                fator(lado, False, "Baixas: " + " e ".join(partes))
            elif comp in ligas_com_lesoes and (data_jogo.date() - dt.date.today()).days <= 1:
                fator(lado, True, "Sem lesionados conhecidos")

        previsoes.append((
            jogo_id, round(lam_casa, 2), round(lam_fora, 2), r["resultado"],
            round(100 * r["p1"], 2), round(100 * r["px"], 2), round(100 * r["p2"], 2),
            r["placar"], round(100 * r["prob_placar"], 2),
            round(100 * r["mais25"], 2), round(100 * r["ambas"], 2),
            round(100 * base["p1"], 2), round(100 * base["px"], 2), round(100 * base["p2"], 2),
            round(base_casa, 2), round(base_fora, 2),
            json.dumps(fatores, ensure_ascii=False)))

        # 4) quem vai marcar (quem está lesionado não entra)
        for eq, lam in ((casa, lam_casa), (fora, lam_fora)):
            total = golos_equipa.get((comp, eq)) or 0
            if total <= 0:
                continue
            fora_de_jogo = {j[0] for j in dados_lesoes[eq][0] if j[1] == "Fora"}
            candidatos = [m for m in sorted(por_equipa.get((comp, eq), []), reverse=True)
                          if not any(mesmo_jogador(f, m[2]) for f in fora_de_jogo)]
            for golos, jogador_id, _nome in candidatos[:3]:
                parte = min(golos / total, 1.0)
                # 0.85: um jogador nem sempre joga os 90 minutos
                prob = 1 - math.exp(-lam * parte * 0.85)
                prev_marcadores.append((jogo_id, jogador_id, eq, round(100 * prob, 2)))

    # -- guardar -----------------------------------------------------------
    with cursor() as cur:
        cur.execute("""DELETE pm FROM previsoes_marcadores pm JOIN jogos j ON j.id = pm.jogo_id
                       WHERE j.estado IN ('SCHEDULED','TIMED')""")
        cur.execute("""DELETE p FROM previsoes p JOIN jogos j ON j.id = p.jogo_id
                       WHERE j.estado IN ('SCHEDULED','TIMED')""")
        if previsoes:
            cur.executemany(
                """INSERT INTO previsoes (jogo_id, golos_casa_prev, golos_fora_prev,
                       resultado_previsto, prob_casa, prob_empate, prob_fora, placar_provavel,
                       prob_placar, prob_mais_2_5, prob_ambas_marcam,
                       prob_casa_base, prob_empate_base, prob_fora_base,
                       golos_casa_base, golos_fora_base, fatores, metodo)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                           'poisson')""",
                previsoes)
        if prev_marcadores:
            cur.executemany(
                """INSERT IGNORE INTO previsoes_marcadores (jogo_id, jogador_id, equipa_id, prob_marcar)
                   VALUES (%s, %s, %s, %s)""", prev_marcadores)
    return len(previsoes)


# ---------------------------------------------------------------------
# TESTE NA ÉPOCA INTEIRA
#   Para cada jogo já jogado, o robô faz a previsão usando SÓ os jogos que
#   aconteceram antes dele (como se estivesse no passado) e compara com o
#   resultado real. Assim sabemos quanto ele acerta a sério.
#   (as lesões não entram: o plano grátis não dá lesões de jogos passados)
# ---------------------------------------------------------------------
def testar_epoca(cursor):
    with cursor() as cur:
        cur.execute("""SELECT id, competicao_id, equipa_casa_id, equipa_fora_id,
                              golos_casa, golos_fora, data_jogo
                       FROM jogos
                       WHERE estado IN ('FINISHED','AWARDED') AND golos_casa IS NOT NULL
                       ORDER BY data_jogo, id""")
        jogos = cur.fetchall()

    ligas, equipas, linhas = {}, {}, []
    i = 0
    while i < len(jogos):
        # jogos à mesma hora são previstos todos antes de se juntar os resultados
        j = i
        while j < len(jogos) and jogos[j][6] == jogos[i][6]:
            j += 1
        grupo = jogos[i:j]
        for jogo_id, comp, casa, fora, gc, gf, _data in grupo:
            ec, ef = equipas.get((comp, casa)), equipas.get((comp, fora))
            golos = golos_base(ligas.get(comp), ec, ef)
            if golos is None:
                continue
            lam_casa = min(max(golos[0] * forma(ec)["mult"], 0.05), LIMITE_GOLOS)
            lam_fora = min(max(golos[1] * forma(ef)["mult"], 0.05), LIMITE_GOLOS)
            r = calcular_jogo(lam_casa, lam_fora)
            real = "1" if gc > gf else "X" if gc == gf else "2"
            linhas.append((
                jogo_id, comp, r["resultado"], real,
                round(100 * r["p1"], 2), round(100 * r["px"], 2), round(100 * r["p2"], 2),
                r["placar"], round(100 * r["mais25"], 2), round(100 * r["ambas"], 2),
                int(r["resultado"] == real),
                int(r["placar"] == f"{gc}-{gf}"),
                int((r["mais25"] >= 0.5) == (gc + gf > 2)),
                int((r["ambas"] >= 0.5) == (gc > 0 and gf > 0)),
            ))
        for jogo_id, comp, casa, fora, gc, gf, _data in grupo:
            somar_jogo(ligas, equipas, comp, casa, fora, gc, gf)
        i = j

    with cursor() as cur:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS previsoes_teste (
                jogo_id         INT PRIMARY KEY,
                competicao_id   INT NOT NULL,
                previsao        CHAR(1) NOT NULL,
                real_1x2        CHAR(1) NOT NULL,
                prob_casa       DECIMAL(5,2),
                prob_empate     DECIMAL(5,2),
                prob_fora       DECIMAL(5,2),
                placar_prev     VARCHAR(7),
                prob_mais_2_5   DECIMAL(5,2),
                prob_ambas      DECIMAL(5,2),
                acertou_1x2     TINYINT NOT NULL,
                acertou_placar  TINYINT NOT NULL,
                acertou_golos   TINYINT NOT NULL,   -- mais/menos de 2,5 golos
                acertou_ambas   TINYINT NOT NULL,   -- ambas marcam sim/não
                FOREIGN KEY (jogo_id) REFERENCES jogos(id),
                FOREIGN KEY (competicao_id) REFERENCES competicoes(id)
            )""")
        cur.execute("DELETE FROM previsoes_teste")
        if linhas:
            cur.executemany(
                """INSERT INTO previsoes_teste VALUES
                   (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""", linhas)
    return len(linhas)
