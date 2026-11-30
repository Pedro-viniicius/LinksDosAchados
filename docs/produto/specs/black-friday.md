# Especificação de UI/UX: Black Friday

Pedido do dono em 04/11/2026: ver só os produtos que a própria loja marca como oferta de Black Friday (Mercado Livre, Amazon, Shopee). Não vale "black" no título (327 títulos têm a palavra, quase todos cor ou marca). Plano do `arquiteto` em `docs/produto/planos/black-friday.md` (em paralelo). Esta spec só desenha a apresentação; o que depende do plano está em "A alinhar com o plano".

## Objetivo e usuário
O dono, sozinho, no computador, com pressa sazonal: quer abrir o site, ver "o que a loja diz que é Black Friday" e copiar mensagens desses produtos. Precisa confiar que o selo vem da loja, e saber se a marcação está em dia.

## Decisão de desenho (resumo)
1. **Entrada "Black Friday" é um filtro transversal, fora dos 4 grupos**, numa faixa própria acima dos grupos de abas. Black Friday não é um tema de produto (como Cozinha ou Games): um produto de Cozinha pode ser Black. Pôr dentro dos grupos obrigaria a escolher entre "Cozinha" e "Black" e esconderia metade da ideia.
2. **Nome: "Black Friday"** (por extenso). "Black" sozinho repete justamente a confusão dos 327 títulos (cor, marca) e some em leitor de tela sem contexto. Rótulo da entrada, do selo e das mensagens é o mesmo.
3. **Selo no cartão** em Tinta cheia com texto "Black Friday", não em Etiqueta (a cor Etiqueta fica nos ~5% de acento: Copiar, aba ativa, foco, desconto, logo).
4. **Contagem na própria entrada**, em Mono, como nas abas, e as contagens das abas passam a refletir o filtro (ver Layout).

## Fluxo
1. Dono abre o site: vê a faixa "Black Friday" com contagem (ex.: `Black Friday  38`).
2. Clica: a entrada fica ativa (`aria-pressed="true"`), a lista mostra só produtos marcados, de todas as abas (sem aba ativa, depende do `dev` da aba desmarcável; ver abaixo). Clicar de novo desliga.
3. Opcional: escolhe uma aba para refinar (Black Friday + Cozinha). Filtros de loja, busca, preço, ordem e título continuam valendo em conjunto.
4. Copia mensagens como sempre. O template não muda (ver pergunta Q4 sobre texto "Black Friday" na mensagem).
5. Sem produto marcado: estado vazio com a saída (abaixo).

Relação com a aba: com Black Friday ativo e **nenhuma aba escolhida**, a lista mostra todas as categorias marcadas (comportamento "sem aba = todos" que o `dev` está fazendo). Se houver aba escolhida, o filtro refina dentro da aba. Ativar Black Friday **não** apaga a aba escolhida e vice-versa; a combinação aparece no resumo da lista (ver Textos).

## Layout (mobile e desktop)
Ordem em `#telaOfertas`: faixa Black Friday → grupos de abas → contador → faixa de preços → filtros → lista.

**Faixa `.black-faixa`** (nova, dentro de `#tabs` ou logo antes dele; irmã dos `.tabs-grupo`):
- Desktop (≥ 640 px): mesma grade dos grupos (`.tabs-grupo`: coluna de 144 px com rótulo "Sazonal" + pílula). Reusa a linha para alinhar com os grupos; rótulo `.lbl` "Em oferta da loja".
- Mobile (< 640 px, onde os grupos empilham rótulo e pílulas): rótulo em cima, pílula embaixo, largura da pílula pelo conteúdo, alvo 44 px (`--alvo` com `pointer:coarse`).
- No `<select id="selCat">` do mobile (versão em lista das abas, `.sel-cat`): a entrada **não** vira `<option>`, porque é filtro e não categoria. Fica sempre a pílula visível acima do select.
- A pílula é um `<button type="button" class="tab tab-black" aria-pressed>` (reusa `.tab`, mesmo alvo, foco e `.active`), com o texto "Black Friday" e a contagem em `.muted` Mono.
- Diferença visual da pílula em relação às abas: ponto cheio em Tinta antes do texto não é necessário; a distinção vem da faixa separada e do rótulo. Mantém a regra "Etiqueta só em aba ativa": ativa = `.tab.active` (Etiqueta clara + borda + negrito). Nada novo de cor na entrada.
- Largura: sem rolagem horizontal em 320 px; texto "Black Friday 38" cabe em 1 linha (~130 px); `overflow-wrap:anywhere` herdado.

