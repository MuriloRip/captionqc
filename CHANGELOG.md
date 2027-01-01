# Changelog

Todas as mudanças relevantes do CaptionQC ficam registradas aqui. O projeto
segue [Versionamento Semântico](https://semver.org/lang/pt-BR/).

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
