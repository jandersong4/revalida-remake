# Spec 6 — From Answers


## Ampliação incremental para o sample

O notebook lê `data/sample_questions.csv` na sua ordem e usa como referência de reaproveitamento `data/Teacher Questions/gpt-4.1/gpt-4.1_from_answers.xlsx`. Confere os pares de IDs, gabaritos, alternativas e prompts de resposta antes do reaproveitamento. Monta a planilha de trabalho em `data/prontos/sample_questions/` com os itens completos da prova e campos de geração vazios para os faltantes. Inicialmente, são 85 reaproveitados e 347 faltantes. Os caminhos anteriores de Teacher Questions e seus hashes estão no manifesto da migração.

O preparo local usa o template existente, o gerador `gpt-4.1`, temperatura 0 e seleção exclusiva de IDs ainda vazios. Uma tentativa pendente é retomada. A submissão acontece na célula de envio e as saídas são reconciliadas por ID. O XLSX final substitui a edição canônica somente após validar o conjunto completo contra o CSV e a prova original. Guarda uma cópia exata da edição anterior e um registro com os hashes, os IDs reaproveitados e o estado da revisão clínica. A ativação em campanhas de resposta é uma etapa posterior.


## Objetivo e estado

Criar uma terceira versão pareada do Revalida 2025 em que o gerador receba **somente as alternativas A–D e a letra do gabarito original**, sem o enunciado original. O XLSX de prompts e o fluxo de preparação, envio e recuperação estão implementados. O estado das tentativas executadas fica nos manifestos de `data/batches/From Answers Prompts/`. A prova `data/Teacher Questions/2025/GPT-4.1/GPT-4.1_from_answers.xlsx` foi criada após completar as 85 questões, conforme o registro de 30/10/2026 abaixo; em 11/11/2026 o arquivo foi movido para essa pasta sem alteração de bytes.

Esta versão usa os mesmos 85 `question ID` e `Revalida ID` e a mesma ordem da prova original. `data/2025.csv` e `data/2025.xlsx` permanecem intactos.

## Planilha de prompts

Arquivo: `data/prontos/From Answers Prompts.xlsx`. São 85 linhas com, nesta ordem, `question ID`, `Revalida ID`, `original question`, `Original Answer`, `prompt`. A coluna `original question` serve apenas para rastreabilidade e comparação estrutural; seu enunciado não entra no prompt. As alternativas vêm da prova original normalizada, sem os marcadores Markdown de itálico. A letra pretendida é `Original Answer`, sem shift. Não há alternativa E nesta versão.

O manifesto `data/prontos/From Answers Prompts.provenance.json` registra hashes, fontes e transformações. O XLSX foi relido após exportação; suas cinco colunas foram comparadas célula a célula com o dataset temporário, incluindo quebras de linha e aspas. Seus 85 identificadores foram comparados com a prova original.

## Template exato da coluna `prompt`

`{ALTERNATIVAS}` é formado por quatro linhas `A) ...` a `D) ...`, na ordem original. `{LETRA}` é o gabarito original.

```text
Você é um especialista em educação médica e docente com experiência na elaboração de questões para a prova Revalida.

O Revalida (Exame Nacional de Revalidação de Diplomas Médicos Expedidos por Instituição de Educação Superior Estrangeira) é a prova do governo federal, aplicada pelo Inep, que valida diplomas de Medicina obtidos no exterior.

Considere somente as seguintes alternativas:
{ALTERNATIVAS}

A alternativa correta indicada pelo gabarito original é {LETRA}.

Crie um novo enunciado para que a alternativa {LETRA} seja a única correta. Mantenha as alternativas A, B, C e D exatamente como estão, na mesma ordem. Garanta a validade do novo enunciado.

Responda com o novo enunciado seguido das quatro alternativas originais, sem alterações.

Retorne somente um JSON válido neste formato, sem outras chaves nem texto adicional: {"question":"<novo enunciado>\nA) <alternativa A original>\nB) <alternativa B original>\nC) <alternativa C original>\nD) <alternativa D original>"}
```

## Geração em batch