**Contagem**
- Na pílula: total de itens marcados que passam pelas regras de validade (não expirados), contando **todos** os itens (não só a aba atual), como a contagem das abas conta todos. Formato `38`, Mono, sem parênteses.
- Contagem das abas com Black Friday ativo: cada aba mostra quantos itens **marcados** tem (aba sem marcado mostra `0` e continua clicável; ao clicar cai no estado vazio da aba). Sem Black ativo, as abas contam tudo como hoje. Motivo: dono vê onde estão os Black sem clicar aba a aba.
- Leitura de tela: o botão tem `aria-label` completo, "Black Friday, 38 produtos, filtro" não é necessário; basta o nome acessível natural "Black Friday 38" mais `aria-pressed`. Contagem muda de forma programática: avisar em `#anuncioLista` (já `role="status"`): "Black Friday ligado: 38 produtos." / "Black Friday desligado: 1.240 produtos."
- O contador do cabeçalho (`#count`, totais por loja) não muda.
- Mudo no estado zero: `0` com a pílula ainda ativável (para chegar ao estado vazio com a explicação, não desabilitada; desabilitada esconderia o motivo).

## Selo no cartão
- Componente novo `.selo-black` no `renderCard`, na linha do rótulo da loja (logo no topo do cartão, ao lado do rótulo neutro da loja, que continua). Não entra em `.idade-preco` (essa linha é sobre idade do preço; misturar confunde "Black Friday" com "desatualizado").
- Texto fixo: **"Black Friday"**. Não abrevia em mobile.
- Estilo: pílula `--r-pill`, `padding:0 var(--s2)`, `font:var(--t-rotulo)`, fundo `--tinta`, texto `--sobre-tinta`, sem borda. Contraste: `#F7F7F5` sobre `#111110` ≈ 17:1; no escuro `#121211` sobre `#EDEDEA` ≈ 16:1. Os dois pares já existem e se invertem sozinhos no `prefers-color-scheme`. Nenhuma cor nova, nenhum token novo.
- Diferença do selo "Desatualizado": aquele é contorno neutro (`--linha-campo`), este é cheio; os dois podem aparecer juntos sem se parecer. Se aparecerem juntos, ficam em linhas distintas (loja+Black Friday em cima, idade do preço embaixo, como hoje).
- Quando a marcação está "velha" mas ainda válida (ver Expiração): selo continua igual; a idade aparece em `title`/tooltip não (tooltip não é acessível). Em vez disso, ver Expiração.
- Leitura de tela: o texto visível "Black Friday" basta; sem `aria-label` extra. Ordem do DOM: loja → selo → título.
- Conteúdo longo: o selo é `white-space:nowrap`; a linha da loja usa `flex-wrap:wrap` (se o rótulo de loja for longo, o selo quebra para a linha de baixo, não estoura o cartão).

## Estados
| Estado | Comportamento |
|---|---|
| Padrão | Pílula inativa, contagem; selo só nos marcados |
| Hover / foco / ativo | Herdam `.tab` (hover borda Mudo; foco anel `--foco` 2 px; ativo Etiqueta clara + borda + negrito) |
| Carregando / erro de carga | Como hoje (`#estadoLista`); a faixa fica escondida junto com as abas (`.sem-dados`), pois a contagem ainda não existe |
| Nenhum produto marcado (ver abaixo) | Pílula com `0`; ao clicar, estado vazio específico |
| Black ativo + filtros que zeram a lista | Estado "sem resultado" existente, com "Limpar filtros"; "Limpar filtros" **também desliga Black Friday?** Não: desliga só filtros de loja, busca, preço e título; o Black tem botão próprio no estado (ver Textos). Pergunta Q5 |
| Black ativo + aba sem marcado | Mensagem de aba sem Black (Textos) com ação "Ver todas as abas" |
| Marcação expirada | Ver abaixo |
| Sucesso | Não há ação própria; copiar segue com "✓ Copiado" |

### Estado vazio: nenhum produto marcado
Ocorre quando a coleta ainda não gravou marcação, ou toda marcação expirou. Usa o bloco `.vazio` existente (`htmlEstadoLista`, `role="status"`), no lugar da lista, com as abas e a faixa à vista (como `aba-vazia`, que esconde filtros e paginação).
- Diz o que houve e o que fazer, sem culpa: título "Nenhum produto marcado como Black Friday agora." Corpo: "A marcação vem da coleta. Rode a coleta para trazer o que as lojas marcam." Mais a linha de comando por loja, **o texto do comando depende do plano** (ver A alinhar). O site nunca pede credencial (regra existente do quadro de preços).
- Botões: primário secundário "Como atualizar a marcação" (abre o quadro de comandos, no padrão do "Como atualizar os preços") e "Ver todos os produtos" (desliga o filtro). Uma ação principal só: a de ver todos fica como `linklike`.
- Se a marcação existe só para algumas lojas (ex.: ML e Amazon sim, Shopee não), a lista mostra o que tem e uma nota fina acima: "Sem produtos marcados na Shopee." Com `role="status"` não repetido (nota é texto estático, não anuncia).

