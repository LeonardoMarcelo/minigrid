# Roteiro do vídeo de demonstração

As cinco cenas que o enunciado exige, com o comando a digitar, o que a tela
precisa mostrar e a frase a narrar. `./scripts/demo.sh` conduz as cenas 2 a 5
com pausas, para a gravação sair sem digitação ao vivo.

**Duração alvo:** 6 a 8 minutos.

Todos os comandos deste roteiro rodam **dentro da EC2-A**, em `/opt/minigrid`,
alcançada por `aws ssm start-session --target <id>`. Não há porta 22 aberta
neste projeto, e isso é parte do que se mostra.

## Antes de gravar

```bash
./scripts/preflight.sh          # ambiente em ordem
./scripts/ligar.sh              # instâncias de pé, imprime as URLs
./scripts/gerar-tarefa-jvm.sh   # produz minigrid/tarefas_exemplo/MonteCarloPi.jar
./scripts/demo.sh --sem-pausa   # ensaio: confirma que tudo passa
```

> O `gerar-tarefa-jvm.sh` é obrigatório antes da cena 3: o `.jar` da tarefa não
> é versionado, e sem ele a submissão JVM falha com arquivo inexistente. Ele é
> separado do `.jar` do *worker* de propósito — um é a tarefa que viaja na
> mensagem, o outro é a infraestrutura que a executa.

**Janelas a deixar abertas**, lado a lado:

| Janela | Conteúdo |
|---|---|
| 1 | terminal com o cliente |
| 2 | navegador no **painel** `http://<ip>:8080` |
| 3 | navegador no **Consul** `http://<ip>:8500/ui/dc1/services` |
| 4 | navegador no **RabbitMQ** `http://<ip>:15672/#/queues` |

> As três interfaces só respondem para os IPs em `ips_permitidos`. Se a tela
> ficar branca, é o security group fazendo o trabalho dele — e o seu IP mudou.

---

## Cena 1 — inicialização e registro no serviço de nomes

> *"Os componentes do MiniGrid sobem com um único comando. Esta é a exigência
> do requisito G: um arquivo `docker-compose.yml`, um `docker compose up`."*

Na EC2-A o `user-data` já subiu tudo no *boot*. Para mostrar o comando sendo o
comando, basta reexibir o estado:

```bash
docker compose ps
```

> *"Repare que nenhum trabalhador tem endereço configurado. Eles se registram
> sozinhos no serviço de nomes — e na verdade vão além: não escutam porta
> alguma, são consumidores de fila. Não há endereço para o cliente conhecer."*

```bash
docker compose run --rm cliente trabalhadores
```

**Mostrar na tela:** a aba do Consul, serviço `trabalhador`, e os nós
aparecendo com a arquitetura em `Meta`.

> *"E aqui estão as duas réplicas do coordenador. Só uma carrega a tag `lider`
> — ela ganhou um lock de sessão no Consul."*

**Mostrar:** Consul → Services → `coordenador`, as duas instâncias, uma com a
tag `lider`.

---

## Cena 2 — submissão por RPC e passagem pela fila

> *"Submeter é uma chamada remota em gRPC, e ela é assíncrona: devolve o
> identificador na hora, sem esperar a tarefa executar."*

```bash
ID=$(docker compose run --rm -T cliente submeter /tarefas/monte_carlo_pi.py \
     --entrada '{"amostras": 4000000, "semente": 7}')
echo $ID
```

> *"O identificador voltou em milissegundos, para uma tarefa que vai levar
> minutos. O coordenador publicou na fila e respondeu."*

**Mostrar:** aba do RabbitMQ, fila `minigrid.tarefas.python.qualquer`, com a
mensagem passando por ela.

> *"A fila é durável e as mensagens persistentes. Se nenhum trabalhador
> estivesse de pé, a tarefa esperaria aqui — é o desacoplamento no tempo que o
> requisito C pede."*

```bash
docker compose run --rm cliente acompanhar $ID
```

> *"`Acompanhar` é um fluxo: o servidor empurra cada mudança de estado. O
> cliente não consulta em laço."*

**Mostrar:** o painel, a linha da tarefa indo de `recebida` a `em_execucao`
com a barra de progresso avançando.

> Vale uma frase sobre o cliente, se houver tempo: *"e note que eu nunca passei
> endereço de coordenador nenhum para este comando — só o serviço de nomes. É a
> transparência de localização, e há um teste que verifica literalmente a
> assinatura da fachada para garantir que ela não aceite um endereço."*

---

## Cena 3 — dois tipos de ambiente virtualizado

> *"O requisito D pede pelo menos dois tipos de virtualização, e ao menos um nó
> em arquitetura de processador diferente. Vamos aos três ambientes."*

**Primeiro: contêiner x86_64, na EC2-A.**

