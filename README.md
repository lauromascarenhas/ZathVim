# ZathVim

Leitor de PDF minimalista **estilo Zathura**, 100% orientado ao teclado (**ideologia Vim**), com suporte nativo a:

- **Highlights** (6 cores, seleção de texto totalmente pelo teclado em modo Visual)
- **Comentários por seleção** (destaca o trecho e anexa uma nota com marcador `[C]`)
- **Comentários por página** (notas vinculadas à página inteira com badge `[P:N]`)
<!-- - **Exportação real em PDF** via `pypdf` (`Highlight` + `Text` padrão ISO 32000, compatível com Okular, Evince, Zathura e Acrobat)
- **Exportação em Markdown** (`:export-md`) e persistência automática em JSON (SHA-256) -->

## Requisitos

Já utiliza as bibliotecas nativas do sistema (sem necessidade de instalar pacotes extras):

- Python 3
- `PySide6` (`QtPdf`, `QtWidgets`, `QtPrintSupport`)
- `pypdf` (para `:export-pdf` e `:import-pdf-annots`)

## Como executar

```bash
chmod +x zathvim.py
./zathvim.py caminho/do/arquivo.pdf
```

Ou via módulo Python:

```bash
python3 -m zathvim caminho/do/arquivo.pdf
```

Para gerar um PDF de exemplo e abrir:

```bash
python3 tests/make_sample.py
./zathvim.py exemplo_zathvim.pdf
```

## Atalhos de Teclado

Pressione **`F1`**, **`g?`** ou **`:keys`** dentro do aplicativo para abrir o guia pesquisável.

### Navegação (Zathura)
| Atalho | Ação |
|---|---|
| `h` / `j` / `k` / `l` (ou Setas) | Rolar esquerda / baixo / cima / direita (aceita contador, ex: `5j`) |
| `J` / `K` (`PgDn` / `PgUp`) | Próxima página / página anterior |
| `Space` / `Shift+Space` | Rolar tela inteira abaixo / acima |
| `Ctrl+f` / `Ctrl+b` | Rolar tela cheia abaixo / acima |
| `Ctrl+d` / `Ctrl+u` | Rolar meia tela abaixo / acima |
| `gg` / `G` (`<n>G`, `<n>gg`) | Primeira / última página (ou ir para página `<n>`) |
| `H` / `L` | Topo / rodapé da página atual |
| `Ctrl+o` / `Ctrl+i` | Voltar / avançar no histórico de saltos (jumplist) |
| `m<char>` / `'<char>` | Definir marca / ir para marca (`a-z`, `A-Z`, `0-9`, `''` volta) |
| `f` / `F` | Seguir link (hints) / copiar destino do link |
| `Tab` | Alternar Sumário / Índice |
| `q` / `ZZ` / `Ctrl+q` | Fechar painel ou sair |

### Visualização & Zoom (Zathura)
| Atalho | Ação |
|---|---|
| `+` / `=` / `zI` / `Ctrl++` | Aumentar zoom (`150=` define 150%) |
| `-` / `zO` / `Ctrl+-` | Diminuir zoom |
| `z0` | Zoom 100% |
| `a` | Ajustar à janela inteira (`best-fit`) |
| `s` | Ajustar à largura (`fit-width`) |
| `r` / `gr` | Rotacionar 90° horário / anti-horário |
| `R` | Recarregar documento |
| `d` | Alternar modo de página dupla |
| `Ctrl+r` | Alternar modo escuro (`recolor`) |
| `F5` / `F11` | Modo apresentação / Tela cheia |
| `Ctrl+n` / `Ctrl+m` | Ocultar/mostrar statusbar / inputbar |
| `Ctrl+p` | Imprimir |

### Busca & Comandos
| Atalho | Ação |
|---|---|
| `/` / `?` | Buscar à frente / para trás |
| `n` / `N` | Próxima ocorrência / anterior |
| `Ctrl+l` ou `:nohl` | Limpar destaques de busca |
| `,s` ou `:hl-search` | Transformar resultados da busca na página em highlights |
| `:` | Linha de comando Vim (com `Tab` e histórico `↑`/`↓`) |

