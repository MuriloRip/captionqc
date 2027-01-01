# CaptionQC

Legenda sincronizada nem sempre é legenda legível. Às vezes o texto passa
rápido demais, a linha fica comprida, uma fala sobrepõe a outra ou o intervalo
entre elas é curto demais para acompanhar. O CaptionQC lê arquivos SRT, VTT,
ASS, SSA, TTML/DFXP e SBV, aponta esses problemas legenda por legenda e, quando a correção
não exige inventar texto nem tempo novo, gera uma cópia corrigida. Também
compara duas legendas do mesmo vídeo para achar dessincronia e mostra o
ritmo de leitura minuto a minuto.

Serve para revisar legenda de vídeo, curso, streaming ou conteúdo acessível
antes de publicar. Roda na sua máquina, usa só a biblioteca padrão do Python
e não envia arquivo nenhum para fora.

![Fluxo do CaptionQC: uma legenda SRT, VTT, ASS, SSA, TTML ou SBV, ou uma pasta de legendas, passa pela auditoria de velocidade, duração, linhas, sobreposição, intervalo e ritmo, gerando relatórios e, opcionalmente, uma cópia com correções seguras](docs/assets/fluxo.png)

## Instalação

Requer Python 3.10 ou mais novo.

```bash
git clone https://github.com/MuriloRip/captionqc.git
cd captionqc
python3 -m pip install .
captionqc --version
```

Sem instalar, a partir da raiz do projeto:

```bash
PYTHONPATH=src python3 -m captionqc examples/demo.srt
```

## Uso

Um arquivo:

```bash
captionqc legenda.srt
captionqc legenda.srt --json relatorio.json --html relatorio.html --csv relatorio.csv --sarif relatorio.sarif
captionqc legenda.vtt --fix legenda-corrigida.vtt
captionqc legenda.ass --rhythm-csv ritmo.csv
captionqc legenda.ttml --fix legenda-corrigida.ttml
captionqc legenda.sbv
```

Um diretório inteiro, com busca recursiva por `.srt`, `.vtt`, `.ass`, `.ssa`, `.ttml`, `.dfxp` e `.sbv`:

```bash
captionqc legendas/ --json lote.json --html lote.html --csv lote.csv --sarif lote.sarif
captionqc legendas/ --fix-dir corrigidas/
```

No lote, o relatório traz o resultado de cada arquivo e o total. Terminal,
JSON e HTML incluem um resumo por arquivo com contagens e até três piores
legendas, para começar a revisão pelo que está mais problemático. Arquivo
ilegível não interrompe os outros: ele entra no relatório como ilegível e o
código de saída final é 2. As cópias de `--fix-dir` espelham os caminhos
relativos, então `legendas/modulo1/aula.srt` vira
`corrigidas/modulo1/aula.srt`. O diretório de saída não pode ficar dentro do
diretório auditado, para a próxima execução não auditar a própria correção.

Também dá para passar vários arquivos de uma vez:

```bash
captionqc aula-01.srt aula-02.vtt --csv relatorio.csv
```

## Comparar sincronia

Quando existem duas legendas do mesmo vídeo — por exemplo a sua e uma de
referência, ou a mesma fala em outro idioma — `--compare` alinha as legendas
dos dois arquivos e aponta a dessincronia de cada par:

```bash
captionqc minha.srt --compare referencia.srt --json comparacao.json --html comparacao.html
captionqc minha.srt --compare referencia.srt --fix minha-alinhada.srt
captionqc minha.srt --compare referencia.srt --fix minha-alinhada.srt --fix-drift
captionqc minha.srt --compare referencia.srt --fix minha-alinhada.srt --fix-segmented-drift
```

O relatório separa três coisas que costumam se misturar:

- **deslocamento constante**: todas as legendas atrasadas pelo mesmo tempo.
  A mediana dos deslocamentos diz quanto mover; com `--fix`, a cópia já sai
  deslocada por esse valor;
