"""
ODDS REAIS E PROVA DE LUCRO
===========================
Para saber se o robô dá mesmo dinheiro, não chega acertar: é preciso comparar
as probabilidades dele com as ODDS das casas de apostas.

  valor de uma aposta = probabilidade do robô x odd da casa - 1
  ex.: robô diz 50% e a casa paga 2,30  ->  0,50 x 2,30 - 1 = +15%  (aposta de valor)
       robô diz 50% e a casa paga 1,80  ->  0,50 x 1,80 - 1 = -10%  (não compensa)

As odds vêm do site football-data.co.uk (grátis, sem chave):
  - ficheiro de cada liga: todos os jogos da época, com as odds médias das casas
  - fixtures.csv: os próximos jogos (aparecem uns dias antes), com as odds médias

Este ficheiro faz três coisas:
  1) LUCRO PASSADO: junta as previsões "às cegas" da época (tabela previsoes_teste,
     cada uma feita só com os jogos anteriores) com as odds reais e calcula quanto
     se teria ganho ou perdido apostando 1 EUR em cada aposta de valor.
  2) REGISTO: antes de cada jogo, guarda as apostas de valor do robô com a odd e a
     hora (tabela apostas_registo). Depois de guardada, uma aposta nunca muda.
  3) Quando o jogo acaba, marca se a aposta foi ganha e o lucro.
O registo é a prova a sério: são apostas escolhidas ANTES dos jogos.
"""

import csv
import datetime as dt
import io
import os
from pathlib import Path

import requests

from lesoes import parecenca

URL_EPOCA = "https://football-data.co.uk/mmz4281/{epoca}/{ficheiro}.csv"
URL_PROXIMOS = "https://football-data.co.uk/fixtures.csv"

# código da liga no nosso robô -> nome do ficheiro no football-data.co.uk
FICHEIROS = {"PL": "E0", "PD": "SP1", "BL1": "D1", "SA": "I1", "FL1": "F1", "PPL": "P1"}

MARGEM = 0.05       # só conta como aposta de valor se o robô vir pelo menos +5%
ODD_MAXIMA = 5.0    # odds muito altas acertam raramente: o resultado é muito sorte
MARGENS_TESTE = [0.0, 0.05, 0.10, 0.20]

ESCOLHAS = ["1", "X", "2", "Mais 2,5", "Menos 2,5"]
# ficheiro do registo (no GitHub fica num ramo próprio; ver .github/workflows/robo.yml)
REGISTO = os.environ.get("REGISTO_APOSTAS", "")
CAMPOS_REGISTO = ["liga", "jogo_api_id", "data_jogo", "casa", "fora", "escolha", "prob",
                  "odd", "valor", "registado_em", "resultado", "lucro"]


