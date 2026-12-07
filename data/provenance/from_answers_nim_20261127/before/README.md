# Revalida Remake

Projeto de pesquisa sobre a geração de questões contrafactuais a partir do Revalida 2025 e a comparação de provas respondidas por modelos de linguagem.

**Comece pelo [guia vivo da pesquisa](docs/GUIA_DA_PESQUISA.md)** para conhecer a ideia, o estado atual e as perguntas abertas. O [estado da arte inicial](docs/ESTADO_DA_ARTE.md) conecta o projeto à literatura; [referências comentadas](references/README.md) e [BibTeX](references/referencias.bib) guardam as fontes para consulta. O [registro metodológico](docs/DECISOES_METODOLOGICAS.md) distingue escolhas históricas de decisões pendentes. [EspecificaçãoDoProjeto.md](EspecificaçãoDoProjeto.md) preserva o recorte científico e os resultados exploratórios das cinco versões iniciais, com datas próprias. As orientações de integridade dos dados estão em [AGENTS.md](AGENTS.md).

## Piloto Revalida 2021–2025

O piloto usa [sample_questions.csv](data/sample_questions.csv) e [sample_questions.xlsx](data/sample_questions.xlsx). A triagem reteve 432 questões textuais com gabarito A–D. Foram 85 de 2025, 88 de 2024, 89 de 2023, 86 de 2022 e 84 de 2021. O [manifesto de proveniência](data/provenance/sample_questions/manifest.json) registra fontes, hashes, diferenças de 2025 e motivos de exclusão por ID.

As duas versões ativas, `original` e `original_e`, ficam diretamente em `data/Teacher Questions/`. Cada uma contém os mesmos 432 pares de IDs e seis colunas. O gabarito de ambas vem da fonte. As outras cinco versões dependem da aprovação do protocolo de geração e revisão. A segmentação está preenchida nos 432 itens. As categorias dos 347 itens acrescentados permanecem pendentes.

Por padrão, os notebooks usam `sample_questions` e futuras campanhas gravam em `data/results/sample_questions/`. A opção `DATASET = "2025"` resolve as sete provas históricas de 85 itens pelo [arquivo da migração](data/provenance/teacher_questions_flatten_20261123/manifest.json). As planilhas e os registros descritos nas seções históricas abaixo dizem respeito a esse recorte. A montagem do piloto usa `python3 -m src.build_sample` e verifica os três XLSX e o CSV antes da publicação.

## Onde estão os arquivos

- `data/2025.csv` e `data/2025.xlsx`: referência geral das 100 questões, com os arrays `enunciado__sentences`, suas contagens e a coluna `categoria` ([Specs 8 e 11](Specs/Spec%2011.md)).
- `data/prontos/`: planilhas de prompts e questões geradas. `half_1_prompt.xlsx` e `half_2_prompt.xlsx` estão completos (85/85 cada); em `half_2`, 11 enunciados foram aceitos sob a regra posterior que permite reescrita do fragmento ([Specs 9 e 10](Specs/Spec%2010.md)).
- `data/Teacher Questions/`: provas preparadas pelo *professor* (original ou LLM gerador). `original question.xlsx` e `original question_E.xlsx` ficam na raiz; `gpt-4.1/` contém `gpt-4.1_shift1.xlsx`, `gpt-4.1_shift1_e.xlsx`, `gpt-4.1_from_answers.xlsx`, `gpt-4.1_half_1.xlsx` e `gpt-4.1_half_2.xlsx`.
- `data/batches/`: requisições, manifestos, saídas brutas e relatórios de cada execução.
- `data/results/2025/<pasta do modelo>/`: respostas consolidadas dos modelos avaliados.
- `data/provenance/teacher-questions/2025/`: proveniência da construção das provas e registro da migração dos caminhos.

Os XLSX de prova completos têm a aba `Questions` e as colunas `question ID`, `Revalida ID`, `question`, `correct_answer`, `prompt`, `model` e `categoria`. Neles, `model` identifica quem **criou** a questão (`original` ou `gpt-4.1`). Os XLSX de resultados contêm essas seis primeiras colunas, seguidas de `answer`, `justification`, `Version` e `categoria`. `Version` repete em todas as linhas o código canônico da prova indicado no nome do arquivo, como `from_answers` ou `shift1`. `answer` é a alternativa escolhida por quem **respondeu**, enquanto `correct_answer` permanece o gabarito de referência. `categoria` foi associada pelo `question ID` da fonte 2025 e repetida nas versões pareadas. No arquivo histórico, cada prova completa tem 85 itens. As provas originais do sample têm 432.

## Completar From Answers

`Build From Answers.ipynb` usa `sample_questions.csv` e consulta `data/Teacher Questions/gpt-4.1/gpt-4.1_from_answers.xlsx` pelos dois identificadores. O fluxo inicial reaproveita 85 itens e prepara no máximo 347 requisições. A etapa de envio é explícita. Quando todos os itens forem aceitos estruturalmente, a consolidação atualiza a prova no caminho canônico, com cópia exata da edição anterior e proveniência. As questões geradas aguardam revisão clínica antes de entrar nas campanhas de resposta do sample.

## Completar Shift 1