- **deriva**: o atraso cresce ao longo do vídeo (em ms/min), típico de
  legenda feita para outra taxa de quadros. Deslocar não resolve; com
  `--fix-drift`, a cópia corrigida remapeia os tempos por uma escala
  ajustada aos pares alinhados (modelo afim com rejeição de pares fora da
  curva), e o relatório mostra intercepto, inclinação, fator de escala e
  resíduo do ajuste. É opt-in: sem a flag, `--fix` só desloca;
- **legenda sem correspondente**: fala que só existe de um lado. Ela é
  listada à parte e não desloca o pareamento das seguintes;
- **corte removido ou inserido no meio**: o atraso dá um salto de uma vez,
  em vez de crescer aos poucos. Com `--fix-segmented-drift`, a cópia é
  corrigida por trechos, cada um com seu modelo de deslocamento/escala.
  Só aplica com corte claro e confiante: pelo menos 8 pares alinhados,
  4 por trecho, salto de pelo menos 750 ms e resíduo baixo. Sem isso, a
  cópia sai sem essa correção e o terminal explica o motivo. O modelo
  fica em `summary.segmented_drift_model` no JSON da comparação.

![Deriva segmentada do CaptionQC: antes do corte a origem atrasa 400 ms, depois adianta 4600 ms, com salto de -5000 ms corrigido por trechos](docs/assets/deriva-segmentada.png)

O alinhamento usa ordem, proximidade de tempo e semelhança de texto, então
tradução também pareia. Deslocamento até 250 ms é ok, até 1000 ms é alerta e
acima disso é erro; ajuste com `--sync-tolerance-ms` e `--sync-error-ms`.
Legenda sem correspondente e erro de sincronia fazem o código de saída ser 1.
Duração muito diferente da referência (`duration_mismatch`) é alerta e
conta no status do par e do resumo, sem reprovar sozinha. A correção de
deriva global também tem trava de confiança: menos de 5 pares, trecho
menor que 30 s ou resíduo p95 acima de 500 ms não é corrigido.

![Comparação de sincronia do CaptionQC entre dessincronizada.srt e referencia.srt, com oito pares, deslocamento mediano de 1000 ms, deriva de 484 ms por minuto e uma fala só na origem](docs/assets/comparacao.png)

Para uma temporada inteira, `--compare-dir` compara pasta contra pasta,
pareando pelo caminho relativo sem extensão — os formatos podem diferir
entre os lados, então `aula-02.vtt` na origem pareia com `aula-02.srt` na
referência. Arquivo sem correspondente aparece dos dois lados, e
`--fix-dir` grava as cópias alinhadas espelhando a pasta de origem:

```bash
captionqc legendas/ --compare-dir referencias/ --json comparacao-lote.json --html comparacao-lote.html
captionqc legendas/ --compare-dir referencias/ --fix-dir alinhadas/ --fix-drift
```

![Comparação em lote do CaptionQC entre as pastas de exemplo, com aula-01 em erro por deriva, aula-02 em alerta por deslocamento constante e dois arquivos sem correspondente](docs/assets/comparacao-lote.png)

## Ritmo por minuto

Todo relatório traz o ritmo de leitura: legendas, caracteres, palavras,
tempo de fala, silêncio, cobertura e CPS médio de cada minuto, além de
legendas por minuto, minuto mais cheio e maior silêncio do arquivo. Serve
para achar o trecho em que a fala acelera demais ou a legenda some por um
tempo longo, coisa que a média do arquivo inteiro esconde.

O terminal resume em uma linha, o HTML mostra a tabela com barra de volume
e `--rhythm-csv` grava uma linha por minuto para abrir em planilha. No lote,
cada arquivo tem o seu ritmo; na comparação, os dois lados têm.

Se quiser reprovar minuto acelerado demais, configure o alerta de ritmo
(desligado por padrão, para não mudar o comportamento de quem já usa):

```bash
captionqc legenda.srt --max-chars-per-minute 900 --max-chars-per-minute-error 1200
captionqc legenda.srt --max-cues-per-minute 20
```

