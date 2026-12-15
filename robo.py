"""
ROBÔ DE ESTATÍSTICAS DE FUTEBOL
================================
Vai buscar ao site football-data.org os jogos das principais ligas
europeias, guarda tudo na base de dados MySQL "robo_estatisticas"
e atualiza os resultados ao vivo, de minuto a minuto.

Como usar:
    python robo.py            -> fica sempre a correr (para parar: Ctrl+C)
    python robo.py --uma-vez  -> faz só uma atualização e termina

As definições (chave do site, ligas, password do MySQL) estão no
ficheiro config.ini, na mesma pasta.
"""

import configparser
import datetime as dt
import os
import sys
import time
from pathlib import Path

import pymysql
import requests

import odds
import previsoes
from lesoes import Lesoes

PASTA = Path(__file__).resolve().parent
URL_BASE = "https://api.football-data.org/v4"

# De quantas em quantas horas o robô volta a descarregar a época inteira
# (para apanhar jogos adiados ou com a hora mudada)
HORAS_ENTRE_CARGAS_COMPLETAS = 6

ESTADOS_PT = {
    "SCHEDULED": "Agendado",
    "TIMED": "Agendado",
    "IN_PLAY": "A decorrer",
    "PAUSED": "Intervalo",
    "EXTRA_TIME": "Prolongamento",
    "PENALTY_SHOOTOUT": "Penáltis",
    "FINISHED": "Terminado",
    "AWARDED": "Decidido",
    "SUSPENDED": "Suspenso",
    "POSTPONED": "Adiado",
    "CANCELLED": "Cancelado",
}
ESTADOS_AO_VIVO = {"IN_PLAY", "PAUSED", "EXTRA_TIME", "PENALTY_SHOOTOUT"}
ESTADOS_TERMINADOS = {"FINISHED", "AWARDED"}


# ---------------------------------------------------------------------
# Configuração
# ---------------------------------------------------------------------
def ler_config():
    ficheiro = PASTA / "config.ini"
    if not ficheiro.exists():
        sys.exit(f"Não encontrei o ficheiro {ficheiro}")
    cfg = configparser.ConfigParser()
    cfg.read(ficheiro, encoding="utf-8")
    chave = cfg.get("api", "chave", fallback="").strip()
    if not chave or chave == "COLA_AQUI_A_TUA_CHAVE":
        sys.exit("Falta a chave do football-data.org no ficheiro config.ini "
                 "(linha 'chave = ...').")
    return cfg


# ---------------------------------------------------------------------
# Ligação ao site football-data.org
# ---------------------------------------------------------------------
class Api:
    """Faz os pedidos ao site, respeitando o limite de 10 pedidos por minuto."""

    INTERVALO_MINIMO = 6.5  # segundos entre pedidos (10 por minuto = 1 a cada 6 s)

    def __init__(self, chave):
        self.sessao = requests.Session()
        self.sessao.headers.update({
            "X-Auth-Token": chave,
            # Nos planos pagos estes cabeçalhos trazem golos e cartões.
            # No plano grátis não fazem mal nenhum.
            "X-Unfold-Goals": "true",
            "X-Unfold-Bookings": "true",
        })
        self.ultimo_pedido = 0.0

    def get(self, caminho, params=None):
        espera = self.INTERVALO_MINIMO - (time.monotonic() - self.ultimo_pedido)
        if espera > 0:
            time.sleep(espera)
        for tentativa in range(3):
            self.ultimo_pedido = time.monotonic()
            try:
                r = self.sessao.get(URL_BASE + caminho, params=params, timeout=20)
            except requests.RequestException as erro:
                aviso(f"Sem ligação ao site ({erro.__class__.__name__}). Tento outra vez.")
                time.sleep(10)
                continue
            if r.status_code == 200:
                return r.json()
            if r.status_code == 429:  # pedidos a mais: esperar
                segundos = int(r.headers.get("X-RequestCounter-Reset", "60") or 60)
                aviso(f"Limite de pedidos atingido. Espero {segundos} s.")
                time.sleep(segundos + 1)
                continue
            if r.status_code in (400, 403):
                try:
                    mensagem = r.json().get("message", "")
                except ValueError:
                    mensagem = r.text[:200]
                if r.status_code == 400 and "token" in mensagem.lower():
                    sys.exit("A chave do football-data.org no config.ini está errada.")
                aviso(f"O site recusou {caminho}: {mensagem}")
                return None
            aviso(f"O site respondeu {r.status_code} a {caminho}.")
            return None
        return None