`Build New Questions.ipynb` permite escolher GPT-4.1 ou `nvidia/nemotron-3.5-bolt-e4b`. O GPT preserva o fluxo Batch e o reaproveitamento existente. O Bolt lê literalmente os prompts de `data/prontos/sample_questions/New Revalida Prompts.xlsx`, gera uma questão por vez pela API NVIDIA NIM e salva cada tentativa. Cada passagem tenta somente pendentes, com até dez retentativas além da inicial por questão; itens aceitos não são enviados novamente. A prova completa vai para `data/Teacher Questions/nemotron-3.5-bolt-e4b/nemotron-3.5-bolt-e4b_shift1.xlsx`, com gabarito cíclico A→B→C→D→A e revisão clínica pendente. Veja [Build New Questions NIM](Specs/Build%20New%20Questions%20NIM.md).

## Responder questões

[Specs/Answer Questions.md](Specs/Answer%20Questions.md) é a especificação operacional atual dos dois notebooks e de `src/answer_campaign.py`, `src/answer_batch.py`, `src/nim_answer.py`, `src/local_answer.py` e `src/llm_calls.py`. `Answer Questions.ipynb` acompanha as cinco versões por Batch e registra IDs e estados em `batches.json`. O protótipo `Answer Questions Local.ipynb` usa NVIDIA NIM hospedado: responde item a item, com concorrência limitada dentro de cada versão, salva cada tentativa em `data/batches/answers-nim/`, retoma apenas os IDs pendentes e consolida cada versão ao completar 85 respostas válidas. Para o novo piloto Nemotron Lightning, o raciocínio é explicitamente desligado para gerar JSON conciso; a opção e o limite de concorrência ficam registrados na campanha. Seu registro é `nim_campaign[__<REPLICATE_ID>].json`, separado de `batches.json`; os XLSX NIM usam `<id-do-modelo>_<versão-da-prova>.xlsx`, sem a réplica. A [Spec 4](Specs/Spec%204.md) registra a origem do fluxo; a [Spec 7](Specs/Spec%207.md) preserva o perfil anterior com vLLM.

O notebook NVIDIA NIM usa diretamente este repositório local. Abra-o com um kernel Python local na raiz do projeto, ou ajuste `PROJECT_ROOT` para o caminho absoluto da pasta. A chave `NVIDIA_NIM_KEY` é lida do `.env` local ou do ambiente; provas, tentativas e resultados permanecem no repositório.

**Toda mudança no contrato, nas condições de execução, nos caminhos, na validação, na retomada ou nos artefatos do código de resposta deve atualizar `Specs/Answer Questions.md` na mesma alteração.** Mudanças metodológicas também devem ter sua justificativa registrada antes de novas execuções. A mudança de localização das provas não altera os XLSX de origem nem os resultados históricos.

## Limite de interpretação

As taxas de acerto atualmente disponíveis são concordância com o gabarito registrado. Nas versões geradas, esse gabarito é provisório até revisão clínica independente; a concordância não demonstra, por si só, resposta única, equivalência de conteúdo ou dificuldade.

O notebook [Correlação de rankings entre versões.ipynb](Correlação%20de%20rankings%20entre%20versões.ipynb) compara descritivamente os rankings dos modelos nas cinco versões por Pearson, Spearman e mudanças de ordem entre pares de modelos. As decisões e limites dessa análise estão em [Analises/Estabilidade do ranking entre versões.md](Analises/Estabilidade%20do%20ranking%20entre%20versões.md).

O notebook [Escolha da alternativa E.ipynb](Escolha%20da%20alternativa%20E.ipynb) apresenta tabelas por modelo e pelas sete versões, mapa de calor, comparação pareada de `original_e` com `shift1_e`, distribuição A–E e transições para E. Analisa `2025` e `sample_questions` separadamente, usando somente os itens comuns a todos os modelos e versões selecionados em cada conjunto. As definições e os limites estão em [Analises/Escolha da alternativa E.md](Analises/Escolha%20da%20alternativa%20E.md). Cada execução salva PNGs, JSONs e proveniência em uma nova pasta de `data/plots/escolha_e/`.

A migração dos nomes de modelos está registrada em `data/provenance/model_id_naming_20261113.json`, com caminhos, hashes e cópias exatas dos XLSX anteriores. As pastas de resultados e os prefixos dos XLSX usam a parte final do ID da API, em minúsculas.

A retirada da réplica dos nomes dos 14 XLSX Nemotron está registrada em `data/provenance/nim_result_names_20261113.json`, com caminhos, hashes idênticos e cópias exatas dos arquivos anteriores. Os registros históricos das campanhas continuam apontando para os caminhos antigos e são resolvidos pelos manifestos de migração.

A coluna `Version` foi acrescentada aos 42 XLSX de resultados em `data/results/2025/`. O manifesto `data/provenance/result_version_20261114.json` guarda o código atribuído, os hashes anteriores e atuais e os caminhos das cópias exatas anteriores à edição.

A análise de dificuldade está no notebook [rasch habilidade estavel.ipynb](rasch%20habilidade%20estavel.ipynb), com [protocolo](Analises/Rasch%20habilidade%20estavel.md).

### Rasch com habilidade variável

O [notebook Rasch com habilidade variável](rasch%20habilidade%20variável.ipynb) estima habilidades e rankings por prova, mostra mudanças de posição e compara previsões com o ajuste de habilidade estável em questões reservadas. O [protocolo](Analises/Rasch%20habilidade%20variável.md) define o painel de referência, os contrastes e as verificações.
