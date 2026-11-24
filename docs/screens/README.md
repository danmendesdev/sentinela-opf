# Telas de referência da interface nova

Rascunho validado pelo dono em 24/11/2026 como direção da interface (D16, item 11 de "Para validar" da spec). **Todos os números, rotas, temas e chamados são fictícios.**

O rascunho junta o que funciona nos dois apps de origem:

- **App do Caetano:** login com a conta do Service Desk, a esteira de chamados, o roadmap regulatório (timeline e o painel do tema, com os campos do `ThemeDrawer`) e as configurações.
- **Sentinela OPF v1 e as imagens de referência do painel do time e do painel por domínio:** indicadores, semáforo por domínio, PCM, MQD, agenda regulatória e planos de ação.
- **Esta spec:** catálogo fechado de fontes, com homologação, vigilância e quarentena de coletas (seções 1 e 3), evidências guardadas com SHA-256 (E1) e as saídas S1 a S3.

O público principal é quem está na sustentação. Por isso a tela inicial é uma fila de trabalho ("Precisa de você hoje"). A visão executiva sai dos mesmos números, mudando os filtros.

| Tela | Print | O que mostra |
|---|---|---|
| Login | [login.png](login.png) | Entrada com a conta do Service Desk; aviso do captcha depois de tentativas falhas (achado A6); estado do Service Desk. |
| Visão geral | [overview.png](overview.png) | Fila "Precisa de você hoje", indicadores, saúde das fontes, semáforo por domínio, agenda de 90 dias e chamados por etapa. |
| Chamados e esteira | [tickets.png](tickets.png) | Esteira em 6 etapas, lista de chamados e detalhe com anexos, evidência, linha do tempo e as ações "Cobrar a Estrutura" (S3) e "Abrir issue" (S1). |
| Domínio | [domain.png](domain.png) | Rotas do domínio, qualidade do dado (MQD), heatmap de conformidade mensal (PCM) por família, demandas regulatórias e planos de ação. |
| Roadmap regulatório | [roadmap.png](roadmap.png) | Timeline de temas por mês e o painel do tema, com os marcos e a análise das obrigações. |
| Configurações | [settings.png](settings.png) | As 14 fontes do catálogo com implementação, homologação, agenda, última coleta e vigilância; a quarentena; as saídas (Azure DevOps desligado por padrão). |

## Fora do rascunho

- **Jornadas e funis** e **Resources e consentimentos**, das imagens de referência: as fontes correspondentes estão como planejadas no catálogo.
- **Problemas, auditoria, mapa de domínios e feature flags** aparecem só como itens de menu.
- **Tema escuro:** só existe o botão.

## Fonte e como gerar os prints de novo

- O rascunho editável é o canvas https://claude.ai/artifact/HySSZHSK3cfg3WHJYENF5P, que é privado do dono.
- `source/` tem os arquivos `.dc.html` do canvas e o `support.js`, um renderizador mínimo do formato do canvas que só serve para gerar os prints. O menu lateral é o componente `Sidebar.dc.html`.
- Para gerar os prints:
  1. sirva `source/` por HTTP, por exemplo com `python3 -m http.server 8799 --bind 127.0.0.1`;
  2. rode `node source/shot.cjs http://127.0.0.1:8799 <pasta de saída> <executável do Chromium>`, que precisa do pacote `playwright-core` (ou da variável `PLAYWRIGHT_CORE` apontando para ele);
  3. renomeie os PNGs gerados para os nomes da tabela acima.
- O Chromium pede cerca de 1 GB de RAM. Na máquina do dono, rode limitado, por exemplo com `systemd-run --user --scope -p MemoryMax=1200M`.
