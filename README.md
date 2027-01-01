# CaptionQC

Uma legenda pode estar sincronizada com o vídeo e ainda assim ser ruim de ler:
texto rápido demais, linha comprida, uma fala sobrepondo a outra ou intervalo
curto demais entre elas. O CaptionQC lê um arquivo SRT ou VTT, aponta esses
problemas legenda por legenda e, quando dá para corrigir sem inventar texto ou
tempo novo, gera uma cópia corrigida.

Ele foi feito para quem revisa legenda de vídeo, curso, streaming ou conteúdo
acessível e quer uma checagem rápida antes de publicar. Roda localmente, usa
só a biblioteca padrão do Python e não envia o arquivo para lugar nenhum.

## Instalação

Requer Python 3.10 ou mais novo.

```bash
git clone <url-do-repositorio>
cd captionqc
python3 -m pip install .
captionqc --version
```

Sem instalar, a partir da raiz do projeto:

```bash
PYTHONPATH=src python3 -m captionqc examples/demo.srt
```

## Uso

```bash
# Resumo e problemas no terminal
captionqc legenda.srt

# Relatórios para guardar ou compartilhar
captionqc legenda.srt --json relatorio.json --html relatorio.html

# Cópia com correções seguras; o arquivo original não é alterado
captionqc legenda.vtt --fix legenda-corrigida.vtt

# Limites mais rígidos para um público específico
captionqc legenda.srt --max-cps 17 --max-chars-per-line 37 --min-gap-ms 120
```

Use `captionqc --help` para ver todos os limites configuráveis.

### Exemplo reproduzível

O repositório traz dois arquivos de demonstração:

- `examples/demo.srt`: seis legendas com problemas plantados.
- `examples/demo.vtt`: exemplo limpo.

```bash
captionqc examples/demo.srt --json demo/report.json --html demo/report.html --fix demo/demo.fixed.srt
captionqc examples/demo.vtt
```

No SRT de demonstração, o resultado é 3 legendas ok, 1 alerta e 2 erros: uma
legenda rápida e longa demais, uma sobreposição de 500 ms e um intervalo de
40 ms. A cópia corrigida remove a sobreposição deixando 80 ms de intervalo. Os
relatórios gerados ficam em `demo/report.json` e `demo/report.html`.

## O que é verificado

Cada legenda recebe `ok`, `warning` (alerta) ou `error` (erro), sempre com o
motivo. Os padrões são:

| Regra | Alerta | Erro |
| --- | ---: | ---: |
| Caracteres por segundo | > 20 | > 25 |
| Duração | < 1000 ms ou > 7000 ms | < 500 ms ou ≤ 0 |
| Linhas por legenda | > 2 | > 3 |
| Caracteres por linha | > 42 | > 50 |
| Intervalo até a próxima | < 80 ms | sobreposição |
| Texto e ordem | fora de ordem | texto vazio |

Caracteres por segundo conta o texto visível, sem tags de marcação, incluindo
espaços entre palavras e excluindo quebras de linha.

Esses números são uma referência prática, não uma norma universal. Plataforma,
tamanho de tela e público mudam o que é confortável; por isso os limites podem
ser ajustados por flag. Combinações inválidas, como alerta maior que o limite
de erro, são recusadas antes da análise.

## Saída e códigos de saída

No terminal, a primeira linha resume o arquivo e as seguintes listam cada
problema com o número da legenda. O JSON traz os limites usados, o resumo e os
dados de cada legenda. O HTML é um relatório único, sem JavaScript nem arquivos
externos.

| Código | Significado |
| ---: | --- |
| 0 | nenhum erro; alertas são permitidos |
| 1 | pelo menos uma legenda com erro |
| 2 | uso inválido, arquivo ilegível/malformado ou falha ao gravar saída |

Isso permite usar o CaptionQC em CI sem transformar alerta em falha do build.
Se a sua regra for mais rígida, trate o campo `summary.status` do JSON no seu
próprio script.

## Correções seguras

Com `--fix`, o CaptionQC grava outro arquivo aplicando apenas:

- ordenar as legendas pelo tempo de início;
- normalizar espaços repetidos, bordas e linhas vazias;
- remover sobreposição simples encurtando o fim da legenda anterior, de
  preferência deixando o intervalo mínimo configurado.

Ele não reescreve texto, não quebra linha por conta própria e não tenta
ressincronizar com a fala. Quando remover a sobreposição zeraria a duração, a
legenda é mantida e o problema continua relatado. A saída não pode ser o mesmo
arquivo da entrada.

## Limites

- Não avalia sincronia com o áudio, ortografia, tradução ou qualidade da
  transcrição.
- Não entende se a quebra de linha faz sentido na frase.
- Tags são ignoradas nas medições e preservadas no texto, mas posicionamento e
  estilo VTT (`cue settings`) não são preservados na cópia corrigida.
- Arquivo VTT precisa do cabeçalho `WEBVTT`; bloco malformado gera erro em vez
  de ser ignorado em silêncio.
- Não faz transcrição, tradução, edição de vídeo, nuvem, login ou dashboard.

## Desenvolvimento

```bash
python3 -m unittest discover -s tests -v
```

A CI roda os testes em Python 3.10, 3.11 e 3.12, instala o pacote e executa os
exemplos. Para contribuir, veja [CONTRIBUTING.md](CONTRIBUTING.md). Mudanças
por versão estão no [CHANGELOG.md](CHANGELOG.md); relatos de segurança seguem
[SECURITY.md](SECURITY.md).

## Licença

MIT. Veja [LICENSE](LICENSE).
