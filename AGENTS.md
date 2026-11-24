# Instruções para agentes

Vale para qualquer LLM ou agente que trabalhe neste repositório. O `CLAUDE.md` só importa este arquivo.

## O que é este repositório

É o Sentinela OPF novo: o monitor de aderência regulatória do Dream Bank ao Open Finance Brasil, unindo o Sentinela OPF v1 e o motor de chamados do Caetano. Por enquanto só tem documentação.

- `docs/spec.md` é a fonte da verdade: decisões (seção 1), catálogo de fontes, verificação, evidências, saídas e os itens ainda em aberto ("Para validar").
- `contracts/` tem um contrato por fonte, o repositório de evidências (`E1`) e os conectores de saída (`S1` a `S3`). Comece pelo `contracts/README.md`.
- Os dois sistemas de origem ficam em outros repositórios (spec, seção 9).

## Como trabalhar

- **Spec antes de código.** Nenhum código entra antes de a spec ser aprovada. Cada contrato aprovado vira um PBI.
- **Entrevista de validação, um item por vez.** Para cada item de "Para validar": explique o problema em linguagem simples, dê as opções e a recomendação, e converse até o dono decidir. Só então passe ao próximo. Nunca apresente vários itens juntos.
- **Registre cada decisão logo depois:** marque o checkbox em `docs/spec.md` com a decisão e a data, e acrescente a linha na tabela de decisões (seção 1), com o porquê.
- **Questione antes de decidir:** procure casos de borda, impacto em outras partes e o anti-pitch (por que pode dar errado). Depois de decidido, não reabra a decisão. Se algo contradisser uma decisão já tomada, pare e pergunte.
- **Nada importante fica só na conversa.** Ao parar, atualize "Estado atual" abaixo.
- **Commit e push só quando o dono pedir.** Mensagens no padrão Conventional Commits, em português.

## Regras do projeto

- **Idioma:** documentação, commits e conversa em português do Brasil, com acentuação. Código e nomes (campos, enums, arquivos) em inglês, com campos e enums em `snake_case`.
- **Sem menção à empresa real.** O banco é sempre o Dream Bank. Exemplos e cenários usam só dado fictício.
- **Dados reais do v1:** não leia `data/` nem `config.local.yaml` do `sentinela-opf-v1`.
- **Credenciais:** nunca peça nem registre. Os contratos citam só o nome da credencial.
- **Máquina do dono:** tem 7,6 GB de RAM e costuma estar perto do limite. Antes de rodar algo pesado (build .NET, Docker, navegador sem tela, modelos locais), avise e peça para liberar memória. O ClamAV do app do Caetano pede até 4 GB e não deve subir nela.

## Estado atual (24/11/2026)

- Feito: spec com as decisões D1 a D15 e os 21 contratos (F1 a F16, QS, E1, S1 a S3).
- **A entrevista parou no item 1 de "Para validar", a linguagem do núcleo.** A recomendação é .NET, mas o dono teme o peso do .NET na máquina dele. Combinamos medir antes de decidir: rodar a API do app do Caetano direto (sem Docker e sem ClamAV) e medir a memória no build e com o app no ar. Ainda não foi medido.
- Depois do item 1, seguir pelos itens 2 a 10, na ordem.
- Os cerca de 140 itens de "Para validar" dentro dos contratos só são resolvidos quando cada contrato virar PBI.

## Pendências fora da spec

- Levar ao Caetano os achados da spec, seção 10.
- Dar ao Caetano acesso a este repositório (colaborador no GitHub).
- Subir o app do Caetano no meshnet da NordVPN. O `compose.yaml` dele só escuta em `127.0.0.1:8443`.
- A análise publicada (spec, seção 9) está desatualizada.
