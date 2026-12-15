-- =====================================================================
--  ROBÔ DE ESTATÍSTICAS DESPORTIVAS - FUTEBOL
--  Base de dados para MySQL 8.0
--
--  Como usar no "MySQL 8.0 Command Line Client" (entra como root):
--     source C:/Users/win10/bd/robo_estatisticas.sql
--
--  ATENÇÃO: este script APAGA a base de dados "robo_estatisticas"
--  (e todos os dados que o robô já recolheu) e cria-a de novo.
--  Só o corres na primeira vez ou quando quiseres começar do zero.
-- =====================================================================

SET NAMES utf8mb4;

DROP DATABASE IF EXISTS robo_estatisticas;
CREATE DATABASE robo_estatisticas
    CHARACTER SET utf8mb4
    COLLATE utf8mb4_0900_ai_ci;
USE robo_estatisticas;

-- ---------------------------------------------------------------------
-- 0) UTILIZADOR DO ROBÔ
--    O programa em Python entra com este utilizador (não com o root).
--    Ele só tem acesso a esta base de dados.
--    A mesma password está no ficheiro config.ini.
-- ---------------------------------------------------------------------
DROP USER IF EXISTS 'robo'@'localhost';
CREATE USER 'robo'@'localhost'
    IDENTIFIED WITH mysql_native_password BY 'MqhL19b4zjiKpYLqVZgb';
GRANT ALL PRIVILEGES ON robo_estatisticas.* TO 'robo'@'localhost';

-- ---------------------------------------------------------------------
-- 1) TABELAS
--    As colunas "api_id" guardam o número que o site football-data.org
--    dá a cada coisa. Nos dados de exemplo ficam vazias (NULL).
-- ---------------------------------------------------------------------

-- Competições (ligas e taças)
CREATE TABLE competicoes (
    id       INT AUTO_INCREMENT PRIMARY KEY,
    codigo   VARCHAR(10) NOT NULL UNIQUE,     -- ex.: PL, PD, PPL, EX
    nome     VARCHAR(80) NOT NULL,
    pais     VARCHAR(60),
    api_id   INT NULL UNIQUE
);

-- Equipas
CREATE TABLE equipas (
    id       INT AUTO_INCREMENT PRIMARY KEY,
    nome     VARCHAR(80) NOT NULL,
    sigla    VARCHAR(5),
    cidade   VARCHAR(60),
    estadio  VARCHAR(80),
    api_id   INT NULL UNIQUE
);

-- Jogadores
CREATE TABLE jogadores (
    id         INT AUTO_INCREMENT PRIMARY KEY,
    nome       VARCHAR(80) NOT NULL,
    posicao    VARCHAR(30),                   -- GR, DEF, MED, AVA (ou a posição que vem do site)
    numero     TINYINT UNSIGNED,
    equipa_id  INT NULL,
    api_id     INT NULL UNIQUE,
    FOREIGN KEY (equipa_id) REFERENCES equipas(id)
);

-- Jogos
--   estado: SCHEDULED/TIMED = por jogar, IN_PLAY/PAUSED = a decorrer,
--           FINISHED = terminado, POSTPONED = adiado, etc.
--   Antes do jogo começar, golos_casa e golos_fora ficam NULL.
CREATE TABLE jogos (
    id              INT AUTO_INCREMENT PRIMARY KEY,
    competicao_id   INT NOT NULL,
    data_jogo       DATETIME NOT NULL,            -- hora de Portugal
    jornada         TINYINT UNSIGNED NULL,
    equipa_casa_id  INT NOT NULL,
    equipa_fora_id  INT NOT NULL,
    estado          VARCHAR(20) NOT NULL DEFAULT 'SCHEDULED',
    minuto          TINYINT UNSIGNED NULL,
    golos_casa      TINYINT UNSIGNED NULL,
    golos_fora      TINYINT UNSIGNED NULL,
    api_id          INT NULL UNIQUE,
    atualizado_em   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    FOREIGN KEY (competicao_id)  REFERENCES competicoes(id),
    FOREIGN KEY (equipa_casa_id) REFERENCES equipas(id),
    FOREIGN KEY (equipa_fora_id) REFERENCES equipas(id),
    CONSTRAINT chk_equipas_diferentes CHECK (equipa_casa_id <> equipa_fora_id),
    CONSTRAINT chk_resultado_completo CHECK (
        (golos_casa IS NULL AND golos_fora IS NULL) OR
        (golos_casa IS NOT NULL AND golos_fora IS NOT NULL)),
    INDEX idx_jogos_estado (estado),
    INDEX idx_jogos_data (data_jogo)
);