### Expiração da marcação
Princípio: **a loja diz que é Black Friday agora; o que a loja disse há semanas não vale**. Mesmo raciocínio do preço desatualizado.
- Marcação tem data de coleta (do plano). Passou do prazo: o produto **deixa de contar e de aparecer no filtro Black Friday e perde o selo**, em vez de continuar com selo "velho". Motivo: selo errado numa mensagem para grupo é pior que selo faltando; o dono não vê selo, não confia nele, e a mensagem nem leva o texto.
- Aviso discreto, fora da lista, quando há marcações expiradas: na faixa Black Friday, uma linha em Legenda Mudo: "12 produtos tinham o selo, mas a marcação está velha. Rode a coleta de novo." (singular: "1 produto tinha..."). Some quando 0. Texto, não só cor.
- O prazo vem do plano e é mostrado no texto do quadro de ajuda ("vale por N horas"); não escrever o número fixo no componente.
- Fim do evento: depois da data final configurada, a pílula some se a contagem for 0 (ver Q2).

## Textos da interface
Guardar em constante nova `TXT_BLACK` (linha própria, perto de `TXT_PRECOS`):
| Chave | Texto |
|---|---|
| rotuloFaixa | Em oferta da loja |
| entrada | Black Friday |
| anuncioLigado | Black Friday ligado: {N} produtos. (singular: "1 produto.") |
| anuncioDesligado | Black Friday desligado: {N} produtos. |
| selo | Black Friday |
| resumoComAba | Black Friday em {ABA}: {N} produtos. |
| vazioTitulo | Nenhum produto marcado como Black Friday agora. |
| vazioCorpo | A marcação vem da coleta. Rode a coleta para trazer o que as lojas marcam como Black Friday. |
| vazioAjuda | Como atualizar a marcação |
| vazioVerTodos | Ver todos os produtos |
| abaSemBlack | Nenhum produto de {ABA} está marcado como Black Friday. |
| abaSemBlackAcao | Ver todas as categorias |
| expirados | {N} produtos tinham o selo, mas a marcação está velha. Rode a coleta de novo. |
| expiradosUm | 1 produto tinha o selo, mas a marcação está velha. Rode a coleta de novo. |
| lojaSem | Sem produtos marcados na {LOJA}. |
| semResultadoBlack | Nenhum produto Black Friday com estes filtros. |
| desligarBlack | Desligar Black Friday |

Termos: "marcado", nunca "taggeado". "Coleta" é o termo que o dono já usa.

## Acessibilidade (WCAG 2.2 AA)
- A pílula é `<button>` nativo com `aria-pressed`, igual às abas; teclado: Tab/Enter/Espaço, sem setas customizadas. Ordem do DOM: faixa Black Friday antes dos grupos, que é a ordem visual.
- Foco visível: herda o anel `--foco` de 2 px; contraste 4,8:1 (claro) e o laranja no escuro, ambos ≥ 3:1.
- Selo: Tinta/`--sobre-tinta`, ~16–17:1 nos dois temas; texto, não só cor (SC 1.4.1). Tamanho `--t-rotulo` 12 px: abaixo do corpo, mas é rótulo auxiliar, como `.idade-preco .velho`.
- Alvo: `--alvo` (36 px; 44 px em `pointer:coarse`), SC 2.5.8 ok.
- Mudança de lista anunciada em `#anuncioLista` (role `status`, `aria-live="polite"`) ao ligar/desligar. O `render()` devolve o foco ao botão equivalente (`guardarFoco`/`devolverFoco`): a pílula precisa ser reconhecida por esses (`tipo:'black'`), senão o foco se perde ao re-renderizar.
- Estado vazio recebe `role="status"` (como os existentes); sem foco forçado, exceto quando o dono estava no estado e o botão some (regra existente `doEstado`).
- `prefers-reduced-motion`: sem animação nova.
- Zoom 200% e 320 px: faixa quebra para rótulo em cima; sem rolagem horizontal.