A taxa é o que começa dentro de cada minuto; minuto final parcial conta o
que foi observado, sem extrapolar. Alerta aparece no terminal, no JSON, no
HTML e no SARIF; no nível de erro, o código de saída é 1.

## Perfis

`--profile` escolhe um conjunto de limites pronto:

| Perfil | Para quê | CPS alerta/erro | Linha alerta/erro | Duração mínima | Intervalo |
| --- | --- | ---: | ---: | ---: | ---: |
| `padrao` | referência geral, sem assumir plataforma | 20 / 25 | 42 / 50 | 1000 ms | 80 ms |
| `streaming` | TV ou computador, acompanhando a cena | 20 / 25 | 42 / 50 | 1000 ms | 80 ms |
| `curso` | aula gravada, termo técnico na tela | 17 / 21 | 37 / 42 | 1200 ms | 100 ms |
| `infantil` | criança em fase de leitura | 14 / 17 | 32 / 37 | 1500 ms | 120 ms |

Esses números são ponto de partida, não norma de plataforma nem regra de
acessibilidade. Eles existem para você não precisar montar os limites do zero
toda vez. Qualquer flag sobrescreve o perfil:

```bash
captionqc legenda.srt --profile infantil --max-cps 16
captionqc legenda.srt --max-cps 17 --max-chars-per-line 37 --min-gap-ms 120
```

Use `captionqc --help` para ver todas as flags.

## Exemplo

A pasta `examples/` traz material para testar sem procurar legenda:

- `examples/demo.srt`: seis legendas com problemas plantados.
- `examples/demo.vtt`: exemplo limpo.
- `examples/lote/`: dois arquivos para auditoria em lote, um deles VTT com
  identificador e posicionamento.
- `examples/v3.srt`: maiúsculas, repetição consecutiva e uma legenda longa
  que pode ser dividida com `--split-long`.
- `examples/demo.ass`: ASS com estilo, falante, placa posicionada, nota de
  produção e uma fala rápida demais, espalhado por três minutos.
- `examples/referencia.srt` e `examples/dessincronizada.srt`: par para
  comparação, com atraso que cresce de 400 ms para 1600 ms e uma fala a
  mais na versão dessincronizada.
- `examples/demo.ttml` e `examples/demo.sbv`: os mesmos problemas do demo
  ASS nos formatos TTML e SBV.
- `examples/comparacao/`: pastas `origem/` e `referencia/` para
  `--compare-dir`, com deriva, deslocamento constante, formatos diferentes
  entre os lados e arquivo sem correspondente dos dois lados.
- `examples/corte-removido.srt` e `examples/referencia-corte.srt`: corte de
  5 s removido no meio, para `--fix-segmented-drift`.

```bash
captionqc examples/demo.srt --json demo/report.json --html demo/report.html --csv demo/report.csv --fix demo/demo.fixed.srt
captionqc examples/demo.vtt
captionqc examples/lote --profile curso --json demo/lote-report.json --html demo/lote-report.html --csv demo/lote-report.csv --sarif demo/lote-report.sarif
captionqc examples/v3.srt --sarif demo/v3-report.sarif --fix demo/v3.fixed.srt --split-long
captionqc examples/demo.ass --json demo/v4-ass-report.json --html demo/v4-ass-report.html --rhythm-csv demo/v4-rhythm.csv --fix demo/demo.fixed.ass
captionqc examples/dessincronizada.srt --compare examples/referencia.srt --json demo/v4-compare.json --html demo/v4-compare.html --csv demo/v4-compare.csv --sarif demo/v4-compare.sarif --fix demo/dessincronizada.fixed.srt
captionqc examples/dessincronizada.srt --compare examples/referencia.srt --fix demo/dessincronizada.drift-fixed.srt --fix-drift
captionqc examples/demo.ttml --json demo/v5-ttml-report.json --fix demo/demo.fixed.ttml
captionqc examples/demo.sbv --json demo/v5-sbv-report.json --fix demo/demo.fixed.sbv
captionqc examples/comparacao/origem --compare-dir examples/comparacao/referencia --json demo/v5-compare-batch.json --html demo/v5-compare-batch.html --csv demo/v5-compare-batch.csv --sarif demo/v5-compare-batch.sarif
captionqc examples/demo.srt --max-chars-per-minute 200 --max-chars-per-minute-error 300
captionqc examples/corte-removido.srt --compare examples/referencia-corte.srt --json demo/v6-segmented-compare.json --fix demo/corte-removido.segmented-fixed.srt --fix-segmented-drift
```

