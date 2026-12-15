-- =====================================================================
--  CONSULTAS DO ROBÔ (podes correr quantas vezes quiseres, não apaga nada)
--
--  No "MySQL 8.0 Command Line Client":
--     source C:/Users/win10/bd/consultas.sql
--
--  Para mudar de liga, muda o código na linha "SET @liga = ..." abaixo:
--     PL  = Premier League (Inglaterra)    PD  = La Liga (Espanha)
--     BL1 = Bundesliga (Alemanha)          SA  = Serie A (Itália)
--     FL1 = Ligue 1 (França)               PPL = Liga Portugal
--     CL  = Liga dos Campeões              EX  = Liga de Exemplo
-- =====================================================================

SET NAMES utf8mb4;
USE robo_estatisticas;

-- Jogos a decorrer AGORA (todas as ligas)
SELECT '===== JOGOS AO VIVO =====' AS secao;
SELECT liga, minuto, casa, golos_casa, golos_fora, fora FROM v_jogos_ao_vivo
ORDER BY liga, casa;

SET @liga = 'PL';

-- Classificação ao vivo (conta os jogos a decorrer)
SELECT '===== CLASSIFICAÇÃO AO VIVO =====' AS secao;
SELECT equipa, jogos, vitorias, empates, derrotas,
       golos_marcados AS gm, golos_sofridos AS gs, diferenca AS dif, pontos
FROM v_classificacao_ao_vivo
WHERE liga = @liga
ORDER BY pontos DESC, diferenca DESC, golos_marcados DESC;

-- Classificação oficial (só jogos terminados)
SELECT '===== CLASSIFICAÇÃO OFICIAL =====' AS secao;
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
       p.resultado_previsto AS previsao,
       CASE WHEN j.golos_casa IS NULL OR j.estado NOT IN ('FINISHED','AWARDED') THEN '-'
            WHEN j.golos_casa > j.golos_fora THEN '1'
            WHEN j.golos_casa = j.golos_fora THEN 'X' ELSE '2' END AS `real`,
       CONCAT_WS('-', j.golos_casa, j.golos_fora) AS resultado
FROM previsoes p
JOIN jogos j       ON j.id  = p.jogo_id
JOIN competicoes c ON c.id  = j.competicao_id
JOIN equipas ec    ON ec.id = j.equipa_casa_id
JOIN equipas ef    ON ef.id = j.equipa_fora_id
WHERE c.codigo = @liga
ORDER BY j.data_jogo, j.id;