# ---------------------------------------------------------------- tabelas
def preparar_tabelas(cursor):
    with cursor() as cur:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS odds_jogos (
                jogo_id     INT PRIMARY KEY,
                odd_casa    DECIMAL(6,2),
                odd_empate  DECIMAL(6,2),
                odd_fora    DECIMAL(6,2),
                odd_mais    DECIMAL(6,2),      -- mais de 2,5 golos
                odd_menos   DECIMAL(6,2),      -- menos de 2,5 golos
                fonte       VARCHAR(20) NOT NULL,
                atualizado_em DATETIME NOT NULL,
                FOREIGN KEY (jogo_id) REFERENCES jogos(id)
            )""")
        cur.execute("""
            CREATE TABLE IF NOT EXISTS apostas_registo (
                liga          VARCHAR(10) NOT NULL,
                jogo_api_id   INT NOT NULL,
                data_jogo     DATETIME NOT NULL,
                casa          VARCHAR(80) NOT NULL,
                fora          VARCHAR(80) NOT NULL,
                escolha       VARCHAR(12) NOT NULL,
                prob          DECIMAL(5,2) NOT NULL,   -- probabilidade do robô (%)
                odd           DECIMAL(6,2) NOT NULL,   -- odd média das casas
                valor         DECIMAL(6,2) NOT NULL,   -- prob x odd - 1 (%)
                registado_em  DATETIME NOT NULL,
                resultado     TINYINT NULL,            -- 1 ganhou, 0 perdeu, NULL por jogar
                lucro         DECIMAL(6,2) NULL,       -- com 1 EUR apostado
                PRIMARY KEY (jogo_api_id, escolha)
            )""")


# ---------------------------------------------------------------- ler as odds
def codigo_epoca(hoje=None):
    hoje = hoje or dt.date.today()
    ano = hoje.year if hoje.month >= 7 else hoje.year - 1
    return f"{ano % 100:02d}{(ano + 1) % 100:02d}"


def descarregar(url):
    r = requests.get(url, timeout=30, headers={"User-Agent": "robo-estatisticas"})
    r.raise_for_status()
    return list(csv.DictReader(io.StringIO(r.content.decode("utf-8-sig", errors="replace"))))


def numero(linha, *colunas):
    """Primeira coluna com uma odd válida (ex.: média das casas; se faltar, Bet365)."""
    for c in colunas:
        try:
            v = float(linha.get(c) or "")
        except ValueError:
            continue
        if v > 1.0:
            return v
    return None


def data_csv(texto):
    for formato in ("%d/%m/%Y", "%d/%m/%y"):
        try:
            return dt.datetime.strptime(texto, formato).date()
        except ValueError:
            pass
    return None


def odds_da_linha(linha):
    return (numero(linha, "AvgH", "B365H"), numero(linha, "AvgD", "B365D"),
            numero(linha, "AvgA", "B365A"), numero(linha, "Avg>2.5", "B365>2.5"),
            numero(linha, "Avg<2.5", "B365<2.5"))


def ligar_jogos(cur, comp_id, linhas):
    """Descobre que jogo da nossa base de dados é cada linha do ficheiro
    (mesma liga, data a 1 dia de distância, nomes das equipas parecidos)."""
    cur.execute("""SELECT j.id, DATE(j.data_jogo), ec.nome, COALESCE(ec.nome_completo, ''),
                          ef.nome, COALESCE(ef.nome_completo, '')
                   FROM jogos j
                   JOIN equipas ec ON ec.id = j.equipa_casa_id
                   JOIN equipas ef ON ef.id = j.equipa_fora_id
                   WHERE j.competicao_id = %s""", (comp_id,))
    por_dia = {}
    for jogo in cur.fetchall():
        por_dia.setdefault(jogo[1], []).append(jogo)

    pares = []
    for n, linha in enumerate(linhas):
        dia = data_csv(linha.get("Date", ""))
        if not dia:
            continue
        for d in (-1, 0, 1):
            for jogo_id, _dia, cn, cc, fn, fc in por_dia.get(dia + dt.timedelta(days=d), []):
                pc = max(parecenca(linha["HomeTeam"], cn), parecenca(linha["HomeTeam"], cc))
                pf = max(parecenca(linha["AwayTeam"], fn), parecenca(linha["AwayTeam"], fc))
                pontos = pc + pf - 0.05 * abs(d)
                # pelo menos uma das equipas tem de bater bem certo
                if max(pc, pf) >= 0.6 and pontos >= 0.9:
                    pares.append((pontos, n, jogo_id))
    # os pares mais parecidos primeiro; cada linha e cada jogo só uma vez
    ligados, usadas, usados = {}, set(), set()
    for pontos, n, jogo_id in sorted(pares, reverse=True):
        if n in usadas or jogo_id in usados:
            continue
        usadas.add(n)
        usados.add(jogo_id)
        ligados[jogo_id] = linhas[n]
    return ligados


def atualizar_odds(cursor):
    """Descarrega as odds e guarda-as na tabela odds_jogos. Devolve (guardadas, erros)."""
    with cursor() as cur:
        cur.execute("SELECT codigo, id FROM competicoes")
        competicoes = dict(cur.fetchall())
    epoca = codigo_epoca()
    proximos, erros = [], []
    try:
        proximos = descarregar(URL_PROXIMOS)
    except (requests.RequestException, ValueError) as erro:
        erros.append(f"próximos jogos: {erro}")

    guardadas = 0
    agora = dt.datetime.now()
    for codigo, ficheiro in FICHEIROS.items():
        comp_id = competicoes.get(codigo)
        if comp_id is None:
            continue
        try:
            epoca_linhas = descarregar(URL_EPOCA.format(epoca=epoca, ficheiro=ficheiro))
        except (requests.RequestException, ValueError) as erro:
            erros.append(f"{codigo}: {erro}")
            epoca_linhas = []
        for fonte, linhas in (("epoca", epoca_linhas),
                              ("proximos", [l for l in proximos if l.get("Div") == ficheiro])):
            if not linhas:
                continue
            with cursor() as cur:
                ligados = ligar_jogos(cur, comp_id, linhas)
                for jogo_id, linha in ligados.items():
                    odds = odds_da_linha(linha)
                    if not any(odds):
                        continue
                    cur.execute(
                        """INSERT INTO odds_jogos VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                           ON DUPLICATE KEY UPDATE odd_casa = VALUES(odd_casa),
                               odd_empate = VALUES(odd_empate), odd_fora = VALUES(odd_fora),
                               odd_mais = VALUES(odd_mais), odd_menos = VALUES(odd_menos),
                               fonte = VALUES(fonte), atualizado_em = VALUES(atualizado_em)""",
                        (jogo_id, *odds, fonte, agora))
                    guardadas += 1
    return guardadas, erros


# ---------------------------------------------------------------- contas
def opcoes(p1, px, p2, pmais, odds):
    """As 5 apostas possíveis de um jogo: (escolha, probabilidade 0-1, odd)."""
    o1, ox, o2, omais, omenos = odds
    lista = [("1", p1, o1), ("X", px, ox), ("2", p2, o2)]
    if pmais is not None:
        lista += [("Mais 2,5", pmais, omais), ("Menos 2,5", 1 - pmais, omenos)]
    return [(e, p, float(o)) for e, p, o in lista if o and p is not None]


def ganhou(escolha, gc, gf):
    return {"1": gc > gf, "X": gc == gf, "2": gc < gf,
            "Mais 2,5": gc + gf > 2, "Menos 2,5": gc + gf < 3}[escolha]


def resumo(apostas):
    """apostas: lista de (ganhou?, odd). Lucro com 1 EUR em cada."""
    n = len(apostas)
    ganhas = sum(1 for g, _ in apostas if g)
    lucro = sum((o - 1) if g else -1 for g, o in apostas)
    odd_media = sum(o for _, o in apostas) / n if n else 0
    return {"apostas": n, "ganhas": ganhas,
            "acerto": round(100 * ganhas / n, 1) if n else None,
            "odd_media": round(odd_media, 2),
            "lucro": round(lucro, 2),
            "roi": round(100 * lucro / n, 1) if n else None}


def lucro_passado(cursor, liga=None):
    """Testa a época: previsões feitas só com os jogos anteriores + odds reais."""
    filtro, params = "", []
    if liga and liga != "TODAS":
        filtro, params = "AND c.codigo = %s", [liga]
    with cursor() as cur:
        cur.execute(f"""
            SELECT c.codigo, t.prob_casa, t.prob_empate, t.prob_fora, t.prob_mais_2_5,
                   j.golos_casa, j.golos_fora,
                   o.odd_casa, o.odd_empate, o.odd_fora, o.odd_mais, o.odd_menos
            FROM previsoes_teste t
            JOIN jogos j        ON j.id = t.jogo_id
            JOIN competicoes c  ON c.id = t.competicao_id
            JOIN odds_jogos o   ON o.jogo_id = t.jogo_id
            WHERE j.golos_casa IS NOT NULL {filtro}""", params)
        linhas = cur.fetchall()

    estrategias = {f"valor_{int(m * 100)}": [] for m in MARGENS_TESTE}
    por_mercado = {"1X2": [], "Golos": []}
    por_liga = {}
    favorito, mercado_todo = [], []
    for (codigo, p1, px, p2, pmais, gc, gf, *odds) in linhas:
        probs = [float(p) / 100 if p is not None else None for p in (p1, px, p2, pmais)]
        lista = opcoes(*probs, odds)
        if not lista:
            continue
        # referência: apostar sempre no favorito do robô (1X2)
        fav = max((x for x in lista if x[0] in ("1", "X", "2")), key=lambda x: x[1], default=None)
        if fav:
            favorito.append((ganhou(fav[0], gc, gf), fav[2]))
        for escolha, p, odd in lista:
            mercado_todo.append((ganhou(escolha, gc, gf), odd))
            valor = p * odd - 1
            if odd > ODD_MAXIMA:
                continue
            for m in MARGENS_TESTE:
                if valor >= m:
                    estrategias[f"valor_{int(m * 100)}"].append((ganhou(escolha, gc, gf), odd))
            if valor >= MARGEM:
                aposta = (ganhou(escolha, gc, gf), odd)
                por_mercado["1X2" if escolha in ("1", "X", "2") else "Golos"].append(aposta)
                por_liga.setdefault(codigo, []).append(aposta)

    return {
        "jogos": len(linhas),
        "margem": int(MARGEM * 100),
        "odd_maxima": ODD_MAXIMA,
        "estrategias": [dict(resumo(estrategias[f"valor_{int(m * 100)}"]), margem=int(m * 100))
                        for m in MARGENS_TESTE],
        "favorito": resumo(favorito),
        "tudo": resumo(mercado_todo),
        "por_mercado": {k: resumo(v) for k, v in por_mercado.items()},
        "por_liga": {k: resumo(v) for k, v in sorted(por_liga.items())},
    }


# ---------------------------------------------------------------- registo
def carregar_registo(cursor, caminho):
    if not caminho or not Path(caminho).exists():
        return 0
    with open(caminho, encoding="utf-8", newline="") as f:
        linhas = list(csv.DictReader(f))
    with cursor() as cur:
        for l in linhas:
            cur.execute(
                """INSERT IGNORE INTO apostas_registo VALUES
                   (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                [l[c] if l[c] != "" else None for c in CAMPOS_REGISTO])
    return len(linhas)


