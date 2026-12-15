"""
EXPORTAR O SITE PÚBLICO
=======================
Cria a pasta "_site" com a versão pública do site (só apostas e previsões):
  _site/index.html        -> a página (a mesma da app, em "modo público")
  _site/dados/*.json      -> os dados de cada liga

É usado pelo GitHub (ficheiro .github/workflows/robo.yml) de 15 em 15 minutos,
depois de o robô atualizar a base de dados. Também dá para correr no PC:
    python exportar.py
"""

import datetime as dt
import json
import os
from pathlib import Path

import app as app_mod

PASTA = Path(__file__).resolve().parent
SAIDA = PASTA / "_site"
CACHE_LESOES = os.environ.get("LESOES_ANTERIORES", "")


def escrever(nome, dados):
    with open(SAIDA / "dados" / nome, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, separators=(",", ":"))


def recuperar_lesoes():
    """No GitHub a base de dados começa vazia em cada atualização. Para não gastar
    os 100 pedidos por dia do api-football, as lesões só são pedidas de 6 em 6
    horas; nas outras vezes usamos as da atualização anterior."""
    if not CACHE_LESOES or not Path(CACHE_LESOES).exists():
        return 0
    bd = app_mod.robo.bd
    with bd.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM lesoes")
        if cur.fetchone()[0] > 0:
            return 0  # esta atualização já foi buscar lesões novas
    try:
        linhas = json.loads(Path(CACHE_LESOES).read_text(encoding="utf-8"))
    except ValueError:
        return 0
    guardadas = 0
    with bd.cursor() as cur:
        for l in linhas:
            cur.execute(
                """INSERT IGNORE INTO lesoes (competicao_id, equipa_id, data_jogo, jogador, tipo, motivo)
                   SELECT c.id, e.id, %s, %s, %s, %s
                   FROM competicoes c, equipas e
                   WHERE c.codigo = %s AND e.api_id = %s""",
                (l["data_jogo"], l["jogador"], l["tipo"], l["motivo"], l["liga"], l["equipa_api_id"]))
            guardadas += cur.rowcount
    if guardadas:
        bd.fazer_previsoes()
    return guardadas


def main():
    recuperadas = recuperar_lesoes()

    # apaga os ficheiros antigos (sem apagar as pastas: no Windows o OneDrive às vezes não deixa)
    (SAIDA / "dados").mkdir(parents=True, exist_ok=True)
    for ficheiro in list(SAIDA.rglob("*")):
        if ficheiro.is_file():
            ficheiro.unlink()

    # a página, em modo público
    html = (PASTA / "web" / "index.html").read_text(encoding="utf-8")
    html = html.replace("<head>", "<head>\n<script>window.MODO_PUBLICO = true;</script>", 1)
    html = html.replace("<title>Robô de Estatísticas</title>",
                        "<title>Robô de Estatísticas · Probabilidades</title>", 1)
    (SAIDA / "index.html").write_text(html, encoding="utf-8")
    (SAIDA / ".nojekyll").write_text("", encoding="utf-8")

    cliente = app_mod.app.test_client()

    def api(caminho):
        r = cliente.get(caminho)
        if r.status_code != 200:
            raise RuntimeError(f"{caminho} respondeu {r.status_code}")
        return r.get_json()

    ligas = [l for l in api("/api/ligas") if l["codigo"] != "EX"]
    escrever("ligas.json", ligas)

    # o robô correu noutro programa, por isso vemos as lesões na base de dados
    total = app_mod.consultar("SELECT COUNT(*) AS n, MAX(atualizado_em) AS quando FROM lesoes")[0]
    if app_mod.robo.lesoes is None:
        lesoes_estado = (f"{total['n']} jogadores fora ou em dúvida hoje e amanhã "
                         f"(consulta feita de 6 em 6 horas)")
    elif app_mod.robo.lesoes:
        lesoes_estado = (f"atualizado às {dt.datetime.now():%H:%M} "
                         f"({total['n']} jogadores fora ou em dúvida hoje e amanhã)")
    else:
        lesoes_estado = "sem chave do api-football.com"
    escrever("estado.json", {
        "estado": "Ligado",
        "ultima_atualizacao": dt.datetime.now().strftime("%Y-%m-%dT%H:%M"),
        "intervalo": 900,
        "novidades": [],
        "lesoes": lesoes_estado,
    })

    for codigo in ["TODAS"] + [l["codigo"] for l in ligas]:
        escrever(f"apostas_{codigo}.json", api(f"/api/apostas?liga={codigo}"))
        escrever(f"previsoes_{codigo}.json", api(f"/api/previsoes?liga={codigo}"))
        escrever(f"teste_{codigo}.json", api(f"/api/teste?liga={codigo}"))
        escrever(f"lucro_{codigo}.json", api(f"/api/lucro?liga={codigo}"))

    # guardar as lesões para a próxima atualização
    linhas = app_mod.consultar(
        """SELECT c.codigo AS liga, e.api_id AS equipa_api_id, le.data_jogo,
                  le.jogador, le.tipo, le.motivo
           FROM lesoes le
           JOIN competicoes c ON c.id = le.competicao_id
           JOIN equipas e     ON e.id = le.equipa_id
           WHERE le.data_jogo >= CURDATE() - INTERVAL 1 DAY AND e.api_id IS NOT NULL""")
    for l in linhas:
        l["data_jogo"] = l["data_jogo"].isoformat()
    escrever("lesoes_cache.json", linhas)

    ficheiros = len(list((SAIDA / "dados").iterdir()))
    print(f"Site exportado para {SAIDA} ({ficheiros} ficheiros de dados).")


if __name__ == "__main__":
    main()
