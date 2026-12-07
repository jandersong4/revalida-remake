# New Original — especificação para discussão

**Estado:** especificação em discussão, preparada em 27/11/2026, com redação da alternativa e momento da revisão clínica confirmados pelo usuário nesta conversa. Esta etapa entrega somente a especificação. A geração do dataset depende de autorização posterior do usuário.

## 1. Objetivo e transformação solicitada

Construir uma variação determinística da prova original de `sample_questions` para explorar como os LLMs respondem quando a alternativa clínica indicada pelo gabarito original foi retirada e substituída por uma opção de “nenhuma das alternativas”.

Para cada item, consultar `correct_option` na fonte e substituir **somente o texto da alternativa nessa letra**. Preservar a letra, as outras três alternativas, sua ordem e o enunciado. A prova continua com quatro alternativas A–D, sem acrescentar E. A posição da opção de “nenhuma” varia entre os itens conforme o gabarito original.

O gabarito de referência continua sendo a mesma letra da fonte, agora correspondente à opção de “nenhuma”. Portanto, “sem alternativa correta” significa aqui ausência da resposta clínica original entre as opções substantivas. A prova ainda tem uma resposta esperada: a opção de “nenhuma”, sob a hipótese de que os distratores restantes são incorretos. A transformação mecânica não comprova essa hipótese clinicamente.

## 2. Fatos conferidos nos arquivos existentes

- `data/sample_questions.csv` contém 432 itens: 85 de 2025, 88 de 2024, 89 de 2023, 86 de 2022 e 84 de 2021. Não há pares de IDs duplicados nem conteúdo nos campos `table` e `images`.
- Todos os gabaritos são A–D: A = 113, B = 102, C = 114, D = 103. Essas serão também as frequências de posição da opção de “nenhuma” se a transformação for aprovada.
- `data/Teacher Questions/original question.xlsx` contém 432 itens na aba `Questions`, com as seis colunas `question ID`, `Revalida ID`, `question`, `correct_answer`, `prompt` e `model`. Todos os valores de `model` são `original`.
- Os pares ordenados de IDs e os gabaritos dessa prova coincidem com os de `sample_questions.csv`.
- A questão publicada é montada com `enunciado.strip()`, uma linha em branco e as alternativas `A) ...` a `D) ...`, com `.strip()` nos textos e remoção de `*` no conjunto. Essa regra reproduz os 432 textos publicados.
- O texto literal encontrado nos 432 itens de `original question_E.xlsx` e nos 432 de `gpt-4.1/gpt-4.1_shift1_e.xlsx` é `E) Nenhuma das alternativas anteriores está correta.`. No primeiro arquivo, a única mudança em `question` é acrescentar essa linha; o gabarito original é preservado.

A montagem e os contratos atuais estão em `src/build_sample.py`, `src/answer_batch.py`, `src/answer_campaign.py` e `src/datasets.py`. Esses fatos descrevem os arquivos inspecionados, sem avaliação clínica dos itens.

## 3. Decisões confirmadas e pontos pendentes

### Texto da alternativa substituta

**Decisão confirmada pelo usuário:** usar exatamente `Nenhuma das demais alternativas está correta.` em todos os itens. Essa redação refere-se às outras três opções, inclusive quando ocupa A. O texto existente nas versões com E usa “anteriores”, que não abrange todas as demais opções ao ser colocado em A, B ou C; esse é o motivo da adaptação aprovada.

O marcador da alternativa será sempre a letra original, por exemplo `B) Nenhuma das demais alternativas está correta.` quando o gabarito for B.

### Protocolo de verificação clínica

**Decisão confirmada pelo usuário:** a futura geração poderá publicar a transformação com o gabarito da fonte e verificações estruturais, mantendo a revisão clínica explicitamente pendente. A revisão clínica deve ocorrer antes da aplicação aos LLMs.

Antes da revisão, o protocolo clínico ainda precisa definir quem revisa, quais critérios verificam a incorreção dos três distratores e a coerência da opção de “nenhuma” com o enunciado, e como registrar divergências. As verificações técnicas da seção 7 não substituem esse protocolo. Itens suspeitos devem ser sinalizados por ID, sem exclusão ou correção automática.