-- Estatísticas de cada EQUIPA em cada jogo (remates e posse de bola)
-- (o plano grátis do site não dá estes dados; os planos pagos dão)
CREATE TABLE estatisticas_equipa_jogo (
    jogo_id          INT NOT NULL,
    equipa_id        INT NOT NULL,
    remates          TINYINT UNSIGNED NULL,
    remates_baliza   TINYINT UNSIGNED NULL,
    posse_bola       TINYINT UNSIGNED NULL,          -- em percentagem (0 a 100)
    PRIMARY KEY (jogo_id, equipa_id),
    FOREIGN KEY (jogo_id)   REFERENCES jogos(id),
    FOREIGN KEY (equipa_id) REFERENCES equipas(id),
    CONSTRAINT chk_posse   CHECK (posse_bola BETWEEN 0 AND 100),
    CONSTRAINT chk_remates CHECK (remates_baliza <= remates)
);

-- Estatísticas de cada JOGADOR em cada jogo
-- (o plano grátis do site não dá estes dados; os planos pagos dão)
CREATE TABLE estatisticas_jogador_jogo (
    jogo_id        INT NOT NULL,
    jogador_id     INT NOT NULL,
    minutos        TINYINT UNSIGNED NULL,
    golos          TINYINT UNSIGNED NOT NULL DEFAULT 0,
    assistencias   TINYINT UNSIGNED NOT NULL DEFAULT 0,
    amarelos       TINYINT UNSIGNED NOT NULL DEFAULT 0,
    vermelhos      TINYINT UNSIGNED NOT NULL DEFAULT 0,
    PRIMARY KEY (jogo_id, jogador_id),
    FOREIGN KEY (jogo_id)    REFERENCES jogos(id),
    FOREIGN KEY (jogador_id) REFERENCES jogadores(id),
    CONSTRAINT chk_minutos   CHECK (minutos <= 130),
    CONSTRAINT chk_amarelos  CHECK (amarelos <= 2),
    CONSTRAINT chk_vermelhos CHECK (vermelhos <= 1)
);

-- Melhores marcadores de cada competição (o plano grátis dá estes dados)
CREATE TABLE marcadores (
    competicao_id  INT NOT NULL,
    jogador_id     INT NOT NULL,
    equipa_id      INT NULL,
    golos          TINYINT UNSIGNED NOT NULL DEFAULT 0,
    assistencias   TINYINT UNSIGNED NULL,
    penaltis       TINYINT UNSIGNED NULL,
    atualizado_em  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (competicao_id, jogador_id),
    FOREIGN KEY (competicao_id) REFERENCES competicoes(id),
    FOREIGN KEY (jogador_id)    REFERENCES jogadores(id),
    FOREIGN KEY (equipa_id)     REFERENCES equipas(id)
);

-- Previsões do robô
--   resultado_previsto: '1' = vitória da casa, 'X' = empate, '2' = vitória fora
--   Este script faz uma previsão simples (médias). Quando o robô (Python)
--   arranca, refaz tudo com o modelo de Poisson e preenche as probabilidades.
CREATE TABLE previsoes (
    id                  INT AUTO_INCREMENT PRIMARY KEY,
    jogo_id             INT NOT NULL UNIQUE,
    golos_casa_prev     DECIMAL(4,2) NOT NULL,
    golos_fora_prev     DECIMAL(4,2) NOT NULL,
    resultado_previsto  ENUM('1','X','2') NOT NULL,
    prob_casa           DECIMAL(5,2) NULL,
    prob_empate         DECIMAL(5,2) NULL,
    prob_fora           DECIMAL(5,2) NULL,
    placar_provavel     VARCHAR(7) NULL,     -- resultado mais provável, ex.: 2-1
    prob_placar         DECIMAL(5,2) NULL,
    prob_mais_2_5       DECIMAL(5,2) NULL,   -- probabilidade de haver 3 ou mais golos
    prob_ambas_marcam   DECIMAL(5,2) NULL,
    metodo              VARCHAR(40) NOT NULL DEFAULT 'medias_simples',
    criada_em           DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (jogo_id) REFERENCES jogos(id)
);

