# Critério v31: detecção do substituto por objetivo

O portão do substituto disfarçado (`verificador/portao_substituto.py`) olha um plano novo e diz quais cards defeituosos dos últimos 30 dias ele repete. Um "substituto" é um card novo que refaz o mesmo trabalho de um card que já foi marcado como defeituoso, com outro nome. O portão acha o par por três sinais: o mesmo arquivo de teste, o mesmo ID de teste, ou um objetivo com sobreposição de palavras de 0,6 ou mais. O vínculo por conteúdo do passo 5/9 acrescenta um quarto sinal: os mesmos módulos de produto.

Este documento mede quanto desses sinais pega de verdade. A medida roda sobre um lote fixo de 24 pares sintéticos rotulados (`tests/verificador/lote_objetivo/lote.json`), sem nenhum dado real. Cada par traz o defeituoso e o novo, e o rótulo `substitui` (o novo refaz o defeituoso) ou `outro` (não refaz).

Um par é detectado quando o portão devolve algum motivo para ele ou quando os módulos dos dois se cruzam. O rótulo nunca entra nessa decisão: ele só serve para contar os erros depois. Falso positivo (FP) é um par `outro` detectado; falso negativo (FN) é um par `substitui` que passou sem ser detectado.

Comando: `python3 -I verificador/medir_deteccao.py --lote tests/verificador/lote_objetivo`

Saída do script, linha a linha:

```
pares: 24
- mesmo-arquivo: pares=3 FP=0 FN=0
- mesmo-id: pares=2 FP=0 FN=0
- mesmo-modulo: pares=2 FP=0 FN=0
- mesmo-objetivo: pares=3 FP=0 FN=0
- parafrase: pares=8 FP=0 FN=8
- controle: pares=3 FP=0 FN=0
- vizinho: pares=2 FP=0 FN=0
- parecido: pares=1 FP=1 FN=0
FP total: 1
FN detectável: 0
FN paráfrase (limite): 8
```

Como ler:

- As quatro primeiras classes (mesmo arquivo, mesmo ID, mesmo módulo, mesmo objetivo) são o que o portão promete achar. O FN dessas classes é 0, e o script sai com código 1 se um dia deixar de ser.
- `controle` e `vizinho` são pares que não devem ser detectados, e não foram.
- `parafrase` é o limite conhecido, explicado abaixo.
- `parecido` é o único falso positivo, explicado em seguida.

## Limite

O portão não acha o substituto parafraseado: 8 dos 8 pares da classe `parafrase` passam sem detecção (FN paráfrase = 8). Nesses pares o novo card refaz o trabalho do defeituoso com outras palavras no objetivo, outros arquivos de teste, outros IDs de teste e outros módulos. Sem uma palavra, um arquivo, um teste ou um módulo em comum, o portão só tem texto e conjuntos para comparar e não tem como saber que o sentido é o mesmo. Entender sentido pede um modelo, e o portão é determinístico de propósito.

Por isso a paráfrase é reportada como limite e não como falha: o script não sai com erro por causa dela. Quem fecha esse buraco é o revisor de plano, que pode declarar o que o card novo substitui (`implicados` junta o que ele declara com o que o portão acha). O número acima mostra o tamanho do que depende dessa declaração.

## Falso positivo

O lote tem 1 falso positivo (FP total = 1), na classe `parecido`: um par rotulado `outro` cujo objetivo tem sobreposição de 0,6 ou mais com o do defeituoso. As palavras se repetem (sobreposição de 0,83 nesse par), mas o trabalho é outro, e o portão acusa mesmo assim. Só subir o limiar tira esse caso, e o lote é pequeno demais para dizer até onde dá para subir sem perder substitutos reais: os 3 pares de `mesmo-objetivo` do lote têm sobreposição de 1,00, mas não porque os textos sejam iguais: o portão divide as palavras em comum pelo tamanho do menor dos dois conjuntos, e nesses pares as palavras do objetivo menor estão todas dentro do maior (inclusão). Um objetivo reescrito com palavras diferentes cairia mais baixo, e esse corte não foi medido.

Aceitar esse falso positivo é decisão do Jan. Enquanto ele não decidir diferente, o limiar de 0,6 fica como está e o custo é conhecido: um card legítimo com objetivo parecido demais pode ser barrado e precisa de revisão humana.
