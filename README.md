# Sentinela OPF

Monitor de aderência regulatória do Dream Bank ao Open Finance Brasil. Este repositório junta o Sentinela OPF v1 (`danmendesdev/sentinela-opf-v1`) e o motor de chamados do Service Desk do `caetanopsn/openfinance-incident-intelligence`.

O sistema é definido por contratos: o catálogo fechado de fontes, o contrato de cada uma e a suíte de conformidade que verifica qualquer implementação. O núcleo será em .NET 10 (D17), e a implementação de cada fonte pode ser em qualquer linguagem, desde que passe na conformidade do contrato.

## Onde está cada coisa

- [docs/spec.md](docs/spec.md): a fonte da verdade, com as decisões, o catálogo de fontes, a verificação, as evidências, as saídas e os itens ainda em aberto.
- [contracts/](contracts/): um contrato por fonte, o repositório de evidências e os conectores de saída. Comece pelo [contracts/README.md](contracts/README.md).
- [docs/screens/](docs/screens/README.md): as telas de referência da interface nova (D16), com dados fictícios.
- [AGENTS.md](AGENTS.md): como trabalhar no repositório e o estado atual. Quem for continuar o trabalho, pessoa ou agente, começa por ele.

Por enquanto, o repositório só tem documentação: nenhum código entra antes de a spec ser aprovada.
