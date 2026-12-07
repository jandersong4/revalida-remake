# Spec 10 — Geração das versões half_1 e half_2

## Geração incremental no sample

`Build Half Questions.ipynb` prepara e acompanha um lote independente para cada versão. Inicialmente, cada planilha de trabalho tem 432 pares de IDs, 85 questões reaproveitadas e 347 pendentes. Os prompts, gabaritos e o critério de aceitação estrutural seguem as Specs 9 e 10. O envio ocorre na célula **Enviar lotes**. Reexecuções retomam lotes pendentes por versão e o reenvio seleciona somente itens ainda vazios.

A publicação é feita quando as duas versões estiverem completas. As saídas canônicas são `gpt-4.1_half_1.xlsx` e `gpt-4.1_half_2.xlsx` em `data/Teacher Questions/gpt-4.1/`. As duas edições anteriores de 85 itens são arquivadas com seus hashes. A revisão clínica permanece pendente.

## Objetivo e decisões

Gerar duas provas pareadas do Revalida 2025 com `gpt-4.1`. Cada item usa o prompt já preparado na Spec 9. Um único notebook, `Build Half Questions.ipynb`, recebe `VERSION = 'half_1'` ou `'half_2'` e escolhe, respectivamente, `data/prontos/half_1_prompt.xlsx` ou `data/prontos/half_2_prompt.xlsx`. A escolha é feita antes de preparar cada batch. O nome da versão não é `Ref1` ou `Ref2`.

As duas entradas têm os mesmos 85 IDs, ordem e gabaritos das versões pareadas anteriores. A prova final de cada versão é somente XLSX, com seis colunas `question ID`, `Revalida ID`, `question`, `correct_answer`, `prompt`, `model`, na aba `Questions`. Os destinos são `data/Teacher Questions/2025/GPT-4.1/GPT-4.1_half_1.xlsx` e `GPT-4.1_half_2.xlsx`. Não alterar `data/2025.csv` nem `data/2025.xlsx`.

## Contrato de entrada e geração

A entrada da Spec 9 tem `question ID`, `Revalida ID`, `original question`, `Original Answer`, `partial enunciado`, `prompt`, `New Question` e `correct_answer`. Antes de preparar um batch, validar IDs únicos e preenchidos, os gabaritos A–D, alternativas originais A–D e a igualdade literal do `prompt` ao template da Spec 9 para a versão selecionada. A coluna `original question` serve à conferência, não é enviada ao modelo. O conteúdo enviado é **exatamente** a coluna `prompt`.

Usar a camada `src/llm_calls.py` via `src/half_batch.py`, com Batch em `/v1/chat/completions`, modelo `gpt-4.1`, temperatura 0, sem limite explícito de tokens de conclusão e Structured Outputs estrito com objeto JSON contendo somente a string `question`. O notebook separa preparo de JSONL, envio explícito, monitoramento, download, merge e reenvio seletivo. `custom_id` é `question ID`. Nenhuma chamada à API ocorre ao importar o módulo ou validar a planilha. Preparar o JSONL também não submete o batch.

Cada tentativa conserva `requests.jsonl`, `manifest.json`, `<nome-base>_batch_id.txt` após envio, `output.jsonl`, `errors.jsonl` e `review.json` em `data/batches/<nome da entrada>/<run_id>/`. O manifesto registra hashes, versão, modelo, parâmetros, IDs e estado. Reenvios incluem somente IDs ainda vazios e são ligados à tentativa anterior.

## Reconciliação

Associar respostas por `custom_id`, sem depender da ordem. Aceitar apenas HTTP 200, término normal, sem recusa, JSON válido com apenas `question`, enunciado não vazio e alternativas A–D preservadas na ordem. Na comparação das alternativas, aceitar diferenças de itálico Markdown e a troca de uma ou mais quebras de linha por um espaço dentro da alternativa, conforme a Spec 6.

**Regra vigente após decisão posterior:** não exigir que o fragmento de `partial enunciado` seja preservado literalmente nem que apareça como prefixo ou sufixo. A posição e integridade do fragmento continuam sendo características descritivas que podem ser auditadas, mas não critérios de aceitação. A saída ainda precisa passar pelos critérios de JSON, enunciado não vazio e alternativas A–D preservadas. Isso permite que o modelo reescreva parte do fragmento; a validação estrutural não prova que o novo enunciado seja clinicamente válido ou tenha resposta única. As rejeições históricas por fragmento permanecem nos `review.json` das tentativas originais, sem reescrita.

Ao aceitar, preencher `New Question` e `correct_answer` juntos no XLSX de prompts. `correct_answer` recebe a letra de `Original Answer` **sem deslocamento** e é o gabarito de referência pretendido, ainda sujeito à revisão clínica. `answer` designa apenas a escolha de um modelo respondente e não é coluna deste dataset. Falhas ficam vazias. Antes de cada merge sobre XLSX existente, guardar snapshot na pasta da tentativa; escrever atomicamente.

