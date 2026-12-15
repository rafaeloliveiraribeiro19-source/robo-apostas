"""
LESÕES (site API-Football)
==========================
O football-data.org não tem lesões, por isso o robô vai buscá-las a um
segundo site: api-football.com (plano grátis: 100 pedidos por dia).

Para cada dia (hoje e amanhã; o plano grátis não deixa mais) pede a lista de jogadores que vão
falhar ou estão em dúvida para os jogos das nossas ligas, descobre a que
equipa da nossa base de dados corresponde cada um e guarda na tabela "lesoes".
"""

import datetime as dt
import difflib
import re
import time
import unicodedata

import requests

URL_BASE = "https://v3.football.api-sports.io"

# Número de cada liga no API-Football
LIGAS_API_FOOTBALL = {
    "PL": 39, "PD": 140, "BL1": 78, "SA": 135, "FL1": 61, "PPL": 94, "CL": 2,
}
# O plano grátis só dá lesões de ontem, hoje e amanhã -> pedimos hoje e amanhã
DIAS = 1

TIPOS = {"Missing Fixture": "Fora", "Questionable": "Dúvida"}

# palavras que não ajudam a distinguir equipas
PALAVRAS_IGNORADAS = {
    "fc", "cf", "sc", "sl", "ac", "as", "ssc", "afc", "ud", "rcd", "cd", "sd", "ca", "us",
    "ss", "club", "de", "la", "le", "fk", "sv", "vfb", "vfl", "tsg", "fsv", "bc", "rc",
    "og", "real", "1", "04", "05", "1899", "1846", "1909", "hsc", "ogc", "stade", "losc",
}


def normalizar(texto):
    texto = unicodedata.normalize("NFKD", texto or "")
    texto = "".join(c for c in texto if not unicodedata.combining(c)).lower()
    palavras = re.findall(r"[a-z0-9]+", texto)
    return [p for p in palavras if p not in PALAVRAS_IGNORADAS]


def parecenca(nome_a, nome_b):
    """Diz de 0 a 1 se dois nomes de equipa parecem a mesma equipa."""
    a, b = normalizar(nome_a), normalizar(nome_b)
    if not a or not b:
        return 0.0
    razao = difflib.SequenceMatcher(None, " ".join(a), " ".join(b)).ratio()
    comuns = {p for p in a if len(p) >= 4} & {p for p in b if len(p) >= 4}
    return razao + (0.3 if comuns else 0.0)


def mesmo_jogador(nome_lesao, nome_marcador):
    """'V. Pavlidis' e 'Vangelis Pavlidis' são o mesmo jogador?"""
    a, b = normalizar(nome_lesao), normalizar(nome_marcador)
    if not a or not b or a[-1] != b[-1] or len(a[-1]) < 3:
        return False
    # se os dois têm primeiro nome/inicial, a primeira letra tem de bater certo
    return len(a) == 1 or len(b) == 1 or a[0][0] == b[0][0]


class Lesoes:
    def __init__(self, chave, bd):
        self.bd = bd
        self.sessao = requests.Session()
        self.sessao.headers["x-apisports-key"] = chave
        self.estado = "Ainda não atualizado"
        self.restantes = None

    def pedir(self, params):
        for tentativa in range(3):
            try:
                r = self.sessao.get(URL_BASE + "/injuries", params=params, timeout=25)
            except requests.RequestException:
                time.sleep(5)
                continue
            self.restantes = r.headers.get("x-ratelimit-requests-remaining")
            if r.status_code == 429:
                time.sleep(65)
                continue
            dados = r.json() if r.status_code == 200 else {}
            erros = dados.get("errors")
            if erros:
                texto = "; ".join(erros.values()) if isinstance(erros, dict) else "; ".join(map(str, erros))
                raise RuntimeError(texto)
            return dados.get("response") or []
        raise RuntimeError("o site api-football.com não respondeu")

    def atualizar(self, ids_competicoes):
        """ids_competicoes: dicionário codigo -> id interno da competição."""
        ligas = {LIGAS_API_FOOTBALL[c]: ids_competicoes[c]
                 for c in ids_competicoes if c in LIGAS_API_FOOTBALL}
        if not ligas:
            return 0
        hoje = dt.date.today()
        guardadas = 0
        try:
            for d in range(DIAS + 1):
                dia = hoje + dt.timedelta(days=d)
                itens = self.pedir({"date": dia.isoformat(), "timezone": "Europe/Lisbon"})
                linhas = self.ligar_a_equipas(itens, ligas, dia)
                self.bd.guardar_lesoes(dia, linhas)
                guardadas += len(linhas)
                time.sleep(7)  # o plano grátis deixa 10 pedidos por minuto
        except RuntimeError as erro:
            self.estado = f"Erro: {erro}"
            return guardadas
        self.estado = f"Atualizado às {dt.datetime.now():%H:%M} ({guardadas} jogadores)"
        return guardadas

    def ligar_a_equipas(self, itens, ligas, dia):
        """Descobre a que equipa da nossa base de dados pertence cada lesão."""
        candidatos = {}  # comp_id -> [(equipa_id, nome, nome_completo)]
        linhas = []
        for item in itens:
            comp_id = ligas.get((item.get("league") or {}).get("id"))
            if comp_id is None:
                continue
            if comp_id not in candidatos:
                candidatos[comp_id] = self.bd.equipas_a_jogar(comp_id, dia)
            nome_equipa = (item.get("team") or {}).get("name") or ""
            melhor, pontos = None, 0.0
            for equipa_id, nome, nome_completo in candidatos[comp_id]:
                p = max(parecenca(nome_equipa, nome), parecenca(nome_equipa, nome_completo or ""))
                if p > pontos:
                    melhor, pontos = equipa_id, p
            if melhor is None or pontos < 0.6:
                continue
            jogador = item.get("player") or {}
            linhas.append((comp_id, melhor, (jogador.get("name") or "?")[:80],
                           TIPOS.get(jogador.get("type"), jogador.get("type") or "Fora")[:30],
                           (jogador.get("reason") or "")[:80]))
        return linhas