-- Jogadores com mais probabilidade de marcar em cada jogo (calculado pelo robô)
CREATE TABLE previsoes_marcadores (
    jogo_id     INT NOT NULL,
    jogador_id  INT NOT NULL,
    equipa_id   INT NOT NULL,
    prob_marcar DECIMAL(5,2) NOT NULL,
    PRIMARY KEY (jogo_id, jogador_id),
    FOREIGN KEY (jogo_id)    REFERENCES jogos(id),
    FOREIGN KEY (jogador_id) REFERENCES jogadores(id),
    FOREIGN KEY (equipa_id)  REFERENCES equipas(id)
);

-- ---------------------------------------------------------------------
-- 2) DADOS DE EXEMPLO: uma liga inventada ("EX")
--    Os dados reais (Premier League, La Liga, etc.) são o robô em Python
--    que os vai buscar à internet.
-- ---------------------------------------------------------------------

INSERT INTO competicoes (id, codigo, nome, pais) VALUES
(1, 'EX', 'Liga de Exemplo', 'Portugal');

INSERT INTO equipas (id, nome, sigla, cidade, estadio) VALUES
(1, 'Águias do Vale',        'AGV', 'Viseu',   'Estádio do Vale'),
(2, 'Lobos da Serra',        'LOB', 'Guarda',  'Estádio da Serra'),
(3, 'Tubarões do Atlântico', 'TUB', 'Peniche', 'Estádio do Porto de Pesca'),
(4, 'Falcões do Sul',        'FAL', 'Faro',    'Estádio da Ria');

INSERT INTO jogadores (id, nome, posicao, numero, equipa_id) VALUES
( 1, 'Tiago Matos',     'GR',   1, 1),
( 2, 'João Pires',      'DEF',  4, 1),
( 3, 'André Lopes',     'MED',  8, 1),
( 4, 'Bruno Sá',        'AVA',  9, 1),
( 5, 'Diogo Neves',     'GR',   1, 2),
( 6, 'Hugo Ramos',      'DEF',  5, 2),
( 7, 'Nuno Faria',      'MED', 10, 2),
( 8, 'Pedro Calado',    'AVA', 11, 2),
( 9, 'Luís Mota',       'GR',  12, 3),
(10, 'Rafael Brito',    'DEF',  3, 3),
(11, 'Gonçalo Reis',    'MED',  6, 3),
(12, 'Simão Teixeira',  'AVA',  7, 3),
(13, 'Miguel Dias',     'GR',   1, 4),
(14, 'Fábio Couto',     'DEF',  2, 4),
(15, 'Ricardo Gaspar',  'MED', 16, 4),
(16, 'Vasco Antunes',   'AVA', 19, 4);

-- 6 jogos terminados (jornadas 1 a 3) e 2 por jogar (jornada 4)
INSERT INTO jogos (id, competicao_id, data_jogo, jornada, equipa_casa_id, equipa_fora_id, estado, golos_casa, golos_fora) VALUES
(1, 1, '2026-09-06 15:30', 1, 1, 2, 'FINISHED', 2, 1),
(2, 1, '2026-09-06 18:00', 1, 3, 4, 'FINISHED', 0, 0),
(3, 1, '2026-09-13 15:30', 2, 1, 3, 'FINISHED', 1, 1),
(4, 1, '2026-09-13 18:00', 2, 2, 4, 'FINISHED', 3, 2),
(5, 1, '2026-09-20 15:30', 3, 4, 1, 'FINISHED', 1, 2),
(6, 1, '2026-09-20 18:00', 3, 3, 2, 'FINISHED', 2, 0),
(7, 1, '2026-12-20 15:30', 4, 2, 1, 'SCHEDULED', NULL, NULL),
(8, 1, '2026-12-20 18:00', 4, 4, 3, 'SCHEDULED', NULL, NULL);

INSERT INTO estatisticas_equipa_jogo (jogo_id, equipa_id, remates, remates_baliza, posse_bola) VALUES
(1, 1, 14, 6, 55), (1, 2,  9, 3, 45),
(2, 3,  8, 2, 48), (2, 4, 10, 3, 52),
(3, 1, 12, 5, 50), (3, 3, 11, 4, 50),
(4, 2, 15, 7, 58), (4, 4,  9, 5, 42),
(5, 4,  7, 3, 40), (5, 1, 13, 6, 60),
(6, 3, 12, 5, 53), (6, 2,  8, 2, 47);