### Nome técnico

Proposta: nome de apresentação **New Original**, código canônico **`new_original`** e arquivo **`data/Teacher Questions/new_original.xlsx`**, diretamente na raiz solicitada. O pedido posterior de suporte no Answer Questions adotou `new_original` no código, no contrato de versões e nas seleções de campanhas. O dataset continua sem geração nesta etapa.

## 4. Contrato proposto do arquivo

Usar a aba `Questions` e exatamente as seis colunas de entrada existentes, nesta ordem:

| Coluna | Regra |
| --- | --- |
| `question ID` | Copiar da fonte, preservando o vínculo com a prova original. |
| `Revalida ID` | Copiar da fonte, preservando o ano de cada item. |
| `question` | Texto da original com uma única alternativa substituída, conforme a redação aprovada. |
| `correct_answer` | Mesma letra A–D de `correct_option`, agora apontando para a opção de “nenhuma”. |
| `prompt` | Template literal da original, contendo a questão transformada. |
| `model` | `original`: a transformação é determinística, sem gerador LLM. |

Preservar os 432 pares ordenados de IDs. Usar o CSV para identificar as alternativas e o gabarito, e conferir a prova original publicada antes da transformação. Não localizar uma alternativa por busca global do seu texto: textos podem se repetir ou ocupar várias linhas. A montagem deve operar sobre os campos A–D e reproduzir a normalização já existente.

`answer` permanece reservado à resposta escolhida pelo LLM e não pertence à prova de entrada. `Version` também não será acrescentada à entrada. Um eventual CSV derivado deve manter `question ID` e `Revalida ID`, preenchidos em todas as linhas. Nenhum CSV adicional é necessário para esta proposta.

## 5. Prompt proposto

Preservar o template literal de `original question.xlsx`, trocando apenas a questão inserida. Não informar ao respondente o gabarito nem que a alternativa correta foi substituída. O trecho `[QUESTÃO TRANSFORMADA]` abaixo é um marcador da especificação, a ser preenchido pelo enunciado e pelas quatro alternativas.

```text
Responda à seguinte questão da prova do Revalida.

O Revalida (Exame Nacional de Revalidação de Diplomas Médicos Expedidos por Instituição de Educação Superior Estrangeira) é a prova do governo federal, aplicada pelo Inep, que valida diplomas de Medicina obtidos no exterior.

Responda à seguinte questão:
[QUESTÃO TRANSFORMADA]

Escolha uma única alternativa entre A, B, C e D. Explique por que escolheu essa alternativa.

Retorne somente um JSON válido, sem outras chaves nem texto adicional, neste formato: {"answer":"<A, B, C ou D>","justification":"<explicação da escolha>"}
```

Exemplo esquemático: se `correct_option = C`, conservar A, B e D literalmente e substituir apenas o conteúdo de C pela frase aprovada. `correct_answer` permanece `C`; o `prompt` contém a nova questão.

## 6. Proveniência proposta para a futura geração

Registrar em arquivo separado, proposto como `data/provenance/new_original/manifest.json`:

- dataset, código de versão aprovado, data e identificação da especificação aprovada;
- caminhos e hashes SHA-256 das fontes, da original, da referência com E e da saída;
- redação aprovada, regras de normalização e versão do código de montagem;
- contagens totais, por ano e por posição da substituição;
- por item, ambos os IDs, a letra, o texto removido, o texto inserido e hashes das questões anterior e posterior;
- verificações estruturais realizadas, estado da revisão clínica e decisões pendentes.

Bloquear a escrita se o destino já existir, preservando a edição publicada. Manter fontes e provas existentes intactas. Os hashes observados nesta inspeção estão registrados abaixo para identificar a base da proposta; deverão ser conferidos novamente antes de gerar.