def guardar_registo(cursor, caminho):
    if not caminho:
        return
    with cursor() as cur:
        cur.execute(f"SELECT {', '.join(CAMPOS_REGISTO)} FROM apostas_registo "
                    "ORDER BY data_jogo, jogo_api_id, escolha")
        linhas = cur.fetchall()
    Path(caminho).parent.mkdir(parents=True, exist_ok=True)
    with open(caminho, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(CAMPOS_REGISTO)
        for l in linhas:
            w.writerow(["" if v is None else v for v in l])


def registar_apostas(cursor):
    """Guarda as apostas de valor dos próximos jogos (só a primeira vez: nunca mudam)."""
    agora = dt.datetime.now().replace(microsecond=0)
    with cursor() as cur:
        cur.execute("""
            SELECT c.codigo, j.api_id, j.data_jogo, ec.nome, ef.nome,
                   p.prob_casa, p.prob_empate, p.prob_fora, p.prob_mais_2_5,
                   o.odd_casa, o.odd_empate, o.odd_fora, o.odd_mais, o.odd_menos
            FROM previsoes p
            JOIN jogos j        ON j.id = p.jogo_id
            JOIN competicoes c  ON c.id = j.competicao_id
            JOIN equipas ec     ON ec.id = j.equipa_casa_id
            JOIN equipas ef     ON ef.id = j.equipa_fora_id
            JOIN odds_jogos o   ON o.jogo_id = j.id
            WHERE j.estado IN ('SCHEDULED', 'TIMED') AND j.data_jogo > %s
              AND o.fonte = 'proximos' AND j.api_id IS NOT NULL""", (agora,))
        jogos = cur.fetchall()
        novas = 0
        for (codigo, api_id, data_jogo, casa, fora, p1, px, p2, pmais, *odds) in jogos:
            probs = [float(p) / 100 if p is not None else None for p in (p1, px, p2, pmais)]
            for escolha, p, odd in opcoes(*probs, odds):
                valor = p * odd - 1
                if valor < MARGEM or odd > ODD_MAXIMA:
                    continue
                cur.execute(
                    """INSERT IGNORE INTO apostas_registo
                       (liga, jogo_api_id, data_jogo, casa, fora, escolha, prob, odd, valor, registado_em)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    (codigo, api_id, data_jogo, casa[:80], fora[:80], escolha,
                     round(100 * p, 2), odd, round(100 * valor, 2), agora))
                novas += cur.rowcount
    return novas


def fechar_apostas(cursor):
    """Marca as apostas dos jogos que já acabaram."""
    with cursor() as cur:
        cur.execute("""
            SELECT r.jogo_api_id, r.escolha, r.odd, j.golos_casa, j.golos_fora
            FROM apostas_registo r
            JOIN jogos j ON j.api_id = r.jogo_api_id
            WHERE r.resultado IS NULL AND j.estado IN ('FINISHED', 'AWARDED')
              AND j.golos_casa IS NOT NULL""")
        fechadas = 0
        for api_id, escolha, odd, gc, gf in cur.fetchall():
            g = ganhou(escolha, gc, gf)
            cur.execute("""UPDATE apostas_registo SET resultado = %s, lucro = %s
                           WHERE jogo_api_id = %s AND escolha = %s""",
                        (int(g), round(float(odd) - 1, 2) if g else -1, api_id, escolha))
            fechadas += 1
    return fechadas


def resumo_registo(cursor, liga=None):
    filtro, params = "", []
    if liga and liga != "TODAS":
        filtro, params = "WHERE liga = %s", [liga]
    with cursor() as cur:
        cur.execute(f"""SELECT liga, data_jogo, casa, fora, escolha, prob, odd, valor,
                               registado_em, resultado, lucro
                        FROM apostas_registo {filtro}
                        ORDER BY data_jogo DESC, casa, escolha""", params)
        linhas = cur.fetchall()
    fechadas = [(bool(l[9]), float(l[6])) for l in linhas if l[9] is not None]
    lista = [{"liga": l[0], "data_jogo": l[1].strftime("%Y-%m-%dT%H:%M"), "casa": l[2],
              "fora": l[3], "escolha": l[4], "prob": float(l[5]), "odd": float(l[6]),
              "valor": float(l[7]), "registado_em": l[8].strftime("%Y-%m-%dT%H:%M"),
              "resultado": l[9], "lucro": None if l[10] is None else float(l[10])}
             for l in linhas]
    primeira = min((l[8] for l in linhas), default=None)
    return {"resumo": resumo(fechadas),
            "por_jogar": sum(1 for l in linhas if l[9] is None),
            "desde": primeira.strftime("%Y-%m-%d") if primeira else None,
            "apostas": lista[:150]}


# ---------------------------------------------------------------- tudo junto
def atualizar(cursor):
    """Chamado pelo robô: odds novas, registo das apostas e contas feitas."""
    preparar_tabelas(cursor)
    carregadas = carregar_registo(cursor, REGISTO)
    guardadas, erros = atualizar_odds(cursor)
    novas = registar_apostas(cursor)
    fechadas = fechar_apostas(cursor)
    guardar_registo(cursor, REGISTO)
    estado = (f"{guardadas} jogos com odds; {novas} apostas novas no registo; "
              f"{fechadas} apostas fechadas")
    if carregadas:
        estado += f"; {carregadas} apostas lidas do registo"
    if erros:
        estado += "; erros: " + " | ".join(erros)
    return estado


if __name__ == "__main__":
    # teste: python odds.py  -> mostra o lucro que o robô teria tido nesta época
    import json
    import robo
    bd = robo.BaseDados(robo.ler_config())
    print(atualizar(bd.cursor))
    print(json.dumps(lucro_passado(bd.cursor), ensure_ascii=False, indent=1))