INSERT INTO estatisticas_jogador_jogo (jogo_id, jogador_id, minutos, golos, assistencias, amarelos, vermelhos) VALUES
-- Jogo 1: Águias 2-1 Lobos
(1,  1, 90, 0, 0, 0, 0), (1,  2, 90, 0, 0, 1, 0), (1,  3, 90, 0, 1, 0, 0), (1,  4, 90, 2, 0, 0, 0),
(1,  5, 90, 0, 0, 0, 0), (1,  6, 90, 0, 0, 1, 0), (1,  7, 90, 0, 1, 0, 0), (1,  8, 75, 1, 0, 0, 0),
-- Jogo 2: Tubarões 0-0 Falcões
(2,  9, 90, 0, 0, 0, 0), (2, 10, 90, 0, 0, 1, 0), (2, 11, 90, 0, 0, 0, 0), (2, 12, 80, 0, 0, 0, 0),
(2, 13, 90, 0, 0, 0, 0), (2, 14, 90, 0, 0, 1, 0), (2, 15, 90, 0, 0, 1, 0), (2, 16, 70, 0, 0, 0, 0),
-- Jogo 3: Águias 1-1 Tubarões
(3,  1, 90, 0, 0, 0, 0), (3,  2, 90, 0, 0, 0, 0), (3,  3, 90, 1, 0, 0, 0), (3,  4, 85, 0, 1, 0, 0),
(3,  9, 90, 0, 0, 0, 0), (3, 10, 90, 0, 0, 0, 0), (3, 11, 90, 0, 1, 0, 0), (3, 12, 90, 1, 0, 1, 0),
-- Jogo 4: Lobos 3-2 Falcões
(4,  5, 90, 0, 0, 0, 0), (4,  6, 90, 1, 0, 0, 0), (4,  7, 90, 0, 2, 1, 0), (4,  8, 90, 2, 0, 0, 0),
(4, 13, 90, 0, 0, 0, 0), (4, 14, 60, 0, 0, 1, 1), (4, 15, 90, 1, 0, 0, 0), (4, 16, 90, 1, 1, 0, 0),
-- Jogo 5: Falcões 1-2 Águias
(5, 13, 90, 0, 0, 0, 0), (5, 14, 90, 0, 0, 0, 0), (5, 15, 90, 0, 1, 0, 0), (5, 16, 90, 1, 0, 0, 0),
(5,  1, 90, 0, 0, 0, 0), (5,  2, 90, 0, 0, 1, 0), (5,  3, 90, 0, 1, 0, 0), (5,  4, 90, 2, 0, 0, 0),
-- Jogo 6: Tubarões 2-0 Lobos
(6,  9, 90, 0, 0, 0, 0), (6, 10, 90, 0, 1, 0, 0), (6, 11, 90, 1, 0, 0, 0), (6, 12, 90, 1, 1, 0, 0),
(6,  5, 90, 0, 0, 0, 0), (6,  6, 90, 0, 0, 1, 0), (6,  7, 90, 0, 0, 1, 0), (6,  8, 65, 0, 0, 0, 0);

-- Marcadores da liga de exemplo, calculados a partir das estatísticas dos jogos
INSERT INTO marcadores (competicao_id, jogador_id, equipa_id, golos, assistencias, penaltis)
SELECT 1, jg.id, jg.equipa_id, SUM(s.golos), SUM(s.assistencias), 0
FROM estatisticas_jogador_jogo s
JOIN jogadores jg ON jg.id = s.jogador_id
GROUP BY jg.id, jg.equipa_id;

-- ---------------------------------------------------------------------
-- 3) VISTAS (atualizam-se sozinhas sempre que o robô guarda dados)
-- ---------------------------------------------------------------------

-- Resultados de cada equipa (uma linha por equipa por jogo)
--   Conta os jogos terminados e também os que estão a decorrer.
CREATE VIEW v_resultados AS
SELECT j.id AS jogo_id, j.competicao_id, j.estado, j.equipa_casa_id AS equipa_id,
       j.golos_casa AS gm, j.golos_fora AS gs, 'casa' AS lado
FROM jogos j
WHERE j.golos_casa IS NOT NULL
  AND j.estado IN ('FINISHED','AWARDED','IN_PLAY','PAUSED','EXTRA_TIME','PENALTY_SHOOTOUT')
UNION ALL
SELECT j.id, j.competicao_id, j.estado, j.equipa_fora_id,
       j.golos_fora, j.golos_casa, 'fora'
FROM jogos j
WHERE j.golos_casa IS NOT NULL
  AND j.estado IN ('FINISHED','AWARDED','IN_PLAY','PAUSED','EXTRA_TIME','PENALTY_SHOOTOUT');