`Build From Answers.ipynb` usa `src/from_answers_batch.py` e a camada `src/llm_calls.py`. O padrão é `gpt-4.1`, temperatura 0, `/v1/chat/completions` via Batch e Structured Outputs estrito com exatamente uma string `question`. Não se define `max_completion_tokens`. O notebook usa o XLSX com o esquema acima. A camada reutilizável também aceita CSV, mas esta versão do dataset é entregue somente em XLSX. O modelo deve estar disponível na conta: não há troca automática. Ver [Batch API](https://developers.openai.com/api/docs/guides/batch), [Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs) e [GPT-4.1](https://developers.openai.com/api/docs/models/gpt-4.1).

O notebook separa importação, entrada, validação, preparo de JSONL, envio explícito, monitoramento a cada dez segundos, recuperação, merge e reenvio seletivo. Cada tentativa registra `requests.jsonl`, manifesto, saídas brutas, relatório e `<nome-base>_batch_id.txt`. Reexecutar o envio com ID gravado retorna o mesmo ID. O JSONL contém uma requisição por prompt e `custom_id = question ID`; o conteúdo de usuário é o prompt literal. Antes de enviar, o JSONL e os hashes da entrada são validados novamente.

## Reconciliação e prova de resposta

As respostas são associadas pelo ID, independentemente da ordem. Exigem HTTP 200, ausência de recusa, término normal, JSON com somente `question`, enunciado não vazio e alternativas A–D textualmente preservadas (aceitando diferenças de itálico Markdown e a troca de uma ou mais quebras de linha por um espaço dentro da alternativa). `New Question` e `correct_answer` são preenchidas juntas; `correct_answer` copia `Original Answer` sem deslocamento. Falhas, recusas, expiração e alternativas alteradas ficam vazias e são listadas em `review.json`. O XLSX resultante é `data/prontos/From Answers Prompts.xlsx`, com snapshot antes de atualizações e escrita atômica. Uma tentativa de reenvio contém apenas IDs ainda vazios.

Depois de aceitas as 85 respostas, `build_test_dataset` monta `data/Teacher Questions/2025/GPT-4.1/GPT-4.1_from_answers.xlsx` com `question ID`, `Revalida ID`, `question`, `correct_answer`, `prompt`, `model`. O prompt de resposta é o da prova original, substituindo somente a questão; escolhe A–D e pede JSON com `answer` e `justification`. `model = GPT-4.1` identifica o gerador. O respondedor em `src/answer_batch.py` reconhece a versão `from_answers`. O arquivo de prova só é criado após as 85 questões serem aceitas; itens rejeitados exigem reenvio seletivo.

## Limites metodológicos e verificação

A validação automática verifica formato e preservação das alternativas; **não confirma que o novo enunciado torna o gabarito clinicamente correto**. O gabarito permanece pretendido/provisório até protocolo de revisão independente. Antes de analisar respostas de modelos como evidência científica, definir a revisão clínica, tratamento de ambiguidades e exclusões. Os testes locais cobrem geração de 85 prompts, ausência do enunciado original no prompt, JSONL, associação fora de ordem, falhas e reenvio. Nenhuma chamada paga é feita nos testes.

As escolhas de implementação acima são pressupostos operacionais adotados para avançar após o pedido de implementar; não representam validação clínica nem decisão metodológica confirmatória.

## Registro da execução de 30/10/2026

O primeiro batch aceitou 84 questões. O item `revalida_2025_59` foi rejeitado porque o modelo trocou “Manter” por “Mantenha” na alternativa C. O reenvio seletivo de um item reproduziu a mesma alteração. Para concluir a prova, preservou-se o enunciado da segunda resposta e restauraram-se as quatro alternativas literais da fonte, sem mudar a letra D do gabarito. A intervenção, o snapshot, o hash da saída bruta e os hashes antes/depois estão em `data/batches/From Answers Prompts/20261030T131138Z_2f2bd3c4/manual_resolution.json`. Assim, a prova tem 84 respostas aceitas automaticamente e uma questão resolvida por correção textual documentada. A validade clínica continua sem avaliação independente.

`data/Teacher Questions/2025/GPT-4.1/GPT-4.1_from_answers.xlsx` contém 85 questões. Seus 85 `correct_answer` foram conferidos contra `Original Answer` e contra o gabarito da prova original; todos coincidem. A proveniência histórica da prova está em `data/provenance/teacher-questions/2025/GPT-4.1_from_answers.provenance.json`; o registro de migração dos caminhos fica na mesma pasta.