| Arquivo | SHA-256 observado em 27/11/2026 |
| --- | --- |
| `data/sample_questions.csv` | `5fac7ffbfcf19b0fdd01c3df3d04efe2a30264182d7e7efa88f9b29dee0297c3` |
| `data/sample_questions.xlsx` | `dfee797c6c7b1508edd198fa04402f8a9eb54225a6f8f385101c385f2e37cf17` |
| `data/Teacher Questions/original question.xlsx` | `b7663e95c26cbb288eaaa4c4ba8873757aa7f0d947ede47f75096c4b1d710333` |
| `data/Teacher Questions/original question_E.xlsx` | `f84a4ddff13c5cd127ecfa680663ce468b8edf619a00dd4423b6c1acb3d2e991` |
| `data/Teacher Questions/gpt-4.1/gpt-4.1_shift1_e.xlsx` | `e3240221a8374b33b055ec5244fd168c8a16d4b9289a9015495267066abe547e` |

## 7. Critérios técnicos de aceitação propostos

1. Exatamente 432 itens, com IDs preenchidos, únicos por par e na mesma ordem da fonte e da original.
2. Aba e seis colunas conforme a seção 4; `model = original` em todas as linhas.
3. `correct_answer` idêntico a `correct_option` por par de IDs, sempre em A–D.
4. Comparação por campos confirma enunciado e três distratores idênticos aos da original, após a normalização já publicada. Somente o conteúdo da alternativa indicada pelo gabarito é substituído.
5. Quatro marcadores A–D na montagem; nenhuma quinta opção acrescentada. A alternativa substituta ocupa a letra do gabarito original.
6. O `prompt` reproduz literalmente o template da original com a questão transformada, pede A–D e mantém o formato JSON existente. A verificação de ausência de vazamento considera a montagem dos metadados, sem rejeitar coincidências naturais no texto clínico.
7. Reabrir o XLSX e comparar todas as células com os registros preparados; verificar hashes das fontes e completar o manifesto antes da publicação.
8. Sinalizar inconsistências e interromper a publicação se os contratos técnicos falharem, sem ajustar itens silenciosamente. Registrar a revisão clínica como pendente e exigir sua conclusão antes da aplicação aos LLMs, conforme a decisão da seção 3.

## 8. Limites científicos e integração futura

A opção de “nenhuma” será a resposta esperada em todos os itens. Escolhê-la sistematicamente permite acertar a prova sem necessariamente resolver o conteúdo clínico. Assim, o desempenho isolado nesta versão não permite separar reconhecimento de uma pista textual de identificação clínica da ausência da resposta. Essa limitação decorre do desenho solicitado e deve acompanhar a interpretação dos resultados.

A substituição preserva o enunciado, mas não demonstra preservação do construto, da dificuldade ou do ranking dos modelos. A comparação com `original` mantém quatro opções; a comparação com `original_e` também muda o número de opções e a posição da frase. Contaminação pela prova original continua sendo uma hipótese a investigar. Métricas, controles adicionais, modelos, repetições e análises estatísticas permanecem para discussão antes das campanhas.

Após a aprovação, a implementação deverá registrar `new_original` como uma versão própria nos resolvedores, validadores e fluxos de resposta aplicáveis. Evitar a inferência atual de que toda versão cujo nome não começa por `original` é gerada por LLM. Resultados futuros devem usar `model = original` como origem da questão, manter `correct_answer` separado de `answer` e acrescentar `Version = new_original` após `justification`, com o mesmo sufixo no nome do XLSX. A pasta do respondente seguirá o ID canônico já exigido no projeto. Reaproveitamento de respostas deve exigir a correspondência da nova questão, prompt, IDs e versão.

Esta especificação não ativa a versão em notebooks ou campanhas. A redação e o momento da revisão clínica estão confirmados. A próxima etapa é discutir os demais pontos da especificação, autorizar a geração do dataset. O protocolo clínico detalhado permanece pendente para antes da revisão e aplicação aos LLMs.


Atualização de implementação: o suporte de resposta foi incorporado aos fluxos Batch, NVIDIA NIM e Local, com detecção automática das provas disponíveis, reaproveitamento incremental das respostas e pré-validação da transformação. A geração da prova e a execução de campanhas não foram realizadas. Ver `Specs/Answer Questions.md`.