```bash
docker compose run --rm cliente submeter /tarefas/contar_primos.py \
  --entrada '{"inicio": 2, "fim": 500000}'
```

**Mostrar:** painel, coluna `arquitetura` = `x86_64`.

**Segundo: contêiner aarch64, na EC2 Graviton. Sem emulação.**

```bash
docker compose run --rm cliente submeter /tarefas/monte_carlo_pi.py \
  --afinidade arm64 --entrada '{"amostras": 4000000, "semente": 7}'
```

**Mostrar:** painel, coluna `arquitetura` = `aarch64`, em destaque.

> *"Esta tarefa rodou em ARM nativo, num processador Graviton. Não é emulação —
> e, curiosamente, o Graviton é mais barato por hora que o x86 equivalente."*

Para provar na tela, por SSM na EC2-B:

```bash
uname -m           # aarch64
```

**Terceiro: a máquina virtual de processo. Fora de contêiner.**

> *"O segundo tipo de virtualização é a JVM. E repare: ela NÃO está no
> `docker-compose.yml`. O requisito G manda que o ambiente que não é contêiner
> seja iniciado por um script — e o sistema tem de funcionar antes dele
> existir."*

```bash
docker compose run --rm cliente submeter /tarefas/MonteCarloPi.jar --runtime jvm
```

> O ponto de entrada não precisa ser informado: com `--runtime jvm` o cliente
> usa `br.minigrid.tarefas.MonteCarloPi`. E o `.jar` é lido como **bytes e
> codificado em base64**, não como texto — um detalhe que custou um defeito
> para aparecer.

**Mostrar:** RabbitMQ, fila `minigrid.tarefas.jvm.qualquer` com **1 mensagem
esperando**. A tarefa foi aceita e está na fila; ninguém a executa ainda.

> *"A tarefa está aceita, na fila, esperando. Isto é o oposto de ser recusada:
> uma grade que rejeitasse trabalho por falta de nó adequado não teria
> desacoplamento no tempo nenhum. Agora ligo o trabalhador JVM."*

```bash
sudo systemctl start minigrid-worker-jvm      # na EC2-B
```

> A unidade já vem instalada e habilitada pelo `user-data`, mas **não
> iniciada** — justamente para esta cena existir. Fora da AWS, o equivalente é
> `./scripts/iniciar-worker-jvm.sh`.

**Mostrar:** Consul, o nó `trabalhador-jvm-...` aparecendo com
`ambiente=jvm`; e o painel, a tarefa saindo de `recebida` para `concluida`.

> *"O sistema o absorveu sozinho. Ninguém reconfigurou nada, ninguém reiniciou
> nada. E não é um caso especial no código: trabalhadores são consumidores de
> fila, e o sistema nunca consulta uma lista de nós para decidir se aceita uma
> tarefa."*

Se sobrar tempo, a tabela de comparação dos três ambientes, com números medidos
nesta infraestrutura:

```bash
./scripts/medir-ambientes.sh
```

| Ambiente | O que a máquina virtual imita | Tempo medido |
|---|---|---|
| Contêiner `aarch64` nativo | chamadas de sistema do Linux | **0,253 s** |
| Contêiner `x86_64` sob QEMU | as mesmas chamadas, outra ISA | **0,341 s** |
| JVM | um conjunto de instruções abstrato | **0,032 s** |

> *"A JVM é a mais rápida aqui porque o JIT compila o laço aritmético para
> código nativo. O contêiner emulado é o mais lento, e a diferença é o preço da
> tradução de instruções — não da virtualização em si."*

---

## Cena 4 — migração de tarefa em andamento

> *"Agora o requisito E. Vou submeter uma tarefa longa e desligar o trabalhador
> no meio dela."*

```bash
ID=$(docker compose run --rm -T cliente submeter /tarefas/monte_carlo_pi.py \
     --entrada '{"amostras": 40000000, "semente": 7}')
docker compose run --rm cliente acompanhar $ID &
```

**Esperar o progresso passar de 0,30.** Mostrar o checkpoint gravado:

```bash
curl -s "http://localhost:8500/v1/kv/minigrid/checkpoints/$ID?raw=true" | jq
```

> *"Este é o checkpoint. Note que não há um único número de ponto flutuante
> aqui: o progresso é string decimal, e os contadores são inteiros. É essa
> disciplina que permite retomar em outra arquitetura — e ela não é só
> convenção: há validação que recusa `float` e `tuple` na hora de GRAVAR, nos
> dois lados, no Python e no Java."*

```bash
docker stop minigrid-trabalhador
```

**Mostrar:** painel, o estado indo para **`migrada`** (amarelo).

> *"O trabalhador recebeu SIGTERM. Antes de sair, ele cancelou o consumo,
> publicou `migrada` e devolveu a tarefa à fila com o checkpoint. A ordem
> importa: cancelar o consumo primeiro é o que impede o broker de devolver a
> tarefa ao nó que está morrendo."*

