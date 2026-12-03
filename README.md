# Sentinela OPF

Monitor de aderência regulatória do Dream Bank ao Open Finance Brasil. Este repositório junta o Sentinela OPF v1 (`danmendesdev/sentinela-opf-v1`) e o motor de chamados do Service Desk do `caetanopsn/openfinance-incident-intelligence`.

O sistema é definido por contratos: o catálogo fechado de fontes, o contrato de cada uma e a suíte de conformidade que verifica qualquer implementação. O núcleo será em .NET 10 (D17), e a implementação de cada fonte pode ser em qualquer linguagem, desde que passe na conformidade do contrato.

## Onde está cada coisa

- [docs/spec.md](docs/spec.md): a fonte da verdade, com as decisões, o catálogo de fontes, a verificação, as evidências, as saídas e os itens ainda em aberto.
- [contracts/](contracts/): um contrato por fonte, o repositório de evidências e os conectores de saída. Comece pelo [contracts/README.md](contracts/README.md).
- [guides/](guides/README.md): o passo a passo para uma LLM construir o sync das fontes públicas, dos dashboards e do Service Desk, e a correlação dos chamados.
- [src/quicksight/](src/quicksight/README.md): o exportador do QuickSight vindo do v1 (login, navegação e exportação dos CSVs), que roda sozinho.
- [docs/screens/](docs/screens/README.md): as telas de referência da interface nova (D16), com dados fictícios.
- [AGENTS.md](AGENTS.md): como trabalhar no repositório e o estado atual. Quem for continuar o trabalho, pessoa ou agente, começa por ele.

Por enquanto, o repositório só tem documentação: nenhum código entra antes de a spec ser aprovada.

## Telas de referência

Direção da interface validada em 24/11/2026. Todos os dados são fictícios. O que cada tela mostra e de onde veio cada ideia está em [docs/screens/README.md](docs/screens/README.md).

### Login

![Login com a conta do Service Desk](docs/screens/login.png)

### Visão geral

![Visão geral: fila do dia, indicadores, saúde das fontes e semáforo por domínio](docs/screens/overview.png)

### Chamados e esteira

![Esteira de chamados com o detalhe do chamado selecionado](docs/screens/tickets.png)

### Domínio

![Visão do domínio Crédito: rotas, MQD, PCM, demandas e planos de ação](docs/screens/domain.png)

### Roadmap regulatório

![Timeline de temas regulatórios e o painel do tema selecionado](docs/screens/roadmap.png)

### Configurações

![Catálogo de fontes com homologação e vigilância, quarentena e saídas](docs/screens/settings.png)