No SRT de demonstração são 3 legendas ok, 1 alerta e 2 erros: uma legenda
rápida e longa demais, uma sobreposição de 500 ms e um intervalo de 40 ms. A
cópia corrigida remove a sobreposição deixando 80 ms de intervalo. Os
relatórios gerados ficam em `demo/`.

![Terminal executando o CaptionQC no arquivo examples/demo.srt, com 3 legendas ok, 1 alerta e 2 erros, além dos caminhos dos relatórios JSON, HTML e CSV e da cópia corrigida](docs/assets/terminal.png)

O relatório HTML mostra o ritmo por minuto e cada legenda com tempo,
duração, intervalo, velocidade de leitura, status, texto e motivo do
problema:

![Relatório HTML do CaptionQC para demo.srt, com seis legendas em tabela, três ok, um alerta de intervalo curto e dois erros por velocidade, linha longa e sobreposição](docs/assets/relatorio-html.png)

## O que é verificado

Cada legenda recebe `ok`, `warning` (alerta) ou `error` (erro), sempre com o
motivo. No perfil padrão:

| Regra | Alerta | Erro |
| --- | ---: | ---: |
| Caracteres por segundo | > 20 | > 25 |
| Duração | < 1000 ms ou > 7000 ms | < 500 ms ou ≤ 0 |
| Linhas por legenda | > 2 | > 3 |
| Caracteres por linha | > 42 | > 50 |
| Intervalo até a próxima | < 80 ms | sobreposição |
| Texto e ordem | fora de ordem | texto vazio |
| Repetição | mesmo texto da legenda anterior | — |
| Maiúsculas | frase longa quase toda em maiúsculas | — |

Repetição compara o texto visível ignorando caixa e espaços repetidos, mas
só entre legendas consecutivas. Maiúsculas só alerta quando há pelo menos
três palavras, doze letras e 90% das letras em caixa alta; sigla ou rótulo
curto não é tratado como frase gritada.

Caracteres por segundo conta o texto visível, sem tags de marcação, incluindo
espaços entre palavras e excluindo quebras de linha. Combinação inválida de
limites, como alerta maior que o limite de erro, é recusada antes da análise.

## Relatórios e códigos de saída

No terminal sai um resumo por arquivo e a lista de problemas. O JSON guarda
perfil, limites usados, resumo e os dados de cada legenda; no lote, guarda
também a lista de arquivos. O HTML é um arquivo único, sem JavaScript. O CSV
tem uma linha por legenda, com código de cada problema, para abrir em
planilha e filtrar. O SARIF 2.1.0 leva os mesmos achados para ferramentas de
CI e revisão de código, com regra, nível, arquivo, legenda, linha de
origem (`startLine`) e tempos. Célula de CSV que começaria como fórmula
em planilha (`=`, `+`, `-`, `@`) é neutralizada com apóstrofo. Arquivo
único ilegível gera os relatórios pedidos marcando o erro e sai com
código 2, sem quebrar a geração de HTML/CSV/SARIF/ritmo.

| Código | Significado |
| ---: | --- |
| 0 | nenhum erro; alertas são permitidos |
| 1 | pelo menos uma legenda com erro |
| 2 | uso inválido, entrada ilegível/malformada ou falha ao gravar saída |

Dá para usar em CI sem transformar alerta em falha do build. Se a sua regra
for mais rígida, trate `summary.status` do JSON no seu próprio script.

## Correções seguras

Com `--fix` ou `--fix-dir`, o CaptionQC grava outro arquivo aplicando apenas:

- ordenar as legendas pelo tempo de início;
- normalizar espaços repetidos, bordas e linhas vazias;
- remover sobreposição simples encurtando o fim da legenda anterior, de
  preferência deixando o intervalo mínimo configurado;