```bash
docker start minigrid-trabalhador
```

**Mostrar:** o painel, o progresso **retomando de onde parou** — não de zero — e
a coluna `trabalhador` mudando de nome.

> *"Outro nó pegou a tarefa e retomou de trinta por cento. O identificador não
> mudou. Para o cliente, é a mesma tarefa: ele viu um evento `migrada` e o
> progresso continuar."*

```bash
docker compose run --rm cliente resultado $ID
```

> *"E o resultado é idêntico ao de uma execução sem interrupção. Migrar não
> trocou correção por disponibilidade."*

> **Este é um dos três gatilhos.** Se houver tempo, vale dizer os outros dois em
> uma frase: *"além do desligamento ordenado, a migração também dispara por
> morte abrupta do nó — aí quem devolve a tarefa é o broker, e um vigia no
> coordenador publica o evento — e por sobrecarga, quando o detector lê o
> `cpu.max` do cgroup e o trabalhador pede para ser substituído."*

---

## Cena 5 — eleição de novo coordenador

> *"Por último, o requisito F. Vou matar a réplica principal do coordenador."*

```bash
curl -s http://localhost:8500/v1/kv/minigrid/lider/endereco?raw=true
docker stop minigrid-coordenador-1
```

**Mostrar:** o painel, seção "Réplicas do coordenador" — a que era líder
desaparece.

> *"O líder morreu sem avisar ninguém. Não teria como: a morte foi abrupta. O
> que acontece é que a sessão dele no Consul deixa de ser renovada, expira, e o
> Consul libera o lock. O standby, que estava parado numa consulta bloqueante,
> acorda e assume."*

```bash
# acompanhar a troca
watch -n1 'curl -s http://localhost:8500/v1/kv/minigrid/lider/endereco?raw=true'
```

> *"Medimos esse prazo: 25,5 segundos, decompostos em 20,1 até o lock ser
> liberado e 2,2 até o standby adquiri-lo. E o número tem história — o documento
> de design prometia 20, até descobrirmos que o Consul aplica até o DOBRO do TTL
> como margem antes de invalidar a sessão. A primeira versão do laço levava 33
> segundos porque desperdiçava uma janela inteira de consulta bloqueante."*

**Mostrar:** painel, `coordenador-2` agora marcado **LÍDER**.

> *"E o cliente continua submetendo, sem reconfigurar nada. Ele resolve o líder
> pelo serviço de nomes a cada chamada."*

```bash
docker compose run --rm cliente submeter /tarefas/contar_primos.py \
  --entrada '{"inicio": 2, "fim": 100000}'
```

---

## Fechamento

> *"Resumindo: o cliente submeteu tarefas sem nunca saber onde elas rodavam.
> Elas executaram em contêineres de duas arquiteturas diferentes e numa máquina
> virtual de processo. Uma delas trocou de nó no meio da execução e terminou
> correta. E o coordenador foi substituído sem a aplicação perceber."*

**Mostrar por último:** o painel com a aba "Chamadas interceptadas".

> *"E tudo isso foi medido pelo interceptador do middleware: método, origem e
> tempo de resposta de cada chamada que atravessou o sistema. O painel é outro
> processo e não enxerga a memória do coordenador — então cada registro viaja
> até aqui pela própria exchange de eventos. O requisito do interceptador
> servindo ao requisito da publicação e assinatura."*

```bash
./scripts/desligar.sh      # desligar na frente da câmera
./scripts/custo.sh --credito 50
```

> *"E desligo as instâncias, porque crédito de nuvem não espera."*

---

## Conferir antes de enviar

- [ ] As cinco cenas aparecem, na ordem
- [ ] O `.jar` da tarefa foi gerado **antes** de gravar
- [ ] O `uname -m` do nó ARM está **legível** na tela
- [ ] A fila `jvm` aparece com mensagem **esperando**, antes de o worker subir
- [ ] O estado `migrada` aparece no painel
- [ ] O progresso **não** volta a zero depois da migração
- [ ] O checkpoint na tela **não** tem ponto flutuante
- [ ] A troca de líder aparece no painel
- [ ] O cliente submete com sucesso **depois** da troca
- [ ] As instâncias foram desligadas ao fim

### Nada sensível na tela

Esta é a conferência que não dá para refazer depois de publicar o vídeo:

- [ ] Nenhum `cat .env` e nenhum log com `S3_SECRET_KEY` ou senha do RabbitMQ
- [ ] O **ID da conta AWS** não aparece — ele vaza fácil em `terraform output`,
      em ARNs de role e no prompt de alguns shells
- [ ] Nenhum **IP de integrante** visível no `terraform.tfvars`, no
      `local.auto.tfvars` ou no security group aberto no console
- [ ] Se o console da AWS aparecer, o canto superior direito mostra conta e
      usuário — recorte, ou não mostre o console