# ---------------------------------------------------------------------
# Base de dados
# ---------------------------------------------------------------------
class BaseDados:
    def __init__(self, cfg):
        s = cfg["mysql"]
        self.opcoes = dict(
            host=s.get("host", "localhost"),
            port=s.getint("porta", 3306),
            user=s.get("utilizador", "robo"),
            password=s.get("password", ""),
            database=s.get("base_de_dados", "robo_estatisticas"),
            charset="utf8mb4",
            autocommit=True,
        )
        try:
            self.con = pymysql.connect(**self.opcoes)
        except pymysql.err.OperationalError as erro:
            sys.exit(f"Não consegui entrar no MySQL: {erro}\n"
                     "Confirma que correste o robo_estatisticas.sql e que o "
                     "MySQL está ligado.")

        previsoes.preparar_tabelas(self.cursor)

    def cursor(self):
        try:
            self.con.ping(False)
        except pymysql.err.Error:
            self.con = pymysql.connect(**self.opcoes)  # ligação perdida: volta a ligar
        return self.con.cursor()

    # -- inserir ou atualizar (devolve o id interno) -----------------------
    def competicao(self, c):
        with self.cursor() as cur:
            cur.execute(
                """INSERT INTO competicoes (codigo, nome, pais, api_id)
                   VALUES (%s, %s, %s, %s)
                   ON DUPLICATE KEY UPDATE nome = VALUES(nome), pais = COALESCE(VALUES(pais), pais),
                       api_id = VALUES(api_id), id = LAST_INSERT_ID(id)""",
                (c["code"], c["name"], (c.get("area") or {}).get("name"), c["id"]))
            return cur.lastrowid

    def equipa(self, e):
        if not e or e.get("id") is None:
            return None
        with self.cursor() as cur:
            cur.execute(
                """INSERT INTO equipas (nome, sigla, nome_completo, api_id) VALUES (%s, %s, %s, %s)
                   ON DUPLICATE KEY UPDATE nome = VALUES(nome), sigla = VALUES(sigla),
                       nome_completo = COALESCE(VALUES(nome_completo), nome_completo),
                       id = LAST_INSERT_ID(id)""",
                (e.get("shortName") or e.get("name") or "?", e.get("tla"), e.get("name"), e["id"]))
            return cur.lastrowid

    def jogador(self, j, equipa_id=None):
        if not j or j.get("id") is None:
            return None
        with self.cursor() as cur:
            cur.execute(
                """INSERT INTO jogadores (nome, posicao, equipa_id, api_id)
                   VALUES (%s, %s, %s, %s)
                   ON DUPLICATE KEY UPDATE nome = VALUES(nome),
                       posicao = COALESCE(VALUES(posicao), posicao),
                       equipa_id = COALESCE(VALUES(equipa_id), equipa_id),
                       id = LAST_INSERT_ID(id)""",
                (j.get("name") or "?", j.get("position") or j.get("section"),
                 equipa_id, j["id"]))
            return cur.lastrowid

    def jogo_antigo(self, api_id):
        with self.cursor() as cur:
            cur.execute("SELECT estado, golos_casa, golos_fora FROM jogos WHERE api_id = %s",
                        (api_id,))
            return cur.fetchone()

    def guardar_jogo(self, comp_id, casa_id, fora_id, m, data_local, minuto, gc, gf):
        with self.cursor() as cur:
            cur.execute(
                """INSERT INTO jogos (competicao_id, data_jogo, jornada, equipa_casa_id,
                       equipa_fora_id, estado, minuto, golos_casa, golos_fora, api_id)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                   ON DUPLICATE KEY UPDATE data_jogo = VALUES(data_jogo),
                       jornada = VALUES(jornada), estado = VALUES(estado),
                       minuto = VALUES(minuto), golos_casa = VALUES(golos_casa),
                       golos_fora = VALUES(golos_fora), id = LAST_INSERT_ID(id)""",
                (comp_id, data_local, m.get("matchday"), casa_id, fora_id,
                 m.get("status", "SCHEDULED"), minuto, gc, gf, m["id"]))
            return cur.lastrowid

    def guardar_eventos(self, jogo_id, m, ids_equipas):
        """Golos e cartões de cada jogador (só vêm nos planos pagos)."""
        golos = m.get("goals") or []
        cartoes = m.get("bookings") or []
        if not golos and not cartoes:
            return
        contas = {}

        def linha(jogador, equipa):
            jid = self.jogador(jogador, ids_equipas.get((equipa or {}).get("id")))
            if jid is None:
                return None
            return contas.setdefault(jid, {"g": 0, "a": 0, "am": 0, "v": 0})

        for g in golos:
            if g.get("type") != "OWN":  # autogolo não conta para o marcador
                c = linha(g.get("scorer"), g.get("team"))
                if c is not None:
                    c["g"] += 1
            c = linha(g.get("assist"), g.get("team"))
            if c is not None:
                c["a"] += 1
        for b in cartoes:
            c = linha(b.get("player"), b.get("team"))
            if c is None:
                continue
            if b.get("card") == "YELLOW":
                c["am"] = min(c["am"] + 1, 2)
            elif b.get("card") == "YELLOW_RED":
                c["am"], c["v"] = 2, 1
            elif b.get("card") == "RED":
                c["v"] = 1
        with self.cursor() as cur:
            cur.execute("DELETE FROM estatisticas_jogador_jogo WHERE jogo_id = %s", (jogo_id,))
            for jid, c in contas.items():
                cur.execute(
                    """INSERT INTO estatisticas_jogador_jogo
                       (jogo_id, jogador_id, golos, assistencias, amarelos, vermelhos)
                       VALUES (%s, %s, %s, %s, %s, %s)""",
                    (jogo_id, jid, c["g"], c["a"], c["am"], c["v"]))

    def guardar_estatisticas_equipa(self, jogo_id, equipa_id, equipa_json):
        """Remates e posse de bola (só vêm no extra pago de estatísticas)."""
        st = equipa_json.get("statistics") or {}
        if not st:
            return
        remates = st.get("shots")
        baliza = st.get("shots_on_goal")
        if remates is not None and baliza is not None and baliza > remates:
            baliza = remates
        with self.cursor() as cur:
            cur.execute(
                """INSERT INTO estatisticas_equipa_jogo
                       (jogo_id, equipa_id, remates, remates_baliza, posse_bola)
                   VALUES (%s, %s, %s, %s, %s)
                   ON DUPLICATE KEY UPDATE remates = VALUES(remates),
                       remates_baliza = VALUES(remates_baliza),
                       posse_bola = VALUES(posse_bola)""",
                (jogo_id, equipa_id, remates, baliza, st.get("ball_possession")))

    def guardar_marcadores(self, comp_id, lista):
        with self.cursor() as cur:
            cur.execute("DELETE FROM marcadores WHERE competicao_id = %s", (comp_id,))
        for s in lista:
            equipa_id = self.equipa(s.get("team"))
            jogador_id = self.jogador(s.get("player"), equipa_id)
            if jogador_id is None:
                continue
            with self.cursor() as cur:
                cur.execute(
                    """INSERT INTO marcadores (competicao_id, jogador_id, equipa_id,
                           golos, assistencias, penaltis)
                       VALUES (%s, %s, %s, %s, %s, %s)""",
                    (comp_id, jogador_id, equipa_id, s.get("goals") or 0,
                     s.get("assists"), s.get("penalties")))

    def equipas_a_jogar(self, comp_id, dia):
        """Equipas com jogo nesta liga no dia indicado (ou 1 dia antes/depois)."""
        with self.cursor() as cur:
            cur.execute(
                """SELECT DISTINCT e.id, e.nome, e.nome_completo FROM jogos j
                   JOIN equipas e ON e.id IN (j.equipa_casa_id, j.equipa_fora_id)
                   WHERE j.competicao_id = %s
                     AND DATE(j.data_jogo) BETWEEN %s - INTERVAL 1 DAY AND %s + INTERVAL 1 DAY""",
                (comp_id, dia, dia))
            return cur.fetchall()

    def guardar_lesoes(self, dia, linhas):
        with self.cursor() as cur:
            cur.execute("DELETE FROM lesoes WHERE data_jogo = %s", (dia,))
            if linhas:
                cur.executemany(
                    """INSERT IGNORE INTO lesoes (competicao_id, equipa_id, data_jogo, jogador, tipo, motivo)
                       VALUES (%s, %s, %s, %s, %s, %s)""",
                    [(c, e, dia, j, t, m) for c, e, j, t, m in linhas])

    def fazer_previsoes(self):
        feitas = previsoes.fazer_previsoes(self.cursor)
        previsoes.testar_epoca(self.cursor)  # volta a testar o modelo com os jogos já jogados
        return feitas

    def jogos_por_confirmar(self):
        """Jogos dos últimos 3 dias que já deviam ter acabado mas não estão terminados."""
        with self.cursor() as cur:
            cur.execute(
                """SELECT api_id FROM jogos
                   WHERE api_id IS NOT NULL
                     AND estado IN ('SCHEDULED','TIMED','IN_PLAY','PAUSED',
                                    'EXTRA_TIME','PENALTY_SHOOTOUT')
                     AND data_jogo BETWEEN NOW() - INTERVAL 3 DAY
                                       AND NOW() - INTERVAL 150 MINUTE""")
            return [linha[0] for linha in cur.fetchall()]

    def jogos_de_hoje(self, codigos):
        marcas = ",".join(["%s"] * len(codigos))
        with self.cursor() as cur:
            cur.execute(
                f"""SELECT c.codigo, j.data_jogo, j.estado, j.minuto,
                           ec.nome, j.golos_casa, j.golos_fora, ef.nome,
                           p.resultado_previsto
                    FROM jogos j
                    JOIN competicoes c ON c.id = j.competicao_id
                    JOIN equipas ec ON ec.id = j.equipa_casa_id
                    JOIN equipas ef ON ef.id = j.equipa_fora_id
                    LEFT JOIN previsoes p ON p.jogo_id = j.id
                    WHERE DATE(j.data_jogo) = CURDATE() AND c.codigo IN ({marcas})
                    ORDER BY j.data_jogo, c.codigo""",
                codigos)
            return cur.fetchall()


