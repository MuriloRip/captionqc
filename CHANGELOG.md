# Changelog

Todas as mudanças relevantes do CaptionQC ficam registradas aqui. O projeto
segue [Versionamento Semântico](https://semver.org/lang/pt-BR/).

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