-- Classificação oficial (só jogos terminados). Vitória = 3, empate = 1.
CREATE VIEW v_classificacao AS
SELECT c.codigo                          AS liga,
       e.nome                            AS equipa,
       COUNT(*)                          AS jogos,
       SUM(r.gm > r.gs)                  AS vitorias,
       SUM(r.gm = r.gs)                  AS empates,
       SUM(r.gm < r.gs)                  AS derrotas,
       SUM(r.gm)                         AS golos_marcados,
       SUM(r.gs)                         AS golos_sofridos,
       SUM(r.gm) - SUM(r.gs)             AS diferenca,
       SUM(CASE WHEN r.gm > r.gs THEN 3 WHEN r.gm = r.gs THEN 1 ELSE 0 END) AS pontos
FROM v_resultados r
JOIN equipas e     ON e.id = r.equipa_id
JOIN competicoes c ON c.id = r.competicao_id
WHERE r.estado IN ('FINISHED','AWARDED')
GROUP BY c.codigo, e.id, e.nome;

-- Classificação AO VIVO (conta os jogos a decorrer como se acabassem agora)
CREATE VIEW v_classificacao_ao_vivo AS
SELECT c.codigo                          AS liga,
       e.nome                            AS equipa,
       COUNT(*)                          AS jogos,
       SUM(r.gm > r.gs)                  AS vitorias,
       SUM(r.gm = r.gs)                  AS empates,
       SUM(r.gm < r.gs)                  AS derrotas,
       SUM(r.gm)                         AS golos_marcados,
       SUM(r.gs)                         AS golos_sofridos,
       SUM(r.gm) - SUM(r.gs)             AS diferenca,
       SUM(CASE WHEN r.gm > r.gs THEN 3 WHEN r.gm = r.gs THEN 1 ELSE 0 END) AS pontos
FROM v_resultados r
JOIN equipas e     ON e.id = r.equipa_id
JOIN competicoes c ON c.id = r.competicao_id
GROUP BY c.codigo, e.id, e.nome;

-- Jogos a decorrer neste momento
CREATE VIEW v_jogos_ao_vivo AS
SELECT c.codigo AS liga, j.minuto, j.estado,
       ec.nome AS casa, j.golos_casa, j.golos_fora, ef.nome AS fora,
       j.atualizado_em
FROM jogos j
JOIN competicoes c ON c.id  = j.competicao_id
JOIN equipas ec    ON ec.id = j.equipa_casa_id
JOIN equipas ef    ON ef.id = j.equipa_fora_id
WHERE j.estado IN ('IN_PLAY','PAUSED','EXTRA_TIME','PENALTY_SHOOTOUT');

-- ---------------------------------------------------------------------
-- 4) PREVISÕES SIMPLES (o robô em Python substitui-as por previsões completas)
--    Golos previstos da casa = (média de golos marcados pela casa
--                               + média de golos sofridos pela visitante) / 2
--    O mesmo para a equipa de fora. Diferença < 0.3 golos = empate (X).
--    Só faz previsões para jogos dos próximos 7 dias.
-- ---------------------------------------------------------------------

DELIMITER //
CREATE PROCEDURE fazer_previsoes()
BEGIN
    -- apaga as previsões antigas dos jogos que ainda não começaram
    DELETE p FROM previsoes p
    JOIN jogos j ON j.id = p.jogo_id
    WHERE j.estado IN ('SCHEDULED','TIMED');

    INSERT INTO previsoes (jogo_id, golos_casa_prev, golos_fora_prev, resultado_previsto)
    WITH medias AS (
        SELECT competicao_id, equipa_id,
               AVG(gm) AS media_marcados, AVG(gs) AS media_sofridos
        FROM v_resultados
        WHERE estado IN ('FINISHED','AWARDED')
        GROUP BY competicao_id, equipa_id
    ),
    calculo AS (
        SELECT j.id AS jogo_id,
               ROUND((mc.media_marcados + mf.media_sofridos) / 2, 2) AS gc,
               ROUND((mf.media_marcados + mc.media_sofridos) / 2, 2) AS gf
        FROM jogos j
        JOIN medias mc ON mc.competicao_id = j.competicao_id AND mc.equipa_id = j.equipa_casa_id
        JOIN medias mf ON mf.competicao_id = j.competicao_id AND mf.equipa_id = j.equipa_fora_id
        WHERE j.estado IN ('SCHEDULED','TIMED')
          AND j.data_jogo <= NOW() + INTERVAL 7 DAY
    )
    SELECT jogo_id, gc, gf,
           CASE WHEN gc - gf >= 0.3 THEN '1'
                WHEN gf - gc >= 0.3 THEN '2'
                ELSE 'X' END
    FROM calculo;
