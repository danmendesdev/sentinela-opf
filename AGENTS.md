# Instruções para agentes

Vale para qualquer LLM ou agente que trabalhe neste repositório. O `CLAUDE.md` só importa este arquivo.

## O que é este repositório

É o Sentinela OPF novo: o monitor de aderência regulatória do Dream Bank ao Open Finance Brasil, unindo o Sentinela OPF v1 e o motor de chamados do Caetano. Tem a documentação do sistema novo e, em `v1/`, o código-fonte do Sentinela OPF v1.

- `docs/spec.md` é a fonte da verdade: decisões (seção 1), catálogo de fontes, verificação, evidências, saídas e os itens ainda em aberto ("Para validar").
- `contracts/` tem um contrato por fonte, o repositório de evidências (`E1`) e os conectores de saída (`S1` a `S3`). Comece pelo `contracts/README.md`.
- `guides/` ensina **como** construir o sync e a correlação, passo a passo. Não repete os contratos; se divergirem, o contrato prevalece: pare e avise. Comece pelo `guides/README.md`.
- `v1/` tem o código-fonte completo do Sentinela OPF v1 (Python, FastAPI, SQLite), sem nenhum dado: o banco e as coletas são refeitos do zero onde ele rodar. Ele tem as próprias instruções em `v1/AGENTS.md`; comece pelo `v1/README.md`.
- Os dois sistemas de origem ficam em outros repositórios (spec, seção 9).

## Como trabalhar

- **Spec antes de código.** Nenhum código entra antes de a spec ser aprovada. Cada contrato aprovado vira um PBI.
- **Entrevista de validação, um item por vez.** Para cada item de "Para validar": explique o problema em linguagem simples, dê as opções e a recomendação, e converse até o dono decidir. Só então passe ao próximo. Nunca apresente vários itens juntos.
- **Registre cada decisão logo depois:** marque o checkbox em `docs/spec.md` com a decisão e a data, e acrescente a linha na tabela de decisões (seção 1), com o porquê.
- **Questione antes de decidir:** procure casos de borda, impacto em outras partes e o anti-pitch (por que pode dar errado). Depois de decidido, não reabra a decisão. Se algo contradisser uma decisão já tomada, pare e pergunte.
- **Nada importante fica só na conversa.** Ao parar, atualize "Estado atual" abaixo.
- **Commit e push só quando o dono pedir.** Mensagens no padrão Conventional Commits, em português.

## Entrevista no modo chat (claude.ai)

A entrevista pode acontecer numa conversa do claude.ai, sem acesso à máquina do dono. Nesse caso:

- **Leitura:** este repositório é lido pelo conector do GitHub. Os clones locais citados na spec (seção 9) não estão ao alcance; os repositórios de origem só podem ser lidos pelo conector, se o dono tiver acesso a eles. Não leia `data/` nem `config.local.yaml` do v1 nem por ali.
- **Registro das decisões:** mantenha na conversa um bloco "Decisões para registrar", atualizado a cada decisão, com o texto exato de cada mudança: o checkbox de "Para validar", a linha da tabela de decisões (seção 1) e o "Estado atual" abaixo. Gravar no repositório pelo conector só acontece se o dono pedir na própria conversa; senão, ele aplica o bloco depois no Claude Code.
- **O que não dá para fazer no chat:** rodar qualquer coisa na máquina do dono. A medição de memória do item 1 é feita no Claude Code. Enquanto ela não sair, pule o item 1 e comece pelo 2; os itens 2 a 10 não dependem da linguagem.

## Regras do projeto

- **Idioma:** documentação, commits e conversa em português do Brasil, com acentuação. Código e nomes (campos, enums, arquivos) em inglês, com campos e enums em `snake_case`.
- **Sem menção à empresa real.** O banco é sempre o Dream Bank. Exemplos e cenários usam só dado fictício.
- **Dados reais do v1:** não leia `data/` nem `config.local.yaml` do `sentinela-opf-v1`.
- **Credenciais:** nunca peça nem registre. Os contratos citam só o nome da credencial.
- **Máquina do dono:** tem 7,6 GB de RAM e costuma estar perto do limite. Antes de rodar algo pesado (build .NET, Docker, navegador sem tela, modelos locais), avise e peça para liberar memória. O ClamAV do app do Caetano pede até 4 GB e não deve subir nela.

## Estado atual (04/12/2026)

- Feito: spec com as decisões D1 a D17 e os 21 contratos (F1 a F16, QS, E1, S1 a S3).
- Decididos em 24/11/2026: item 1, núcleo em .NET 10 (D17), e item 11, interface nova (D16).
- Direção da interface validada em 24/11/2026: telas de referência em `docs/screens/` (dado fictício).
- Guias de construção escritos em 01/12/2026 (`guides/`). Os coletores públicos do v1 foram conferidos nesse dia contra as fontes reais (`guides/02-public-sources.md`, seção 2). As divergências entre o v1 e os contratos estão no fim dos guias e se resolvem nos PBIs.
- Em 03/12/2026, a pedido do dono, o código do QuickSight do v1 entrou em `src/quicksight/` e passou a rodar sozinho (linha de comando e testes), e o repositório ficou público por algumas horas; voltou a privado no mesmo dia.
- Em 04/12/2026, a pedido do dono, o código do v1 inteiro entrou em `v1/` (só os arquivos versionados, sem `data/` nem o histórico do Git) e substituiu o `src/quicksight/`. Motivo: construir o sistema novo só pelas especificações, dentro do Dream Bank, não estava dando certo; o v1 vai rodar lá e coletar os dados de lá. A suíte do v1 passou na pasta nova (610 testes).
- Em 18/12/2026, a pedido do dono, entraram duas pastas da plataforma Open Finance, separadas do Sentinela: `template-produto/` (template .NET 10 da API do produto, com Contas como família de exemplo; 286 testes) e `gateway-plataforma/` (gateway da plataforma, .NET 10 com YARP; 329 testes). As duas seguem o mesmo `docs/CONTRATO-GATEWAY.md`. O guia visual do template está em `template-produto/docs/guia.html`.
- **Próximo: a entrevista dos itens 2 a 10 de "Para validar", na ordem.**
- Os cerca de 140 itens de "Para validar" dentro dos contratos só são resolvidos quando cada contrato virar PBI.

## Pendências fora da spec

- Dar ao Caetano acesso a este repositório (colaborador no GitHub).
- A análise publicada (spec, seção 9) está desatualizada.