## Construção das provas

Somente após os 85 itens de uma versão estarem preenchidos e aceitos, gerar sua prova XLSX. Conferir IDs e ordem com `data/Teacher Questions/2025/original question.xlsx`, `Revalida ID`, gabarito e alternativas. Para cada linha, substituir apenas a questão original no prompt de resposta da prova original pela nova questão. `model = GPT-4.1` identifica o gerador. Se qualquer item estiver pendente, impedir a construção. Registrar hashes das fontes e saída em `<prova>.provenance.json`.

## Limites e questões científicas

O fluxo implementa uma geração por item com temperatura 0, herdando o protocolo operacional de From Answers. A validade clínica, unicidade do gabarito, plausibilidade dos distratores, equivalência do construto, efeito do fragmento fornecido e possível memorização de questões do Revalida não são verificados automaticamente. Antes de tratar os resultados como evidência confirmatória, definir revisão independente e critérios de seleção; manter resultados exploratórios identificados como tal. Uma eventual campanha de modelos respondedores deve registrar estas versões e ser planejada separadamente.

## Execução exploratória de 13/11/2026

Foram enviados dois batches iniciais de 85 itens cada, usando os prompts literais da Spec 9, e realizados dois reenvios seletivos para `half_2`, sem mudar o prompt. `half_1` aceitou 85/85 na primeira tentativa e sua prova XLSX foi criada. `half_2` aceitou 61/85, depois mais 11/24 e mais 2/13; **11 itens continuam pendentes** após três tentativas, portanto a prova `half_2` não foi criada. Os 11 IDs e os manifestos de execução constam de `data/provenance/half_generation_20261113.json`. Nenhum item rejeitado foi preenchido manualmente.

A inspeção das 11 últimas respostas rejeitadas encontrou três casos em que o conteúdo do fragmento está no final, mas o espaço inicial do fragmento foi perdido na ligação com a parte nova (`revalida_2025_15`, `_35`, `_80`). Os outros oito incluem alterações textuais adicionais ou deslocamento do trecho. Todos permanecem pendentes sob a regra literal aprovada. O gabarito das questões aceitas continua sendo uma referência pretendida, sem revisão clínica independente.

O notebook reconhece planilhas já preenchidas: com 85 itens completos, mostra a prova existente sem preparar outro batch; com itens parcialmente preenchidos, informa os pendentes e direciona ao reenvio seletivo a partir do último `run_dir`. Para retomar um batch preparado ou em andamento, configurar `RESUME_RUN_DIR`. Assim, reexecutar o notebook não tenta reenviar itens já aceitos.

### Quarta tentativa seletiva

A pedido do usuário, os 11 itens pendentes de `half_2` foram reenviados em `data/batches/half_2_prompt/20261113T180010Z_7c33384b`, sem mudança de prompt ou parâmetros. O batch remoto concluiu 11/11 requisições, mas as 11 saídas falharam novamente na preservação literal do fragmento final. O merge aceitou 0/11; `half_2` permanece em 74/85 e não há XLSX de prova final. O manifesto, a saída bruta e o relatório estão nessa pasta, com hash e IDs atualizados em `data/provenance/half_generation_20261113.json`. Uma nova regra de aceitação, correção textual ou mudança de prompt será uma condição metodológica distinta e requer decisão explícita antes de execução.

### Decisão posterior sobre aceitação

O usuário decidiu retirar a exigência de preservação literal do fragmento e aceitar enunciados em que ele foi reescrito. Essa mudança se aplica ao validador de geração e à construção da prova, sem alterar prompts, modelo, parâmetros ou saídas brutas. Os 11 itens pendentes têm respostas estruturalmente válidas em cada uma das quatro tentativas arquivadas; a seleção de qual tentativa usar em cada item deve ser registrada antes do preenchimento. A nova regra aumenta a cobertura, mas pode mudar conteúdo clínico ou o gabarito pretendido; a revisão independente ganha importância antes de qualquer conclusão científica.

**Seleção e conclusão:** o usuário escolheu a resposta estruturalmente válida **mais recente** para cada um dos 11 itens. Todas vieram do batch `20261113T180010Z_7c33384b`. O preenchimento ocorreu em `data/prontos/half_2_prompt.xlsx` somente nas colunas `New Question` e `correct_answer` das 11 linhas antes vazias; o snapshot e a lista de IDs, hashes e gabaritos estão em `data/batches/half_2_prompt/policy_accept_latest_20261113/`. Os relatórios antigos de rejeição permanecem intactos. A planilha final contém 85/85 questões, e `data/Teacher Questions/2025/GPT-4.1/GPT-4.1_half_2.xlsx` foi construída com 85 linhas. Os 11 fragmentos modificados continuam identificáveis por comparação com `partial enunciado`; sua aceitação não equivale a aprovação clínica. Não houve chamada adicional ao LLM nessa etapa. A proveniência consolidada foi atualizada em `data/provenance/half_generation_20261113.json`.