## O que o dev precisa implementar
1. `TXT_BLACK` (linha única) com os textos acima.
2. Estado `blackAtivo` (persistido em `localStorage`, como `activeCat`; chave nova) e filtro em `filtrarItens`/`filtrada` combinando com aba, loja, busca, preço e título. **Depende do campo do plano** (nome e forma da marcação em `GET /api/items`).
3. `contarAbas` que, com Black ativo, conta só os marcados; contagem total da pílula separada.
4. Faixa `.black-faixa` com a pílula em `desenharAbas`, usando `.tab`; fora de `selCat`; reconhecimento em `guardarFoco`/`devolverFoco`.
5. Selo `.selo-black` em `renderCard`, com `esc()` no texto, na linha da loja.
6. Estados vazios (nenhum marcado, aba sem Black, sem resultado) em `htmlEstadoLista`, e a nota de expirados e de loja sem marcação.
7. Quadro "Como atualizar a marcação" (reuso do padrão de `quadroPrecos`) quando o plano definir os comandos.
8. `#anuncioLista` ao ligar/desligar.
9. Conflito com `#telaOfertas.aba-vazia` e `.sem-dados`: a faixa deve ficar visível quando só a lista está vazia.
10. Se o plano criar nova categoria em vez de filtro (ver abaixo), as sections 2-4 mudam.
11. Testes de front em `testes/` (aviso do CLAUDE.md: `disparo.test.html` está perto do limite de navegações por hash; não somar lá). Página nova, p.ex. `testes/black.test.html`.
12. Se o disparo automático ganhar filtro "só Black Friday" na regra, é outra spec (não está nesta).

## Arquivos de apresentação afetados
`index.html` apenas (CSS: `.black-faixa`, `.tab-black`, `.selo-black`; marcação: faixa e selo; strings: `TXT_BLACK`). Nenhum token novo. Quem mexe: um `dev` está no `index.html` agora; a implementação desta spec só começa depois que ele terminar, e como depende de lógica de dados, fica com o `dev`; o `designer` entra na revisão visual (375 e 1280 px, claro e escuro).

## A alinhar com o plano
| Ponto | Hipótese desta spec | Se for diferente |
|---|---|---|
| Aba transversal x categoria própria | Filtro transversal (flag no item), fora dos grupos | Se o plano criar `cat` "Black Friday": o item deixaria sua categoria de produto, perdendo gênero, Cozinha etc.; recomendo contra. Se mesmo assim, vira 5º grupo "Sazonal" com uma só aba, sem `.tab-black`, e o selo continua |
| Forma do campo marcado | Booleano mais data de coleta (`black_em`), nome a definir | Contagem e expiração usam a data; sem data, não há expiração e o aviso de "marcação velha" sai |
| Prazo de expiração | Configurável como `preco_validade_horas`; mostrado no quadro | Número fixo: troca o texto do quadro |
| Como cada loja sinaliza | Só afeta o texto da ajuda e a nota "Sem produtos marcados na {LOJA}" | Se uma loja não tem sinal confiável, a nota vira "A {LOJA} não informa Black Friday" |
| Comando de coleta | Texto do quadro de ajuda por loja | Preencher `vazioCorpo`/quadro |
| A marcação sai do item quando a loja tira? | Sim (no próximo coletar, flag volta a falso) | Se não, o selo some só pela expiração |
| Campo no `/api/items` | Vem no item | Se não vier, a faixa fica oculta |
| API v1 do Achadinho Turbo | Fora do escopo | Se expor, é outra spec |

## Perguntas em aberto para o dono
- **Q1.** "Black Friday" por extenso serve, ou prefere "Black"? (Recomendo por extenso.)
- **Q2.** Depois do evento (27/11/2026 e a semana seguinte), a entrada some sozinha quando zerar, ou fica para sempre com `0`?
- **Q3.** Produto marcado que deixa de ser marcado pela loja: some do filtro e do selo na hora da próxima coleta (recomendado) ou fica até vencer o prazo?
- **Q4.** A mensagem copiada deve ganhar "Black Friday" no texto (ex.: título ou linha própria) quando o produto for marcado? Isso toca `buildMsg` e `montar_mensagem` (paridade), não só visual.
- **Q5.** "Limpar filtros" deve também desligar Black Friday, ou só os filtros comuns (recomendado: só os comuns, com botão próprio "Desligar Black Friday")?
- **Q6.** Produto marcado com preço desatualizado pode ser copiado? Hoje o selo "Desatualizado" já avisa; manter igual?
- **Q7.** No disparo automático, quer regra "só Black Friday"? (outra entrega)