### Highlights & Cursor / Seleção pelo Teclado (Modo CARET + VISUAL)
| Atalho | Ação |
|---|---|
| `v` / `V` | Entrar no modo **CARET** (cursor livre; `V` mostra guia da linha) |
| `gv` | Voltar à última posição do cursor |
| `ch` (ou `,h`) | Entrar no modo **CARET** pronto para destacar |
| `cs` (ou `,c`) | Entrar no modo **CARET** pronto para comentar |
| `h`/`j`/`k`/`l`, `w`/`b`/`e`, `0`/`^`/`$`, `gg`/`G`, `f<c>`/`F<c>` | Mover o cursor livremente (também aceita clique do mouse) |
| `v` / `Space` / `Enter` *(no CARET)* | **Ancorar** início da seleção na posição exata do cursor (`VISUAL`) |
| `V` *(no CARET)* | Ancorar seleção por linha inteira (`V-LINE`) |
| `Space` / `v` *(no VISUAL)* | Soltar âncora e reposicionar o cursor (`CARET`) |
| `iw` / `il` | Selecionar palavra inteira / linha inteira sob o cursor |
| `o` *(no VISUAL)* | Inverter ponta ativa da seleção |
| `m` / `H` / `Enter` | Aplicar **Highlight** (palavra no CARET ou seleção no VISUAL) |
| `c` | Criar **Comentário por seleção** (destaca + abre editor) |
| `y` | Copiar texto (palavra no CARET ou seleção no VISUAL) |
| `t` | Ciclar cor ativa do highlight |
| `e` / `d` | Editar / remover highlight(s) sob o cursor ou seleção |
| `J` / `K` | Mudar de página mantendo cursor livre |
| `Esc` | Voltar ao modo Normal |

### Comentários por Página, Seleção & Painel
| Atalho | Ação |
|---|---|
| `cp` / `cc` / `,p` | Criar ou editar **comentário da página atual** |
| `cP` / `,P` | Adicionar um **novo** comentário na página atual |
| `cs` / `,c` | Entrar em modo Visual pronto para **comentar seleção** |
| `ce` | Editar anotação mais próxima na página |
| `cd` | Excluir comentário(s) da página atual |
| `ca` / `cl` / `,a` | Alternar painel lateral de **Anotações & Comentários** |
| `]h` / `[h` (`gh` / `gH`) | Próximo / anterior highlight |
| `]c` / `[c` (`gc` / `gC`) | Próximo / anterior comentário (página ou seleção) |
| `]p` / `[p` | Próximo / anterior comentário de página |
| `]a` / `[a` | Próxima / anterior anotação |
| `,l` | Mostrar / ocultar camada de anotações na tela |
| `,1` .. `,6` | Escolher cor: amarelo, verde, azul, rosa, laranja, roxo |
| `u` / `U` | Desfazer / refazer alteração de anotação |
| `,e` / `:export-pdf [arq]` | Exportar PDF com anotações embutidas |
| `,m` / `:export-md [arq]` | Exportar notas em Markdown |

### Editor Modal de Comentário
- `Ctrl+S` ou `Ctrl+Enter`: salva e fecha imediatamente.
- `Esc`: alterna do modo `INSERT` para o mini-modo `NORMAL`:
  - `i` / `a` / `o` / `O`: voltar ao `INSERT`
  - `h` / `j` / `k` / `l` / `w` / `b` / `0` / `$` / `x` / `u`: edição básica Vim
  - `ZZ` ou `:wq`: salvar e fechar
  - `ZQ` ou `:q!`: descartar e fechar
- `Alt+1` .. `Alt+6`: trocar cor da anotação.

## Comandos úteis (`:`)

- `:open <arquivo.pdf>` / `:o`
- `:write` / `:w`
- `:export-pdf [caminho.pdf]`
- `:export-md [caminho.md]`
- `:export-json [caminho.json]` / `:import-json <caminho.json>`
- `:import-pdf-annots` (importa highlights/notas já presentes no PDF)
- `:hl <yellow|green|blue|pink|orange|purple>`
- `:set <opção> [valor]` (ex: `:set recolor true`, `:set dual-page 2`, `:set sidecar-beside-pdf true`, `:set scroll-step 90`)
- `:bmark <nome>` / `:bdelete <nome>` / `:blist` / `:marks`
- `:map <tecla> <comando>` / `:unmap <tecla>`
- `:info` / `:keys` / `:help`

## Testes

```bash
QT_QPA_PLATFORM=offscreen python3 tests/test_core.py
```