- com `--split-long`, dividir uma legenda longa demais em duas no ponto
  natural de pontuação, repartindo o tempo proporcionalmente ao texto.

A divisão é sempre opt-in: `--split-long` exige `--fix` ou `--fix-dir` e não
acontece na auditoria comum. Ela só divide quando existe pontuação natural,
não há tags nem bloco de override ASS no texto, cada parte cabe nas linhas recomendadas e as duas
mantêm duração mínima recomendada, intervalo mínimo e velocidade de leitura
recomendada. Sem essas condições, a legenda fica intacta. O texto não é
reescrito; só ganha uma fronteira de legenda e quebras de linha.

No WebVTT, identificador da legenda e posicionamento/estilo (`cue settings`,
como `align:center` ou `line:90%`) são preservados na cópia. No ASS/SSA, a
cópia preserva estilo, nome de quem fala, os demais campos do evento e as
tags de posicionamento; linhas `Comment` de produção não viram legenda nem
entram na cópia. `\N` é quebra de linha e `\n` é quebra suave (espaço);
campo `Text` fora do fim do `Format` é lido sem perder vírgulas do texto.
No TTML, a cópia preserva o `<head>` original (estilos, layout e
metadados) e os atributos do `<tt>`. Arquivo em windows-1252 é lido e a
cópia corrigida sai em UTF-8. Na comparação, `--fix` desloca todas as legendas pelo
deslocamento sistemático mediano antes das outras correções seguras. Na divisão, a
segunda parte recebe identificador derivado para não duplicar o original.
Ele não tenta ressincronizar com a fala. Quando remover a sobreposição
zeraria a duração, a legenda fica como está e o problema continua no
relatório. Saída nunca sobrescreve a entrada.

## Limites

- Não avalia sincronia com o áudio, ortografia, tradução ou qualidade da
  transcrição. A comparação mede uma legenda contra outra, não contra a
  fala; se a referência estiver errada, o deslocamento sai errado junto.
- ASS/SSA: lê a seção `[Events]`; não interpreta animação, karaokê nem
  desenho além de ignorar o desenho na contagem de caracteres. A cópia
  corrigida preserva cabeçalho e estilos originais, mas comentários de
  produção não são mantidos.
- TTML/DFXP: lê os `<p>` e os tempos; não interpreta layout, animação nem
  regras de estilo além de guardar nome de estilo e região. A cópia
  corrigida preserva `<head>` e atributos do `<tt>`, mas regenera o
  `<body>` com tempos absolutos; estrutura de `<div>` aninhada não é
  mantida. Arquivo com `DOCTYPE`/`ENTITY` é recusado.
- A correção de deriva global assume atraso afim no tempo (deslocamento +
  escala). A segmentada cobre até 4 trechos com salto claro; corte sem
  pares suficientes dos dois lados, ou vários cortes pequenos, não é
  corrigido — o resíduo no relatório mostra quando o modelo não explica
  os pares.
- Não sabe se a quebra de linha faz sentido na frase.
- Arquivo VTT precisa do cabeçalho `WEBVTT`; bloco malformado gera erro em vez
  de ser ignorado em silêncio.
- Não faz transcrição, tradução, edição de vídeo, nuvem, login ou dashboard.

## Desenvolvimento

```bash
python3 -m unittest discover -s tests -v
```

A CI roda os testes em Python 3.10, 3.11 e 3.12, instala o pacote e executa
os exemplos, incluindo lote, SARIF, divisão opt-in, ASS com ritmo,
comparação de sincronia, correção de deriva global e segmentada, TTML/SBV
com `<head>` preservado, comparação em lote e alerta de ritmo. Para contribuir, veja
[CONTRIBUTING.md](CONTRIBUTING.md). Mudanças por versão estão no
[CHANGELOG.md](CHANGELOG.md); relatos de segurança seguem
[SECURITY.md](SECURITY.md).

## Licença

MIT. Veja [LICENSE](LICENSE).
