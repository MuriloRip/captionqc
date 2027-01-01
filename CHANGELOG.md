# Changelog

Todas as mudanças relevantes do CaptionQC ficam registradas aqui. O projeto
segue [Versionamento Semântico](https://semver.org/lang/pt-BR/).

## [6.0.0] - 2027-01-01

### Adicionado

- Deriva segmentada com `--fix-segmented-drift` (opt-in, junto de
  `--compare --fix` ou `--compare-dir --fix-dir`): detecta corte removido
  ou inserido no meio do vídeo como salto no atraso e corrige por trechos,
  cada um com modelo afim próprio. Só aplica com pelo menos 8 pares,
  4 por trecho, salto de pelo menos 750 ms, resíduo p95 de até 350 ms e
  melhora clara sobre o modelo global. O JSON da comparação traz
  `summary.segmented_drift_model` com trechos, saltos e resíduos.
- A cópia corrigida de TTML/DFXP preserva o `<head>` original (estilos,
  layout, metadados) e os atributos do `<tt>`, inclusive com prefixo de
  namespace. O `<body>` continua regenerado com tempos absolutos.
- Legenda em windows-1252 é lida (fallback quando UTF-8 falha); a cópia
  corrigida sai em UTF-8.
- SARIF traz `startLine` com a linha física da legenda na origem, e o JSON
  ganhou `source_line` por legenda e por par de comparação.

### Corrigido

- Arquivo único ilegível não quebra mais `--html`/`--rhythm-csv` (nem os
  outros relatórios): o relatório marca o erro e o código de saída é 2.
- `--fix-dir` recusa, antes de gravar, alvo repetido para entradas
  diferentes (`a/aula.srt` e `b/aula.srt`) e alvo que sobrescreveria uma
  entrada ou um relatório.
- `--split-long` não divide legenda ASS com bloco de override/desenho,
  para não apagar posicionamento e timing.
- ASS: `\n` é quebra suave (espaço), só `\N` quebra linha; campo `Text`
  fora do fim do `Format` é lido com as vírgulas do texto.
- CSV neutraliza injeção de fórmula em planilha em todas as saídas, e o
  alerta de ritmo vira linha própria no CSV em vez de quebrar a geração.
- Correção de deriva global exige confiança mínima: pelo menos 5 pares,
  30 s de trecho e resíduo p95 de até 500 ms. O modelo traz `confidence`
  e `span_ms`.
- `duration_mismatch` conta no status do par, nas contagens e no resumo
  da comparação.

### Compatibilidade

- Comandos e códigos de saída continuam valendo. O JSON ganhou
  `source_line` e `summary.segmented_drift_model`; o modelo de deriva
  ganhou `confidence` e `span_ms`. Correção segmentada nunca acontece sem
  `--fix-segmented-drift`, e deriva global com poucos pares deixou de ser
  aplicada.

## [5.0.0] - 2027-01-01

### Adicionado

- Correção de deriva por escala de tempo com `--fix-drift` (opt-in, junto
  de `--compare --fix` ou `--compare-dir --fix-dir`): em vez de só deslocar
  pelo valor mediano, ajusta um modelo afim do atraso ao longo do vídeo,
  com rejeição de pares fora da curva, e remapeia os tempos da origem.
  O relatório da comparação traz o modelo em `summary.drift_model`
  (intercepto, inclinação, fator de escala, resíduo p95 e pares usados).
  Deriva acima de 10% ou com menos de 3 pares não é corrigida.
- Entrada TTML/DFXP e SBV. TTML lê os `<p>` com tempo herdado do `<div>`,
  expressões de relógio e de offset (`12.5s`, `500ms`, quadros e ticks),
  estilo, região e `xml:id`; SBV lê o formato do YouTube, incluindo
  `[br]`. Lote coleta `.ttml`, `.dfxp` e `.sbv` também, e a cópia corrigida
  sai no mesmo formato.
- Comparação em lote pasta contra pasta com `--compare-dir`: pareia pelo
  caminho relativo sem extensão (formatos podem diferir entre os lados),
  lista arquivo sem correspondente dos dois lados e agrega terminal, JSON,
  HTML, CSV, SARIF e ritmo. Com `--fix-dir`, grava as cópias alinhadas
  espelhando a pasta de origem.
- Alerta de ritmo por minuto configurável, desligado por padrão:
  `--max-chars-per-minute`/`--max-chars-per-minute-error` e
  `--max-cues-per-minute`/`--max-cues-per-minute-error`. O alerta aparece
  no terminal, no JSON (`summary.rhythm.alerts`), no HTML e no SARIF;
  no nível de erro, reprova com código de saída 1.

### Corrigido

- A cópia corrigida de ASS/SSA agora preserva a seção de estilos original
  (e o restante do cabeçalho e das seções fora de `[Events]`) em vez de
  regenerar estilos com valores padrão. Fonte, cor e margens do autor
  sobrevivem à correção.

### Compatibilidade

- Comandos, códigos de saída e campos existentes continuam valendo. O JSON
  da comparação ganhou `summary.drift_model`; o ritmo ganhou `alerts` e as
  taxas por minuto de cada minuto. Alerta de ritmo só existe quando um
  limite é configurado, então o comportamento anterior não muda sozinho.
  A correção de deriva nunca acontece sem `--fix-drift`.

## [4.0.0] - 2027-01-01

### Adicionado

- Entrada ASS e SSA: lê a seção `[Events]` pelo `Format` do arquivo,
  ignora linhas `Comment`, guarda estilo e nome de quem fala, e não conta
  tags de posicionamento nem desenho vetorial como texto. A cópia corrigida
  sai em ASS/SSA preservando estilo, falante, campos originais e tags de
  posicionamento. Lote passa a coletar `.ass` e `.ssa` também.
- Comparação de sincronia com `--compare REFERENCIA`: alinha as legendas de
  dois arquivos do mesmo vídeo por ordem, tempo e semelhança de texto,
  aponta dessincronia legenda por legenda e separa deslocamento constante
  (mediana) de deriva ao longo do tempo (ms/min). Legenda que só existe de
  um lado aparece como sem correspondente, sem deslocar os pares seguintes.
  Com `--fix`, a cópia sai deslocada pelo deslocamento sistemático mediano.
  Tolerância e erro configuráveis com `--sync-tolerance-ms` e
  `--sync-error-ms`. Relatórios da comparação saem em terminal, JSON, HTML,
  CSV e SARIF.
- Ritmo por minuto: cada relatório traz legendas, caracteres, palavras,
  tempo de fala, silêncio, cobertura e CPS médio por minuto, além de
  legendas/minuto, minuto mais cheio e maior silêncio do arquivo. O HTML
  mostra a tabela com barra de volume e `--rhythm-csv` grava uma linha por
  minuto para planilha.

### Compatibilidade

- Comandos, códigos de saída e campos existentes continuam valendo. O JSON
  ganhou `summary.rhythm` e, em cada legenda, `style` e `speaker` (vazios
  fora de ASS/SSA). O CSV ganhou as colunas `style` e `speaker` no fim.
  Comparação é modo novo: o código de saída é 1 quando há erro de sincronia,
  legenda sem correspondente ou erro de legibilidade na origem.

## [3.0.0] - 2027-01-01

### Adicionado

- Relatório SARIF 2.1.0 com `--sarif`, incluindo regra, nível, arquivo,
  legenda, tempos e impressão estável de cada achado para ferramentas de CI
  e revisão de código.
- Resumo por arquivo no lote, no terminal, no JSON e no HTML, com contagens
  e até três piores legendas de cada arquivo.
- Alertas para legenda repetida consecutivamente e para texto longo quase
  todo em maiúsculas. Siglas e rótulos curtos não entram na regra de
  maiúsculas.
- Divisão opcional de legenda longa demais com `--split-long`, junto de
  `--fix` ou `--fix-dir`. A divisão só acontece em ponto natural de
  pontuação, sem marcação no texto, quando as duas partes mantêm duração,
  intervalo e velocidade de leitura recomendados.

### Compatibilidade

- Comandos, códigos de saída e campos existentes continuam valendo. O JSON
  ganhou `summary.worst_cues` e, no lote,
  `summary.file_summaries`. As novas regras são alertas, portanto não mudam
  sozinhas o código de saída. A divisão nunca acontece sem `--split-long`.

## [2.0.0] - 2027-01-01

### Adicionado

- Auditoria em lote: diretório com vários arquivos `.srt`/`.vtt`, busca
  recursiva, relatório agregado e cópias corrigidas com `--fix-dir`
  espelhando os caminhos relativos. Arquivo ilegível não interrompe o lote,
  mas o código de saída final é 2.
- Perfis de limites `padrao`, `streaming`, `curso` e `infantil`, com
  `--profile`. São pontos de partida documentados, não norma de plataforma;
  qualquer flag de limite continua sobrescrevendo o perfil.
- Relatório CSV com `--csv`, uma linha por legenda, para abrir em planilha ou
  filtrar por código de problema.

### Corrigido

- A cópia corrigida de WebVTT agora preserva o identificador da legenda e os
  `cue settings` de posicionamento/estilo, como `align:center` e `line:90%`.

### Compatibilidade

- Uso de um arquivo só, flags da v1, códigos de saída e campos do JSON da v1
  continuam valendo. O JSON ganhou o campo `profile` e, no lote, a lista
  `files` com o resultado de cada arquivo.

## [1.0.0] - 2027-01-01

Primeira versão pública.

### Adicionado

- Validação de legendas SRT e VTT por caracteres por segundo, duração,
  número de linhas, caracteres por linha, sobreposição e intervalo.
- Classificação de cada legenda como `ok`, `warning` ou `error`, com o motivo.
- Relatórios em texto no terminal, JSON e HTML.
- Correções seguras com `--fix`: ordenar legendas, normalizar espaçamento e
  remover sobreposição simples sem reescrever o texto.
- Limites configuráveis por linha de comando e códigos de saída para uso em CI.
- Exemplos reproduzíveis, demonstração gerada, testes automatizados e CI.
