# Diagramas

## O que cada um mostra

### `arquitetura.mmd`

O diagrama que o enunciado exige. Evidencia, nominalmente:

1. **as quatro camadas** — aplicação, middleware MiniGrid, transporte, e
   SO/ambiente virtual;
2. **o caminho de uma tarefa**, numerado de 1 a 7, da chamada RPC do cliente
   até a fila de mensagens e o trabalhador;
3. **o serviço de nomes**, e as setas pontilhadas de registro e resolução que
   chegam nele;
4. **as duas réplicas do coordenador**, com o lock de liderança entre elas;
5. **o tipo de virtualização de cada nó** — contêiner `x86_64`, contêiner
   `aarch64`, e máquina virtual de processo (JVM) fora de contêiner.

Cores: verde é o líder, cinza o standby, roxo o serviço de nomes, laranja o nó
ARM, azul a JVM, amarelo as exchanges.

### `fluxo-tarefa.mmd`

Diagrama de sequência da submissão até o resultado. A segunda metade é o
requisito E: a tarefa troca de nó **e de arquitetura**, e o progresso não volta
a zero.

## Como exportar

```bash
npx -y @mermaid-js/mermaid-cli -i diagrama/arquitetura.mmd \
    -o diagrama/arquitetura.png -b white --size 2400

npx -y @mermaid-js/mermaid-cli -i diagrama/fluxo-tarefa.mmd \
    -o diagrama/fluxo-tarefa.png -b white --size 2000
```

A opção é `--size`, não `--width` nem `-w`.

> **Por que os `.mmd` não têm um cabeçalho de comentário.** O `mermaid-cli`
> falha ao interpretar um bloco `%%` que venha **antes** da declaração do
> diagrama (`graph TB`, `sequenceDiagram`): ele reporta
> `Parse error on line 1: Expecting 'NEWLINE', 'SPACE', 'GRAPH'`. Comentário
> depois da primeira linha funciona; antes, não. É por isso que esta explicação
> está aqui e não lá.