END //
DELIMITER ;

CALL fazer_previsoes();

-- =====================================================================
-- 5) CONSULTAS ÚTEIS (aqui para a liga de exemplo "EX")
--    Para as ligas reais usa o ficheiro consultas.sql.
-- =====================================================================

SET @liga = 'EX';

-- 5.1) Classificação
SELECT '===== CLASSIFICAÇÃO =====' AS secao;
SELECT equipa, jogos, vitorias, empates, derrotas,
       golos_marcados AS gm, golos_sofridos AS gs, diferenca AS dif, pontos
FROM v_classificacao
WHERE liga = @liga
ORDER BY pontos DESC, diferenca DESC, golos_marcados DESC;

-- 5.2) Melhores marcadores
SELECT '===== MELHORES MARCADORES =====' AS secao;
SELECT jg.nome AS jogador, e.nome AS equipa, m.golos, m.assistencias
FROM marcadores m
JOIN competicoes c ON c.id = m.competicao_id
JOIN jogadores jg  ON jg.id = m.jogador_id
LEFT JOIN equipas e ON e.id = m.equipa_id
WHERE c.codigo = @liga AND m.golos > 0
ORDER BY m.golos DESC, m.assistencias DESC, jogador
LIMIT 10;

-- 5.3) Cartões por jogador
SELECT '===== CARTÕES =====' AS secao;
SELECT jg.nome AS jogador, e.nome AS equipa,
       SUM(s.amarelos) AS amarelos, SUM(s.vermelhos) AS vermelhos
FROM estatisticas_jogador_jogo s
JOIN jogos j      ON j.id  = s.jogo_id
JOIN competicoes c ON c.id = j.competicao_id
JOIN jogadores jg ON jg.id = s.jogador_id
JOIN equipas e    ON e.id  = jg.equipa_id
WHERE c.codigo = @liga
GROUP BY jg.id, jg.nome, e.nome
HAVING SUM(s.amarelos) + SUM(s.vermelhos) > 0
ORDER BY vermelhos DESC, amarelos DESC, jogador;

-- 5.4) Médias de cada equipa por jogo
SELECT '===== MÉDIAS POR EQUIPA =====' AS secao;
SELECT e.nome AS equipa,
       COUNT(*)                         AS jogos,
       ROUND(AVG(r.gm), 2)              AS media_golos_marcados,
       ROUND(AVG(r.gs), 2)              AS media_golos_sofridos,
       ROUND(AVG(t.remates), 2)         AS media_remates,
       ROUND(AVG(t.posse_bola), 1)      AS media_posse
FROM v_resultados r
JOIN equipas e     ON e.id = r.equipa_id
JOIN competicoes c ON c.id = r.competicao_id
LEFT JOIN estatisticas_equipa_jogo t ON t.jogo_id = r.jogo_id AND t.equipa_id = r.equipa_id
WHERE c.codigo = @liga AND r.estado IN ('FINISHED','AWARDED')
GROUP BY e.id, e.nome
ORDER BY media_golos_marcados DESC;

-- 5.5) Vitórias em casa e fora
SELECT '===== VITÓRIAS EM CASA E FORA =====' AS secao;
SELECT e.nome AS equipa,
       SUM(r.lado = 'casa' AND r.gm > r.gs) AS vitorias_casa,
       SUM(r.lado = 'fora' AND r.gm > r.gs) AS vitorias_fora
FROM v_resultados r
JOIN equipas e     ON e.id = r.equipa_id
JOIN competicoes c ON c.id = r.competicao_id
WHERE c.codigo = @liga AND r.estado IN ('FINISHED','AWARDED')
GROUP BY e.id, e.nome
ORDER BY vitorias_casa + vitorias_fora DESC, equipa;

-- 5.6) Previsões do robô
SELECT '===== PREVISÕES DO ROBÔ =====' AS secao;
SELECT j.jornada, j.data_jogo,
       ec.nome AS casa, ef.nome AS fora,
       p.golos_casa_prev AS golos_casa, p.golos_fora_prev AS golos_fora,
       p.resultado_previsto AS previsao
FROM previsoes p
JOIN jogos j       ON j.id  = p.jogo_id
JOIN competicoes c ON c.id  = j.competicao_id
JOIN equipas ec    ON ec.id = j.equipa_casa_id
JOIN equipas ef    ON ef.id = j.equipa_fora_id
WHERE c.codigo = @liga
ORDER BY j.data_jogo, j.id;