# ---------------------------------------------------------------------
# O robô
# ---------------------------------------------------------------------
eventos = []  # últimas novidades, para mostrar no ecrã


def aviso(texto):
    hora = dt.datetime.now().strftime("%H:%M:%S")
    print(f"[{hora}] {texto}", flush=True)


def novidade(texto):
    hora = dt.datetime.now().strftime("%H:%M")
    eventos.append(f"[{hora}] {texto}")
    del eventos[:-12]
    aviso(texto)


def para_hora_local(utc_texto):
    data = dt.datetime.fromisoformat(utc_texto.replace("Z", "+00:00"))
    return data.astimezone().replace(tzinfo=None)


class Robo:
    def __init__(self, cfg):
        self.api = Api(cfg.get("api", "chave").strip())
        self.bd = BaseDados(cfg)
        self.codigos = [c.strip().upper()
                        for c in cfg.get("api", "competicoes").split(",") if c.strip()]
        self.intervalo = max(cfg.getint("api", "intervalo", fallback=60), 30)
        self.ids_competicoes = {}  # codigo -> id interno
        self.ultima_carga = None
        self.ultima_atualizacao = None
        chave_lesoes = cfg.get("lesoes", "chave", fallback="").strip()
        if chave_lesoes and chave_lesoes != "COLA_AQUI_A_TUA_CHAVE":
            self.lesoes = Lesoes(chave_lesoes, self.bd)
        else:
            self.lesoes = None
        self.estado = "A arrancar..."
        self.odds_estado = "Ainda não atualizado"

    # -- guardar um jogo vindo do site ------------------------------------
    def processar_jogo(self, m, mostrar_novidades):
        comp = dict(m.get("competition") or {})
        comp.setdefault("area", m.get("area"))
        comp_id = self.ids_competicoes.get(comp.get("code"))
        if comp_id is None:
            comp_id = self.bd.competicao(comp)
            self.ids_competicoes[comp["code"]] = comp_id
        casa, fora = m.get("homeTeam") or {}, m.get("awayTeam") or {}
        casa_id, fora_id = self.bd.equipa(casa), self.bd.equipa(fora)
        if casa_id is None or fora_id is None:
            return None  # equipas ainda por definir (ex.: eliminatórias)

        resultado = (m.get("score") or {}).get("fullTime") or {}
        gc, gf = resultado.get("home"), resultado.get("away")
        if gc is None or gf is None:
            gc = gf = None
        try:
            minuto = int(m["minute"]) if m.get("minute") is not None else None
        except (TypeError, ValueError):
            minuto = None
        estado = m.get("status", "SCHEDULED")

        antigo = self.bd.jogo_antigo(m["id"])
        if antigo and antigo[0] in ESTADOS_TERMINADOS and estado in ("SCHEDULED", "TIMED"):
            return None  # o site mandou uma versão atrasada de um jogo que já acabou
        jogo_id = self.bd.guardar_jogo(comp_id, casa_id, fora_id, m,
                                       para_hora_local(m["utcDate"]), minuto, gc, gf)
        self.bd.guardar_eventos(jogo_id, m, {casa.get("id"): casa_id, fora.get("id"): fora_id})
        self.bd.guardar_estatisticas_equipa(jogo_id, casa_id, casa)
        self.bd.guardar_estatisticas_equipa(jogo_id, fora_id, fora)

        mudou = antigo is None or antigo != (estado, gc, gf)
        if mostrar_novidades and antigo is not None and mudou:
            nome_c = casa.get("shortName") or casa.get("name")
            nome_f = fora.get("shortName") or fora.get("name")
            placar = f"{nome_c} {gc if gc is not None else '-'}-{gf if gf is not None else '-'} {nome_f}"
            estado_antigo, gc_antigo, gf_antigo = antigo
            if estado in ESTADOS_AO_VIVO and estado_antigo not in ESTADOS_AO_VIVO | ESTADOS_TERMINADOS:
                novidade(f"{comp.get('code')}: começou {placar}")
            if estado in ESTADOS_AO_VIVO and ((gc or 0) > (gc_antigo or 0) or (gf or 0) > (gf_antigo or 0)):
                novidade(f"{comp.get('code')}: GOLO! {placar}")
            if estado in ESTADOS_TERMINADOS and estado_antigo not in ESTADOS_TERMINADOS:
                novidade(f"{comp.get('code')}: terminou {placar}")
        return (comp.get("code"), estado, mudou)

    # -- descarregar a época inteira de cada liga --------------------------
    def carga_completa(self):
        aviso("A descarregar todos os jogos da época (demora 1 a 2 minutos)...")
        for codigo in self.codigos:
            dados = self.api.get(f"/competitions/{codigo}/matches")
            if not dados:
                continue
            comp = dados.get("competition") or {"code": codigo, "name": codigo}
            comp.setdefault("area", dados.get("area"))
            self.ids_competicoes[codigo] = self.bd.competicao(comp)
            jogos = dados.get("matches") or []
            for m in jogos:
                m.setdefault("competition", comp)
                self.processar_jogo(m, mostrar_novidades=False)
            aviso(f"  {codigo}: {len(jogos)} jogos guardados.")
        for codigo in self.codigos:
            self.atualizar_marcadores(codigo)
        if self.lesoes:
            aviso("A ir buscar as lesões ao api-football.com...")
            self.lesoes.atualizar(self.ids_competicoes)
            aviso(f"  Lesões: {self.lesoes.estado}")
        self.bd.fazer_previsoes()
        try:
            self.odds_estado = odds.atualizar(self.bd.cursor)
        except Exception as erro:  # sem odds o resto do robô continua
            self.odds_estado = f"Erro: {erro}"
        aviso(f"  Odds: {self.odds_estado}")
        self.ultima_carga = dt.datetime.now()

    def atualizar_marcadores(self, codigo):
        dados = self.api.get(f"/competitions/{codigo}/scorers", {"limit": 20})
        if dados and codigo in self.ids_competicoes:
            self.bd.guardar_marcadores(self.ids_competicoes[codigo], dados.get("scorers") or [])

    # -- atualização rápida: jogos de ontem e de hoje -----------------------
    def atualizar_hoje(self):
        hoje = dt.datetime.now(dt.timezone.utc).date()
        dados = self.api.get("/matches", {
            "competitions": ",".join(self.codigos),
            "dateFrom": (hoje - dt.timedelta(days=1)).isoformat(),
            "dateTo": hoje.isoformat(),
        })
        jogos = (dados or {}).get("matches") or []

        # No plano grátis, as listas às vezes vêm atrasadas. Os jogos que já
        # deviam ter acabado (últimos 3 dias) são pedidos outra vez, um a um.
        atrasados = self.bd.jogos_por_confirmar()
        for i in range(0, len(atrasados), 50):
            extra = self.api.get("/matches", {"ids": ",".join(map(str, atrasados[i:i + 50]))})
            jogos += (extra or {}).get("matches") or []

        # Se o mesmo jogo veio duas vezes, fica a versão mais recente
        por_id = {}
        for m in jogos:
            atual = por_id.get(m["id"])
            if atual is None or (m.get("lastUpdated") or "") >= (atual.get("lastUpdated") or ""):
                por_id[m["id"]] = m

        terminaram, houve_mudancas = set(), False
        for m in por_id.values():
            info = self.processar_jogo(m, mostrar_novidades=True)
            if info is None:
                continue
            codigo, estado, mudou = info
            houve_mudancas |= mudou
            if mudou and estado in ESTADOS_TERMINADOS:
                terminaram.add(codigo)
        for codigo in terminaram:
            self.atualizar_marcadores(codigo)
        if houve_mudancas:
            self.bd.fazer_previsoes()

    # -- ecrã -------------------------------------------------------------
    def mostrar(self, limpar=True):
        if limpar:
            os.system("cls" if os.name == "nt" else "clear")
        agora = dt.datetime.now().strftime("%d/%m/%Y %H:%M:%S")
        print("=" * 72)
        print(f"  ROBÔ DE ESTATÍSTICAS DE FUTEBOL      atualizado: {agora}")
        print(f"  Ligas: {', '.join(self.codigos)}      (Ctrl+C para parar)")
        print("=" * 72)
        jogos = self.bd.jogos_de_hoje(self.codigos)
        if not jogos:
            print("\n  Hoje não há jogos destas ligas.")
        else:
            print("\n  JOGOS DE HOJE")
            for liga, data, estado, minuto, casa, gc, gf, fora, prev in jogos:
                if estado in ESTADOS_AO_VIVO:
                    quando = f"{minuto}'" if minuto else ESTADOS_PT.get(estado, estado)
                    quando = f"AO VIVO {quando}"
                elif estado in ESTADOS_TERMINADOS:
                    quando = "Terminado"
                elif estado in ("SCHEDULED", "TIMED"):
                    quando = data.strftime("%H:%M")
                else:
                    quando = ESTADOS_PT.get(estado, estado)
                placar = f"{gc}-{gf}" if gc is not None else " - "
                extra = f"  (previsão: {prev})" if prev and estado in ("SCHEDULED", "TIMED") else ""
                print(f"  {liga:<4} {quando:<15} {casa[:20]:>20} {placar:^7} {fora[:20]:<20}{extra}")
        if eventos:
            print("\n  ÚLTIMAS NOVIDADES")
            for e in eventos:
                print("  " + e)
        print(f"\n  Próxima atualização daqui a {self.intervalo} segundos.")
        print("  Classificações e marcadores: source C:/Users/win10/bd/consultas.sql")

    # -- ciclo principal --------------------------------------------------
    def correr(self, uma_vez=False):
        self.carga_completa()
        self.atualizar_hoje()
        self.mostrar(limpar=not uma_vez)
        if uma_vez:
            return
        while True:
            time.sleep(self.intervalo)
            if dt.datetime.now() - self.ultima_carga > dt.timedelta(hours=HORAS_ENTRE_CARGAS_COMPLETAS):
                self.carga_completa()
            self.atualizar_hoje()
            self.mostrar()

    # -- usado pela app (app.py): corre sem desenhar no ecrã ---------------
    def correr_em_fundo(self):
        self.estado = "A descarregar a época inteira..."
        while True:
            try:
                if (self.ultima_carga is None or dt.datetime.now() - self.ultima_carga
                        > dt.timedelta(hours=HORAS_ENTRE_CARGAS_COMPLETAS)):
                    self.carga_completa()
                self.estado = "A atualizar..."
                self.atualizar_hoje()
                self.ultima_atualizacao = dt.datetime.now()
                self.estado = "Ligado"
            except SystemExit as erro:  # ex.: chave errada
                self.estado = f"Parado: {erro}"
                return
            except Exception as erro:  # um erro não pode parar o robô
                self.estado = f"Erro: {erro} (tento outra vez)"
                aviso(f"Erro: {erro}")
            time.sleep(self.intervalo)


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    cfg = ler_config()
    robo = Robo(cfg)
    try:
        robo.correr(uma_vez="--uma-vez" in sys.argv)
    except KeyboardInterrupt:
        print("\nRobô parado. Até à próxima!")


if __name__ == "__main__":
    main()
