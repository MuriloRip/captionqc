# Contribuindo

O CaptionQC é uma ferramenta pequena e de escopo fechado: validar a
legibilidade de arquivos SRT/VTT/ASS/SSA localmente. Correções de bug, testes de borda
e melhorias de documentação são bem-vindas. Transcrição, tradução, edição de
vídeo e sincronização automática com áudio ficam fora do projeto.

## Rodando localmente

Requer Python 3.10 ou mais novo. Não há dependências de execução.

```bash
python3 -m unittest discover -s tests -v
PYTHONPATH=src python3 -m captionqc examples/demo.srt
PYTHONPATH=src python3 -m captionqc examples/demo.vtt
```

Para testar a instalação:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/captionqc --version
```

## Antes de abrir um pull request

- Inclua um teste para correção de bug ou comportamento novo.
- Rode a suíte completa.
- Atualize o README quando mudar uso, limites ou saída.
- Registre mudanças relevantes no `CHANGELOG.md`.
- Não inclua legendas reais, dados pessoais ou segredos nos exemplos e testes.
